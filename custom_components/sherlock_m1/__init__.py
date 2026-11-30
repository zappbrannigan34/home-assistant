"""Xiaomi Sherlock M1 BLE Lock custom integration."""

from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_MAC, Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN
from .coordinator import SherlockM1Coordinator

PLATFORMS: list[Platform] = [Platform.LOCK, Platform.SENSOR]

SERVICE_BOLT = "bolt"
SERVICE_BOLT_SCHEMA = vol.Schema(
    {
        vol.Optional(CONF_MAC): cv.string,
    }
)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Xiaomi Sherlock M1 from a config entry."""
    coordinator = SherlockM1Coordinator(hass, entry)
    coordinator.async_start()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    entry.runtime_data = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    if not hass.services.has_service(DOMAIN, SERVICE_BOLT):

        async def _async_handle_bolt(call: ServiceCall) -> None:
            target_mac = (call.data.get(CONF_MAC) or "").strip().upper()
            coordinators: list[SherlockM1Coordinator] = list(
                hass.data.get(DOMAIN, {}).values()
            )
            if not coordinators:
                raise HomeAssistantError("Нет настроенных замков Sherlock M1")
            for coord in coordinators:
                if not target_mac or coord.mac == target_mac:
                    await coord.async_operate("bolt")
                    return
            raise HomeAssistantError(f"Замок с MAC {target_mac} не найден")

        hass.services.async_register(
            DOMAIN, SERVICE_BOLT, _async_handle_bolt, schema=SERVICE_BOLT_SCHEMA
        )

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        coordinator: SherlockM1Coordinator | None = hass.data.get(DOMAIN, {}).pop(
            entry.entry_id, None
        )
        if coordinator is not None:
            coordinator.async_stop()
        if not hass.data.get(DOMAIN):
            hass.services.async_remove(DOMAIN, SERVICE_BOLT)
    return unload_ok
