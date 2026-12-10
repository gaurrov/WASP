"""EVC visit panels: the versioned rules, a pure solver that suggests a panel, and the checks a
confirmed panel must pass.

The solver never decides. It proposes a panel from hard constraints (no conflict, no blocked date,
no repeated affiliation, load limit) and soft scores (region, discipline, spare load). Hard
constraints are never relaxed: when no panel satisfies them the result is Infeasible, with reasons.
The person who confirms a panel is the only one who can book a visit.
"""

import bisect
import calendar
import re
import uuid
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.milestones import MAX_PANEL
from app.models import Application, EvcPanel, EvcPanelMember, Expert, Institution
from app.regions import region_of

RULES_FILE = Path(__file__).with_name("panel_rules.yaml")
STATUSES = frozenset({"active", "draft"})
WEIGHTS = ("same_region", "discipline_exact", "discipline_allied", "spare_load")
REASON_TEXT = {
    "inactive": "inactive",
    "same_institution": "works at the institution being visited",
    "declared_coi": "declared conflict of interest",
    "unavailable": "unavailable on the visit date",
    "at_load_limit": "at the monthly visit limit",
    "excluded": "excluded from this panel",
}


@dataclass(frozen=True)
class Discipline:
    code: str
    label: str
    keywords: tuple[str, ...]
    allied: tuple[str, ...]


@dataclass(frozen=True)
class PanelRules:
    version: int
    status: str
    norm_note: str
    panel_size: int
    min_discipline_match: int
    max_visits_per_month: int
    distinct_affiliations: bool
    weights: dict[str, int]
    disciplines: dict[str, Discipline]


@dataclass(frozen=True)
class Candidate:
    id: str
    name: str
    email: str
    region: str
    disciplines: frozenset[str]
    affiliation: str | None  # the institution id the expert works at
    coi: frozenset[str]  # institution ids and normalised trust names
    blocked: tuple[tuple[date, date], ...]
    load: int  # visits this month on other cases
    active: bool = True


@dataclass(frozen=True)
class Case:
    institution_id: str
    region: str
    disciplines: frozenset[str]  # exact matches for the programme; empty = not configured
    allied: frozenset[str]
    keys: frozenset[str]  # the institution's id and normalised names, checked against COI
    visit_date: date


@dataclass(frozen=True)
class Suggestion:
    members: list[dict[str, Any]]
    alternates: list[dict[str, Any]]
    score: int
    rules_version: int
    eligible: int
    eliminated: dict[str, int]


@dataclass(frozen=True)
class Infeasible:
    eliminated: dict[str, int]
    eligible: int
    failures: list[str]


# --- Rules --------------------------------------------------------------------------------


def _parse(spec: dict[str, Any]) -> PanelRules:
    where = f"panel rules v{spec.get('version')}"
    if spec.get("status") not in STATUSES:
        raise ValueError(f"{where}: status must be active or draft")
    if not spec.get("norm_note"):
        raise ValueError(f"{where}: needs a norm_note (provisional)")
    size = spec["panel_size"]
    if not isinstance(size, int) or not 1 <= size <= MAX_PANEL:
        raise ValueError(f"{where}: panel_size must be from 1 to {MAX_PANEL}")
    disciplines = {
        code: Discipline(
            code,
            d["label"],
            tuple(k.lower() for k in d["keywords"]),
            tuple(d.get("allied", [])),
        )
        for code, d in spec["disciplines"].items()
    }
    for d in disciplines.values():
        for allied in d.allied:
            if allied not in disciplines:
                raise ValueError(f"{where}: unknown discipline {allied} allied to {d.code}")
    missing = [w for w in WEIGHTS if w not in spec["weights"]]
    if missing:
        raise ValueError(f"{where}: weights missing {', '.join(missing)}")
    return PanelRules(
        version=int(spec["version"]),
        status=spec["status"],
        norm_note=" ".join(spec["norm_note"].split()),
        panel_size=size,
        min_discipline_match=int(spec["min_discipline_match"]),
        max_visits_per_month=int(spec["max_visits_per_month"]),
        distinct_affiliations=bool(spec["distinct_affiliations"]),
        weights={w: int(spec["weights"][w]) for w in WEIGHTS},
        disciplines=disciplines,
    )


