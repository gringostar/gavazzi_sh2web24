"""Exercise synthetic configuration imports and reject ambiguous writable mappings."""

import pytest
from conftest import ROOT, mapping


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "utf-16-be"])
def test_uploaded_driver_encodings(tmp_path, synthetic_driver, encoding):
    path = tmp_path / "Driver.xml"
    data = synthetic_driver.encode(encoding)
    if encoding == "utf-16-be":
        data = b"\xfe\xff" + data
    path.write_bytes(data)
    text = mapping.read_driver_file(path)
    assert mapping.parse_driver(text) == mapping.parse_driver(synthetic_driver)


@pytest.mark.parametrize("data", [b"", b"\xff", b"x" * (mapping.MAX_MAPPING_BYTES + 1)])
def test_uploaded_driver_rejects_empty_undecodable_or_oversized_file(tmp_path, data):
    path = tmp_path / "Driver.xml"
    path.write_bytes(data)
    with pytest.raises(ValueError):
        mapping.read_driver_file(path)


def test_uploaded_driver_also_limits_decoded_size(tmp_path):
    path = tmp_path / "Driver.xml"
    path.write_bytes(("\u0800" * (mapping.MAX_MAPPING_BYTES // 2 - 1)).encode("utf-16"))
    with pytest.raises(ValueError, match="Decoded"):
        mapping.read_driver_file(path)


def test_controller_name_uses_single_house_and_decodes_spaces():
    text = """<sxweb><locations><location><family>Location__House</family>
    <name>Maple_x0020_House</name></location></locations></sxweb>"""
    assert mapping.suggest_controller_name(text) == "Maple House"


def test_controller_name_does_not_choose_between_different_houses():
    text = """<sxweb><locations>
    <location><family>Location__House</family><name>House A</name></location>
    <location><family>Location__House</family><name>House B</name></location>
    </locations></sxweb>"""
    assert mapping.suggest_controller_name(text) == "SH2WEB24"
    assert mapping.suggest_controller_name("<sxweb/>") == "SH2WEB24"


def test_legacy_name_requires_common_house_path():
    controls = [
        mapping.Control("A", "a", 0, room="Rod / House A / Upstairs / Kitchen"),
        mapping.Control("B", "b", 1, room="Rod / House A / Downstairs / Hall"),
        mapping.Control("Presence", "presence", 4, room="Rod / House A"),
    ]
    assert mapping.legacy_controller_name(controls) == "House A"
    controls.append(mapping.Control("C", "c", 2, room="Rod / House B / Hall"))
    assert mapping.legacy_controller_name(controls) == "SH2WEB24"
    assert mapping.legacy_controller_name([mapping.Control("D", "d", 3)]) == "SH2WEB24"


def test_synthetic_yaml_preserves_commands_and_dimmers():
    controls = mapping.parse_mapping("""
lights:
  - {name: Hall lamp, unique_id: hall, address: 17, command_on: 255, command_off: 10}
  - {name: Study dimmer, unique_id: study, address: 63, brightness: true}
switches:
  - {name: Presence simulation, unique_id: presence, address: 109}
""")
    assert [(c.name, c.address, c.unique_id) for c in controls] == [
        ("Hall lamp", 17, "hall"),
        ("Study dimmer", 63, "study"),
        ("Presence simulation", 109, "presence"),
    ]
    assert (controls[0].command_on, controls[0].command_off) == (255, 10)
    assert controls[1].brightness and controls[1].command_on == 100
    assert controls[2].kind == "switch"


def test_synthetic_driver_names_locations_and_function_types(synthetic_driver):
    controls = mapping.parse_mapping(synthetic_driver)
    assert mapping.suggest_controller_name(synthetic_driver) == "Maple House"
    assert mapping.legacy_controller_name(controls) == "Maple House"
    assert [(c.name, c.address, c.kind, c.brightness) for c in controls] == [
        ("Hall lamp", 17, "light", False),
        ("Study dimmer", 63, "light", True),
        ("Presence simulation", 109, "switch", False),
    ]
    assert all(c.room == "Root / Maple House / Study" for c in controls)
    assert all(c.area == "Study" for c in controls)


def test_missing_or_house_level_light_location_does_not_invent_an_area(synthetic_driver):
    for location in ("2", "999"):
        driver = synthetic_driver.replace("<location_id>3", f"<location_id>{location}")
        assert all(control.area is None for control in mapping.parse_driver(driver))


@pytest.mark.parametrize(
    "text",
    [
        "lights: []",
        "null",
        "lights: [1]",
        "lights: null",
        "lights: [{name: Lamp, address: -1}]",
        "lights: [{name: Lamp, address: true}]",
        "lights: [{name: Lamp, address: 65536}]",
        "lights: [{name: Lamp, address: 1, slave: 0}]",
        "lights: [{name: Lamp, address: 1, write_type: coil}]",
        "lights: [{name: Lamp, address: 1, brightness_address: 2}]",
        "lights: [{name: Lamp, address: 1, verify: {address: 2}}]",
        "lights: [{name: Lamp, address: 1, command_on: 0}]",
        "lights: [{name: A, address: 1}, {name: B, address: 1}]",
        "lights: [{name: A, address: 1, unique_id: x}, {name: B, address: 2, unique_id: x}]",
        "- lights: [{name: A, address: 1}]\n- lights: [{name: B, address: 2}]",
        '<!DOCTYPE sxweb [<!ENTITY a "unsafe">]><sxweb/>',
        "<html></html>",
        "<sxweb>",
    ],
)
def test_reject_unsafe_or_unsupported_mapping(text):
    with pytest.raises(ValueError):
        mapping.parse_mapping(text)


def test_maps_separate_slaves_and_command_values():
    result = mapping.parse_mapping("""
lights:
  - {name: Light, address: 0, slave: 1, command_on: 255, command_off: 10}
switches:
  - {name: Playback, address: 0, slave: 2}
""")
    assert result[0].command_on == 255
    assert result[0].command_off == 10
    assert result[1].kind == "switch"
    assert result[0].key != result[1].key


def test_generic_driver_discovers_only_known_function_state():
    result = mapping.parse_mapping("""<sxweb><functions>
<function><unique_id>42</unique_id><family>Function__Light</family><name>Lamp_x0020_A</name>
<modbus_map><map_items>
<map_item><relationship>function_state</relationship><start_address>17</start_address>
<function_code>3</function_code><num_word>1</num_word><data_type>UInt16</data_type></map_item>
<map_item><relationship>preset</relationship><start_address>18</start_address>
<function_code>3</function_code><num_word>1</num_word><data_type>UInt16</data_type></map_item>
</map_items></modbus_map></function>
<function><unique_id>99</unique_id><family>Function__LightGroupCommand</family></function>
</functions></sxweb>""")
    assert [(c.name, c.address, c.unique_id) for c in result] == [("Lamp A", 17, "function_42")]


def test_import_limit():
    with pytest.raises(ValueError):
        mapping.parse_mapping(" " * (mapping.MAX_MAPPING_BYTES + 1))


def test_generic_example_is_importable():
    assert len(mapping.parse_mapping((ROOT / "examples/controls.yaml").read_text())) == 2


def test_percentage_dimmer_mapping_and_readback():
    dimmer = mapping.parse_mapping("""
lights:
  - name: Dimmer
    address: 26
    brightness: true
    scan_interval: 2
    verify: {delay: 1}
""")[0]
    assert dimmer.command_on == 100
    assert dimmer.write_delay == 1
    assert dimmer.is_on(0) is False
    assert dimmer.is_on(50) is True
    assert dimmer.is_on(100) is True
    assert dimmer.is_on(101) is None
    assert dimmer.is_on(None) is None
    assert dimmer.command(True) == 100
    assert dimmer.command(False) == 0
    assert dimmer.command(True, 128) == 50
    assert dimmer.command(True, 1) == 1
    assert dimmer.command(True, 0) == 0
    assert dimmer.command(True, 255) == 100


@pytest.mark.parametrize(
    "extra",
    [
        "brightness: 1",
        "brightness: true, command_on: 1",
        "brightness: true, command_off: 1",
        "write_delay: -1",
        "write_delay: .nan",
        "verify: {delay: 99}",
        "scan_interval: true",
    ],
)
def test_invalid_dimmer_or_timing_settings(extra):
    with pytest.raises(ValueError):
        mapping.parse_mapping(f"lights: [{{name: Dimmer, address: 26, {extra}}}]")
