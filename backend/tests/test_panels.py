"""EVC panels: the rules file, the pure solver, and the hard constraints it never relaxes."""

import random
import time
from dataclasses import replace
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Notification, NotificationDelivery, WorkflowEvent
from app.models.enums import UserRole
from app.panels import (
    Candidate,
    Case,
    Infeasible,
    Suggestion,
    active_rules,
    parse_rules,
    suggest,
    validate,
)
from tests.conftest import auth_headers, seed_experts, utc_today
from tests.test_milestones import case_at
from tests.test_queues import create, submit


@pytest.fixture
def world(client, make_user):
    return {
        "inst": make_user(UserRole.INSTITUTION),
        "reviewer": make_user(UserRole.REVIEWER),
        "committee": make_user(UserRole.COMMITTEE_OFFICER),
        "admin": make_user(UserRole.ADMIN),
    }


VISIT = date(2026, 12, 20)
CASE = Case(
    institution_id="inst-1",
    region="South",
    disciplines=frozenset({"cse"}),
    allied=frozenset({"ece"}),
    keys=frozenset({"inst-1", "abc institute of technology"}),
    visit_date=VISIT,
)
RULES = active_rules()


def expert(
    i: int,
    *,
    region: str = "South",
    disciplines: tuple[str, ...] = ("cse",),
    affiliation: str | None = None,
    coi: tuple[str, ...] = (),
    blocked: tuple[tuple[date, date], ...] = (),
    load: int = 0,
    active: bool = True,
) -> Candidate:
    return Candidate(
        id=f"e{i:03d}",
        name=f"Expert {i:03d}",
        email=f"expert{i:03d}@experts.example",
        region=region,
        disciplines=frozenset(disciplines),
        affiliation=affiliation,
        coi=frozenset(coi),
        blocked=blocked,
        load=load,
        active=active,
    )


def pool(n: int = 6, **kw) -> list[Candidate]:
    return [expert(i, **kw) for i in range(n)]


def test_rules_file_is_provisional_and_loads():
    assert RULES.status == "active"
    assert "Provisional" in RULES.norm_note
    assert RULES.panel_size == 3
    assert {"cse", "ece"} <= set(RULES.disciplines)


def spec(**over) -> dict:
    base = {
        "version": 1,
        "status": "active",
        "norm_note": "Provisional. Illustrative numbers.",
        "panel_size": 3,
        "min_discipline_match": 2,
        "max_visits_per_month": 2,
        "distinct_affiliations": True,
        "weights": {
            "same_region": 3,
            "discipline_exact": 2,
            "discipline_allied": 1,
            "spare_load": 1,
        },
        "disciplines": {"cse": {"label": "CSE", "keywords": ["computer"], "allied": []}},
    }
    return base | over


def test_a_rules_version_needs_a_norm_note():
    with pytest.raises(ValueError, match="norm_note"):
        parse_rules([spec(norm_note="")])


def test_versions_are_unique():
    with pytest.raises(ValueError, match="duplicate"):
        parse_rules([spec(), spec()])


def test_allied_and_expert_discipline_codes_must_be_known():
    bad = spec(disciplines={"cse": {"label": "CSE", "keywords": ["x"], "allied": ["nope"]}})
    with pytest.raises(ValueError, match="unknown discipline"):
        parse_rules([bad])


@pytest.mark.parametrize("size", [0, 11])
def test_panel_size_is_between_one_and_the_maximum(size):
    with pytest.raises(ValueError, match="panel_size"):
        parse_rules([spec(panel_size=size)])


def test_drafts_are_ignored_and_the_latest_active_version_wins():
    rules = parse_rules(
        [spec(version=1), spec(version=2, status="draft"), spec(version=3, panel_size=4)]
    )
    assert [r.version for r in rules if r.status == "active"] == [1, 3]


def test_unknown_programme_is_infeasible_and_never_guessed():
    result = suggest(pool(), replace(CASE, disciplines=frozenset()), RULES)
    assert isinstance(result, Infeasible)
    assert result.failures == ["programme discipline not configured"]


