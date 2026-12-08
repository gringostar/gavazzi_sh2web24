"""Optional module bus voltage, current and communication quality."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass

from .entity import GavazziObservationEntity


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator = entry.runtime_data.diagnostics
    async_add_entities(
        GavazziSensor(coordinator, entry, point)
        for point in coordinator.points.values()
        if point.platform == "sensor"
    )


class GavazziSensor(GavazziObservationEntity, SensorEntity):
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator, entry, point):
        super().__init__(coordinator, entry, point)
        self._attr_native_unit_of_measurement = point.unit
        self._attr_suggested_display_precision = 2 if point.unit == "mA" else 1
        if point.unit == "V":
            self._attr_device_class = SensorDeviceClass.VOLTAGE
        elif point.unit == "mA":
            self._attr_device_class = SensorDeviceClass.CURRENT
        else:
            self._attr_icon = "mdi:signal"

    @property
    def native_value(self):
        return self.point.value(self.raw_value)
