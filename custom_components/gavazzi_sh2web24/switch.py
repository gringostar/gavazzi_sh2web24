"""Switch entities, including driver-exported presence playback functions."""

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .entity import GavazziControl


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    coordinator = entry.runtime_data.controls
    async_add_entities(
        GavazziSwitch(coordinator, entry, control)
        for control in coordinator.client.controls.values()
        if control.kind == "switch"
    )


class GavazziSwitch(GavazziControl, SwitchEntity):
    """An on/off function exposed as a Home Assistant switch."""
