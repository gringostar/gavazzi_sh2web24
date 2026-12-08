"""Local control of Carlo Gavazzi SH2WEB24 controllers over Modbus TCP."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST, CONF_PORT, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .areas import assign_unassigned_areas
from .client import ControllerClient
from .const import CONF_ENTITIES, CONF_POLL_INTERVAL, DEFAULT_TIMEOUT, DOMAIN
from .coordinator import (
    GavazziCoordinator,
    GavazziInputCoordinator,
    GavazziObservationCoordinator,
    GavazziRuntime,
)
from .entity_migrations import enable_default_indicators
from .mapping import legacy_controller_name, validate_controls
from .observations import validate_observations

PLATFORMS = [Platform.LIGHT, Platform.SWITCH, Platform.BINARY_SENSOR, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    controls = validate_controls(entry.data[CONF_ENTITIES])
    # Rename only our earlier generated titles; retain user-assigned titles and IDs.
    if entry.title in {
        f"Smart House ({entry.data[CONF_HOST]})",
        f"SH2WEB24 ({entry.data[CONF_HOST]})",
    }:
        hass.config_entries.async_update_entry(
            entry,
            title=legacy_controller_name(controls),
        )
    client = ControllerClient(
        entry.data[CONF_HOST], entry.data[CONF_PORT], DEFAULT_TIMEOUT, controls
    )
    coordinator = GavazziCoordinator(hass, client, entry.data[CONF_POLL_INTERVAL])
    points = validate_observations(entry.data.get("observations", []))
    enable_default_indicators(hass, entry, points)
    try:
        await coordinator.async_config_entry_first_refresh()
        entry.runtime_data = GavazziRuntime(
            connections=entry.data.get("configured_connections", {}),
            connections_status=entry.data.get("connections_status", "not_available"),
            controls=coordinator,
            inputs=GavazziInputCoordinator(
                hass,
                client,
                [p for p in points if p.is_input or p.is_indicator],
            ),
            diagnostics=GavazziObservationCoordinator(
                hass,
                client,
                [p for p in points if not (p.is_input or p.is_indicator)],
                max(10, entry.data[CONF_POLL_INTERVAL]),
            ),
        )
        # Resolve the actual HA device ID before registering any child entities.
        hub = dr.async_get(hass).async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer="Carlo Gavazzi",
            model="SH2WEB24",
        )
        entry.runtime_data.hub_device_id = hub.id
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        # All platforms have registered now, so cross-platform entity IDs can be resolved.
        if entry.runtime_data.connections:
            for updates in (
                entry.runtime_data.controls,
                entry.runtime_data.inputs,
                entry.runtime_data.diagnostics,
            ):
                updates.async_update_listeners()
        assign_unassigned_areas(hass, entry, points, controls)
        # Cabinet signals now belong to the controller. Remove only empty, solely
        # owned former module devices after HA has moved their entity associations.
        devices = dr.async_get(hass)
        entities = er.async_get(hass)
        cabinet_identifiers = {
            (DOMAIN, f"{entry.entry_id}_module_{point.module_id}")
            for point in points
            if point.is_cabinet_module
        }
        # Old registries iterate device IDs; new registries iterate device entries.
        all_devices = [
            devices.async_get(item) if isinstance(item, str) else item for item in devices.devices
        ]
        for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
            solely_owned = (
                device.config_entry_id == entry.entry_id
                if hasattr(device, "config_entry_id")
                else device.config_entries == {entry.entry_id}
            )
            if (
                cabinet_identifiers.intersection(device.identifiers)
                and solely_owned
                and not er.async_entries_for_device(
                    entities, device.id, include_disabled_entities=True
                )
                and not any(d and d.via_device_id == device.id for d in all_devices)
            ):
                devices.async_remove_device(device.id)
    except BaseException:
        client.close()
        raise
    entry.async_on_unload(client.close)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
