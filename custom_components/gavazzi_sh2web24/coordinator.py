"""Poll controller state and expose it to HA entities."""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import timedelta

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .client import ControllerClient, ControllerError
from .const import DOMAIN
from .observations import Observation

LOGGER = logging.getLogger(__name__)


class GavazziCoordinator(DataUpdateCoordinator[dict[str, int | None]]):
    def __init__(self, hass: HomeAssistant, client: ControllerClient, interval: int) -> None:
        super().__init__(hass, LOGGER, name=DOMAIN, update_interval=timedelta(seconds=interval))
        self.client = client

    async def _async_update_data(self) -> dict[str, int | None]:
        try:
            return await self.client.async_read_states()
        except ControllerError as exc:
            raise UpdateFailed(str(exc)) from exc


class GavazziObservationCoordinator(DataUpdateCoordinator[dict[str, int | None]]):
    def __init__(self, hass, client, points: list[Observation], interval: float | None):
        super().__init__(
            hass,
            LOGGER,
            name=f"{DOMAIN}_module_states",
            update_interval=timedelta(seconds=interval) if interval else None,
            always_update=False,
        )
        self.client = client
        self.points = {point.unique_id: point for point in points}

    async def _async_update_data(self):
        # Disabled entities have no listener context and produce no Modbus traffic.
        points = [self.points[uid] for uid in self.async_contexts() if uid in self.points]
        try:
            return await self.client.async_read_observations(points)
        except ControllerError as exc:
            raise UpdateFailed(str(exc)) from exc


class GavazziInputCoordinator(GavazziObservationCoordinator):
    """Use a precise timer: HA's normal coordinator intervals round to seconds."""

    def __init__(self, hass, client, points):
        super().__init__(hass, client, points, None)
        self._unsub_input_poll = None
        self._input_poll_task = None

    @callback
    def async_add_listener(self, update_callback, context=None):
        remove_listener = super().async_add_listener(update_callback, context)
        if self._unsub_input_poll is None and not (
            self.config_entry and self.config_entry.pref_disable_polling
        ):
            self._unsub_input_poll = async_track_time_interval(
                self.hass,
                self._async_poll_inputs,
                timedelta(seconds=0.5),
                cancel_on_shutdown=True,
            )

        @callback
        def remove():
            remove_listener()
            if not any(self.async_contexts()) and self._unsub_input_poll:
                self._unsub_input_poll()
                self._unsub_input_poll = None

        return remove

    async def _async_poll_inputs(self, _now):
        # A slow controller must not cause a backlog of half-second requests.
        if self._input_poll_task is not None or not any(self.async_contexts()):
            return
        self._input_poll_task = asyncio.current_task()
        try:
            await self.async_refresh()
        finally:
            self._input_poll_task = None

    async def async_shutdown(self):
        if self._unsub_input_poll:
            self._unsub_input_poll()
            self._unsub_input_poll = None
        if self._input_poll_task:
            self._input_poll_task.cancel()
            await asyncio.gather(self._input_poll_task, return_exceptions=True)
        await super().async_shutdown()


@dataclass
class GavazziRuntime:
    controls: GavazziCoordinator
    inputs: GavazziInputCoordinator
    diagnostics: GavazziObservationCoordinator
    hub_device_id: str = ""
    connections: dict = field(default_factory=dict)
    connections_status: str = "not_available"
