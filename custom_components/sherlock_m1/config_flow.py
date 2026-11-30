"""Config flow for Xiaomi Sherlock M1 BLE Lock."""

from __future__ import annotations

import re
from typing import Any

import voluptuous as vol

from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_NAME
from homeassistant.helpers.device_registry import format_mac

from .const import (
    CONF_BEACONKEY,
    CONF_LTMK,
    CONF_MAC,
    CONF_POST_LOGIN_DELAY,
    DEFAULT_NAME,
    DEFAULT_POST_LOGIN_DELAY,
    DOMAIN,
    FE95_UUID,
    PRODUCT_ID_SHERLOCK_M1,
)

_HEX_RE = re.compile(r"^[0-9a-fA-F]+$")
_MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}$")


class SherlockM1ConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Xiaomi Sherlock M1 BLE Lock."""

    VERSION = 1

    def __init__(self) -> None:
        """Initialize flow."""
        self._discovered_mac: str | None = None

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle Bluetooth discovery of Xiaomi MiBeacon 0xFE95."""
        fe95 = discovery_info.service_data.get(FE95_UUID)
        if not fe95 or len(fe95) < 5:
            return self.async_abort(reason="not_supported")

        pid = int.from_bytes(fe95[2:4], "little")
        if pid != PRODUCT_ID_SHERLOCK_M1:
            return self.async_abort(reason="not_supported")

        await self.async_set_unique_id(format_mac(discovery_info.address))
        self._abort_if_unique_id_configured()

        self._discovered_mac = format_mac(discovery_info.address).upper()
        self.context["title_placeholders"] = {"name": f"{DEFAULT_NAME} ({self._discovered_mac})"}
        return await self.async_step_user()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle user configuration step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            raw_mac = format_mac(user_input[CONF_MAC].strip()).upper()
            ltmk = user_input[CONF_LTMK].strip().lower()
            beaconkey = (user_input.get(CONF_BEACONKEY) or "").strip().lower()
            name = (user_input.get(CONF_NAME) or DEFAULT_NAME).strip()
            delay = float(
                user_input.get(CONF_POST_LOGIN_DELAY, DEFAULT_POST_LOGIN_DELAY)
            )

            if not _MAC_RE.match(raw_mac):
                errors[CONF_MAC] = "invalid_mac"
            elif len(ltmk) != 64 or not _HEX_RE.match(ltmk):
                errors[CONF_LTMK] = "invalid_ltmk"
            elif beaconkey and (len(beaconkey) != 32 or not _HEX_RE.match(beaconkey)):
                errors[CONF_BEACONKEY] = "invalid_beaconkey"
            else:
                await self.async_set_unique_id(format_mac(raw_mac))
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=name,
                    data={
                        CONF_MAC: raw_mac,
                        CONF_LTMK: ltmk,
                        CONF_BEACONKEY: beaconkey,
                        CONF_POST_LOGIN_DELAY: delay,
                    },
                )

        schema = vol.Schema(
            {
                vol.Required(
                    CONF_NAME, default=DEFAULT_NAME
                ): str,
                vol.Required(
                    CONF_MAC, default=self._discovered_mac or ""
                ): str,
                vol.Required(CONF_LTMK): str,
                vol.Optional(CONF_BEACONKEY, default=""): str,
                vol.Optional(
                    CONF_POST_LOGIN_DELAY, default=DEFAULT_POST_LOGIN_DELAY
                ): vol.All(vol.Coerce(float), vol.Range(min=0.5, max=8.0)),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema, errors=errors)