def parse_rules(specs: list[dict[str, Any]]) -> list[PanelRules]:
    rules = [_parse(s) for s in specs]
    versions = [r.version for r in rules]
    if len(versions) != len(set(versions)):
        raise ValueError("panel_rules.yaml has a duplicate version")
    return rules


@lru_cache
def active_rules() -> PanelRules:
    rules = parse_rules(yaml.safe_load(RULES_FILE.read_text()))
    active = [r for r in rules if r.status == "active"]
    if not active:
        raise ValueError("panel_rules.yaml has no active version")
    return max(active, key=lambda r: r.version)


# --- Solver (pure) -----------------------------------------------------------------------


def _reason(c: Candidate, case: Case, rules: PanelRules, excluded: frozenset[str]) -> str | None:
    """The first hard constraint an expert fails, or None if they are eligible."""
    if not c.active:
        return "inactive"
    if c.affiliation == case.institution_id:
        return "same_institution"
    if c.coi & case.keys:
        return "declared_coi"
    if any(start <= case.visit_date <= end for start, end in c.blocked):
        return "unavailable"
    if c.load >= rules.max_visits_per_month:
        return "at_load_limit"
    if c.id in excluded:
        return "excluded"
    return None


def _discipline(c: Candidate, case: Case) -> str:
    if c.disciplines & case.disciplines:
        return "exact"
    if c.disciplines & case.allied:
        return "allied"
    return "none"


def _strength(kind: str, rules: PanelRules) -> int:
    return {
        "exact": rules.weights["discipline_exact"],
        "allied": rules.weights["discipline_allied"],
    }.get(kind, 0)


def _points(c: Candidate, case: Case, rules: PanelRules) -> int:
    w = rules.weights
    region = w["same_region"] if c.region == case.region else 0
    spare = w["spare_load"] * max(rules.max_visits_per_month - c.load, 0)
    return region + _strength(_discipline(c, case), rules) + spare


def _member(c: Candidate, case: Case, rules: PanelRules, kept: bool) -> dict[str, Any]:
    kind = _discipline(c, case)
    return {
        "id": c.id,
        "name": c.name,
        "email": c.email,
        "score": _points(c, case, rules),
        "kept": kept,
        "reasons": {
            "region": c.region,
            "same_region": c.region == case.region,
            "discipline": kind,
            "strength": _strength(kind, rules),
            "load": c.load,
            "max_load": rules.max_visits_per_month,
        },
    }


def _order(c: Candidate, case: Case, rules: PanelRules) -> tuple:
    return (-_points(c, case, rules), c.load, c.name, c.email)


def _search(
    pool: list[Candidate],
    case: Case,
    rules: PanelRules,
    seats: int,
    used: set[str],
    kept_exact: int,
) -> tuple[int, ...] | None:
    """Exact branch and bound over `pool`, sorted by email. Returns the indices of the best panel.

    Taking an expert before skipping them enumerates panels in email order, so the first panel
    with the top score is the one whose sorted email list comes first. A branch is cut when even
    the best remaining seats cannot beat the best found so far.
    """
    n = len(pool)
    scores = [_points(c, case, rules) for c in pool]
    exact = [_discipline(c, case) == "exact" for c in pool]
    need_exact = max(0, rules.min_discipline_match - kept_exact)
    exact_left = [0] * (n + 1)
    for i in range(n - 1, -1, -1):
        exact_left[i] = exact_left[i + 1] + exact[i]
    # bound[i][k]: the most k more seats can score from pool[i:], ignoring the other constraints.
    bound = [[0] * (seats + 1) for _ in range(n + 1)]
    top: list[int] = []
    for i in range(n - 1, -1, -1):
        bisect.insort(top, scores[i])
        for k in range(1, seats + 1):
            bound[i][k] = bound[i][k - 1] + (top[-k] if k <= len(top) else 0)

    best: dict[str, Any] = {"score": -1, "picked": None}
    chosen: list[int] = []

    # shortcut: recursion depth is the pool size (300 experts is fine, a 10k pool would hit the
    # limit), so iterate with an explicit stack before the pool grows past a few thousand.
    def visit(i: int, score: int, exacts: int) -> None:
        k = seats - len(chosen)
        if k == 0:
            if exacts >= need_exact and score > best["score"]:
                best["score"], best["picked"] = score, tuple(chosen)
            return
        if n - i < k or exacts + exact_left[i] < need_exact:
            return
        if best["picked"] is not None and score + bound[i][k] <= best["score"]:
            return
        aff = pool[i].affiliation
        clash = rules.distinct_affiliations and aff is not None and aff in used
        if not clash:
            chosen.append(i)
            if aff is not None:
                used.add(aff)
            visit(i + 1, score + scores[i], exacts + exact[i])
            if aff is not None:
                used.discard(aff)
            chosen.pop()
        visit(i + 1, score, exacts)

    visit(0, 0, 0)
    return best["picked"]


