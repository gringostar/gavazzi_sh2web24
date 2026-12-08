"""Synthetic regression cases for the device-registration compatibility failure."""

from dataclasses import dataclass
from typing import TypedDict

import pytest
from conftest import load_module

links = load_module("device_links")


@dataclass
class ModernDeviceInfo:
    via_device_id: str | None = None
    via_device: tuple[str, str] | None = None


class LegacyDeviceInfo(TypedDict, total=False):
    via_device: tuple[str, str]


def test_modern_parent_uses_registered_device_id_without_deprecated_field():
    values = links.parent_device_kwargs(ModernDeviceInfo, "example", "entry_abc", "device_xyz")
    assert values == {"via_device_id": "device_xyz"}
    info = ModernDeviceInfo(**values)
    assert info.via_device_id == "device_xyz" and info.via_device is None


def test_old_typed_dict_parent_retains_supported_identifier_format():
    assert links.parent_device_kwargs(LegacyDeviceInfo, "example", "entry_abc", "device_xyz") == {
        "via_device": ("example", "entry_abc"),
    }


def test_modern_parent_requires_registered_hub():
    with pytest.raises(ValueError):
        links.parent_device_kwargs(ModernDeviceInfo, "example", "entry_abc", "")
