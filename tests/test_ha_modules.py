"""HA entity behavior and polling lifecycle; run with the HA runtime installed."""

import asyncio
from contextlib import contextmanager
from dataclasses import is_dataclass
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from conftest import load_module, mapping

pytest.importorskip("homeassistant", reason="Home Assistant runtime not installed locally")

coordinators = load_module("coordinator")
binary_sensors = load_module("binary_sensor")
sensors = load_module("sensor")
flows = load_module("config_flow")
observations = load_module("observations")
areas_module = load_module("areas")
migrations = load_module("entity_migrations")
connections = load_module("connections")


def upload_flow(monkeypatch, path):
    """Use a temporary synthetic upload with the same cleanup contract as HA."""

    async def executor(fn, *args):
        return await asyncio.to_thread(fn, *args)

    @contextmanager
    def uploaded_file(hass, file_id):
        assert file_id == "synthetic-upload-id"
        try:
            yield path
        finally:
            path.unlink()

    flow = flows.GavazziConfigFlow()
    flow.context = {}
    flow.hass = SimpleNamespace(async_add_executor_job=executor)
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = Mock()
    monkeypatch.setattr(flows, "process_uploaded_file", uploaded_file)
    monkeypatch.setattr(flows, "async_probe_host_key", AsyncMock())
    return flow


async def test_file_setup_without_ssh_or_credentials(monkeypatch, tmp_path, module_driver):
    path = tmp_path / "Driver.xml"
    path.write_text(module_driver)
    flow = upload_flow(monkeypatch, path)
    form = await flow.async_step_user()
    defaults = {key.schema: key.default() for key in form["data_schema"].schema}
    assert defaults["configuration_source"] == "file"
    form = await flow.async_step_user(
        {
            "host": " Controller.test ",
            "port": 502,
            "poll_interval": 5,
            "configuration_source": "file",
        }
    )
    assert form["step_id"] == "upload"
    flow.async_set_unique_id.assert_awaited_once_with("controller.test:502")
    form = await flow.async_step_upload({"driver_file": "synthetic-upload-id"})
    assert form["step_id"] == "select"
    assert len(flow._controls) == 3 and len(flow._observations) == 11
    assert not path.exists()
    flows.async_probe_host_key.assert_not_awaited()
    client = SimpleNamespace(async_read_states=AsyncMock(), close=Mock())
    monkeypatch.setattr(flows, "ControllerClient", Mock(return_value=client))
    flow.async_create_entry = Mock(return_value={"type": "create_entry"})
    assert await flow.async_step_select(
        {"name": "Sample controller", "entities": [flow._controls[0].unique_id]}
    ) == {"type": "create_entry"}
    client.async_read_states.assert_awaited_once()
    client.close.assert_called_once()
    saved = flow.async_create_entry.call_args.kwargs["data"]
    assert saved["discovery_source"] == "file"
    assert not {"username", "password", "driver_file"}.intersection(saved)
    assert saved["configured_connections"] == {}
    assert saved["connections_status"] == "not_available"
    assert saved["ssh_fingerprint"] == ""
    assert module_driver not in str(saved)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\xff",
        b"<sxweb>",
        b"<other/>",
        b'<!DOCTYPE sxweb [<!ENTITY x "unsafe">]><sxweb/>',
        b"x" * (mapping.MAX_MAPPING_BYTES + 1),
    ],
)
async def test_bad_upload_reprompts_and_removes_file(monkeypatch, tmp_path, data):
    path = tmp_path / "Driver.xml"
    path.write_bytes(data)
    flow = upload_flow(monkeypatch, path)
    form = await flow.async_step_upload({"driver_file": "synthetic-upload-id"})
    assert form["step_id"] == "upload"
    assert form["errors"] == {"base": "invalid_driver_file"}
    assert not path.exists()
    assert flow._controls == [] and flow._credentials == {}
    flows.async_probe_host_key.assert_not_awaited()


async def test_expired_upload_reprompts(monkeypatch):
    flow = flows.GavazziConfigFlow()
    flow.context = {}
    flow.hass = SimpleNamespace(async_add_executor_job=AsyncMock(side_effect=ValueError("Missing")))
    form = await flow.async_step_upload({"driver_file": "expired-upload-id"})
    assert form["errors"] == {"base": "invalid_driver_file"}


