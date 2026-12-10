import uuid
from datetime import date

import pytest
import yaml
from sqlalchemy import select

from app import routing
from app.db import SessionLocal
from app.models import Application, Institution, WorkflowEvent
from app.models.enums import UserRole, WorkflowRoute
from app.routing import RoutingRule, derive_route, parse_rules, select_rule
from tests.conftest import auth_headers
from tests.fixtures import demo_documents
from tests.test_applications import NEW_APP, upload
from tests.test_workflow import get, post


def rules_from(*specs: dict) -> list[RoutingRule]:
    base = {
        "version": 1,
        "status": "active",
        "priority": 10,
        "route": "scrutiny_only",
        "reason": "r",
        "norm_note": "Illustrative.",
    }
    return parse_rules([{**base, **s} for s in specs])


def applies(**kw) -> dict:
    return {"application_type": "extension_of_approval", **kw}


# --- selection ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("type_", "route"),
    [
        ("extension_of_approval", WorkflowRoute.SCRUTINY_ONLY),
        ("increase_in_intake", WorkflowRoute.SCRUTINY_EVC),
        ("new_programme", WorkflowRoute.EVC_SAC_SHC),
        ("new_institution", WorkflowRoute.EVC_SAC_SHC),
        ("change_of_site", WorkflowRoute.SCRUTINY_EVC),
        ("merger_of_institutions", WorkflowRoute.EVC_SAC_SHC),
        ("conversion_to_coed", WorkflowRoute.SCRUTINY_ONLY),
        ("reduction_in_intake", WorkflowRoute.SCRUTINY_ONLY),
    ],
)
def test_each_application_type_has_a_route(type_, route):
    decision = derive_route(type_, {"sanctioned_intake": 120})
    assert decision.route == route
    assert decision.rule_code and decision.provisional and decision.norm_note


def test_intake_threshold_boundary():
    below = derive_route("extension_of_approval", {"sanctioned_intake": 299})
    at = derive_route("extension_of_approval", {"sanctioned_intake": 300})
    assert below.route == WorkflowRoute.SCRUTINY_ONLY and below.rule_code == "ROUTE-EXT-001"
    assert at.route == WorkflowRoute.SCRUTINY_EVC and at.rule_code == "ROUTE-EXT-002"
    # A missing figure can never satisfy the threshold.
    assert derive_route("extension_of_approval", {}).route == WorkflowRoute.SCRUTINY_ONLY


@pytest.mark.parametrize(
    ("declared", "route", "code"),
    [
        ({"accredited": True}, WorkflowRoute.SCRUTINY_ONLY, "ROUTE-INT-002"),
        ({"accredited": False}, WorkflowRoute.SCRUTINY_EVC, "ROUTE-INT-001"),
        ({}, WorkflowRoute.SCRUTINY_EVC, "ROUTE-INT-001"),
    ],
)
def test_accreditation_routes_an_increase_in_intake_to_scrutiny_only(declared, route, code):
    decision = derive_route("increase_in_intake", {"sanctioned_intake": 60, **declared})
    assert (decision.route, decision.rule_code) == (route, code)


def test_a_boolean_condition_never_matches_a_number():
    assert derive_route("increase_in_intake", {"accredited": 1}).rule_code == "ROUTE-INT-001"
    assert derive_route("increase_in_intake", {"accredited": "true"}).rule_code == "ROUTE-INT-001"


def test_boolean_conditions_only_accept_eq():
    with pytest.raises(ValueError, match="only supports eq"):
        rules_from(
            {
                "code": "X",
                "applies_to": applies(
                    application_type="new_programme",
                    when=[{"field": "accredited", "op": "gte", "value": True}],
                ),
                "route": "scrutiny_only",
                "norm_note": "n",
            }
        )


def test_demo_application_stays_scrutiny_only():
    from app.demo.scenario import DECLARED

    assert DECLARED["sanctioned_intake"] < 300
    assert derive_route("extension_of_approval", DECLARED).route == WorkflowRoute.SCRUTINY_ONLY


