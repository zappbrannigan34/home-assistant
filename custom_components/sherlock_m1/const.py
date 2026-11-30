"""Constants for the Xiaomi Sherlock M1 BLE Lock integration."""

from __future__ import annotations

DOMAIN = "sherlock_m1"

CONF_MAC = "mac"
CONF_LTMK = "ltmk"
CONF_BEACONKEY = "beaconkey"
CONF_POST_LOGIN_DELAY = "post_login_delay"

DEFAULT_NAME = "Sherlock M1"
DEFAULT_POST_LOGIN_DELAY = 2.5

PRODUCT_ID_SHERLOCK_M1 = 0x0175  # 373 = yunshi.lock.s2

FE95_UUID = "0000fe95-0000-1000-8000-00805f9b34fb"
CTRL_UUID = "00000010-0000-1000-8000-00805f9b34fb"
AUTH_UUID = "00000016-0000-1000-8000-00805f9b34fb"
LOCK_OPS_UUID = "00001001-0065-6c62-2e74-6f696d2e696d"
LOCK_STATE_UUID = "00001002-0065-6c62-2e74-6f696d2e696d"
LOCK_LOGS_UUID = "00001003-0065-6c62-2e74-6f696d2e696d"
STDIO_TX_UUID = "00002002-0065-6c62-2e74-6f696d2e696d"

OP_UNLOCK = 0
OP_LOCK = 1
OP_BOLT = 2

OPCODES: dict[str, int] = {
    "unlock": OP_UNLOCK,
    "lock": OP_LOCK,
    "bolt": OP_BOLT,
}

STATE_UNLOCKED = 0
STATE_LOCKED = 1
STATE_BOLTED = 2

STATE_NAMES: dict[int, str] = {
    STATE_UNLOCKED: "unlocked",
    STATE_LOCKED: "locked",
    STATE_BOLTED: "bolted",
}
