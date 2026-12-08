"""Conservative, read-only module signal discovery from the active driver."""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass

from .locations import decode_name as _decode_name
from .locations import location_labels
from .mapping import MAX_MAPPING_BYTES, _integer

# key: (HA platform, unit, enabled by default). Configuration status remains
# optional: firmware labels disagree about its polarity, so expose the raw state.
SIGNALS = {
    "diagnostic_presence": ("binary_sensor", None, True),
    "diagnostic_configuration_ok": ("binary_sensor", None, False),
    "diagnostic_qi": ("sensor", "%", False),
    "diagnostic_qi_submaster": ("sensor", "%", False),
    "diagnostic_submaster_current": ("sensor", "mA", False),
    "diagnostic_submaster_voltage": ("sensor", "V", False),
    "vbus": ("sensor", "V", False),
    **{
        name: ("binary_sensor", None, True)
        for name in (
            "diagnostic_overload_warning",
            "diagnostic_overvoltage",
            "diagnostic_over_temperature",
            "diagnostic_hw_error",
            "diagnostic_over_peak",
            "diagnostic_load_not_present",
            "diagnostic_short_circuit",
        )
    },
}


@dataclass(frozen=True)
class Observation:
    """One single-word module state; deliberately has no command method."""

    unique_id: str
    module_id: str
    module_name: str
    relationship: str
    address: int
    function_code: int
    slave: int = 1
    multiplier: float = 1
    module_family: str = ""
    room: str | None = None
    area: str | None = None

    @property
    def is_cabinet_module(self) -> bool:
        return self.module_family in {
            "Module__ReleModule",
            "Module__Dimmer",
            "Module__MasterGenerator",
        }

    @property
    def is_input(self) -> bool:
        return bool(re.fullmatch(r"in_[1-4]", self.relationship))

    @property
    def is_output(self) -> bool:
        return bool(re.fullmatch(r"out_[1-4]", self.relationship))

    @property
    def is_indicator(self) -> bool:
        return self.is_output and self.module_family == "Module__LightSwitch"

    @property
    def platform(self) -> str:
        return "binary_sensor" if self.is_input or self.is_output else SIGNALS[self.relationship][0]

    @property
    def unit(self) -> str | None:
        return None if self.is_input or self.is_output else SIGNALS[self.relationship][1]

    @property
    def enabled_default(self) -> bool:
        if self.is_input or self.is_output:
            return self.is_input or self.is_indicator
        return SIGNALS[self.relationship][2]

    @property
    def paired_unique_id(self) -> str | None:
        if self.is_input:
            return f"module_{self.module_id}_out_{self.relationship[-1]}"
        if self.is_indicator:
            return f"module_{self.module_id}_in_{self.relationship[-1]}"
        return None

    @property
    def button_position(self) -> str | None:
        if self.is_input or self.is_indicator:
            return {
                "1": "top_left",
                "2": "bottom_left",
                "3": "top_right",
                "4": "bottom_right",
            }[self.relationship[-1]]
        return None

    @property
    def translation_key(self) -> str:
        if self.is_indicator:
            return "indicator"
        return "input" if self.is_input else "output" if self.is_output else self.relationship

    def as_dict(self) -> dict:
        return asdict(self)

    def value(self, raw: int | None) -> bool | float | None:
        if isinstance(raw, bool) or not isinstance(raw, int) or not 0 <= raw <= 65535:
            return None
        if self.platform == "binary_sensor":
            return bool(raw) if raw in (0, 1) else None
        return raw * self.multiplier