def test_state_scoped_rule():
    rules = rules_from(
        {"code": "A", "applies_to": applies()},
        {
            "code": "B",
            "priority": 20,
            "route": "scrutiny_evc",
            "applies_to": applies(states=["Tamil Nadu"]),
        },
    )
    in_state = derive_route("extension_of_approval", {}, "tamil nadu", rules)
    other = derive_route("extension_of_approval", {}, "Kerala", rules)
    unknown = derive_route("extension_of_approval", {}, None, rules)
    assert in_state.rule_code == "B"
    assert other.rule_code == "A" and unknown.rule_code == "A"


def test_no_match_falls_back_to_scrutiny_only():
    decision = derive_route(
        "new_programme", {}, None, rules_from({"code": "A", "applies_to": applies()})
    )
    assert decision.route == WorkflowRoute.SCRUTINY_ONLY
    assert decision.reason == "No routing rule matched"
    assert decision.rule_code is None and decision.provisional


def test_latest_active_version_wins_and_draft_is_ignored():
    rules = rules_from(
        {"code": "A", "applies_to": applies()},
        {"code": "A", "version": 2, "route": "scrutiny_evc", "applies_to": applies()},
        {
            "code": "A",
            "version": 3,
            "route": "evc_sac_shc",
            "status": "draft",
            "applies_to": applies(),
        },
    )
    chosen = select_rule(rules, "extension_of_approval", {})
    assert (chosen.version, chosen.route) == (2, WorkflowRoute.SCRUTINY_EVC)


def test_priority_beats_version_across_codes():
    rules = rules_from(
        {"code": "LOW", "version": 5, "priority": 1, "applies_to": applies()},
        {"code": "HIGH", "priority": 50, "route": "evc_sac_shc", "applies_to": applies()},
    )
    assert select_rule(rules, "extension_of_approval", {}).code == "HIGH"


def test_routing_file_is_valid_and_every_entry_is_provisional():
    rules = routing.load_rules()
    assert rules
    for r in rules:
        assert r.norm_note and r.provisional
    # Published versions are immutable: a code may appear again only as a higher version.
    raw = yaml.safe_load(routing.ROUTING_FILE.read_text())
    assert len({(e["code"], e["version"]) for e in raw}) == len(raw)


def test_invalid_entries_are_rejected():
    with pytest.raises(ValueError, match="norm_note"):
        rules_from({"code": "A", "applies_to": applies(), "norm_note": ""})
    with pytest.raises(ValueError, match="duplicate"):
        rules_from({"code": "A", "applies_to": applies()}, {"code": "A", "applies_to": applies()})


# --- API ---------------------------------------------------------------------------------


def override(client, admin, app_id, route, reason):
    return post(client, admin, f"applications/{app_id}/route", {"route": route, "reason": reason})


def create(client, user, **over):
    return client.post("/api/applications", json={**NEW_APP, **over}, headers=auth_headers(user))


def test_applicant_cannot_choose_the_route(client, make_user):
    inst = make_user(UserRole.INSTITUTION)
    res = create(client, inst, workflow_route="evc_sac_shc")
    assert res.status_code == 201
    body = res.json()
    assert body["workflow_route"] == "scrutiny_only"
    assert body["routing"]["rule_code"] == "ROUTE-EXT-001"
    assert body["routing"]["provisional"] is True
    assert body["routing"]["overridden_by"] is None


def test_route_follows_type_and_declared_values(client, make_user):
    inst = make_user(UserRole.INSTITUTION)
    big = {**NEW_APP["declared"], "sanctioned_intake": 360}
    assert create(client, inst, declared=big).json()["workflow_route"] == "scrutiny_evc"
    assert (
        create(client, inst, application_type="new_programme").json()["workflow_route"]
        == "evc_sac_shc"
    )


