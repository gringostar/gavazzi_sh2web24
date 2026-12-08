"""Verify wire-operation selection, failures and concurrency with a fake transport."""

import asyncio
from types import SimpleNamespace

import pytest
from conftest import client, mapping, observations


def response(value=0, *, error=False, address=0):
    return SimpleNamespace(registers=[value], address=address, isError=lambda: error)


class Transport:
    def __init__(self):
        self.connected = False
        self.calls = []
        self.responses = {}
        self.inflight = 0
        self.max_inflight = 0

    async def connect(self):
        self.connected = True
        return True

    async def read_holding_registers(self, address, *, count, device_id):
        self.calls.append(("read", address, count, device_id))
        self.inflight += 1
        self.max_inflight = max(self.max_inflight, self.inflight)
        await asyncio.sleep(0)
        self.inflight -= 1
        return self.responses.get(address, response())

    async def write_register(self, address, value, *, device_id):
        self.calls.append(("write", address, value, device_id))
        self.inflight += 1
        self.max_inflight = max(self.max_inflight, self.inflight)
        await asyncio.sleep(0)
        self.inflight -= 1
        return response(value, address=address)

    def close(self):
        self.connected = False


def make_client(transport):
    return client.ControllerClient(
        "test",
        502,
        5,
        [
            mapping.Control("First", "first", 0),
            mapping.Control("Second", "second", 26, slave=2, command_on=255),
        ],
        transport=transport,
    )


async def test_poll_reads_exact_registers_without_writing():
    transport = Transport()
    transport.responses[26] = response(1)
    controller = make_client(transport)
    assert await controller.async_read_states() == {"first": 0, "second": 1}
    assert transport.calls == [("read", 0, 1, 1), ("read", 26, 1, 2)]


async def test_write_only_uses_mapped_commands_and_slave():
    transport = Transport()
    controller = make_client(transport)
    await controller.async_write("second", True)
    await controller.async_write("second", False)
    assert transport.calls == [("write", 26, 255, 2), ("write", 26, 0, 2)]
    with pytest.raises(KeyError):
        await controller.async_write("not_mapped", True)
    assert len(transport.calls) == 2


async def test_one_register_failure_does_not_hide_other_entities():
    transport = Transport()
    transport.responses[26] = response(error=True)
    assert await make_client(transport).async_read_states() == {"first": 0, "second": None}


async def test_all_failed_reads_raise():
    transport = Transport()
    transport.responses = {0: response(error=True), 26: response(error=True)}
    with pytest.raises(client.ControllerError):
        await make_client(transport).async_read_states()


async def test_requests_are_serialized():
    transport = Transport()
    controller = make_client(transport)
    await asyncio.gather(controller.async_read_states(), controller.async_write("first", True))
    assert transport.max_inflight == 1


async def test_disconnected_device_stops_after_first_failed_connection():
    class Disconnected(Transport):
        async def connect(self):
            self.calls.append("connect")
            return False

    transport = Disconnected()
    with pytest.raises(client.ControllerError):
        await make_client(transport).async_read_states()
    assert transport.calls == ["connect"]


async def test_write_failure_is_not_retried():
    class FailedWrite(Transport):
        async def write_register(self, *args, **kwargs):
            self.calls.append("write")
            raise TimeoutError

    transport = FailedWrite()
    with pytest.raises(client.ControllerError):
        await make_client(transport).async_write("first", True)
    assert transport.calls == ["write"]


async def test_wrong_acknowledgement_is_rejected():
    class WrongAddress(Transport):
        async def write_register(self, *args, **kwargs):
            return response(1, address=999)

    with pytest.raises(client.ControllerError):
        await make_client(WrongAddress()).async_write("first", True)


async def test_shutdown_closes_connection():
    transport = Transport()
    controller = make_client(transport)
    await controller.async_read_states()
    controller.close()
    assert not transport.connected


