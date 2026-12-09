"""Regions: an AICTE regional office is a state. A region is a default filter, never a
restriction. A user's `region` pre-selects the state filter in the work queue and in reports; the
person can always widen it to every state. Adding another regional office means setting
`users.region` for its staff, with no code change."""

from sqlalchemy import ColumnElement, func

from app.models import Institution


def in_state(state: str) -> ColumnElement[bool]:
    """SQL condition: the institution is in `state` (case-insensitive)."""
    return func.lower(Institution.state) == state.strip().lower()