def test_each_elimination_reason_counts_once_and_the_counts_add_up():
    cands = [
        expert(0),
        expert(1, active=False),
        expert(2, affiliation="inst-1"),
        expert(3, coi=("abc institute of technology",)),
        expert(4, blocked=((date(2026, 12, 1), date(2026, 12, 31)),)),
        expert(5, load=2),
        expert(6),
        expert(7),
    ]
    result = suggest(cands, CASE, RULES, exclude=["e006"])
    assert isinstance(result, Infeasible)
    assert result.eliminated == {
        "inactive": 1,
        "same_institution": 1,
        "declared_coi": 1,
        "unavailable": 1,
        "at_load_limit": 1,
        "excluded": 1,
    }
    assert result.eligible == 2
    assert sum(result.eliminated.values()) + result.eligible == len(cands)


def test_a_declared_coi_by_id_is_a_conflict_too():
    cands = [expert(0, coi=("inst-1",))]
    result = suggest(cands, CASE, RULES, size=1)
    assert result.eliminated == {"declared_coi": 1}


def test_infeasible_when_too_few_eligible():
    result = suggest(pool(2), CASE, RULES)
    assert isinstance(result, Infeasible)
    assert "need 3, 2 eligible" in result.failures


def test_infeasible_when_discipline_coverage_falls_short():
    cands = pool(4, disciplines=("civil",))
    result = suggest(cands, CASE, RULES)
    assert isinstance(result, Infeasible)
    assert "need 2 discipline matches, 0 eligible match" in result.failures


def test_infeasible_when_affiliations_clash():
    cands = pool(4, affiliation="inst-9")
    result = suggest(cands, CASE, RULES)
    assert isinstance(result, Infeasible)
    assert any("affiliation" in f for f in result.failures)


def test_a_suggestion_is_deterministic_whatever_the_input_order():
    cands = [expert(i, region="South" if i % 2 else "North", load=i % 2) for i in range(12)]
    shuffled = list(cands)
    random.Random(7).shuffle(shuffled)
    a = suggest(cands, CASE, RULES)
    b = suggest(shuffled, CASE, RULES)
    assert isinstance(a, Suggestion)
    assert a == b


def test_ties_go_to_the_sorted_email_list_that_comes_first():
    result = suggest(pool(6), CASE, RULES)
    assert [m["id"] for m in result.members] == ["e000", "e001", "e002"]


def test_members_carry_their_reasons_and_two_alternates():
    cands = [expert(0), expert(1, region="North", disciplines=("ece",)), *pool(5)[2:]]
    result = suggest(cands, CASE, RULES)
    assert isinstance(result, Suggestion)
    first = result.members[0]
    assert set(first["reasons"]) >= {"region", "same_region", "discipline", "load", "max_load"}
    assert len(result.alternates) == 2
    assert not {a["id"] for a in result.alternates} & {m["id"] for m in result.members}


def test_keep_holds_a_member_and_exclude_removes_one():
    cands = pool(6)
    result = suggest(cands, CASE, RULES, keep=["e005"], exclude=["e000"], size=2)
    ids = [m["id"] for m in result.members]
    assert "e005" in ids and "e000" not in ids
    assert len(ids) == 3


def test_a_kept_member_who_is_ineligible_makes_the_panel_infeasible():
    cands = [expert(0, active=False), *pool(5)[1:]]
    result = suggest(cands, CASE, RULES, keep=["e000"])
    assert isinstance(result, Infeasible)
    assert any("e000" in f for f in result.failures)


def test_validate_reports_every_hard_violation_of_a_fixed_panel():
    cands = [expert(0, coi=("inst-1",)), expert(1), expert(2, load=2)]
    problems = validate(cands, CASE, RULES, ["e000", "e001", "e002"])
    assert any("e000" in p and "conflict" in p for p in problems)
    assert any("e002" in p and "limit" in p for p in problems)


def test_validate_passes_a_legal_panel():
    cands = pool(3)
    assert validate(cands, CASE, RULES, ["e000", "e001", "e002"]) == []


def test_three_hundred_experts_and_a_panel_of_five_is_fast():
    rng = random.Random(26262)
    regions = ["North", "South", "East", "West"]
    cands = [
        expert(
            i,
            region=rng.choice(regions),
            disciplines=tuple(rng.sample(["cse", "ece", "civil", "mech"], 2)),
            affiliation=f"inst-{rng.randrange(60)}",
            load=rng.randrange(3),
        )
        for i in range(300)
    ]
    started = time.perf_counter()
    result = suggest(cands, CASE, replace(RULES, panel_size=5))
    assert time.perf_counter() - started < 1.0
    assert isinstance(result, Suggestion)
    assert len(result.members) == 5