async def test_dimmer_uses_percent_for_write_and_preserves_partial_state():
    transport = Transport()
    control = mapping.Control("Dimmer", "dimmer", 26, command_on=100, brightness=True)
    controller = client.ControllerClient("test", 502, 5, [control], transport=transport)
    await controller.async_write("dimmer", True, 128)
    await controller.async_write("dimmer", True)
    await controller.async_write("dimmer", False)
    assert transport.calls == [("write", 26, 50, 1), ("write", 26, 100, 1), ("write", 26, 0, 1)]
    transport.responses[26] = response(50)
    assert await controller.async_read_states() == {"dimmer": 50}
    for level in [-1, 256, True]:
        with pytest.raises(ValueError):
            await controller.async_write("dimmer", True, level)
    assert len([c for c in transport.calls if c[0] == "write"]) == 3


class ModuleTransport(Transport):
    async def read_input_registers(self, address, *, count, device_id):
        return await self._module_read("input", address, count, device_id)

    async def read_holding_registers(self, address, *, count, device_id):
        return await self._module_read("holding", address, count, device_id)

    async def _module_read(self, table, address, count, device_id):
        self.calls.append((table, address, count, device_id))
        self.inflight += 1
        self.max_inflight = max(self.max_inflight, self.inflight)
        await asyncio.sleep(0)
        self.inflight -= 1
        return self.responses.get(
            (table, address),
            SimpleNamespace(registers=list(range(count)), isError=lambda: False),
        )


async def test_inputs_batch_only_adjacent_enabled_registers(module_driver):
    transport = ModuleTransport()
    controller = make_client(transport)
    buttons = [p for p in observations.parse_observations(module_driver) if p.is_input]
    values = await controller.async_read_observations(buttons)
    assert values == {"module_7_in_1": 0, "module_7_in_2": 1}
    assert transport.calls == [("input", 31, 2, 1)]
    # No disabled diagnostics, gaps, or holding-register LED outputs were read.
    transport.calls.clear()
    assert await controller.async_read_observations([]) == {}
    assert transport.calls == []


async def test_input_and_holding_addresses_are_distinct_and_read_only(module_driver):
    transport = ModuleTransport()
    controller = make_client(transport)
    points = observations.parse_observations(module_driver)
    selected = [p for p in points if p.module_id == "7" and p.relationship in ("in_1", "out_1")]
    await controller.async_read_observations(selected)
    assert transport.calls == [("holding", 31, 1, 1), ("input", 31, 1, 1)]
    for point in points:
        with pytest.raises(KeyError):
            await controller.async_write(point.unique_id, True)
    assert len(transport.calls) == 2


async def test_indicator_on_does_not_turn_button_input_on(module_driver):
    transport = ModuleTransport()
    transport.responses[("holding", 31)] = response(1)
    transport.responses[("input", 31)] = response(0)
    points = [
        p
        for p in observations.parse_observations(module_driver)
        if p.unique_id in {"module_7_in_1", "module_7_out_1"}
    ]
    controller = make_client(transport)
    values = await controller.async_read_observations(points)
    states = {point.unique_id: point.value(values[point.unique_id]) for point in points}
    assert states == {"module_7_in_1": False, "module_7_out_1": True}
    assert transport.calls == [("holding", 31, 1, 1), ("input", 31, 1, 1)]


async def test_observation_batch_failure_is_local_and_length_checked(module_driver):
    transport = ModuleTransport()
    controller = make_client(transport)
    points = [p for p in observations.parse_observations(module_driver) if p.is_input]
    points.append(
        next(
            p
            for p in observations.parse_observations(module_driver)
            if p.relationship == "diagnostic_over_temperature"
        )
    )
    # A two-word request receiving one word must not shift button states.
    transport.responses[("input", 31)] = response(1)
    values = await controller.async_read_observations(points)
    assert values["module_7_in_1"] is None
    assert values["module_7_in_2"] is None
    assert values["module_9_diagnostic_over_temperature"] == 0


async def test_button_polls_diagnostics_and_commands_share_one_lock(module_driver):
    transport = ModuleTransport()
    controller = make_client(transport)
    points = observations.parse_observations(module_driver)
    await asyncio.gather(
        controller.async_read_observations([p for p in points if p.is_input]),
        controller.async_read_observations([p for p in points if not p.is_input]),
        controller.async_write("first", True),
    )
    assert transport.max_inflight == 1
