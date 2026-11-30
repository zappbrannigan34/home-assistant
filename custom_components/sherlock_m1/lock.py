"""Lock platform for Xiaomi Sherlock M1 BLE Lock."""

from __future__ import annotations

from typing import Any

from homeassistant.components.lock import LockEntity, LockState
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .coordinator import SherlockM1Coordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Sherlock M1 Lock entity."""
    coordinator: SherlockM1Coordinator = entry.runtime_data
    async_add_entities([SherlockM1LockEntity(coordinator)])


class SherlockM1LockEntity(LockEntity, RestoreEntity):
    """Representation of Xiaomi Sherlock M1 BLE Lock."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_assumed_state = False

    def __init__(self, coordinator: SherlockM1Coordinator) -> None:
        """Initialize the lock entity."""
        self._coordinator = coordinator
        self._attr_unique_id = f"{coordinator.mac.lower()}_lock"
        self._attr_device_info = coordinator.device_info

    async def async_added_to_hass(self) -> None:
        """Restore last lock state and subscribe to coordinator updates."""
        await super().async_added_to_hass()
        if self._coordinator.is_locked is None:
            last_state = await self.async_get_last_state()
            if last_state is not None:
                if last_state.state == LockState.LOCKED:
                    self._coordinator.is_locked = True
                elif last_state.state == LockState.UNLOCKED:
                    self._coordinator.is_locked = False

        self.async_on_remove(
            self._coordinator.async_add_listener(self._handle_coordinator_update)
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        """Write updated state to Home Assistant."""
        self.async_write_ha_state()

    @property
    def is_locked(self) -> bool | None:
        """Return true if the lock is locked."""
        return self._coordinator.is_locked

    @property
    def is_locking(self) -> bool:
        """Return true if the lock is currently locking."""
        return self._coordinator.is_locking

    @property
    def is_unlocking(self) -> bool:
        """Return true if the lock is currently unlocking."""
        return self._coordinator.is_unlocking

    @property
    def is_jammed(self) -> bool:
        """Return true if the last BLE command failed or timed out."""
        return self._coordinator.is_jammed

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return diagnostic attributes."""
        return {
            "mac": self._coordinator.mac,
            "is_bolted": self._coordinator.is_bolted,
            "last_scanner": self._coordinator.last_scanner,
            "last_action": self._coordinator.last_action,
            "last_elapsed_sec": self._coordinator.last_elapsed_sec,
            "last_seen": self._coordinator.last_seen_iso,
            "last_error": self._coordinator.last_error,
        }

    async def async_lock(self, **kwargs: Any) -> None:
        """Lock the door over local BLE."""
        await self._coordinator.async_operate("lock")

    async def async_unlock(self, **kwargs: Any) -> None:
        """Unlock the door over local BLE."""
        await self._coordinator.async_operate("unlock")
