"""Parse existing HA mappings and SxTool driver exports without controller access."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml

from .locations import decode_name as _decode_name
from .locations import location_labels

MAX_MAPPING_BYTES = 2_000_000
MAX_ENTITIES = 250


def read_driver_file(path: Path) -> str:
    """Read a bounded UTF-8/UTF-16 XML export without retaining the file."""
    with path.open("rb") as source:
        data = source.read(MAX_MAPPING_BYTES + 1)
    if not data or len(data) > MAX_MAPPING_BYTES:
        raise ValueError("Driver XML must be nonempty and no larger than 2 MB")
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    text = data.decode(encoding)
    if len(text.encode("utf-8")) > MAX_MAPPING_BYTES:
        raise ValueError("Decoded driver XML is too large")
    return text


@dataclass(frozen=True)
class Control:
    """One explicitly identified holding-register control."""

    name: str
    unique_id: str
    address: int
    slave: int = 1
    command_on: int = 1
    command_off: int = 0
    kind: str = "light"
    room: str | None = None
    brightness: bool = False
    write_delay: float = 0
    area: str | None = None

    @property
    def key(self) -> tuple[int, int]:
        return self.slave, self.address

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    def is_on(self, value: int | None) -> bool | None:
        if self.brightness:
            return value > 0 if value is not None and 0 <= value <= 100 else None
        if value == self.command_on:
            return True
        if value == self.command_off:
            return False
        return None

    def command(self, turn_on: bool, brightness: int | None = None) -> int:
        if brightness is not None:
            if not self.brightness:
                raise ValueError("This control does not support brightness")
            _integer(brightness, "brightness", 0, 255)
        if not turn_on:
            return self.command_off
        if brightness is not None:
            return max(1, round(brightness * 100 / 255)) if brightness else 0
        return self.command_on


def _integer(value: Any, label: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{label} must be an integer")
    if not minimum <= value <= maximum:
        raise ValueError(f"{label} must be between {minimum} and {maximum}")
    return value


def validate_controls(items: Any) -> list[Control]:
    """Validate normalized controls before permitting any register writes."""
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_ENTITIES:
        raise ValueError(f"Supply between 1 and {MAX_ENTITIES} controls")
    controls = []
    ids: set[str] = set()
    addresses: set[tuple[int, int]] = set()
    allowed = set(Control.__dataclass_fields__)
    for item in items:
        if not isinstance(item, dict) or set(item) - allowed:
            raise ValueError("Unsupported control fields")
        name, uid = item.get("name"), item.get("unique_id")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Each control needs a name")
        if not isinstance(uid, str) or not uid.strip() or uid in ids:
            raise ValueError("Each control needs a distinct unique_id")
        if item.get("kind", "light") not in ("light", "switch"):
            raise ValueError("Only light and switch controls are supported")
        if item.get("area") is not None and not isinstance(item["area"], str):
            raise ValueError("area must be text")
        if item.get("room") is not None and not isinstance(item["room"], str):
            raise ValueError("room must be text")
        if not isinstance(item.get("brightness", False), bool):
            raise ValueError("brightness must be a boolean")
        delay = item.get("write_delay", 0)
        if isinstance(delay, bool) or not isinstance(delay, (int, float)) or not 0 <= delay <= 10:
            raise ValueError("write_delay must be between 0 and 10 seconds")
        dimmable = item.get("brightness", False)
        control = Control(
            name=name.strip(),
            unique_id=uid,
            address=_integer(item.get("address"), "address", 0, 65535),
            slave=_integer(item.get("slave", 1), "slave", 1, 247),
            command_on=_integer(
                item.get("command_on", 100 if dimmable else 1), "command_on", 0, 65535
            ),
            command_off=_integer(item.get("command_off", 0), "command_off", 0, 65535),
            kind=item.get("kind", "light"),
            room=item.get("room"),
            area=item.get("area"),
            brightness=dimmable,
            write_delay=delay,
        )
        if dimmable and (
            control.kind != "light" or control.command_on != 100 or control.command_off != 0
        ):
            raise ValueError("Dimmers must be lights using 0–100 percent commands")
        if control.command_on == control.command_off:
            raise ValueError("On and off commands must be different")
        if control.key in addresses:
            raise ValueError("A register may only be mapped once per slave")
        ids.add(uid)
        addresses.add(control.key)
        controls.append(control)
    return controls


def suggest_controller_name(text: str) -> str:
    """Use a single house location as a suggestion, avoiding ambiguous installations."""
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise ValueError("XML entities and document types are not supported")
    root = ET.fromstring(text)
    names = {
        _decode_name(location.findtext("name", "")).strip()
        for location in root.findall("locations/location")
        if location.findtext("family") == "Location__House"
    } - {""}
    return next(iter(names)) if len(names) == 1 else "SH2WEB24"


def legacy_controller_name(controls: list[Control]) -> str:
    """Recover the common house from previously stored root/house/room paths."""
    paths = [(control.room or "").split(" / ") for control in controls]
    houses = {tuple(path[:2]) for path in paths if len(path) >= 2}
    if paths and all(len(path) >= 2 for path in paths) and len(houses) == 1:
        return next(iter(houses))[1].strip() or "SH2WEB24"
    return "SH2WEB24"


def parse_driver(text: str) -> list[Control]:
    """Discover supported controls from an exported Driver.xml.

    Only function_state entries for known function families become writable.
    Scene/group commands and dimmer preset registers are deliberately excluded.
    """
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise ValueError("XML entities and document types are not supported")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError("Invalid driver XML") from exc
    if root.tag != "sxweb":
        raise ValueError("Expected an sxweb driver export")
    slave = int(root.findtext("config_info/connections/connection_modbus_tcp/tcp_id", "1"))
    locations = location_labels(root)

    items = []
    families = {
        "Function__Light": "light",
        "Function__LightWithDimmer": "light",
        "Function__Playback": "switch",
    }
    for function in root.findall("functions/function"):
        kind = families.get(function.findtext("family"))
        if kind is None:
            continue
        states = [
            item
            for item in function.findall("modbus_map/map_items/map_item")
            if item.findtext("relationship") == "function_state"
            and item.findtext("function_code") == "3"
            and item.findtext("num_word") == "1"
            and item.findtext("data_type") == "UInt16"
        ]
        if len(states) != 1 or not function.findtext("unique_id"):
            continue
        name = _decode_name(function.findtext("name", ""))
        if name.startswith("(Fx) "):
            name = name[5:]
        items.append(
            Control(
                name=name,
                unique_id=f"function_{function.findtext('unique_id')}",
                address=int(states[0].findtext("start_address", "-1")),
                slave=slave,
                kind=kind,
                brightness=function.findtext("family") == "Function__LightWithDimmer",
                command_on=100 if function.findtext("family") == "Function__LightWithDimmer" else 1,
                room=locations.get(function.findtext("location_id"), (None, None))[0],
                area=locations.get(function.findtext("location_id"), (None, None))[1],
            ).as_dict()
        )
    return validate_controls(items)


def parse_mapping(text: str) -> list[Control]:
    """Accept Driver.xml, a complete Modbus YAML hub, or lights/switches YAML."""
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_MAPPING_BYTES:
        raise ValueError("Mapping must be text no larger than 2 MB")
    if text.lstrip("\ufeff \r\n\t").startswith("<"):
        return parse_driver(text)
    try:
        value = yaml.safe_load(text)
    except (yaml.YAMLError, RecursionError) as exc:
        raise ValueError("Invalid mapping YAML") from exc
    if isinstance(value, dict) and "modbus" in value:
        value = value["modbus"]
    if isinstance(value, list):
        if len(value) != 1:
            raise ValueError("Import one Modbus hub at a time")
        value = value[0]
    if not isinstance(value, dict):
        raise ValueError("Expected lights/switches YAML or Driver.xml")
    items = []
    for platform, kind in [("lights", "light"), ("switches", "switch")]:
        if not isinstance(value.get(platform, []), list):
            raise ValueError(f"{platform} must be a list")
        for item in value.get(platform, []):
            if not isinstance(item, dict):
                raise ValueError("Each control must be a mapping")
            # Do not silently reinterpret other Modbus protocols or verification rules.
            extra = (
                set(item)
                - set(Control.__dataclass_fields__)
                - {"write_type", "verify", "scan_interval"}
            )
            if extra or item.get("write_type", "holding") != "holding":
                raise ValueError("Only single holding-register on/off controls are supported")
            address = item.get("address")
            normalized = {
                k: v for k, v in item.items() if k not in {"write_type", "verify", "scan_interval"}
            }
            if "scan_interval" in item:
                _integer(item["scan_interval"], "scan_interval", 1, 86400)
            if "verify" in item:
                verify = item["verify"]
                if not isinstance(verify, dict) or set(verify) - {"delay"}:
                    raise ValueError("Only verification at the command register is supported")
                normalized["write_delay"] = verify.get("delay", 0)
            normalized.setdefault("unique_id", f"{kind}_{item.get('slave', 1)}_{address}")
            normalized["kind"] = kind
            items.append(normalized)
    return validate_controls(items)