def suggest(
    cands: list[Candidate],
    case: Case,
    rules: PanelRules,
    keep: tuple[str, ...] | list[str] = (),
    exclude: tuple[str, ...] | list[str] = (),
    size: int | None = None,
) -> Suggestion | Infeasible:
    """A panel for `case`: the `keep` experts plus `size` new ones (default: the rest of the panel).

    Pure: the same inputs always give the same answer, whatever the order of `cands`.
    """
    excluded = frozenset(exclude)
    by_id = {c.id: c for c in cands}
    eliminated: dict[str, int] = {}
    eligible: list[Candidate] = []
    for c in cands:
        reason = _reason(c, case, rules, excluded)
        if reason is None:
            eligible.append(c)
        else:
            eliminated[reason] = eliminated.get(reason, 0) + 1

    failures: list[str] = []
    if not case.disciplines:
        return Infeasible(eliminated, len(eligible), ["programme discipline not configured"])

    kept = [by_id[k] for k in keep if k in by_id]
    for k in keep:
        if k not in by_id:
            failures.append(f"{k} is not an expert")
        elif (reason := _reason(by_id[k], case, rules, excluded)) is not None:
            failures.append(f"{k} can't stay on the panel: {REASON_TEXT[reason]}")
    seats = rules.panel_size - len(kept) if size is None else size
    total = len(kept) + seats
    if seats < 0 or total > rules.panel_size:
        failures.append(f"a panel has {rules.panel_size} members, not {total}")
    if len(eligible) < total:
        failures.append(f"need {total}, {len(eligible)} eligible")
    eligible_exact = sum(_discipline(c, case) == "exact" for c in eligible)
    kept_exact = sum(_discipline(c, case) == "exact" for c in kept)
    if eligible_exact < rules.min_discipline_match:
        failures.append(
            f"need {rules.min_discipline_match} discipline matches, {eligible_exact} eligible match"
        )
    kept_affs = [c.affiliation for c in kept if c.affiliation is not None]
    if rules.distinct_affiliations and len(kept_affs) != len(set(kept_affs)):
        failures.append("two kept members share an affiliation")
    if failures:
        return Infeasible(eliminated, len(eligible), failures)

    kept_ids = {c.id for c in kept}
    pool = sorted((c for c in eligible if c.id not in kept_ids), key=lambda c: (c.email, c.id))
    used = set(kept_affs)
    picked = _search(pool, case, rules, seats, used, kept_exact)
    if picked is None:
        return Infeasible(
            eliminated,
            len(eligible),
            [f"no panel of {total} meets the discipline and distinct-affiliation rules"],
        )
    chosen = kept + [pool[i] for i in picked]
    members = sorted(chosen, key=lambda c: _order(c, case, rules))
    panel_ids = {c.id for c in chosen}
    alternates = sorted(
        (c for c in eligible if c.id not in panel_ids), key=lambda c: _order(c, case, rules)
    )[:2]
    return Suggestion(
        members=[_member(c, case, rules, c.id in kept_ids) for c in members],
        alternates=[_member(c, case, rules, False) for c in alternates],
        score=sum(_points(c, case, rules) for c in chosen),
        rules_version=rules.version,
        eligible=len(eligible),
        eliminated=eliminated,
    )