async def test_reconfigure_to_file_removes_credentials_after_modbus_check(
    monkeypatch, tmp_path, module_driver
):
    path = tmp_path / "Driver.xml"
    path.write_text(module_driver)
    flow = upload_flow(monkeypatch, path)
    controls = flows.parse_driver(module_driver)
    original = {
        "host": "controller.test",
        "port": 502,
        "poll_interval": 5,
        "username": "sample-user",
        "password": "synthetic-password",
        "ssh_fingerprint": "previously-pinned-key",
        "discovery_source": "controller",
        "entities": [controls[1].as_dict()],
        "configured_connections": {"stale": {}},
    }
    entry = SimpleNamespace(data=dict(original), title="Saved controller", entry_id="sample")
    flow._get_reconfigure_entry = lambda: entry
    form = await flow.async_step_reconfigure({"configuration_source": "file"})
    assert form["step_id"] == "upload"
    form = await flow.async_step_upload({"driver_file": "synthetic-upload-id"})
    defaults = {key.schema: key.default() for key in form["data_schema"].schema}
    assert defaults["name"] == entry.title
    assert defaults["entities"] == [controls[1].unique_id]
    assert entry.data == original
    client = SimpleNamespace(
        async_read_states=AsyncMock(side_effect=flows.ControllerError("Unavailable")), close=Mock()
    )
    monkeypatch.setattr(flows, "ControllerClient", Mock(return_value=client))
    flow.async_update_reload_and_abort = Mock(return_value={"type": "abort"})
    assign = Mock()
    monkeypatch.setattr(flows, "assign_unassigned_areas", assign)
    form = await flow.async_step_select(defaults)
    assert form["errors"] == {"base": "cannot_connect"}
    flow.async_update_reload_and_abort.assert_not_called()
    assert entry.data == original
    client.async_read_states.side_effect = None
    assert await flow.async_step_select(defaults) == {"type": "abort"}
    saved = flow.async_update_reload_and_abort.call_args.kwargs["data"]
    assert not {"username", "password", "driver_file"}.intersection(saved)
    assert saved["entities"] == original["entities"]
    assert saved["ssh_fingerprint"] == original["ssh_fingerprint"]
    assert saved["configured_connections"] == {} and saved["discovery_source"] == "file"
    assign.assert_called_once_with(flow.hass, entry, flow._observations, [controls[1]])
    flows.async_probe_host_key.assert_not_awaited()


async def test_reconfigure_from_file_to_sftp(monkeypatch, module_driver, functions_configuration):
    async def executor(fn, *args):
        return fn(*args)

    entry = SimpleNamespace(
        data={
            "host": "controller.test",
            "port": 502,
            "poll_interval": 5,
            "discovery_source": "file",
            "entities": [],
        },
        title="Saved controller",
    )
    flow = flows.GavazziConfigFlow()
    flow.context = {}
    flow.hass = SimpleNamespace(async_add_executor_job=executor)
    flow._get_reconfigure_entry = lambda: entry
    form = await flow.async_step_reconfigure()
    defaults = {key.schema: key.default() for key in form["data_schema"].schema}
    assert defaults["configuration_source"] == "file"
    key = SimpleNamespace(get_fingerprint=lambda _: "sample-fingerprint")
    monkeypatch.setattr(flows, "async_probe_host_key", AsyncMock(return_value=key))
    monkeypatch.setattr(flows, "async_fetch_driver", AsyncMock(return_value=module_driver))
    monkeypatch.setattr(
        flows, "async_fetch_functions", AsyncMock(return_value=functions_configuration)
    )
    assert (await flow.async_step_reconfigure({"configuration_source": "controller"}))[
        "step_id"
    ] == "sftp"
    assert (await flow.async_step_sftp({"username": "sample-user", "password": "sample-password"}))[
        "step_id"
    ] == "select"
    assert flow._configuration_source == "controller"
    assert flow._connections_status == "available" and flow._connections
    assert len(flow._controls) == 3 and len(flow._observations) == 11


async def test_discovery_prompts_for_credentials_and_checks_saved_identity(monkeypatch):
    flow = flows.GavazziConfigFlow()
    flow._connection = {"host": "controller.test"}
    flow.context = {}
    key = SimpleNamespace(get_fingerprint=lambda _: "sample-fingerprint")
    monkeypatch.setattr(flows, "async_probe_host_key", AsyncMock(return_value=key))
    fetch = AsyncMock()
    monkeypatch.setattr(flow, "_async_fetch", fetch)
    assert (await flow._async_start_discovery())["step_id"] == "sftp"
    fetch.assert_not_awaited()
    flow._entry = SimpleNamespace(data={"ssh_fingerprint": "different-fingerprint"})
    assert await flow._async_start_discovery() == "host_key_changed"
    fetch.assert_not_awaited()


