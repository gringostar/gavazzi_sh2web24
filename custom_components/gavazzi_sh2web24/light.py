"""On/off and percentage dimmer entities matching existing Modbus controls."""

from homeassistant.components.light import ATTR_BRIGHTNESS, ColorMode, LightEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import GavazziControl


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data.controls
    async_add_entities(
        GavazziLight(coordinator, entry, control)
        for control in coordinator.client.controls.values()
        if control.kind == "light"
    )


class GavazziLight(GavazziControl, LightEntity):
    def __init__(self, coordinator, entry, control):
        super().__init__(coordinator, entry, control)
        mode = ColorMode.BRIGHTNESS if control.brightness else ColorMode.ONOFF
        self._attr_color_mode = mode
        self._attr_supported_color_modes = {mode}

    @property
    def brightness(self) -> int | None:
        if not self.control.brightness or self.is_on is None:
            return None
        value = self.coordinator.data[self.control.unique_id]
        return round(value * 255 / 100)

    async def async_turn_on(self, **kwargs) -> None:
        await self._async_set_state(True, kwargs.get(ATTR_BRIGHTNESS))