def validate(cands: list[Candidate], case: Case, rules: PanelRules, ids: list[str]) -> list[str]:
    """Every hard constraint a fixed panel breaks, as text. Empty means the panel may be booked."""
    by_id = {c.id: c for c in cands}
    problems: list[str] = []
    if len(ids) != len(set(ids)):
        problems.append("the same expert is named twice")
    if len(ids) != rules.panel_size:
        problems.append(f"a panel has {rules.panel_size} members, not {len(ids)}")
    chosen: list[Candidate] = []
    for i in ids:
        c = by_id.get(i)
        if c is None:
            problems.append(f"{i} is not an expert")
            continue
        if (reason := _reason(c, case, rules, frozenset())) is not None:
            problems.append(f"{c.name} ({c.id}): {REASON_TEXT[reason]}")
        chosen.append(c)
    affs = [c.affiliation for c in chosen if c.affiliation is not None]
    if rules.distinct_affiliations and len(affs) != len(set(affs)):
        problems.append("two members share an affiliation")
    exact = sum(_discipline(c, case) == "exact" for c in chosen)
    if exact < rules.min_discipline_match:
        problems.append(f"need {rules.min_discipline_match} discipline matches, {exact} on panel")
    return problems


# --- Database wrapper -------------------------------------------------------------------


def norm_name(name: str | None) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).split())


def match_disciplines(programme: str | None, rules: PanelRules) -> tuple[frozenset, frozenset]:
    """Exact and allied discipline codes for a programme. Never guesses: no keyword, no code."""
    text = (programme or "").lower()
    exact = frozenset(c for c, d in rules.disciplines.items() if any(k in text for k in d.keywords))
    allied = frozenset(a for c in exact for a in rules.disciplines[c].allied) - exact
    return exact, allied


def month_loads(
    db: Session, visit_date: date, exclude_application: uuid.UUID | None = None
) -> dict[uuid.UUID, int]:
    """Visits each expert already has this month on confirmed panels, optionally not counting one
    case (so a case can re-plan its own panel)."""
    first = visit_date.replace(day=1)
    last = visit_date.replace(day=calendar.monthrange(visit_date.year, visit_date.month)[1])
    query = (
        select(EvcPanelMember.expert_id, func.count())
        .join(EvcPanel, EvcPanel.id == EvcPanelMember.panel_id)
        .where(
            EvcPanel.status == "confirmed",
            EvcPanel.visit_date.between(first, last),
            EvcPanelMember.status == "active",
        )
        .group_by(EvcPanelMember.expert_id)
    )
    if exclude_application is not None:
        query = query.where(EvcPanel.application_id != exclude_application)
    return dict(db.execute(query).all())


def build_candidates(
    db: Session, application: Application, visit_date: date, rules: PanelRules
) -> tuple[Case, list[Candidate]]:
    institution = db.get(Institution, application.institution_id)
    exact, allied = match_disciplines(application.declared.get("programme"), rules)
    trust = application.declared.get("trust_name")
    keys = {str(institution.id), norm_name(institution.name), norm_name(trust)} - {""}
    case = Case(
        institution_id=str(institution.id),
        region=region_of(institution.state),
        disciplines=exact,
        allied=allied,
        keys=frozenset(keys),
        visit_date=visit_date,
    )
    loads = month_loads(db, visit_date, application.id)
    cands = [
        Candidate(
            id=str(e.id),
            name=e.name,
            email=e.email,
            region=region_of(e.home_state),
            disciplines=frozenset(e.disciplines),
            affiliation=str(e.affiliation_institution_id) if e.affiliation_institution_id else None,
            coi=frozenset(
                {str(i) for i in e.coi_institution_ids} | {norm_name(n) for n in e.coi_names}
            ),
            blocked=tuple(
                (date.fromisoformat(b["from"]), date.fromisoformat(b["to"])) for b in e.blocked
            ),
            load=loads.get(e.id, 0),
            active=e.is_active,
        )
        for e in db.scalars(select(Expert).order_by(Expert.email))
    ]
    return case, cands