def validate_observations(items: list) -> list[Observation]:
    if not isinstance(items, list) or len(items) > 1000:
        raise ValueError("Expected at most 1000 module signals")
    result = []
    ids, addresses = set(), set()
    for item in items:
        point = Observation(**item)
        if not all(
            isinstance(value, str) and value.strip()
            for value in (point.unique_id, point.module_id, point.module_name, point.relationship)
        ):
            raise ValueError("Module signal identifiers and names must be nonempty text")
        if point.relationship not in SIGNALS and not (point.is_input or point.is_output):
            raise ValueError("Unsupported module signal")
        if not isinstance(point.module_family, str):
            raise ValueError("Module family must be text")
        if any(
            value is not None and not isinstance(value, str) for value in (point.room, point.area)
        ):
            raise ValueError("Module location must be text")
        _integer(point.address, "address", 0, 65535)
        _integer(point.slave, "slave", 1, 247)
        _integer(point.function_code, "function_code", 3, 4)
        if point.is_input and point.function_code != 4:
            raise ValueError("Physical inputs must use input registers")
        if point.is_output and point.function_code != 3:
            raise ValueError("Output states must use holding registers")
        if (
            isinstance(point.multiplier, bool)
            or not isinstance(point.multiplier, (int, float))
            or not math.isfinite(point.multiplier)
            or point.multiplier <= 0
            or (point.platform == "binary_sensor" and point.multiplier != 1)
        ):
            raise ValueError("Invalid module signal scaling")
        address = (point.slave, point.function_code, point.address)
        if point.unique_id in ids or address in addresses:
            raise ValueError("Duplicate module signal")
        ids.add(point.unique_id)
        addresses.add(address)
        result.append(point)
    return result


def parse_observations(text: str) -> list[Observation]:
    if len(text.encode("utf-8")) > MAX_MAPPING_BYTES:
        raise ValueError("Driver exceeds 2 MB")
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise ValueError("XML entities and document types are not supported")
    root = ET.fromstring(text)
    if root.tag != "sxweb":
        raise ValueError("Expected an sxweb driver export")
    slave = int(root.findtext("config_info/connections/connection_modbus_tcp/tcp_id", "1"))
    locations = location_labels(root)
    items = []
    for module in root.findall("modules/module"):
        uid = module.findtext("unique_id", "")
        name = _decode_name(module.findtext("name", "")).strip()
        if not uid or not name:
            continue
        room, area = locations.get(module.findtext("location_id"), (None, None))
        for item in module.findall("modbus_map/map_items/map_item"):
            rel = item.findtext("relationship", "")
            is_input = (
                module.findtext("family") == "Module__LightSwitch"
                and re.fullmatch(r"in_[1-4]", rel)
                and item.findtext("function_code") == "4"
            )
            is_output = (
                (
                    module.findtext("family") == "Module__ReleModule"
                    or (
                        module.findtext("family") == "Module__LightSwitch"
                        and item.findtext("currentworkmode_invariant") == "Out_Real_Digital_Led"
                    )
                )
                and re.fullmatch(r"out_[1-4]", rel)
                and item.findtext("function_code") == "3"
            )
            if rel not in SIGNALS and not is_input and not is_output:
                continue
            if item.findtext("data_type") != "UInt16" or item.findtext("num_word") != "1":
                continue
            binary = bool(is_input or is_output or SIGNALS[rel][0] == "binary_sensor")
            if item.findtext("is_digital") != ("true" if binary else "false"):
                continue
            expected_unit = SIGNALS[rel][1] if rel in SIGNALS else None
            if (
                expected_unit
                and item.findtext("eng_unit_invariant")
                != {"%": "Percentage", "V": "Volt", "mA": "Milliampere"}[expected_unit]
            ):
                continue
            items.append(
                Observation(
                    unique_id=f"module_{uid}_{rel}",
                    module_id=uid,
                    module_name=name,
                    relationship=rel,
                    address=int(item.findtext("start_address", "-1")),
                    function_code=int(item.findtext("function_code", "0")),
                    slave=slave,
                    multiplier=float(item.findtext("multiplier", "1")),
                    module_family=module.findtext("family", ""),
                    room=room,
                    area=area,
                ).as_dict()
            )
    return validate_observations(items)