@pytest.mark.parametrize(
    ("saved", "submitted", "expected"),
    [
        (
            {},
            {"username": " sample ", "password": " secret "},
            {"username": "sample", "password": " secret "},
        ),
        (
            {"username": "sample", "password": "old-secret"},
            {"username": "sample"},
            {"username": "sample", "password": "old-secret"},
        ),
        (
            {"username": "sample", "password": "old-secret"},
            {"username": "replacement", "password": "new-secret"},
            {"username": "replacement", "password": "new-secret"},
        ),
    ],
)
async def test_sftp_accepts_and_retains_credentials(monkeypatch, saved, submitted, expected):
    flow = flows.GavazziConfigFlow()
    flow._entry = SimpleNamespace(data=saved) if saved else None
    flow.context = {}
    fetch = AsyncMock(return_value=None)
    monkeypatch.setattr(flow, "_async_fetch", fetch)
    monkeypatch.setattr(flow, "async_step_select", AsyncMock(return_value={"step_id": "select"}))
    assert await flow.async_step_sftp(submitted) == {"step_id": "select"}
    fetch.assert_awaited_once_with(expected)
    assert flow._credentials == expected
    assert (flow._entry.data if saved else {}) == saved


async def test_sftp_does_not_reuse_password_for_changed_username(monkeypatch):
    flow = flows.GavazziConfigFlow()
    flow.context = {}
    flow._entry = SimpleNamespace(data={"username": "sample", "password": "saved-secret"})
    fetch = AsyncMock()
    monkeypatch.setattr(flow, "_async_fetch", fetch)
    form = await flow.async_step_sftp({"username": "another-user", "password": ""})
    assert form["errors"] == {"base": "invalid_auth"}
    fetch.assert_not_awaited()


async def test_rejected_credentials_are_not_saved_or_returned_to_form(monkeypatch):
    flow = flows.GavazziConfigFlow()
    flow.context = {}
    saved = {"username": "sample", "password": "saved-secret"}
    flow._entry = SimpleNamespace(data=dict(saved))
    monkeypatch.setattr(flow, "_async_fetch", AsyncMock(return_value="invalid_auth"))
    form = await flow.async_step_sftp({"username": "sample", "password": "rejected-secret"})
    assert form["errors"] == {"base": "invalid_auth"}
    assert flow._credentials == {}
    assert flow._entry.data == saved
    password_field = next(key for key in form["data_schema"].schema if key.schema == "password")
    assert password_field.default() is flows.vol.UNDEFINED


def test_configured_links_resolve_current_entity_ids(
    monkeypatch, module_driver, functions_configuration
):
    controls = flows.parse_driver(module_driver)
    graph = connections.parse_connections(module_driver, functions_configuration)
    entry = SimpleNamespace(
        entry_id="sample",
        data={"entities": [c.as_dict() for c in controls]},
        runtime_data=SimpleNamespace(
            hub_device_id="hub",
            connections=graph,
            connections_status="available",
        ),
    )
    coordinator = SimpleNamespace(data={}, last_update_success=True)
    registry = SimpleNamespace(
        async_get_entity_id=lambda platform, domain, uid: f"{platform}.{uid}"
    )
    entity_module = load_module("entity")
    monkeypatch.setattr(entity_module.er, "async_get", lambda _: registry)
    point = next(p for p in observations.parse_observations(module_driver) if p.is_input)
    button = binary_sensors.GavazziBinarySensor(coordinator, entry, point)
    button.hass = SimpleNamespace()
    assert button.extra_state_attributes["linked_controls"] == [
        "light.sample_function_41",
        "light.sample_function_58",
    ]
    light = entity_module.GavazziControl(coordinator, entry, controls[0])
    light.hass = button.hass
    attributes = light.extra_state_attributes
    assert attributes["connections_status"] == "available"
    assert attributes["configured_inputs"][0]["entity_id"] == "binary_sensor.sample_module_7_in_1"
    assert {p["kind"] for p in attributes["configured_outputs"]} == {"relay", "indicator"}


