"""Synthetic cases for mapping controller room names to existing HA areas."""

from types import SimpleNamespace

import pytest
from conftest import load_module

locations = load_module("locations")


@pytest.mark.parametrize("name", ["Study", "study", "  STUDY  ", "Office"])
def test_matches_existing_name_or_alias(name):
    areas = [SimpleNamespace(id="area_a", name="Study", aliases={"Office"})]
    assert locations.match_existing_area(name, areas) == "area_a"


def test_unmatched_and_ambiguous_names_stay_unassigned():
    areas = [
        SimpleNamespace(id="area_a", name="Study", aliases={"Office"}),
        SimpleNamespace(id="area_b", name="Workshop", aliases={"Office"}),
    ]
    for name in (None, "", "Guest room", "Office", "Upper floor / Study"):
        assert locations.match_existing_area(name, areas) is None
    assert len(areas) == 2


def test_normalizes_unicode_and_spacing_without_removing_accents():
    areas = [SimpleNamespace(id="area_a", name="Cafe\u0301  study", aliases=set())]
    assert locations.match_existing_area("CAFÉ STUDY", areas) == "area_a"
    assert locations.match_existing_area("Cafe Study", areas) is None