def test_preview_matches_the_route_stored_on_create(client, make_user):
    inst = make_user(UserRole.INSTITUTION)
    reviewer = make_user(UserRole.REVIEWER)
    for payload in [
        NEW_APP,
        {**NEW_APP, "application_type": "increase_in_intake"},
        {**NEW_APP, "declared": {**NEW_APP["declared"], "sanctioned_intake": 300}},
    ]:
        preview = client.post("/api/routing/preview", json=payload, headers=auth_headers(reviewer))
        assert preview.status_code == 200, preview.text
        created = create(client, inst, **payload).json()
        p = preview.json()
        assert p["route"] == created["workflow_route"]
        assert p["rule_code"] == created["routing"]["rule_code"]
        assert p["reason"] == created["routing"]["reason"]
        assert p["provisional"] and p["norm_note"]
        assert p["stages"][0] == "needs_review" and p["stages"][-1] == "ready_for_decision"


def test_preview_accepts_a_half_filled_form_and_rejects_unknown_types(client, make_user):
    inst = make_user(UserRole.INSTITUTION)
    h = auth_headers(inst)
    ok = client.post("/api/routing/preview", json={"application_type": "new_programme"}, headers=h)
    assert ok.status_code == 200 and ok.json()["route"] == "evc_sac_shc"
    bad = client.post("/api/routing/preview", json={"application_type": "nope"}, headers=h)
    assert bad.status_code == 422
    assert (
        client.post("/api/routing/preview", json={"application_type": "new_programme"}).status_code
        == 401
    )


def test_rules_listing_is_staff_only(client, make_user):
    inst, reviewer = make_user(UserRole.INSTITUTION), make_user(UserRole.REVIEWER)
    assert client.get("/api/routing/rules", headers=auth_headers(inst)).status_code == 403
    rows = client.get("/api/routing/rules", headers=auth_headers(reviewer)).json()
    assert {r["code"] for r in rows} >= {"ROUTE-EXT-001", "ROUTE-NEW-001"}
    assert all(r["provisional"] and r["norm_note"] for r in rows)
    ext2 = next(r for r in rows if r["code"] == "ROUTE-EXT-002")
    assert ext2["conditions"] == ["sanctioned_intake >= 300"]


def test_route_assignment_is_audited(client, make_user):
    inst = make_user(UserRole.INSTITUTION)
    app_id = create(client, inst).json()["id"]
    with SessionLocal() as db:
        event = db.scalar(
            select(WorkflowEvent).where(
                WorkflowEvent.application_id == app_id, WorkflowEvent.event_type == "route_assigned"
            )
        )
    assert event.payload["rule_code"] == "ROUTE-EXT-001"
    assert event.payload["route"] == "scrutiny_only"
    assert event.actor_id == inst.id