@pytest.mark.parametrize("metadata_available", [True, False])
async def test_optional_connections_fetch_preserves_controls(
    monkeypatch,
    module_driver,
    functions_configuration,
    metadata_available,
):
    async def executor(fn, *args):
        return fn(*args)

    flow = flows.GavazziConfigFlow()
    flow.hass = SimpleNamespace(async_add_executor_job=executor)
    flow._connection = {"host": "controller.test"}
    flow._host_key = object()
    monkeypatch.setattr(flows, "async_fetch_driver", AsyncMock(return_value=module_driver))
    fetch = AsyncMock(return_value=functions_configuration)
    if not metadata_available:
        fetch.side_effect = flows.DriverFetchError("Unavailable")
    monkeypatch.setattr(flows, "async_fetch_functions", fetch)
    assert await flow._async_fetch({"username": "test", "password": "not-real"}) is None
    assert len(flow._controls) == 3
    assert flow._connections_status == ("available" if metadata_available else "not_available")
    assert bool(flow._connections) == metadata_available


def device_field(info, name):
    return getattr(info, name, None) if is_dataclass(info) else info.get(name)


async def test_platform_submits_every_discovered_binary_signal(module_driver):
    points = observations.parse_observations(module_driver)
    inputs = SimpleNamespace(points={p.unique_id: p for p in points if p.is_input})
    diagnostics = SimpleNamespace(points={p.unique_id: p for p in points if not p.is_input})
    entry = SimpleNamespace(
        entry_id="sample",
        runtime_data=SimpleNamespace(
            inputs=inputs, diagnostics=diagnostics, hub_device_id="sample_hub"
        ),
    )
    added = []
    await binary_sensors.async_setup_entry(None, entry, added.extend)
    expected = {f"sample_{p.unique_id}" for p in points if p.platform == "binary_sensor"}
    assert {entity.unique_id for entity in added} == expected
    assert len(added) == len(expected)


def test_module_entities_availability_units_and_defaults(module_driver):
    entry = SimpleNamespace(
        entry_id="sample", runtime_data=SimpleNamespace(hub_device_id="sample_hub")
    )
    points = observations.parse_observations(module_driver)
    data = {point.unique_id: 0 for point in points}
    coordinator = SimpleNamespace(data=data, last_update_success=True)
    button_point = next(p for p in points if p.is_input)
    button = binary_sensors.GavazziBinarySensor(coordinator, entry, button_point)
    assert button.is_on is False and button.available
    assert button.entity_registry_enabled_default
    assert button.entity_category is None
    assert button.coordinator_context == button_point.unique_id
    indicator_point = next(point for point in points if point.is_indicator)
    indicator = binary_sensors.GavazziBinarySensor(coordinator, entry, indicator_point)
    assert indicator.entity_registry_enabled_default
    assert indicator.entity_category is None
    assert indicator.extra_state_attributes["button_channel"] == 1
    assert indicator.extra_state_attributes["button_position"] == "top_left"
    data[indicator_point.unique_id] = 0
    assert indicator.icon == "mdi:led-off"
    data[indicator_point.unique_id] = 1
    assert indicator.icon == "mdi:led-on"
    data[indicator_point.unique_id] = None
    assert indicator.icon == "mdi:help-circle-outline"
    data[indicator_point.unique_id] = 1
    coordinator.last_update_success = False
    assert indicator.icon == "mdi:help-circle-outline"
    coordinator.last_update_success = True
    assert device_field(button.device_info, "identifiers") == {
        ("gavazzi_sh2web24", f"sample_module_{button_point.module_id}")
    }
    assert device_field(button.device_info, "suggested_area") != "Study"
    data[button_point.unique_id] = 1
    assert button.is_on is True
    data[button_point.unique_id] = 65535
    assert button.is_on is None and not button.available
    point = next(p for p in points if p.unit == "V")
    sensor = sensors.GavazziSensor(coordinator, entry, point)
    data[point.unique_id] = 235
    assert sensor.native_value == 23.5
    assert not sensor.entity_registry_enabled_default
    assert sensor.native_unit_of_measurement == "V"
    assert device_field(sensor.device_info, "identifiers") == {("gavazzi_sh2web24", "sample")}
    assert sensor.translation_key == "cabinet_diagnostic_submaster_voltage"
    coordinator.last_update_success = False
    assert not sensor.available


async def test_poll_only_entities_with_active_contexts(module_driver):
    points = observations.parse_observations(module_driver)
    coordinator = object.__new__(coordinators.GavazziObservationCoordinator)
    coordinator.points = {p.unique_id: p for p in points}
    coordinator.client = SimpleNamespace(async_read_observations=AsyncMock(return_value={}))
    coordinator.async_contexts = lambda: iter([points[0].unique_id])
    await coordinator._async_update_data()
    coordinator.client.async_read_observations.assert_awaited_once_with([points[0]])


