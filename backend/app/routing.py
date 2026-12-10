"""Route derivation: which approval route does an application follow?

The applicant never picks a route. `derive_route()` selects the highest-priority active entry in
routing.yaml whose conditions match, and the result (rule code, version, reason) is stored on the
application so a reviewer can see why. Mappings are provisional until verified by a person;
there is deliberately no code path that marks one verified.
"""

import operator
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.checklists import APPLICATION_TYPES
from app.models.enums import ApplicationStatus, WorkflowRoute

ROUTING_FILE = Path(__file__).with_name("routing.yaml")
FALLBACK_ROUTE = WorkflowRoute.SCRUTINY_ONLY
FALLBACK_REASON = "No routing rule matched"
FALLBACK_NOTE = "No routing entry applies, so the default route was used."
OPS = {
    "gte": operator.ge,
    "gt": operator.gt,
    "lte": operator.le,
    "lt": operator.lt,
    "eq": operator.eq,
}
STATUSES = {"active", "draft"}

# The stage ladder of each route (after the applicant's submission, before the final decision).
ROUTE_STAGES: dict[WorkflowRoute, list[ApplicationStatus]] = {
    WorkflowRoute.SCRUTINY_ONLY: [
        ApplicationStatus.NEEDS_REVIEW,
        ApplicationStatus.READY_FOR_DECISION,
    ],
    WorkflowRoute.SCRUTINY_EVC: [
        ApplicationStatus.NEEDS_REVIEW,
        ApplicationStatus.EVC_REVIEW,
        ApplicationStatus.READY_FOR_DECISION,
    ],
    WorkflowRoute.EVC_SAC_SHC: [
        ApplicationStatus.NEEDS_REVIEW,
        ApplicationStatus.EVC_REVIEW,
        ApplicationStatus.SAC_SHC_REVIEW,
        ApplicationStatus.READY_FOR_DECISION,
    ],
}
# Statuses before the case leaves scrutiny: the only time a route may still be overridden.
IN_SCRUTINY = {
    ApplicationStatus.DRAFT,
    ApplicationStatus.SUBMITTED,
    ApplicationStatus.PROCESSING,
    ApplicationStatus.NEEDS_REVIEW,
    ApplicationStatus.CLARIFICATION_REQUESTED,
}


@dataclass(frozen=True)
class Condition:
    field: str
    op: str
    value: float | bool

    def holds(self, declared: dict[str, Any]) -> bool:
        actual = declared.get(self.field)
        if isinstance(self.value, bool):  # booleans only compare with eq, and never equal 1 or 0
            return self.op == "eq" and actual is self.value
        if isinstance(actual, bool) or not isinstance(actual, int | float):
            return False  # a missing value never satisfies a condition
        return OPS[self.op](actual, self.value)


@dataclass(frozen=True)
class RoutingRule:
    code: str
    version: int
    status: str
    priority: int
    application_type: str
    conditions: tuple[Condition, ...]
    states: tuple[str, ...]
    route: WorkflowRoute
    reason: str
    norm_note: str
    verified: bool = False

    @property
    def provisional(self) -> bool:
        return not self.verified

    def matches(self, application_type: str, declared: dict[str, Any], state: str | None) -> bool:
        if self.application_type != application_type:
            return False
        if self.states and (state or "").strip().lower() not in {s.lower() for s in self.states}:
            return False
        return all(c.holds(declared) for c in self.conditions)


@dataclass(frozen=True)
class RouteDecision:
    route: WorkflowRoute
    rule_code: str | None
    version: int | None
    reason: str
    provisional: bool
    norm_note: str

    @property
    def stages(self) -> list[ApplicationStatus]:
        return ROUTE_STAGES[self.route]

    def as_record(self) -> dict[str, Any]:
        """What gets stored on the application (applications.routing)."""
        return {
            "rule_code": self.rule_code,
            "version": self.version,
            "reason": self.reason,
            "derived_at": datetime.now(UTC).isoformat(),
            "overridden_by": None,
            "overridden_by_name": None,
            "override_reason": None,
            "provisional": self.provisional,
            "norm_note": self.norm_note,
        }


def _parse(spec: dict[str, Any]) -> RoutingRule:
    where = f"routing entry {spec.get('code')} v{spec.get('version')}"
    applies = spec["applies_to"]
    if applies["application_type"] not in APPLICATION_TYPES:
        raise ValueError(f"{where}: unknown application type {applies['application_type']}")
    if spec["status"] not in STATUSES:
        raise ValueError(f"{where}: status must be one of {sorted(STATUSES)}")
    if not spec.get("norm_note"):
        raise ValueError(f"{where}: every routing entry needs a norm_note (provisional mapping)")
    conditions = tuple(Condition(c["field"], c["op"], c["value"]) for c in applies.get("when", []))
    for c in conditions:
        if c.op not in OPS:
            raise ValueError(f"{where}: unknown operator {c.op}")
        if isinstance(c.value, bool) and c.op != "eq":
            raise ValueError(f"{where}: a boolean condition only supports eq")
    return RoutingRule(
        code=spec["code"],
        version=int(spec["version"]),
        status=spec["status"],
        priority=int(spec.get("priority", 0)),
        application_type=applies["application_type"],
        conditions=conditions,
        states=tuple(applies.get("states", [])),
        route=WorkflowRoute(spec["route"]),
        reason=" ".join(spec["reason"].split()),
        norm_note=" ".join(spec["norm_note"].split()),
        verified=False,  # no code path verifies a routing mapping yet
    )


def parse_rules(specs: list[dict[str, Any]]) -> list[RoutingRule]:
    rules = [_parse(s) for s in specs]
    seen = [(r.code, r.version) for r in rules]
    if len(seen) != len(set(seen)):
        raise ValueError("routing.yaml has a duplicate (code, version)")
    return rules


@lru_cache
def load_rules() -> tuple[RoutingRule, ...]:
    return tuple(parse_rules(yaml.safe_load(ROUTING_FILE.read_text())))


def select_rule(
    rules: list[RoutingRule] | tuple[RoutingRule, ...],
    application_type: str,
    declared: dict[str, Any],
    state: str | None = None,
) -> RoutingRule | None:
    """Highest-priority matching entry. For each code only the latest active version counts."""
    latest: dict[str, RoutingRule] = {}
    for r in rules:
        if r.status == "active" and (r.code not in latest or r.version > latest[r.code].version):
            latest[r.code] = r
    matching = [r for r in latest.values() if r.matches(application_type, declared, state)]
    if not matching:
        return None
    return min(matching, key=lambda r: (-r.priority, r.code))


def derive_route(
    application_type: str,
    declared: dict[str, Any],
    state: str | None = None,
    rules: list[RoutingRule] | tuple[RoutingRule, ...] | None = None,
) -> RouteDecision:
    rule = select_rule(load_rules() if rules is None else rules, application_type, declared, state)
    if rule is None:
        return RouteDecision(FALLBACK_ROUTE, None, None, FALLBACK_REASON, True, FALLBACK_NOTE)
    return RouteDecision(
        rule.route, rule.code, rule.version, rule.reason, rule.provisional, rule.norm_note
    )
