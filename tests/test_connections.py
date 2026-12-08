"""Synthetic, explicit configured links; no personal projects or inferred wiring."""

import json

import pytest
from conftest import connections


def test_buttons_relays_indicators_and_dimmers(module_driver, functions_configuration):
    links = connections.parse_connections(module_driver, functions_configuration)
    light = links["function_41"]
    assert light["name"] == "Hall lamp"
    assert [(p["module_id"], p["signal"]) for p in light["inputs"]] == [
        ("7", "in_1"),
        ("7", "in_2"),
    ]
    assert light["inputs"][0]["input_type"] == "toggle"
    assert {(p["module_id"], p["signal"], p["kind"]) for p in light["outputs"]} == {
        ("11", "out_1", "relay"),
        ("7", "out_1", "indicator"),
    }
    dimmer = links["function_58"]["outputs"][0]
    assert dimmer["module_id"] == "9" and dimmer["kind"] == "dimmer"
    assert dimmer["signal"] is None  # A bus address is not a physical output-channel number.
    assert dimmer["bus_outputs"] == [{"channel": "44", "subnet": "2", "array_index": "0"}]
    assert connections.endpoint_unique_id(dimmer) is None
    assert "not-for-entity-attributes" not in json.dumps(links)


def test_shared_inputs_and_feedback_links_are_separate(module_driver, functions_configuration):
    links = connections.parse_connections(module_driver, functions_configuration)
    button = connections.relationships_for_signal(links, "7", "in_1")
    assert {item["function_id"] for item in button} == {"function_41", "function_58"}
    assert all(item["direction"] == "inputs" for item in button)
    indicator = connections.relationships_for_signal(links, "7", "out_1")
    assert [item["function_id"] for item in indicator] == ["function_41"]
    assert indicator[0]["direction"] == "outputs"
    assert connections.relationships_for_signal(links, "7", "in_4") == []


def test_missing_channels_and_functions_are_not_guessed(module_driver, functions_configuration):
    config = functions_configuration.replace("<relationship>in_2", "<relationship>in_4")
    config = config.replace("<unique_id>58</unique_id>", "<unique_id>888</unique_id>")
    links = connections.parse_connections(module_driver, config)
    assert "function_888" not in links
    assert [p["signal"] for p in links["function_41"]["inputs"]] == ["in_1"]


@pytest.mark.parametrize(
    "invalid",
    [
        "<invalid/>",
        "<configuration/>",
        "<configuration>",
        '<!DOCTYPE configuration [<!ENTITY x "unsafe">]><configuration/>',
        "<configuration><functions><function><unique_id>1</unique_id></function>"
        "<function><unique_id>1</unique_id></function></functions></configuration>",
    ],
)
def test_unsafe_or_ambiguous_connections_rejected(module_driver, invalid):
    with pytest.raises(ValueError):
        connections.parse_connections(module_driver, invalid)
