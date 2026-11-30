"""Local zero-cloud BLE protocol driver for Xiaomi Sherlock M1 (yunshi.lock.s2)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
import time
from typing import Any
import zlib

from bleak.backends.device import BLEDevice
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESCCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from .const import (
    AUTH_UUID,
    CTRL_UUID,
    LOCK_LOGS_UUID,
    LOCK_OPS_UUID,
    LOCK_STATE_UUID,
    OPCODES,
    STATE_NAMES,
    STDIO_TX_UUID,
)

_LOGGER = logging.getLogger(__name__)

RCV_RDY = bytes.fromhex("00000101")
RCV_OK = bytes.fromhex("00000100")
LOG_START = bytes.fromhex("20000000")


def _enc_session(app_key: bytes, app_iv: bytes, counter: int, plaintext: bytes) -> bytes:
    """Encrypt 1-byte lock command payload (7 bytes total)."""
    nonce = app_iv + b"\x00\x00\x00\x00" + counter.to_bytes(4, "little")
    return counter.to_bytes(2, "little") + AESCCM(app_key, tag_length=4).encrypt(
        nonce, plaintext, None
    )


def _dec_session(dev_key: bytes, dev_iv: bytes, data: bytes) -> bytes:
    """Decrypt lock state/log notification from device."""
    cnt = data[0] | (data[1] << 8)
    nonce = dev_iv + b"\x00\x00\x00\x00" + cnt.to_bytes(4, "little")
    return AESCCM(dev_key, tag_length=4).decrypt(nonce, data[2:], None)


def parse_stdio_2002_frame(buf: bytes) -> dict[str, Any]:
    """Parse 69-byte TLV status stream notified on 0x2002 (never GATT Read!)."""
    out: dict[str, Any] = {}
    if len(buf) < 16 or buf[0:4] != b"\xef\x00\x13\x27":
        return out
    total_len = int.from_bytes(buf[8:12], "little")
    if len(buf) < min(total_len, 20):
        return out
    idx = 14
    end = min(len(buf), total_len)
    while idx + 3 <= end:
        tag = buf[idx]
        if tag == 0x00:
            break
        vlen = int.from_bytes(buf[idx + 1 : idx + 3], "little")
        idx += 3
        if vlen == 0 or idx + vlen > end:
            break
        val = buf[idx : idx + vlen]
        idx += vlen
        if tag == 0x05 and vlen == 1:
            temp = int.from_bytes(val, "little", signed=True)
            if -30 <= temp <= 80:
                out["temperature_c"] = temp
        elif tag == 0x10 and vlen == 4:
            out["lock_rtc"] = int.from_bytes(val, "little")
    return out


def parse_mibeacon_fe95(
    payload: bytes, mac: str, beaconkey: bytes | None
) -> dict[str, Any]:
    """Parse passive Xiaomi MiBeacon v4/v5 0xFE95 service data."""
    result: dict[str, Any] = {}
    if len(payload) < 5:
        return result

    fctrl = int.from_bytes(payload[0:2], "little")
    pid = int.from_bytes(payload[2:4], "little")
    frame_cnt = payload[4]
    result["pid"] = pid
    result["frame_cnt"] = frame_cnt

    is_encrypted = bool(fctrl & 0x0008)
    has_mac = bool(fctrl & 0x0010)
    has_cap = bool(fctrl & 0x0020)
    has_obj = bool(fctrl & 0x0040)

    offset = 5
    if has_mac:
        offset += 6
    if has_cap:
        if offset < len(payload):
            cap = payload[offset]
            offset += 1
            if (cap & 0x20) and offset + 2 <= len(payload):
                offset += 2

    if not has_obj or offset >= len(payload):
        return result

    obj_bytes = payload[offset:]
    if is_encrypted:
        if not beaconkey or len(beaconkey) != 16 or len(obj_bytes) < 9:
            return result
        ext_cnt = obj_bytes[-7:-4]
        mic = obj_bytes[-4:]
        ciphertext = obj_bytes[:-7]
        mac_bytes_rev = bytes.fromhex(mac.replace(":", ""))[::-1]
        nonce = mac_bytes_rev + payload[2:4] + bytes([frame_cnt]) + ext_cnt
        try:
            obj_bytes = AESCCM(beaconkey, tag_length=4).decrypt(
                nonce, ciphertext + mic, b"\x11"
            )
        except Exception:
            return result

    pos = 0
    while pos + 3 <= len(obj_bytes):
        obj_id = int.from_bytes(obj_bytes[pos : pos + 2], "little")
        obj_len = obj_bytes[pos + 2]
        pos += 3
        if pos + obj_len > len(obj_bytes):
            break
        val = obj_bytes[pos : pos + obj_len]
        pos += obj_len

        if obj_id in (0x100A, 0x0005) and obj_len >= 1:
            batt = val[0]
            if 0 <= batt <= 100:
                result["battery_pct"] = batt
        elif obj_id == 0x000B and obj_len >= 5:
            act = val[0] & 0x0F
            result["mibeacon_lock_action"] = act
            if act in (0x00, 0x03, 0x04):
                result["is_locked"] = False
            elif act in (0x01, 0x02, 0x05):
                result["is_locked"] = True

    return result


async def execute_lock_operation(
    ble_device: BLEDevice,
    ble_device_callback: Callable[[], BLEDevice | None],
    name: str,
    ltmk: bytes,
    action: str,
    post_login_delay: float = 2.5,
) -> dict[str, Any]:
    """Connect through HA Bluetooth / ESPHome proxy, authenticate via ECDH+LTMK, and run lock command."""
    if action not in OPCODES:
        raise ValueError(f"Unsupported Sherlock M1 action: {action}")
    opcode = OPCODES[action]

    q_ctrl: asyncio.Queue[bytes] = asyncio.Queue()
    q_auth: asyncio.Queue[bytes] = asyncio.Queue()
    q_state: asyncio.Queue[bytes] = asyncio.Queue()
    stdio_buf = bytearray()

    dev_key = b""
    app_key = b""
    dev_iv = b""
    app_iv = b""
    session_ready = False
    t0 = time.monotonic()

    def _on_ctrl(_sender: Any, data: bytearray) -> None:
        q_ctrl.put_nowait(bytes(data))

    def _on_auth(_sender: Any, data: bytearray) -> None:
        q_auth.put_nowait(bytes(data))

    def _on_state(_sender: Any, data: bytearray) -> None:
        if not session_ready or len(data) < 7:
            return
        try:
            plain = _dec_session(dev_key, dev_iv, bytes(data))
            if plain:
                q_state.put_nowait(plain)
        except Exception as err:
            _LOGGER.debug("Ignoring undecryptable 0x1002 frame (%s)", err)

    def _on_logs(_sender: Any, _data: bytearray) -> None:
        return

    def _on_stdio(_sender: Any, data: bytearray) -> None:
        stdio_buf.extend(data)

    client = await establish_connection(
        BleakClientWithServiceCache,
        ble_device,
        name,
        max_attempts=3,
        ble_device_callback=ble_device_callback,
    )

    try:
        await client.start_notify(CTRL_UUID, _on_ctrl)
        await client.start_notify(AUTH_UUID, _on_auth)
        await client.start_notify(LOCK_STATE_UUID, _on_state)
        await client.start_notify(LOCK_LOGS_UUID, _on_logs)
        # Subscribe only (NEVER read 0x2002: firmware rd_author bug hangs SoftDevice)
        await client.start_notify(STDIO_TX_UUID, _on_stdio)
        await asyncio.sleep(0.35)

        priv = ec.generate_private_key(ec.SECP256R1())
        our_pub = priv.public_key().public_bytes(
            Encoding.X962, PublicFormat.UncompressedPoint
        )[1:]

        await client.write_gatt_char(CTRL_UUID, LOG_START, response=False)
        await asyncio.sleep(0.15)
        await client.write_gatt_char(
            AUTH_UUID, bytes([0, 0, 0, 3, 4, 0]), response=False
        )
        ack1 = await asyncio.wait_for(q_auth.get(), timeout=6.0)
        if ack1 != RCV_RDY:
            raise RuntimeError(f"Unexpected pubkey header ACK: {ack1.hex()}")

        for i in range(0, 64, 18):
            chunk = bytes([(i // 18) + 1, 0]) + our_pub[i : i + 18]
            await client.write_gatt_char(AUTH_UUID, chunk, response=False)
            await asyncio.sleep(0.04)

        ack2 = await asyncio.wait_for(q_auth.get(), timeout=6.0)
        if ack2 != RCV_OK:
            raise RuntimeError(f"Unexpected pubkey completion ACK: {ack2.hex()}")

        hdr = await asyncio.wait_for(q_auth.get(), timeout=6.0)
        if len(hdr) < 6:
            raise RuntimeError(f"Invalid peer pubkey header: {hdr.hex()}")
        num_frames = hdr[4] | (hdr[5] << 8)
        await client.write_gatt_char(AUTH_UUID, RCV_RDY, response=False)

        remote_pub = bytearray()
        for _ in range(num_frames):
            pkt = await asyncio.wait_for(q_auth.get(), timeout=6.0)
            remote_pub.extend(pkt[2:])
        await client.write_gatt_char(AUTH_UUID, RCV_OK, response=False)

        peer_key = ec.EllipticCurvePublicKey.from_encoded_point(
            ec.SECP256R1(), b"\x04" + bytes(remote_pub)
        )
        shared = priv.exchange(ec.ECDH(), peer_key)
        derived = HKDF(
            algorithm=SHA256(),
            length=64,
            salt=b"smartcfg-login-salt",
            info=b"smartcfg-login-info",
        ).derive(shared + ltmk)
        dev_key = derived[0:16]
        app_key = derived[16:32]
        dev_iv = derived[32:36]
        app_iv = derived[36:40]
        session_ready = True

        crc = (zlib.crc32(bytes(remote_pub)) & 0xFFFFFFFF).to_bytes(4, "little")
        proof = AESCCM(app_key, tag_length=4).encrypt(bytes(range(16, 28)), crc, None)
        await client.write_gatt_char(
            AUTH_UUID, bytes([0, 0, 0, 5, 1, 0]), response=False
        )
        ack3 = await asyncio.wait_for(q_auth.get(), timeout=6.0)
        if ack3 != RCV_RDY:
            raise RuntimeError(f"Unexpected proof header ACK: {ack3.hex()}")

        await client.write_gatt_char(AUTH_UUID, bytes([1, 0]) + proof, response=False)
        await asyncio.wait_for(q_auth.get(), timeout=6.0)
        cfm = await asyncio.wait_for(q_ctrl.get(), timeout=6.0)
        if not cfm or cfm[0] != 0x21:
            raise RuntimeError(
                f"Sherlock M1 login rejected: {cfm.hex() if cfm else 'empty'}"
            )

        # Sherlock M1 FW 2.0.0_0001 ignores 0x1001 writes during the ~2s post-login settle window
        await asyncio.sleep(post_login_delay)

        for cnt in (1, 2, 3):
            frame = _enc_session(app_key, app_iv, cnt, bytes([opcode]))
            await client.write_gatt_char(LOCK_OPS_UUID, frame, response=True)
            try:
                res = await asyncio.wait_for(q_state.get(), timeout=6.5)
                st_code = res[0]
                telemetry = parse_stdio_2002_frame(bytes(stdio_buf))
                return {
                    "ok": True,
                    "action": action,
                    "state_code": st_code,
                    "state": STATE_NAMES.get(st_code, f"0x{st_code:02x}"),
                    "attempt": cnt,
                    "elapsed_sec": round(time.monotonic() - t0, 2),
                    **telemetry,
                }
            except TimeoutError:
                _LOGGER.debug(
                    "Sherlock M1 %s attempt cnt=%d had no 0x1002 reply within 6.5s, retrying",
                    action,
                    cnt,
                )
                continue

        raise TimeoutError(
            f"Sherlock M1 command '{action}' timed out waiting for 0x1002 confirmation"
        )
    finally:
        if client.is_connected:
            try:
                await client.disconnect()
            except Exception as err:
                _LOGGER.debug("BLE disconnect cleanup warning: %s", err)