def test_admin_override_is_audited_and_reflected(client, make_user):
    inst, admin = make_user(UserRole.INSTITUTION), make_user(UserRole.ADMIN)
    app_id = create(client, inst).json()["id"]
    res = post(
        client,
        admin,
        f"applications/{app_id}/route",
        {"route": "scrutiny_evc", "reason": "Visit needed"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["workflow_route"] == "scrutiny_evc"
    assert body["routing"]["override_reason"] == "Visit needed"
    assert body["routing"]["overridden_by"] == str(admin.id)
    assert body["routing"]["rule_code"] == "ROUTE-EXT-001"  # the derivation stays visible
    events = get(client, admin, f"applications/{app_id}/workflow")["events"]
    overridden = next(e for e in events if e["event_type"] == "route_overridden")
    assert overridden["payload"]["previous_route"] == "scrutiny_only"
    assert overridden["payload"]["route"] == "scrutiny_evc"
    # Same route again, or a short reason, is refused.
    again = post(
        client,
        admin,
        f"applications/{app_id}/route",
        {"route": "scrutiny_evc", "reason": "Visit needed"},
    )
    assert again.status_code == 409
    short = override(client, admin, app_id, "evc_sac_shc", "no")
    assert short.status_code == 422


def test_only_admins_can_override(client, make_user):
    inst, reviewer = make_user(UserRole.INSTITUTION), make_user(UserRole.REVIEWER)
    app_id = create(client, inst).json()["id"]
    body = {"route": "scrutiny_evc", "reason": "Because I said so"}
    for user in (inst, reviewer):
        assert post(client, user, f"applications/{app_id}/route", body).status_code == 403
    assert get(client, inst, f"applications/{app_id}")["workflow_route"] == "scrutiny_only"


def test_override_blocked_once_the_case_leaves_scrutiny(client, make_user):
    inst, admin = make_user(UserRole.INSTITUTION), make_user(UserRole.ADMIN)
    reviewer = make_user(UserRole.REVIEWER)
    app_id = create(client, inst).json()["id"]
    for filename, doc_type, pdf in demo_documents(date.today()):
        upload(client, inst, app_id, pdf, doc_type=doc_type, filename=filename)
    post(client, inst, f"applications/{app_id}/submit")
    # In scrutiny (needs review): still allowed.
    ok = post(
        client,
        admin,
        f"applications/{app_id}/route",
        {"route": "scrutiny_evc", "reason": "Visit needed"},
    )
    assert ok.status_code == 200
    # Move past scrutiny by overriding every open finding, then advancing.
    for f in get(client, reviewer, f"applications/{app_id}/findings"):
        if f["status"] in {"fail", "needs_review", "unable_to_determine"}:
            body = {"outcome": "override", "comment": "Verified offline."}
            assert post(client, reviewer, f"findings/{f['id']}/review", body).status_code == 201
    stage = {"action": "advance", "reason": "Scrutiny cleared."}
    assert post(client, reviewer, f"applications/{app_id}/stage", stage).status_code == 202
    assert get(client, admin, f"applications/{app_id}")["status"] == "evc_review"
    late = post(
        client,
        admin,
        f"applications/{app_id}/route",
        {"route": "scrutiny_only", "reason": "Too late"},
    )
    assert late.status_code == 409


def test_pre_routing_application_has_null_routing(client, make_user):
    inst, admin = make_user(UserRole.INSTITUTION), make_user(UserRole.ADMIN)
    app_id = create(client, inst).json()["id"]
    with SessionLocal() as db:
        db.get(Application, app_id).routing = None
        db.commit()
    detail = get(client, inst, f"applications/{app_id}")
    assert detail["routing"] is None
    listed = get(client, inst, "applications")
    assert listed[0]["routing"] is None
    # An admin override still works and records a readable reason for the old derivation.
    res = post(
        client,
        admin,
        f"applications/{app_id}/route",
        {"route": "scrutiny_evc", "reason": "Visit needed"},
    )
    assert res.status_code == 200
    assert "before automatic routing" in res.json()["routing"]["reason"]


def test_institution_state_scopes_routing(client, make_user):
    inst = make_user(UserRole.INSTITUTION)
    with SessionLocal() as db:
        db.get(Institution, inst.institution_id).state = "Tamil Nadu"
        db.commit()
    # The state-scoped example entry is a draft, so it must not change the route.
    assert (
        create(client, inst, application_type="new_programme").json()["routing"]["rule_code"]
        == "ROUTE-NEW-001"
    )


def test_accreditation_reaches_the_route_through_preview_and_create(client, make_user):
    inst, reviewer = make_user(UserRole.INSTITUTION), make_user(UserRole.REVIEWER)
    for accredited, route in [(True, "scrutiny_only"), (False, "scrutiny_evc")]:
        payload = {
            **NEW_APP,
            "application_type": "increase_in_intake",
            "declared": {**NEW_APP["declared"], "accredited": accredited},
        }
        preview = client.post(
            "/api/routing/preview", json=payload, headers=auth_headers(reviewer)
        ).json()
        created = create(client, inst, **payload).json()
        assert preview["route"] == route == created["workflow_route"]
        assert created["declared"]["accredited"] is accredited


def test_create_stores_only_the_values_the_institution_gave(client, make_user):
    inst = make_user(UserRole.INSTITUTION)
    body = create(client, inst).json()
    with SessionLocal() as db:
        assert db.get(Application, uuid.UUID(body["id"])).declared == NEW_APP["declared"]


def test_unknown_application_type_is_rejected_on_create(client, make_user):
    inst = make_user(UserRole.INSTITUTION)
    assert create(client, inst, application_type="nope").status_code == 422
