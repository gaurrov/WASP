import copy

import pytest

from app import regions
from app.regions import UNMAPPED, load_regions, parse_regions, region_of


def spec(**changes):
    doc = copy.deepcopy(
        {
            "version": 1,
            "status": "provisional",
            "note": "Not verified.",
            "regions": [
                {"code": "a", "name": "A", "office": "X", "states": ["Goa"]},
                {"code": "b", "name": "B", "office": "Y", "states": ["Kerala"]},
            ],
        }
    )
    doc.update(changes)
    return doc


def test_the_shipped_mapping_is_eight_provisional_regions():
    loaded = load_regions()
    assert loaded.status == "provisional"
    assert loaded.note
    assert len(loaded.regions) == 8
    assert len({r.code for r in loaded.regions}) == 8


def test_every_mapped_state_resolves_to_its_region_whatever_the_spelling():
    for region in load_regions().regions:
        for state in region.states:
            assert region_of(f"  {state.upper()} ") == region.code


def test_unknown_blank_and_missing_states_are_unmapped():
    assert region_of(None) == UNMAPPED == "unmapped"
    assert region_of("   ") == "unmapped"
    assert region_of("Atlantis") == "unmapped"


def test_a_state_in_two_regions_is_rejected():
    doc = spec(
        regions=[
            {"code": "a", "name": "A", "office": "X", "states": ["Goa"]},
            {"code": "b", "name": "B", "office": "Y", "states": [" goa "]},
        ]
    )
    with pytest.raises(ValueError, match="more than one region"):
        parse_regions(doc)


def test_a_mapping_without_a_note_is_rejected():
    doc = spec()
    del doc["note"]
    with pytest.raises(ValueError, match="note"):
        parse_regions(doc)


def test_the_reserved_unmapped_code_cannot_be_a_region():
    doc = spec(regions=[{"code": "unmapped", "name": "U", "office": "X", "states": ["Goa"]}])
    with pytest.raises(ValueError, match="reserved"):
        parse_regions(doc)


def test_region_param_rejects_unknown_codes_and_blanks_mean_all(monkeypatch):
    from fastapi import HTTPException

    assert regions.region_param(None) is None
    assert regions.region_param("  ") is None
    assert regions.region_param("southern") == "southern"
    with pytest.raises(HTTPException) as err:
        regions.region_param("atlantis")
    assert err.value.status_code == 422
