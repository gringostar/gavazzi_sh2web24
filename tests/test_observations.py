"""Synthetic module inputs, fault states and engineering units."""

from dataclasses import replace
from random import Random

import pytest
from conftest import mapping, observations


def test_module_discovery_defaults_and_names(module_driver):
    points = observations.parse_observations(module_driver)
    assert len(points) == 11
    by_id = {p.unique_id: p for p in points}
    button = by_id["module_7_in_1"]
    assert button.module_name == "Hall keypad"
    assert button.room == "Root / Maple House / Study"
    assert button.area == "Study"
    assert button.is_input and button.platform == "binary_sensor" and button.enabled_default
    assert by_id["module_7_out_1"].is_indicator
    assert by_id["module_7_out_1"].translation_key == "indicator"
    assert by_id["module_7_out_1"].enabled_default
    assert by_id["module_7_in_1"].paired_unique_id == "module_7_out_1"
    assert by_id["module_7_in_1"].button_position == "top_left"
    assert by_id["module_7_out_1"].button_position == "top_left"
    assert by_id["module_7_out_1"].paired_unique_id == "module_7_in_1"
    assert by_id["module_11_out_1"].paired_unique_id is None
    assert by_id["module_11_out_1"].button_position is None
    assert not by_id["module_11_out_1"].enabled_default
    assert by_id["module_7_diagnostic_presence"].enabled_default
    assert by_id["module_9_diagnostic_over_temperature"].enabled_default
    assert not by_id["module_7_diagnostic_configuration_ok"].enabled_default
    assert not by_id["module_7_diagnostic_qi"].enabled_default
    assert all(not p.enabled_default for p in points if p.platform == "sensor")
    assert observations.validate_observations([p.as_dict() for p in points]) == points


def test_scaling_and_invalid_binary_values(module_driver):
    points = {p.unique_id: p for p in observations.parse_observations(module_driver)}
    assert points["module_15_diagnostic_submaster_current"].value(1234) == 12.34
    assert points["module_15_diagnostic_submaster_current"].unit == "mA"
    assert points["module_15_diagnostic_submaster_voltage"].value(241) == pytest.approx(24.1)
    assert points["module_7_diagnostic_qi"].value(987) == pytest.approx(98.7)
    button = points["module_7_in_1"]
    assert button.value(0) is False
    assert button.value(1) is True
    for raw in (None, 2, 65535, -1, True):
        assert button.value(raw) is None
    assert not hasattr(button, "command")


@pytest.mark.parametrize(
    "change",
    [
        {"function_code": 3},
        {"function_code": True},
        {"address": -1},
        {"slave": 0},
        {"multiplier": float("nan")},
        {"multiplier": 0.1},
        {"relationship": "arbitrary_command"},
        {"module_name": ""},
    ],
)
def test_invalid_saved_signals_rejected(module_driver, change):
    point = observations.parse_observations(module_driver)[0]
    with pytest.raises(ValueError):
        observations.validate_observations([replace(point, **change).as_dict()])


def test_reject_duplicate_signals_and_addresses(module_driver):
    point = observations.parse_observations(module_driver)[0]
    for duplicate in (point, replace(point, unique_id="another")):
        with pytest.raises(ValueError):
            observations.validate_observations([point.as_dict(), duplicate.as_dict()])


def test_reject_wrong_unit_or_non_single_word_signal(module_driver):
    points = observations.parse_observations(module_driver.replace("<num_word>1", "<num_word>2"))
    assert points == []
    points = observations.parse_observations(
        module_driver.replace("<data_type>UInt16", "<data_type>Float32")
    )
    assert points == []
    points = observations.parse_observations(module_driver.replace("Milliampere", "Watt"))
    assert all(p.relationship != "diagnostic_submaster_current" for p in points)


def test_reject_xml_entities():
    with pytest.raises(ValueError):
        observations.parse_observations('<!DOCTYPE sxweb [<!ENTITY x "unsafe">]><sxweb/>')


def test_all_four_corners_are_discovered_on_every_keypad():
    # Deterministic generated data, independent of anyone's installation.
    random = Random(782)
    modules, expected = [], set()
    for module_id in random.sample(range(5000, 9000), 7):
        address = module_id * 4
        points = []
        for corner in range(1, 5):
            expected.add(f"module_{module_id}_in_{corner}")
            points.append(f"""<map_item><relationship>in_{corner}</relationship>
            <start_address>{address + corner}</start_address><function_code>4</function_code>
            <num_word>1</num_word><data_type>UInt16</data_type><is_digital>true</is_digital>
            <multiplier>1</multiplier></map_item>""")
        modules.append(f"""<module><unique_id>{module_id}</unique_id>
        <family>Module__LightSwitch</family><name>Example keypad {module_id}</name>
        <modbus_map><map_items>{"".join(points)}</map_items></modbus_map></module>""")
    points = observations.parse_observations(
        f"<sxweb><modules>{''.join(modules)}</modules></sxweb>"
    )
    assert {point.unique_id for point in points} == expected
    assert all(point.enabled_default and point.platform == "binary_sensor" for point in points)
    expected_positions = {1: "top_left", 2: "bottom_left", 3: "top_right", 4: "bottom_right"}
    for point in points:
        assert point.button_position == expected_positions[int(point.relationship[-1])]
    assert not any(point.is_cabinet_module for point in points)


def test_cabinet_modules_distinguished_from_room_switches(module_driver):
    for point in observations.parse_observations(module_driver):
        assert point.is_cabinet_module == (point.module_id != "7")
        if point.is_input:
            assert not point.is_cabinet_module


def test_repeated_room_names_use_floor_to_distinguish_areas(module_driver):
    driver = module_driver.replace(
        "<name>Study</name><parent_id>2</parent_id>",
        "<name>Bathroom</name><parent_id>4</parent_id>",
    ).replace(
        "</locations>",
        """
    <location><unique_id>4</unique_id><family>Location__Floor</family>
    <name>Lower_x0020_floor</name><parent_id>2</parent_id></location>
    <location><unique_id>5</unique_id><family>Location__Room</family>
    <name>Bathroom</name><parent_id>6</parent_id></location>
    <location><unique_id>6</unique_id><family>Location__Floor</family>
    <name>Upper_x0020_floor</name><parent_id>2</parent_id></location>
    </locations>""",
    )
    assert observations.parse_observations(driver)[0].area == "Lower floor / Bathroom"
    assert mapping.parse_driver(driver)[0].area == "Lower floor / Bathroom"


def test_unknown_or_cyclic_locations_do_not_assign_rooms(module_driver):
    unknown = module_driver.replace(
        "<location_id>3</location_id>", "<location_id>999</location_id>"
    )
    assert all(p.area is None and p.room is None for p in observations.parse_observations(unknown))
    cyclic = module_driver.replace(
        "<name>Study</name><parent_id>2", "<name>Study</name><parent_id>3"
    )
    assert all(p.area is None for p in observations.parse_observations(cyclic))
