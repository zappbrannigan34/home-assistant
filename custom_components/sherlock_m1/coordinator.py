"""Coordinator and state manager for Xiaomi Sherlock M1 BLE Lock."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
from typing import Any

from homeassistant.components import bluetooth
from homeassistant.components.bluetooth.match import ADDRESS, BluetoothCallbackMatcher
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.util import dt as dt_util

from .ble_protocol import execute_lock_operation, parse_mibeacon_fe95
from .const import (
    CONF_BEACONKEY,
    CONF_LTMK,
    CONF_MAC,
    CONF_POST_LOGIN_DELAY,
    DEFAULT_NAME,
    DEFAULT_POST_LOGIN_DELAY,
    DOMAIN,
    FE95_UUID,
    STATE_BOLTED,
    STATE_LOCKED,
)

_LOGGER = logging.getLogger(__name__)


class SherlockM1Coordinator:
    """Manages passive MiBeacon advertisements and active BLE GATT operations."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize the coordinator."""
        self.hass = hass
        self.entry = entry
        self.mac: str = entry.data[CONF_MAC].upper()
        self.name: str = entry.title or DEFAULT_NAME
        self._ltmk: bytes = bytes.fromhex(entry.data[CONF_LTMK])
        bkey_hex = (entry.data.get(CONF_BEACONKEY) or "").strip()
        self._beaconkey: bytes | None = (
            bytes.fromhex(bkey_hex) if len(bkey_hex) == 32 else None
        )
        self.post_login_delay: float = float(
            entry.options.get(
                CONF_POST_LOGIN_DELAY,
                entry.data.get(CONF_POST_LOGIN_DELAY, DEFAULT_POST_LOGIN_DELAY),
            )
        )

        self._op_lock = asyncio.Lock()
        self._listeners: list[Callable[[], None]] = []
        self._unsub_ble: Callable[[], None] | None = None

        self.is_locked: bool | None = None
        self.is_bolted: bool = False
        self.is_locking: bool = False
        self.is_unlocking: bool = False
        self.is_jammed: bool = False

        self.rssi: int | None = None
        self.temperature_c: int | None = None
        self.battery_pct: int | None = None
        self.last_action: str | None = None
        self.last_scanner: str | None = None
        self.last_elapsed_sec: float | None = None
        self.last_error: str | None = None
        self.last_seen_iso: str | None = None

    @property
    def device_info(self) -> DeviceInfo:
        """Return Home Assistant DeviceInfo."""
        return DeviceInfo(
            identifiers={(DOMAIN, self.mac)},
            connections={(CONNECTION_BLUETOOTH, self.mac)},
            name=self.name,
            manufacturer="Xiaomi / Yunshi",
            model="Sherlock M1 (yunshi.lock.s2)",
            sw_version="2.0.0_0001",
        )

    @callback
    def async_add_listener(self, update_callback: Callable[[], None]) -> Callable[[], None]:
        """Register an entity state listener."""
        self._listeners.append(update_callback)

        @callback
        def _remove() -> None:
            if update_callback in self._listeners:
                self._listeners.remove(update_callback)

        return _remove

    @callback
    def _async_notify_listeners(self) -> None:
        """Notify all attached entities of state updates."""
        for listener in list(self._listeners):
            listener()

    @callback
    def async_start(self) -> None:
        """Start listening to passive/active Bluetooth advertisements."""
        svc_info = bluetooth.async_last_service_info(
            self.hass, self.mac, connectable=True
        ) or bluetooth.async_last_service_info(self.hass, self.mac, connectable=False)
        if svc_info is not None:
            self._handle_service_info(svc_info)

        self._unsub_ble = bluetooth.async_register_callback(
            self.hass,
            self._async_ble_callback,
            BluetoothCallbackMatcher({ADDRESS: self.mac}),
            bluetooth.BluetoothScanningMode.PASSIVE,
        )

    @callback
    def async_stop(self) -> None:
        """Unregister Bluetooth callback."""
        if self._unsub_ble is not None:
            self._unsub_ble()
            self._unsub_ble = None

    @callback
    def _async_ble_callback(
        self,
        service_info: bluetooth.BluetoothServiceInfoBleak,
        _change: bluetooth.BluetoothChange,
    ) -> None:
        """Handle incoming BLE advertisement from Sherlock M1."""
        if self._handle_service_info(service_info):
            self._async_notify_listeners()

    @callback
    def _handle_service_info(
        self, service_info: bluetooth.BluetoothServiceInfoBleak
    ) -> bool:
        """Extract RSSI, scanner source, and decrypted MiBeacon fields."""
        changed = False
        if service_info.rssi is not None and service_info.rssi != self.rssi:
            self.rssi = service_info.rssi
            changed = True

        if service_info.source and service_info.source != self.last_scanner:
            self.last_scanner = service_info.source
            changed = True

        self.last_seen_iso = dt_util.utcnow().isoformat()

        fe95 = service_info.service_data.get(FE95_UUID)
        if fe95:
            parsed = parse_mibeacon_fe95(fe95, self.mac, self._beaconkey)
            if "battery_pct" in parsed and parsed["battery_pct"] != self.battery_pct:
                self.battery_pct = parsed["battery_pct"]
                changed = True
            if (
                "is_locked" in parsed
                and not self.is_locking
                and not self.is_unlocking
                and parsed["is_locked"] != self.is_locked
            ):
                self.is_locked = parsed["is_locked"]
                self.last_action = (
                    "locked_passive" if self.is_locked else "unlocked_passive"
                )
                changed = True

        return changed

    async def _async_wait_connectable_device(self, timeout_sec: float = 12.0):
        """Wait for a connectable BLEDevice from HA Bluetooth proxies."""
        deadline = asyncio.get_running_loop().time() + timeout_sec
        while True:
            ble_dev = bluetooth.async_ble_device_from_address(
                self.hass, self.mac, connectable=True
            )
            if ble_dev is not None:
                svc = bluetooth.async_last_service_info(
                    self.hass, self.mac, connectable=True
                )
                if svc and svc.source:
                    self.last_scanner = svc.source
                return ble_dev
            if asyncio.get_running_loop().time() >= deadline:
                return None
            await asyncio.sleep(0.5)

    async def async_operate(self, action: str) -> dict[str, Any]:
        """Serialize and execute lock/unlock/bolt over BLE GATT."""
        async with self._op_lock:
            self.is_jammed = False
            self.last_error = None
            if action in ("lock", "bolt"):
                self.is_locking = True
                self.is_unlocking = False
            else:
                self.is_unlocking = True
                self.is_locking = False
            self._async_notify_listeners()

            try:
                ble_device = await self._async_wait_connectable_device(12.0)
                if ble_device is None:
                    raise HomeAssistantError(
                        f"Замок {self.name} ({self.mac}) не виден ни через один Bluetooth-прокси"
                    )

                result = await execute_lock_operation(
                    ble_device=ble_device,
                    ble_device_callback=lambda: bluetooth.async_ble_device_from_address(
                        self.hass, self.mac, connectable=True
                    ),
                    name=self.name,
                    ltmk=self._ltmk,
                    action=action,
                    post_login_delay=self.post_login_delay,
                )

                st_code = result["state_code"]
                self.is_locked = st_code in (STATE_LOCKED, STATE_BOLTED)
                self.is_bolted = st_code == STATE_BOLTED
                if "temperature_c" in result:
                    self.temperature_c = result["temperature_c"]
                self.last_action = f"{action}_ok"
                self.last_elapsed_sec = result.get("elapsed_sec")
                self.last_seen_iso = dt_util.utcnow().isoformat()

                self.hass.bus.async_fire(
                    f"{DOMAIN}_event",
                    {
                        "mac": self.mac,
                        "action": action,
                        "state": result["state"],
                        "attempt": result["attempt"],
                        "elapsed_sec": self.last_elapsed_sec,
                        "scanner": self.last_scanner,
                    },
                )
                return result

            except Exception as err:
                self.is_jammed = True
                self.last_error = str(err)
                self.last_action = f"{action}_failed"
                _LOGGER.error("Sherlock M1 %s failed: %s", action, err)
                raise HomeAssistantError(f"Ошибка BLE команды {action}: {err}") from err

            finally:
                self.is_locking = False
                self.is_unlocking = False
                self._async_notify_listeners()