async def test_slow_input_poll_does_not_queue_and_cancellation_clears_task():
    coordinator = object.__new__(coordinators.GavazziInputCoordinator)
    coordinator._input_poll_task = None
    coordinator.async_contexts = lambda: iter(["sample_button"])
    started, release = asyncio.Event(), asyncio.Event()

    async def refresh():
        started.set()
        await release.wait()

    coordinator.async_refresh = AsyncMock(side_effect=refresh)
    task = asyncio.create_task(coordinator._async_poll_inputs(None))
    await started.wait()
    await coordinator._async_poll_inputs(None)
    assert coordinator.async_refresh.await_count == 1
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert coordinator._input_poll_task is None


async def test_input_shutdown_cancels_timer_and_inflight_poll(monkeypatch):
    coordinator = object.__new__(coordinators.GavazziInputCoordinator)
    cancel_timer = Mock()
    coordinator._unsub_input_poll = cancel_timer
    task = asyncio.create_task(asyncio.sleep(60))
    coordinator._input_poll_task = task
    shutdown = AsyncMock()
    monkeypatch.setattr(coordinators.GavazziObservationCoordinator, "async_shutdown", shutdown)
    await coordinator.async_shutdown()
    cancel_timer.assert_called_once()
    assert task.cancelled()
    assert coordinator._unsub_input_poll is None
    shutdown.assert_awaited_once()


async def test_reconfigure_preserves_identity_and_existing_selections(monkeypatch, module_driver):
    controls = flows.parse_driver(module_driver)
    entry = SimpleNamespace(
        title="Garden controller",
        entry_id="sample",
        data={
            "host": "controller.test",
            "port": 502,
            "poll_interval": 5,
            "entities": [controls[1].as_dict()],
        },
    )
    flow = flows.GavazziConfigFlow()
    flow.hass = SimpleNamespace()
    flow.context = {}
    flow._entry = entry
    flow._connection = {k: entry.data[k] for k in ("host", "port", "poll_interval")}
    flow._controls = controls
    flow._observations = observations.parse_observations(module_driver)
    flow._credentials = {"username": "sample-login", "password": "synthetic-password"}
    flow._name = entry.title
    form = await flow.async_step_select()
    defaults = {key.schema: key.default() for key in form["data_schema"].schema}
    assert defaults["entities"] == [controls[1].unique_id]
    flow.async_update_reload_and_abort = Mock(return_value={"type": "abort"})
    fake_client = SimpleNamespace(async_read_states=AsyncMock(return_value={}), close=Mock())
    monkeypatch.setattr(flows, "ControllerClient", Mock(return_value=fake_client))
    assign_areas = Mock()
    monkeypatch.setattr(flows, "assign_unassigned_areas", assign_areas)
    result = await flow.async_step_select({"name": entry.title, "entities": defaults["entities"]})
    assert result == {"type": "abort"}
    args, kwargs = flow.async_update_reload_and_abort.call_args
    assert args == (entry,) and kwargs["title"] == entry.title
    assert kwargs["data"]["entities"] == entry.data["entities"]
    assert len(kwargs["data"]["observations"]) == 11
    assert kwargs["data"]["username"] == "sample-login"
    assert kwargs["data"]["password"] == "synthetic-password"
    assign_areas.assert_called_once_with(flow.hass, entry, flow._observations, [controls[1]])


def test_refresh_assigns_only_unassigned_keypads(monkeypatch, module_driver):
    points = observations.parse_observations(module_driver)
    entry = SimpleNamespace(entry_id="sample")
    keypad_id = ("gavazzi_sh2web24", "sample_module_7")
    unassigned = SimpleNamespace(id="keypad", area_id=None, identifiers={keypad_id})
    assigned = SimpleNamespace(id="custom", area_id="my_area", identifiers={keypad_id})
    cabinet = SimpleNamespace(
        id="controller",
        area_id=None,
        identifiers={("gavazzi_sh2web24", "sample")},
    )
    registry = SimpleNamespace(async_update_device=Mock())
    areas = SimpleNamespace(
        async_list_areas=Mock(
            return_value=[
                SimpleNamespace(id="study", name="Study", aliases=set()),
            ]
        )
    )
    monkeypatch.setattr(areas_module.dr, "async_get", lambda _: registry)
    monkeypatch.setattr(
        areas_module.dr,
        "async_entries_for_config_entry",
        lambda *_: [unassigned, assigned, cabinet],
    )
    monkeypatch.setattr(areas_module.ar, "async_get", lambda _: areas)
    areas_module.assign_unassigned_areas(None, entry, points, [])
    registry.async_update_device.assert_called_once_with("keypad", area_id="study")
    areas.async_list_areas.assert_called_once_with()


