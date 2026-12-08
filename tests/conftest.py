"""Load pure mapping/transport modules without requiring a running HA instance."""

import importlib.util
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "gavazzi_protocol_under_test"
module = types.ModuleType(PACKAGE)
module.__path__ = [str(ROOT / "custom_components/gavazzi_sh2web24")]
sys.modules[PACKAGE] = module


def load_module(name):
    fullname = f"{PACKAGE}.{name}"
    spec = importlib.util.spec_from_file_location(fullname, Path(module.__path__[0]) / f"{name}.py")
    result = importlib.util.module_from_spec(spec)
    sys.modules[fullname] = result
    spec.loader.exec_module(result)
    return result


mapping = load_module("mapping")
client = load_module("client")
discovery = load_module("discovery")
observations = sys.modules[f"{PACKAGE}.observations"]
connections = load_module("connections")


@pytest.fixture
def functions_configuration():
    """Explicit fictional bindings, including a shared button and dimmer bus output."""
    return """<configuration><type>smartdupline</type>
    <functions>
      <function><unique_id>41</unique_id><inputs>
        <input_link><unique_id>601</unique_id><input_type>toggle</input_type></input_link>
        <input_link><unique_id>602</unique_id></input_link>
        <input_link><unique_id>999</unique_id></input_link>
      </inputs></function>
      <function><unique_id>58</unique_id><inputs>
        <input_link><unique_id>601</unique_id><input_type>s1</input_type></input_link>
      </inputs><properties><connected_modules><connected_module>9</connected_module>
      </connected_modules></properties><outputs><output><channel>44</channel>
      <subnet>2</subnet><array_index>0</array_index></output></outputs></function>
    </functions>
    <inputs>
      <input><unique_id>601</unique_id><properties><connected_module>7</connected_module>
      </properties><relationship>in_1</relationship></input>
      <input><unique_id>602</unique_id><properties><connected_module>7</connected_module>
      </properties><relationship>in_2</relationship></input>
    </inputs>
    <outputs>
      <output><unique_id>701</unique_id><properties><connected_module>11</connected_module>
      </properties><relationship>out_1</relationship><inputs><input_link>
      <unique_id>41</unique_id></input_link></inputs></output>
      <output><unique_id>702</unique_id><properties><connected_module>7</connected_module>
      </properties><relationship>out_1</relationship><inputs><input_link>
      <unique_id>41</unique_id></input_link></inputs></output>
    </outputs>
    <private_setting>not-for-entity-attributes</private_setting></configuration>"""


@pytest.fixture
def module_driver(synthetic_driver):
    def signal(rel, address, code=4, digital=True, unit="UnknownUnit", scale="1"):
        return f"""<map_item><relationship>{rel}</relationship>
        <start_address>{address}</start_address><function_code>{code}</function_code>
        <num_word>1</num_word><data_type>UInt16</data_type>
        <is_digital>{str(digital).lower()}</is_digital>
        <eng_unit_invariant>{unit}</eng_unit_invariant><multiplier>{scale}</multiplier>
        </map_item>"""

    def module(uid, family, name, signals):
        return f"""<module><unique_id>{uid}</unique_id><family>{family}</family>
        <name>{name}</name><location_id>3</location_id>
        <modbus_map><map_items>{signals}</map_items></modbus_map></module>"""

    modules = module(
        "7",
        "Module__LightSwitch",
        "Hall_x0020_keypad",
        "".join(
            [
                signal("in_1", 31),
                signal("in_2", 32),
                signal("diagnostic_presence", 33),
                signal("diagnostic_configuration_ok", 34),
                signal("diagnostic_qi", 35, digital=False, unit="Percentage", scale="0.1"),
                signal("out_1", 31, code=3).replace(
                    "</map_item>",
                    "<currentworkmode_invariant>Out_Real_Digital_Led</currentworkmode_invariant>"
                    "</map_item>",
                ),
            ]
        ),
    )
    modules += module(
        "9",
        "Module__Dimmer",
        "Study dimmer",
        "".join(
            [
                signal("diagnostic_over_temperature", 71),
                signal("diagnostic_short_circuit", 72),
            ]
        ),
    )
    modules += module("11", "Module__ReleModule", "Garage relay", signal("out_1", 121, code=3))
    modules += module(
        "15",
        "Module__MasterGenerator",
        "Bus generator",
        "".join(
            [
                signal(
                    "diagnostic_submaster_current",
                    91,
                    digital=False,
                    unit="Milliampere",
                    scale="0.01",
                ),
                signal("diagnostic_submaster_voltage", 92, digital=False, unit="Volt", scale="0.1"),
            ]
        ),
    )
    return synthetic_driver.replace("</sxweb>", f"<modules>{modules}</modules></sxweb>")


@pytest.fixture
def synthetic_driver():
    """Independent sample installation; never read private controller exports."""
    functions = "".join(
        f"""<function><unique_id>{uid}</unique_id><family>{family}</family>
        <name>{name}</name><location_id>3</location_id><modbus_map><map_items>
        <map_item><relationship>function_state</relationship>
        <start_address>{address}</start_address><function_code>3</function_code>
        <num_word>1</num_word><data_type>UInt16</data_type></map_item>
        </map_items></modbus_map></function>"""
        for uid, family, name, address in [
            (41, "Function__Light", "Hall_x0020_lamp", 17),
            (58, "Function__LightWithDimmer", "Study_x0020_dimmer", 63),
            (79, "Function__Playback", "Presence_x0020_simulation", 109),
        ]
    )
    return f"""<sxweb><locations>
    <location><unique_id>1</unique_id><family>Location__InstallationRoot</family>
    <name>Root</name></location>
    <location><unique_id>2</unique_id><family>Location__House</family>
    <name>Maple_x0020_House</name><parent_id>1</parent_id></location>
    <location><unique_id>3</unique_id><family>Location__Room</family>
    <name>Study</name><parent_id>2</parent_id></location>
    </locations><functions>{functions}</functions></sxweb>"""
