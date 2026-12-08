"""Serialized Modbus reads and explicitly mapped on/off writes."""

from __future__ import annotations

import asyncio
from typing import Any

from .mapping import Control
from .observations import Observation


class ControllerError(Exception):
    """The controller could not complete an operation."""


class ControllerClient:
    """Own one connection and prevent concurrent requests on that connection."""

    def __init__(
        self, host: str, port: int, timeout: int, controls: list[Control], *, transport: Any = None
    ) -> None:
        self._errors: tuple[type[Exception], ...] = (ControllerError, OSError, TimeoutError)
        if transport is None:
            # HA's modbus dependency supplies its compatible pymodbus version.
            from pymodbus.client import AsyncModbusTcpClient
            from pymodbus.exceptions import ModbusException

            transport = AsyncModbusTcpClient(host, port=port, timeout=timeout, retries=0)
            self._errors += (ModbusException,)
        self._transport = transport
        self._lock = asyncio.Lock()
        self.controls = {control.unique_id: control for control in controls}

    async def _connect(self) -> None:
        if not self._transport.connected and not await self._transport.connect():
            raise ControllerError("Unable to connect to the controller")

    async def _read(self, control: Control) -> int:
        await self._connect()
        response = await self._transport.read_holding_registers(
            control.address,
            count=1,
            device_id=control.slave,
        )
        if response.isError() or len(response.registers) != 1:
            raise ControllerError(
                f"Read failed for slave {control.slave}, register {control.address}"
            )
        return response.registers[0]

    async def async_read_states(self) -> dict[str, int | None]:
        """Read exact mapped registers, avoiding gaps and unrelated addresses."""
        values: dict[str, int | None] = {}
        async with self._lock:
            for uid, control in self.controls.items():
                try:
                    values[uid] = await self._read(control)
                except self._errors as exc:
                    values[uid] = None
                    # A dropped connection affects every entity: do not multiply timeouts.
                    if not self._transport.connected:
                        raise ControllerError("Controller connection lost") from exc
            if all(value is None for value in values.values()):
                raise ControllerError("None of the configured registers could be read")
        return values

    async def async_write(
        self, unique_id: str, turn_on: bool, brightness: int | None = None
    ) -> None:
        """Write FC06 with the configured on/off value; never retry a write."""
        control = self.controls[unique_id]
        command = control.command(turn_on, brightness)
        async with self._lock:
            try:
                await self._connect()
                response = await self._transport.write_register(
                    control.address,
                    command,
                    device_id=control.slave,
                )
                if (
                    response.isError()
                    or response.address != control.address
                    or response.registers != [command]
                ):
                    raise ControllerError("Controller did not acknowledge the on/off command")
            except self._errors as exc:
                raise ControllerError("Controller write failed") from exc

    async def async_read_observations(self, points: list[Observation]) -> dict[str, int | None]:
        """Read only requested points, batching adjacent addresses without crossing gaps."""
        if not points:
            return {}
        ordered = sorted(points, key=lambda p: (p.slave, p.function_code, p.address))
        groups: list[list[Observation]] = []
        for point in ordered:
            if (
                groups
                and len(groups[-1]) < 32
                and (point.slave, point.function_code, point.address)
                == (groups[-1][-1].slave, groups[-1][-1].function_code, groups[-1][-1].address + 1)
            ):
                groups[-1].append(point)
            else:
                groups.append([point])
        values = {}
        # Release between batches so faster input polls and light commands can interleave.
        for group in groups:
            async with self._lock:
                try:
                    await self._connect()
                    first = group[0]
                    read = (
                        self._transport.read_input_registers
                        if first.function_code == 4
                        else self._transport.read_holding_registers
                    )
                    response = await read(first.address, count=len(group), device_id=first.slave)
                    if response.isError() or len(response.registers) != len(group):
                        raise ControllerError("Module register read failed")
                    for point, value in zip(group, response.registers, strict=True):
                        values[point.unique_id] = value
                except self._errors as exc:
                    values.update((point.unique_id, None) for point in group)
                    if not self._transport.connected:
                        raise ControllerError("Controller connection lost") from exc
        if all(value is None for value in values.values()):
            raise ControllerError("None of the module registers could be read")
        return values

    def close(self) -> None:
        self._transport.close()
