"""Explicit configured relationships; never infer wiring or runtime press events."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from .locations import decode_name
from .mapping import MAX_MAPPING_BYTES


def _xml(text, tag):
    if len(text.encode("utf-8")) > MAX_MAPPING_BYTES:
        raise ValueError("Configuration exceeds 2 MB")
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise ValueError("XML entities and document types are not supported")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError("Invalid controller XML") from exc
    if root.tag != tag:
        raise ValueError(f"Expected {tag}")
    return root


def _by_id(nodes):
    result = {}
    for node in nodes:
        uid = node.findtext("unique_id")
        if not uid or uid in result:
            raise ValueError("Missing or duplicate configuration identifier")
        result[uid] = node
    return result


def _bus_details(node):
    return {
        key: node.findtext(f"bus_interface/{key}")
        for key in ("channel", "subnet", "module", "bus_type", "object_id", "inverted")
        if node.findtext(f"bus_interface/{key}") is not None
    }


def parse_connections(driver_text: str, functions_text: str) -> dict:
    driver = _xml(driver_text, "sxweb")
    config = _xml(functions_text, "configuration")
    modules = _by_id(driver.findall("modules/module"))
    driver_functions = _by_id(driver.findall("functions/function"))
    functions = _by_id(config.findall("functions/function"))
    if not functions.keys() & driver_functions.keys():
        raise ValueError("No matching functions between driver and configuration")
    inputs = _by_id(config.findall("inputs/input"))
    outputs = _by_id(config.findall("outputs/output"))
    result = {}

    def endpoint(module_id, relationship, kind):
        if module_id not in modules:
            return None
        module = modules[module_id]
        # A channel must be explicitly present in the driver's module map.
        if relationship and not any(
            item.findtext("relationship") == relationship
            and item.findtext("function_code") == ("4" if kind == "button" else "3")
            for item in module.findall("modbus_map/map_items/map_item")
        ):
            return None
        return {
            "module_id": module_id,
            "module_name": decode_name(module.findtext("name", "")),
            "signal": relationship,
            "kind": kind,
        }

    for uid, function in functions.items():
        if uid not in driver_functions:
            continue
        name = decode_name(driver_functions[uid].findtext("name", ""))
        connections = {"name": name.removeprefix("(Fx) "), "inputs": [], "outputs": []}
        result[f"function_{uid}"] = connections
        for link in function.findall("inputs/input_link"):
            source = inputs.get(link.findtext("unique_id"))
            if source is None:
                continue
            rel = source.findtext("relationship", "")
            module_id = source.findtext("properties/connected_module")
            if (
                module_id not in modules
                or modules[module_id].findtext("family") != "Module__LightSwitch"
            ):
                continue
            if not re.fullmatch(r"in_[1-4]", rel):
                continue
            if item := endpoint(module_id, rel, "button"):
                if bus := _bus_details(source):
                    item["bus_interface"] = bus
                # Preserve the configured role; do not turn it into an observed event.
                for key in ("input_type", "input_command", "output_event"):
                    value = link.findtext(key)
                    if value:
                        item[key] = value
                connections["inputs"].append(item)
        connected = function.findall("properties/connected_modules/connected_module")
        for node in connected:
            module_id = node.text
            if (
                module_id not in modules
                or modules[module_id].findtext("family") != "Module__Dimmer"
            ):
                continue
            if item := endpoint(module_id, None, "dimmer"):
                item["bus_outputs"] = [
                    {
                        key: output.findtext(key)
                        for key in ("channel", "subnet", "array_index")
                        if output.findtext(key) is not None
                    }
                    for output in function.findall("outputs/output")
                ]
                connections["outputs"].append(item)

    for output in outputs.values():
        module_id = output.findtext("properties/connected_module")
        if module_id not in modules:
            continue
        family = modules[module_id].findtext("family")
        kind = {"Module__LightSwitch": "indicator", "Module__ReleModule": "relay"}.get(family)
        rel = output.findtext("relationship", "")
        if not kind or not re.fullmatch(r"out_[1-4]", rel):
            continue
        for link in output.findall("inputs/input_link"):
            target = result.get(f"function_{link.findtext('unique_id')}")
            if target is not None and (item := endpoint(module_id, rel, kind)):
                if bus := _bus_details(output):
                    item["bus_interface"] = bus
                target["outputs"].append(item)
    if any(
        len(function[direction]) > 256
        for function in result.values()
        for direction in ("inputs", "outputs")
    ):
        raise ValueError("Too many configured links for one function")
    return result


def endpoint_unique_id(endpoint):
    if endpoint.get("signal"):
        return f"module_{endpoint['module_id']}_{endpoint['signal']}"
    return None


def relationships_for_signal(connections, module_id, signal):
    """Return direct configuration links only, including one-to-many bindings."""
    result = []
    for uid, function in connections.items():
        for direction in ("inputs", "outputs"):
            for endpoint in function[direction]:
                if endpoint["module_id"] == module_id and endpoint.get("signal") == signal:
                    result.append(
                        {
                            "function_id": uid,
                            "function_name": function["name"],
                            "direction": direction,
                            **endpoint,
                        }
                    )
    return result
