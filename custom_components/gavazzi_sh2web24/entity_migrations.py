"""Update integration defaults without overwriting user choices."""

from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er

from .const import DOMAIN


@callback
def enable_default_indicators(hass, entry, points):
    """Enable indicators disabled by old defaults before adding the platforms."""
    if entry.pref_disable_new_entities:
        return
    registry = er.async_get(hass)
    for point in points:
        if not point.is_indicator:
            continue
        entity_id = registry.async_get_entity_id(
            "binary_sensor",
            DOMAIN,
            f"{entry.entry_id}_{point.unique_id}",
        )
        if entity_id is None:
            continue
        entity = registry.async_get(entity_id)
        if entity and entity.disabled_by == er.RegistryEntryDisabler.INTEGRATION:
            registry.async_update_entity(entity_id, disabled_by=None)
