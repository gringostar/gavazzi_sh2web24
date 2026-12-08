"""Physical button inputs, output states and module fault indicators."""

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity

from .entity import GavazziObservationEntity


async def async_setup_entry(hass, entry, async_add_entities):
    entities = []
    for coordinator in (entry.runtime_data.inputs, entry.runtime_data.diagnostics):
        entities.extend(
            GavazziBinarySensor(coordinator, entry, point)
            for point in coordinator.points.values()
            if point.platform == "binary_sensor"
        )
    async_add_entities(entities)


class GavazziBinarySensor(GavazziObservationEntity, BinarySensorEntity):
    def __init__(self, coordinator, entry, point):
        super().__init__(coordinator, entry, point)
        if point.is_input:
            self._attr_icon = "mdi:gesture-tap-button"
        elif point.relationship == "diagnostic_presence":
            self._attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
        elif not point.is_output and point.relationship != "diagnostic_configuration_ok":
            self._attr_device_class = BinarySensorDeviceClass.PROBLEM

    @property
    def is_on(self):
        return self.point.value(self.raw_value)

    @property
    def icon(self):
        if self.point.is_indicator:
            if not self.available:
                return "mdi:help-circle-outline"
            return "mdi:led-on" if self.is_on else "mdi:led-off"
        return super().icon