def test_refresh_assigns_light_area_and_preserves_manual_assignments(monkeypatch, module_driver):
    controls = flows.parse_driver(module_driver)
    entry = SimpleNamespace(entry_id="sample")
    devices = [
        SimpleNamespace(
            id="light",
            area_id=None,
            identifiers={
                ("gavazzi_sh2web24", f"sample_{controls[0].unique_id}"),
            },
        ),
        SimpleNamespace(
            id="custom",
            area_id="my_area",
            identifiers={
                ("gavazzi_sh2web24", f"sample_{controls[1].unique_id}"),
            },
        ),
    ]
    registry = SimpleNamespace(async_update_device=Mock())
    areas = SimpleNamespace(
        async_list_areas=Mock(
            return_value=[
                SimpleNamespace(id="study", name="Study", aliases=set()),
            ]
        )
    )
    monkeypatch.setattr(areas_module.dr, "async_get", lambda _: registry)
    monkeypatch.setattr(areas_module.dr, "async_entries_for_config_entry", lambda *_: devices)
    monkeypatch.setattr(areas_module.ar, "async_get", lambda _: areas)
    areas_module.assign_unassigned_areas(None, entry, [], controls)
    registry.async_update_device.assert_called_once_with("light", area_id="study")


def test_missing_existing_area_does_not_create_one(monkeypatch, module_driver):
    controls = flows.parse_driver(module_driver)
    entry = SimpleNamespace(entry_id="sample")
    device = SimpleNamespace(
        id="light",
        area_id=None,
        identifiers={
            ("gavazzi_sh2web24", f"sample_{controls[0].unique_id}"),
        },
    )
    registry = SimpleNamespace(async_update_device=Mock())
    areas = SimpleNamespace(async_list_areas=lambda: [], async_get_or_create=Mock())
    monkeypatch.setattr(areas_module.dr, "async_get", lambda _: registry)
    monkeypatch.setattr(areas_module.dr, "async_entries_for_config_entry", lambda *_: [device])
    monkeypatch.setattr(areas_module.ar, "async_get", lambda _: areas)
    areas_module.assign_unassigned_areas(None, entry, [], controls)
    registry.async_update_device.assert_not_called()
    areas.async_get_or_create.assert_not_called()


@pytest.mark.parametrize(
    "disabled_by,block_new,expected",
    [
        ("integration", False, True),
        ("user", False, False),
        (None, False, False),
        ("integration", True, False),
    ],
)
def test_default_indicator_upgrade_preserves_user_choices(
    monkeypatch,
    module_driver,
    disabled_by,
    block_new,
    expected,
):
    points = observations.parse_observations(module_driver)
    registry = SimpleNamespace(
        async_get_entity_id=Mock(return_value="binary_sensor.example_indicator"),
        async_get=Mock(return_value=SimpleNamespace(disabled_by=disabled_by)),
        async_update_entity=Mock(),
    )
    monkeypatch.setattr(migrations.er, "async_get", lambda _: registry)
    entry = SimpleNamespace(entry_id="sample", pref_disable_new_entities=block_new)
    migrations.enable_default_indicators(None, entry, points)
    if expected:
        registry.async_update_entity.assert_called_once_with(
            "binary_sensor.example_indicator",
            disabled_by=None,
        )
    else:
        registry.async_update_entity.assert_not_called()


def test_pair_link_follows_current_entity_registry_id(monkeypatch, module_driver):
    points = observations.parse_observations(module_driver)
    entry = SimpleNamespace(entry_id="sample", runtime_data=SimpleNamespace(hub_device_id="hub"))
    coordinator = SimpleNamespace(data={}, last_update_success=True)
    button_point = next(point for point in points if point.is_input)
    button = binary_sensors.GavazziBinarySensor(coordinator, entry, button_point)
    button.hass = SimpleNamespace()
    registry = SimpleNamespace(async_get_entity_id=Mock(return_value="binary_sensor.renamed_led"))
    entity_module = load_module("entity")
    monkeypatch.setattr(entity_module.er, "async_get", lambda _: registry)
    assert button.extra_state_attributes["paired_entity"] == "binary_sensor.renamed_led"
    registry.async_get_entity_id.assert_called_once_with(
        "binary_sensor",
        "gavazzi_sh2web24",
        "sample_module_7_out_1",
    )
