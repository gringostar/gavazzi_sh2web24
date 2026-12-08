"""Apply controller room suggestions during an explicit configuration refresh."""

from homeassistant.core import callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN
from .locations import match_existing_area


@callback
def assign_unassigned_areas(hass, entry, points, controls):
    """Match unassigned devices to existing areas without creating rooms."""
    suggestions = {
        (DOMAIN, f"{entry.entry_id}_module_{point.module_id}"): point.area
        for point in points
        if point.module_family == "Module__LightSwitch" and point.area
    }
    suggestions.update(
        {
            (DOMAIN, f"{entry.entry_id}_{control.unique_id}"): control.area
            for control in controls
            if control.area
        }
    )
    devices = dr.async_get(hass)
    areas = list(ar.async_get(hass).async_list_areas())
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        if device.area_id is not None:
            continue
        for identifier in device.identifiers:
            if name := suggestions.get(identifier):
                if area_id := match_existing_area(name, areas):
                    devices.async_update_device(device.id, area_id=area_id)
                break
