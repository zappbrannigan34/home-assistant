"""Diagnostic sensors for Xiaomi Sherlock M1 BLE Lock."""

from __future__ import annotations

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    PERCENTAGE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity

from .coordinator import SherlockM1Coordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Sherlock M1 diagnostic sensors."""
    coordinator: SherlockM1Coordinator = entry.runtime_data
    async_add_entities(
        [
            SherlockM1RssiSensor(coordinator),
            SherlockM1TemperatureSensor(coordinator),
            SherlockM1BatterySensor(coordinator),
            SherlockM1LastActionSensor(coordinator),
        ]
    )


class _SherlockM1BaseSensor(SensorEntity):
    """Base diagnostic sensor for Sherlock M1."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: SherlockM1Coordinator, key: str) -> None:
        self._coordinator = coordinator
        self._attr_unique_id = f"{coordinator.mac.lower()}_{key}"
        self._attr_device_info = coordinator.device_info

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self._coordinator.async_add_listener(self._handle_coordinator_update)
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        self.async_write_ha_state()


class SherlockM1RssiSensor(_SherlockM1BaseSensor):
    """Passive BLE RSSI sensor."""

    _attr_name = "RSSI"
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: SherlockM1Coordinator) -> None:
        super().__init__(coordinator, "rssi")

    @property
    def native_value(self) -> int | None:
        return self._coordinator.rssi


class SherlockM1TemperatureSensor(_SherlockM1BaseSensor, RestoreSensor):
    """Internal lock die temperature reported via 0x2002 TLV stream."""

    _attr_name = "Temperature"
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: SherlockM1Coordinator) -> None:
        super().__init__(coordinator, "temperature")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._coordinator.temperature_c is None:
            restored = await self.async_get_last_sensor_data()
            if restored and restored.native_value is not None:
                try:
                    self._coordinator.temperature_c = int(float(restored.native_value))
                except (TypeError, ValueError):
                    pass

    @property
    def native_value(self) -> int | None:
        return self._coordinator.temperature_c


class SherlockM1BatterySensor(_SherlockM1BaseSensor, RestoreSensor):
    """Passive MiBeacon battery sensor (populated when lock broadcasts 0x100A)."""

    _attr_name = "Battery"
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: SherlockM1Coordinator) -> None:
        super().__init__(coordinator, "battery")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._coordinator.battery_pct is None:
            restored = await self.async_get_last_sensor_data()
            if restored and restored.native_value is not None:
                try:
                    self._coordinator.battery_pct = int(float(restored.native_value))
                except (TypeError, ValueError):
                    pass

    @property
    def native_value(self) -> int | None:
        return self._coordinator.battery_pct


class SherlockM1LastActionSensor(_SherlockM1BaseSensor, RestoreEntity):
    """Last executed or passively observed lock action."""

    _attr_name = "Last Action"
    _attr_icon = "mdi:history"

    def __init__(self, coordinator: SherlockM1Coordinator) -> None:
        super().__init__(coordinator, "last_action")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._coordinator.last_action is None:
            last = await self.async_get_last_state()
            if last and last.state not in ("unknown", "unavailable"):
                self._coordinator.last_action = last.state

    @property
    def native_value(self) -> str | None:
        return self._coordinator.last_action