# --- The API: planning, confirming, dropping, and the expert registry ----------------------


def panel_url(app_id, tail: str = "") -> str:
    return f"/api/applications/{app_id}/panel{tail}"


def in_days(n: int) -> str:
    return (utc_today() + timedelta(days=n)).isoformat()


def confirm(client, user, app_id, ids: list[str], day: str | None = None):
    body = {"visit_date": day or in_days(5), "expert_ids": ids}
    return client.post(panel_url(app_id, "/confirm"), json=body, headers=auth_headers(user))


def workflow_events(event_type: str) -> list[WorkflowEvent]:
    with SessionLocal() as db:
        return list(db.scalars(select(WorkflowEvent).where(WorkflowEvent.event_type == event_type)))


def test_planning_is_for_staff_in_the_evc_review_stage(client, world):
    app_id = case_at(client, world)
    seed_experts(4)
    body = {"visit_date": in_days(5)}
    hidden = client.post(
        panel_url(app_id, "/suggest"), json=body, headers=auth_headers(world["inst"])
    )
    assert hidden.status_code == 404
    res = client.post(
        panel_url(app_id, "/suggest"), json=body, headers=auth_headers(world["reviewer"])
    )
    assert res.status_code == 200, res.text
    assert res.json()["suggestion"] is not None
    assert "Provisional" in res.json()["rules"]["norm_note"]

    early = create(client, world["inst"])
    submit(client, world["inst"], early)
    res = client.post(
        panel_url(early, "/suggest"), json=body, headers=auth_headers(world["reviewer"])
    )
    assert res.status_code == 409


def test_confirming_books_the_visit_and_invites_experts_without_a_login(client, world):
    app_id = case_at(client, world)
    ids = seed_experts(3)
    res = confirm(client, world["reviewer"], app_id, ids)
    assert res.status_code == 201, res.text
    assert {m["expert_id"] for m in res.json()["members"]} == set(ids)
    visit = [
        i
        for i in client.get(
            f"/api/applications/{app_id}/milestones", headers=auth_headers(world["reviewer"])
        ).json()["items"]
        if i["kind"] == "visit_scheduled"
    ]
    assert visit[0]["status"] == "done"
    assert workflow_events("evc_panel_confirmed")
    with SessionLocal() as db:
        invites = list(
            db.scalars(select(Notification).where(Notification.kind == "evc_panel_invited"))
        )
        assert len(invites) == 3
        assert all(n.recipient_user_id is None for n in invites)
        mails = {
            d.rendered["to"]
            for d in db.scalars(
                select(NotificationDelivery)
                .join(Notification, Notification.id == NotificationDelivery.notification_id)
                .where(Notification.kind == "evc_panel_invited")
            )
        }
        assert len(mails) == 3 and all(m.endswith("@experts.example") for m in mails)


def test_a_visit_cannot_be_booked_without_a_panel(client, world):
    app_id = case_at(client, world)
    res = client.post(
        f"/api/applications/{app_id}/milestones/visit_scheduled",
        json={"visit_date": in_days(5), "panel": ["A. Rao"]},
        headers=auth_headers(world["reviewer"]),
    )
    assert res.status_code == 409
    assert "confirming a panel" in res.json()["detail"]


def test_a_conflict_of_interest_is_a_violation_never_a_suggestion(client, world):
    admin = auth_headers(world["admin"])
    body = {
        "name": "Dr Conflicted",
        "email": "conflicted@experts.example",
        "home_state": "Tamil Nadu",
        "disciplines": ["cse"],
        "coi_institution_ids": [str(world["inst"].institution_id)],
    }
    conflicted = client.post("/api/experts", json=body, headers=admin)
    assert conflicted.status_code == 201, conflicted.text
    app_id = case_at(client, world)
    res = confirm(client, world["reviewer"], app_id, [conflicted.json()["id"], *seed_experts(2)])
    assert res.status_code == 422
    assert any("declared conflict" in v for v in res.json()["detail"]["violations"])


