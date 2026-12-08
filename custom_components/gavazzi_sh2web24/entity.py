"""Shared control behavior for light and switch platforms."""

import asyncio

from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .client import ControllerError
from .connections import endpoint_unique_id, relationships_for_signal
from .const import DOMAIN
from .coordinator import GavazziCoordinator
from .device_links import parent_device_kwargs
from .mapping import Control
from .observations import Observation


def _function_entity(hass, entry, function_id):
    if hass is None:
        return None
    control = next(
        (item for item in entry.data.get("entities", []) if item["unique_id"] == function_id), None
    )
    if control is None:
        return None
    return er.async_get(hass).async_get_entity_id(
        control.get("kind", "light"),
        DOMAIN,
        f"{entry.entry_id}_{function_id}",
    )


def _endpoint_details(hass, entry, endpoint):
    details = dict(endpoint)
    uid = endpoint_unique_id(endpoint)
    if uid and hass is not None:
        entity_id = er.async_get(hass).async_get_entity_id(
            "binary_sensor",
            DOMAIN,
            f"{entry.entry_id}_{uid}",
        )
        if entity_id:
            details["entity_id"] = entity_id
    return details


class GavazziControl(CoordinatorEntity[GavazziCoordinator]):
    # This is the main entity of its own function device. The device supplies
    # its name; naming the entity as well would repeat the function name.
    _attr_has_entity_name = True

    def __init__(
        self, coordinator: GavazziCoordinator, entry: ConfigEntry, control: Control
    ) -> None:
        super().__init__(coordinator)
        self.control = control
        self._entry = entry
        self._attr_name = None
        self._attr_unique_id = f"{entry.entry_id}_{control.unique_id}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.entry_id}_{control.unique_id}")},
            name=control.name,
            manufacturer="Carlo Gavazzi",
            model="SH2WEB24",
            **parent_device_kwargs(
                DeviceInfo,
                DOMAIN,
                entry.entry_id,
                entry.runtime_data.hub_device_id,
            ),
        )
        self._attr_extra_state_attributes = {
            "modbus_address": control.address,
            "modbus_slave": control.slave,
            "project_location": control.room,
        }

    @property
    def extra_state_attributes(self):
        attributes = dict(self._attr_extra_state_attributes)
        runtime = self._entry.runtime_data
        attributes["connections_status"] = getattr(runtime, "connections_status", "not_available")
        connections = getattr(runtime, "connections", {}).get(self.control.unique_id)
        if connections is not None:
            for direction in ("inputs", "outputs"):
                attributes[f"configured_{direction}"] = [
                    _endpoint_details(self.hass, self._entry, endpoint)
                    for endpoint in connections[direction]
                ]
        return attributes

    @property
    def available(self) -> bool:
        return super().available and self.is_on is not None

    @property
    def is_on(self) -> bool | None:
        value = (self.coordinator.data or {}).get(self.control.unique_id)
        return self.control.is_on(value)

    async def async_turn_on(self, **kwargs) -> None:
        await self._async_set_state(True)

    async def async_turn_off(self, **kwargs) -> None:
        await self._async_set_state(False)

    async def _async_set_state(self, turn_on: bool, brightness: int | None = None) -> None:
        try:
            await self.coordinator.client.async_write(self.control.unique_id, turn_on, brightness)
        except ControllerError as exc:
            raise HomeAssistantError(str(exc)) from exc
        # Read back actual state; polling continues to observe physical switches.
        if self.control.write_delay:
            await asyncio.sleep(self.control.write_delay)
        await self.coordinator.async_request_refresh()


class GavazziObservationEntity(CoordinatorEntity):
    """A read-only signal belonging to a physical module."""

    _attr_has_entity_name = True

    def __init__(self, coordinator, entry, point: Observation):
        super().__init__(coordinator, context=point.unique_id)
        self.point = point
        self._entry = entry
        self._attr_unique_id = f"{entry.entry_id}_{point.unique_id}"
        self._attr_translation_key = (
            f"cabinet_{point.translation_key}" if point.is_cabinet_module else point.translation_key
        )
        self._attr_translation_placeholders = {"module": point.module_name}
        if point.is_input or point.is_output:
            self._attr_translation_placeholders["number"] = point.relationship[-1]
        self._attr_entity_registry_enabled_default = point.enabled_default
        self._attr_entity_category = (
            None if point.is_input or point.is_indicator else EntityCategory.DIAGNOSTIC
        )
        if point.is_cabinet_module:
            self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)})
        else:
            self._attr_device_info = DeviceInfo(
                identifiers={(DOMAIN, f"{entry.entry_id}_module_{point.module_id}")},
                name=point.module_name,
                manufacturer="Carlo Gavazzi",
                **parent_device_kwargs(
                    DeviceInfo,
                    DOMAIN,
                    entry.entry_id,
                    entry.runtime_data.hub_device_id,
                ),
            )
        self._attr_extra_state_attributes = {
            "modbus_address": point.address,
            "modbus_slave": point.slave,
            "modbus_function_code": point.function_code,
            "module_signal": point.relationship,
            "project_location": point.room,
        }
        self._paired_unique_id = (
            f"{entry.entry_id}_{point.paired_unique_id}" if point.paired_unique_id else None
        )
        if self._paired_unique_id:
            self._attr_extra_state_attributes["button_channel"] = int(point.relationship[-1])
            self._attr_extra_state_attributes["button_position"] = point.button_position

    @property
    def extra_state_attributes(self):
        attributes = dict(self._attr_extra_state_attributes)
        if self._paired_unique_id and self.hass is not None:
            if paired := er.async_get(self.hass).async_get_entity_id(
                "binary_sensor",
                DOMAIN,
                self._paired_unique_id,
            ):
                attributes["paired_entity"] = paired
        runtime = self._entry.runtime_data
        attributes["connections_status"] = getattr(runtime, "connections_status", "not_available")
        links = relationships_for_signal(
            getattr(runtime, "connections", {}),
            self.point.module_id,
            self.point.relationship,
        )
        if links:
            linked_entities = set()
            for link in links:
                if entity_id := _function_entity(self.hass, self._entry, link["function_id"]):
                    link["entity_id"] = entity_id
                    linked_entities.add(entity_id)
            attributes["configured_functions"] = links
            attributes["linked_controls"] = sorted(linked_entities)
        return attributes

    @property
    def raw_value(self):
        return (self.coordinator.data or {}).get(self.point.unique_id)

    @property
    def available(self):
        return super().available and self.point.value(self.raw_value) is not None

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        # The listener is now registered, so only enabled signals are fetched.
        await self.coordinator.async_request_refresh()
