"""Exercise the actual HA form codec when HA is installed."""

import importlib.util

import pytest
from conftest import ROOT

pytest.importorskip("homeassistant", reason="Run check_setup_forms.py in the HA container")
pytest.importorskip("probatio")


async def test_all_setup_forms_are_serializable():
    path = ROOT / "scripts/check_setup_forms.py"
    spec = importlib.util.spec_from_file_location("check_setup_forms", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    await module.check_forms()