def test_dropping_a_member_then_reconfirming_supersedes_and_reschedules(client, world):
    app_id = case_at(client, world)
    ids = seed_experts(4)
    assert confirm(client, world["reviewer"], app_id, ids[:3]).status_code == 201
    drop = client.post(
        panel_url(app_id, f"/members/{ids[0]}/drop"),
        json={"reason": "Unwell this week"},
        headers=auth_headers(world["reviewer"]),
    )
    assert drop.status_code == 200, drop.text
    replacement = next(m["id"] for m in drop.json()["suggestion"]["members"] if not m["kept"])
    assert replacement == ids[3]
    res = confirm(client, world["reviewer"], app_id, [ids[1], ids[2], replacement])
    assert res.status_code == 201, res.text
    assert workflow_events("evc_panel_member_dropped")
    assert workflow_events("milestone_rescheduled")
    panels = client.get(panel_url(app_id), headers=auth_headers(world["reviewer"])).json()["panel"]
    assert panels["round"] == 2
    assert {m["expert_id"] for m in panels["members"]} == {ids[1], ids[2], replacement}


def test_load_counts_across_cases_in_the_same_month(client, world):
    ids = seed_experts(3)
    first, second, third = (case_at(client, world) for _ in range(3))
    assert confirm(client, world["reviewer"], first, ids).status_code == 201
    assert confirm(client, world["reviewer"], second, ids).status_code == 201
    res = confirm(client, world["reviewer"], third, ids)
    assert res.status_code == 422
    assert any("monthly visit limit" in v for v in res.json()["detail"]["violations"])


def test_expert_registry_is_admin_written_audited_and_read_by_committee(client, world):
    admin, committee = auth_headers(world["admin"]), auth_headers(world["committee"])
    body = {"name": "Dr Test", "email": "dr.test@experts.example", "home_state": "Tamil Nadu"}
    body["disciplines"] = ["cse"]
    assert client.post("/api/experts", json=body, headers=committee).status_code == 403
    created = client.post("/api/experts", json=body, headers=admin)
    assert created.status_code == 201, created.text
    assert client.post("/api/experts", json=body, headers=admin).status_code == 409
    bad = {**body, "email": "other@experts.example", "disciplines": ["astro"]}
    assert client.post("/api/experts", json=bad, headers=admin).status_code == 422
    expert_id = created.json()["id"]
    patched = client.patch(f"/api/experts/{expert_id}", json={"is_active": False}, headers=admin)
    assert patched.status_code == 200 and patched.json()["is_active"] is False
    assert client.get("/api/experts", headers=committee).status_code == 200
    assert client.get("/api/experts", headers=auth_headers(world["reviewer"])).status_code == 403
    assert workflow_events("expert_created")
    assert workflow_events("expert_updated")


def test_two_seats_are_suggested_when_two_members_are_out():
    cands = pool(5)
    result = suggest(cands, CASE, RULES, keep=["e000"], exclude=["e001", "e002"])
    assert isinstance(result, Suggestion)
    picked = [m for m in result.members if not m["kept"]]
    assert len(result.members) == 3 and len(picked) == 2


def test_the_institution_never_sees_expert_or_drop_events():
    from app.queues import INTERNAL_EVENTS

    assert {"evc_panel_confirmed", "evc_panel_member_dropped"} <= INTERNAL_EVENTS


def test_the_planning_403_names_the_expert_visit_stage():
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app.api.panels import _planning_stage
    from app.models.enums import ApplicationStatus

    officer = SimpleNamespace(role=UserRole.COMMITTEE_OFFICER)
    sac = SimpleNamespace(status=ApplicationStatus.SAC_SHC_REVIEW)
    with pytest.raises(HTTPException) as err:
        _planning_stage(sac, officer)
    assert err.value.status_code == 403
    assert "expert visit" in err.value.detail


def test_expert_email_must_be_an_address(client, world):
    body = {
        "name": "Dr Bad",
        "email": "not-an-email",
        "home_state": "Tamil Nadu",
        "disciplines": [],
    }
    res = client.post("/api/experts", json=body, headers=auth_headers(world["admin"]))
    assert res.status_code == 422


def test_a_non_holder_cannot_drop_a_member(client, world, make_user):
    from tests.test_queues import claim

    app_id = case_at(client, world)
    ids = seed_experts(4)
    assert confirm(client, world["reviewer"], app_id, ids[:3]).status_code == 201
    assert claim(client, world["committee"], app_id).status_code == 200
    stranger = make_user(UserRole.REVIEWER)
    res = client.post(
        panel_url(app_id, f"/members/{ids[0]}/drop"),
        json={"reason": "Unwell"},
        headers=auth_headers(stranger),
    )
    assert res.status_code == 409  # require_case_actor's answer: the holder acts, not others
