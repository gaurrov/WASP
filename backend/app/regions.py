"""Regions: an AICTE regional office covers a group of states. A region is a default filter, never a
restriction. A user's `region` pre-selects the state filter in the work queue and in reports; the
person can always widen it to every state. Adding another regional office means setting
`users.region` for its staff, with no code change.

The state-to-office mapping lives in `aicte_regions.yaml`. It is provisional until an admin
verifies it. A state that no region covers is reported as "unmapped", never dropped."""

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Annotated

import yaml
from fastapi import Depends, HTTPException, Query
from sqlalchemy import ColumnElement, func, or_

from app.models import Institution

REGIONS_FILE = Path(__file__).with_name("aicte_regions.yaml")
UNMAPPED = "unmapped"


@dataclass(frozen=True)
class Region:
    code: str
    name: str
    office: str | None
    states: frozenset[str]  # normalised: stripped and lower-case


@dataclass(frozen=True)
class RegionSet:
    version: int
    status: str
    note: str
    regions: tuple[Region, ...]
    labels: dict[str, str]  # normalised state -> its spelling in the YAML


def normalise_state(state: str | None) -> str:
    return (state or "").strip().lower()


def parse_regions(doc: dict) -> RegionSet:
    if not str(doc.get("note") or "").strip():
        raise ValueError("aicte_regions.yaml needs a note saying how far the mapping is verified")
    seen: dict[str, str] = {}
    labels: dict[str, str] = {}
    regions = []
    for spec in doc["regions"]:
        if spec["code"] == UNMAPPED:
            raise ValueError(f"'{UNMAPPED}' is reserved for states no region covers")
        states = frozenset(normalise_state(s) for s in spec["states"])
        labels |= {normalise_state(s): s.strip() for s in spec["states"]}
        for state in states:
            if state in seen:
                raise ValueError(
                    f"'{state}' is in more than one region ({seen[state]}, {spec['code']})"
                )
            seen[state] = spec["code"]
        regions.append(Region(spec["code"], spec["name"], spec.get("office"), states))
    return RegionSet(doc["version"], doc["status"], doc["note"].strip(), tuple(regions), labels)


@lru_cache
def load_regions() -> RegionSet:
    return parse_regions(yaml.safe_load(REGIONS_FILE.read_text()))


def state_label(state: str | None) -> str:
    """The mapping's spelling of a known state, so variants share one label whatever row comes
    first; unknown states keep their own trimmed text."""
    raw = (state or "").strip()
    return load_regions().labels.get(normalise_state(raw), raw) or "Unspecified"


def region_of(state: str | None) -> str:
    """The region code for a state; blank, missing or unknown states are unmapped."""
    key = normalise_state(state or "")
    return next((r.code for r in load_regions().regions if key in r.states), UNMAPPED)


def _state_column() -> ColumnElement[str]:
    return func.lower(func.trim(Institution.state))


def in_region(code: str) -> ColumnElement[bool]:
    """SQL condition: the institution is in one of the region's states, or unmapped if `code` is
    unmapped."""
    if code == UNMAPPED:
        covered = {s for r in load_regions().regions for s in r.states}
        return or_(Institution.state.is_(None), _state_column().not_in(covered))
    region = next(r for r in load_regions().regions if r.code == code)
    return _state_column().in_(region.states)


def in_state(state: str) -> ColumnElement[bool]:
    """SQL condition: the institution is in `state` (case- and space-insensitive)."""
    return _state_column() == normalise_state(state)


def validate_region(code: str | None) -> str | None:
    """A known region code, or None for no filter. Unknown codes are a client error."""
    code = (code or "").strip() or None
    if code is None or code == UNMAPPED or any(r.code == code for r in load_regions().regions):
        return code
    raise HTTPException(status_code=422, detail="Unknown region")


def region_param(
    region: Annotated[str | None, Query(max_length=32)] = None,
) -> str | None:
    return validate_region(region)


RegionParam = Annotated[str | None, Depends(region_param)]
