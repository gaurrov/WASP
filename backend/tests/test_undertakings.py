"""Undertakings: conditions of an approval, the institution's evidence, and staff review.

An approved case stays approved whatever state its undertakings are in. Only the workflow's
decision moves an application's status, so none of these paths may.
"""

# ruff: noqa: F811  (fixtures are passed by name, as in the other test modules)
import json
import uuid
from datetime import UTC, timedelta

import pytest
from sqlalchemy import select

from app import undertakings
from app.db import SessionLocal
from app.models import Application, Notification, Undertaking, WorkflowEvent
from app.models.enums import UserRole
from tests.conftest import auth_headers, complete_milestones, recommend_and_decide, utc_today
from tests.fixtures import report_pdf
from tests.test_milestones import case_at
from tests.test_monitoring import alerts, scan
from tests.test_queues import advance, clear_scrutiny, create, submit
from tests.test_workflow import APPROVE, case, get, post  # noqa: F401  (case is a fixture)


def condition(**over) -> dict:
    return {
        "text": "Add the library titles noted by the committee",
        "category": "infrastructure",
        "within_days": 90,
        "evidence_doc_type": "other",
        "severity": "medium",
        **over,
    }


def approve(client, reviewer, authority, app_id, conditions: list[dict]):
    clear_scrutiny(client, reviewer, app_id)
    decision = {**APPROVE, "conditions": conditions}
    return recommend_and_decide(client, reviewer, authority, app_id, decision)


def rows(app_id) -> list[Undertaking]:
    with SessionLocal() as db:
        return list(
            db.scalars(
                select(Undertaking)
                .where(Undertaking.application_id == uuid.UUID(app_id))
                .order_by(Undertaking.position)
            )
        )


def events(app_id, event_type: str) -> list[dict]:
    with SessionLocal() as db:
        found = db.scalars(
            select(WorkflowEvent)
            .where(
                WorkflowEvent.application_id == uuid.UUID(app_id),
                WorkflowEvent.event_type == event_type,
            )
            .order_by(WorkflowEvent.seq)
        )
        return [e.payload for e in found]


def exports() -> list[dict]:
    """Report exports are audited on the global chain, not on a case's."""
    with SessionLocal() as db:
        found = db.scalars(
            select(WorkflowEvent).where(WorkflowEvent.event_type == "report_exported")
        )
        return [e.payload for e in found]


def stored_decision(app_id) -> dict:
    with SessionLocal() as db:
        return db.get(Application, uuid.UUID(app_id)).decision


def listed(client, user, app_id) -> list[dict]:
    return get(client, user, f"applications/{app_id}/undertakings")


def upload_evidence(client, institution, app_id, undertaking_id, **form):
    return client.post(
        f"/api/applications/{app_id}/documents",
        files={"file": ("library.pdf", report_pdf(), "application/pdf")},
        data={"undertaking_id": str(undertaking_id), **form},
        headers=auth_headers(institution),
    )


def review(client, user, app_id, undertaking_id, outcome: str, note: str = ""):
    body = {"outcome": outcome, "note": note}
    return post(client, user, f"applications/{app_id}/undertakings/{undertaking_id}/review", body)


def mine(user, kind: str) -> list[Notification]:
    with SessionLocal() as db:
        return list(
            db.scalars(
                select(Notification).where(
                    Notification.recipient_user_id == user.id, Notification.kind == kind
                )
            )
        )


@pytest.fixture
def admin(make_user):
    return make_user(UserRole.ADMIN)


# --- Creation -----------------------------------------------------------------------------


def test_approval_with_conditions_creates_undertakings_in_the_same_decision(
    client,
    case,
    authority,
):
    institution, reviewer, app_id = case
    due_on = utc_today() + timedelta(days=60)
    res = approve(
        client,
        reviewer,
        authority,
        app_id,
        [
            condition(),
            condition(
                text="Show the fire NOC for the new block",
                category="documents",
                within_days=None,
                due_on=due_on.isoformat(),
                evidence_doc_type="fire_noc",
                severity="high",
            ),
        ],
    )
    assert res.status_code == 202, res.text
    assert get(client, institution, f"applications/{app_id}")["status"] == "approved"

    found = rows(app_id)
    assert [u.position for u in found] == [0, 1]
    assert all(u.status.value == "open" for u in found)
    assert found[1].due_at.astimezone(UTC).date() == due_on + timedelta(days=1)
    assert stored_decision(app_id)["conditions"] == [str(u.id) for u in found]
    assert [e["undertaking_id"] for e in events(app_id, "undertaking_created")] == [
        str(u.id) for u in found
    ]
    assert events(app_id, "application_decided")[0]["conditions"] == 2


def test_a_failed_undertaking_write_leaves_the_decision_unmade(
    client,
    case,
    authority,
    monkeypatch,
):
    _, reviewer, app_id = case

    def fail(*args, **kwargs):
        raise RuntimeError("database went away")

    monkeypatch.setattr(undertakings, "create", fail)
    with pytest.raises(RuntimeError):
        approve(client, reviewer, authority, app_id, [condition()])

    with SessionLocal() as db:
        assert db.get(Application, uuid.UUID(app_id)).status.value == "ready_for_decision"
    assert rows(app_id) == []
    assert events(app_id, "application_decided") == []


@pytest.mark.parametrize(
    "decision, bad",
    [
        ("reject", condition()),  # conditions only attach to an approval
        ("approve", condition(due_on=utc_today().isoformat(), within_days=None)),  # not future
        (
            "approve",
            condition(due_on=(utc_today() - timedelta(days=1)).isoformat(), within_days=None),
        ),
        ("approve", condition(due_on=utc_today().isoformat())),  # both due fields
        ("approve", condition(within_days=None)),  # neither due field
        ("approve", condition(within_days=0)),  # out of range
        ("approve", condition(within_days=731)),
        ("approve", condition(category="weather")),
    ],
)
def test_bad_conditions_are_rejected_before_anything_changes(
    client,
    case,
    authority,
    decision,
    bad,
):
    _, reviewer, app_id = case
    clear_scrutiny(client, reviewer, app_id)
    rec = "approve" if decision == "approve" else "reject"
    recommend = post(
        client,
        reviewer,
        f"applications/{app_id}/recommendation",
        {"recommendation": rec, "reason": "Recommending this outcome."},
    )
    assert recommend.status_code == 202, recommend.text
    body = {"decision": decision, "reason": "Looks fine overall", "conditions": [bad]}
    res = post(client, authority, f"applications/{app_id}/decision", body)
    assert res.status_code == 422, res.text
    assert rows(app_id) == []
    assert get(client, reviewer, f"applications/{app_id}")["status"] == "ready_for_decision"


# --- Scoping ------------------------------------------------------------------------------


def test_other_institutions_and_applications_cannot_reach_an_undertaking(
    client,
    case,
    authority,
    make_user,
):
    institution, reviewer, app_id = case
    assert approve(client, reviewer, authority, app_id, [condition()]).status_code == 202
    [u] = rows(app_id)

    stranger = make_user(UserRole.INSTITUTION)
    path = f"/api/applications/{app_id}/undertakings"
    assert client.get(path, headers=auth_headers(stranger)).status_code == 404

    other_app = create(client, institution)  # the same institution, a different case
    res = upload_evidence(client, institution, other_app, u.id)
    assert res.status_code == 404, res.text


def test_evidence_is_accepted_once_while_the_undertaking_is_open(
    client,
    case,
    authority,
):
    institution, reviewer, app_id = case
    assert approve(client, reviewer, authority, app_id, [condition()]).status_code == 202
    [u] = rows(app_id)
    assert upload_evidence(client, institution, app_id, u.id).status_code == 201
    again = upload_evidence(client, institution, app_id, u.id)
    assert again.status_code == 409, again.text


# --- Lifecycle ----------------------------------------------------------------------------


def test_evidence_is_reviewed_and_the_case_stays_approved(
    client,
    case,
    authority,
    make_user,
):
    institution, reviewer, app_id = case
    assert approve(client, reviewer, authority, app_id, [condition()]).status_code == 202
    [u] = rows(app_id)

    # Evidence arrives: the undertaking is submitted and the upload uses its evidence type.
    res = upload_evidence(client, institution, app_id, u.id)
    assert res.status_code == 201, res.text
    assert res.json()["doc_type"] == "other"
    assert listed(client, institution, app_id)[0]["state"] == "submitted"

    # A reviewer sends it back with a note, then the institution resubmits and it is accepted.
    assert review(client, reviewer, app_id, u.id, "reject").status_code == 422
    sent_back = review(client, reviewer, app_id, u.id, "reject", "The list is unsigned.")
    assert sent_back.status_code == 200, sent_back.text
    assert listed(client, institution, app_id)[0]["state"] == "open"
    assert upload_evidence(client, institution, app_id, u.id).status_code == 201
    accepted = review(client, reviewer, app_id, u.id, "accept", "Matches the library list.")
    assert accepted.status_code == 200, accepted.text
    assert listed(client, institution, app_id)[0]["state"] == "accepted"

    assert get(client, reviewer, f"applications/{app_id}")["status"] == "approved"
    assert {e["undertaking_id"] for e in events(app_id, "undertaking_reviewed")} == {str(u.id)}
    assert len(events(app_id, "undertaking_evidence_submitted")) == 2
    assert len(mine(institution, "undertaking_reviewed")) >= 2  # each review tells the institution
    assert not [
        e for e in events(app_id, "application_decided") if e.get("to_status") == "rejected"
    ]


def test_waiving_is_for_the_competent_authority_only(client, case, authority, make_user):
    _, reviewer, app_id = case
    assert approve(client, reviewer, authority, app_id, [condition()]).status_code == 202
    [u] = rows(app_id)
    waive = {"outcome": "waive", "note": "The committee dropped this condition."}
    path = f"applications/{app_id}/undertakings/{u.id}/review"
    assert post(client, reviewer, path, waive).status_code == 403
    assert post(client, make_user(UserRole.ADMIN), path, waive).status_code == 403
    assert post(client, authority, path, {"outcome": "waive", "note": "No"}).status_code == 422
    assert post(client, authority, path, waive).status_code == 200
    assert listed(client, authority, app_id)[0]["state"] == "waived"
    assert get(client, reviewer, f"applications/{app_id}")["status"] == "approved"


def test_accept_needs_evidence_first(client, case, authority):
    _, reviewer, app_id = case
    assert approve(client, reviewer, authority, app_id, [condition()]).status_code == 202
    [u] = rows(app_id)
    assert review(client, reviewer, app_id, u.id, "accept").status_code == 409


# --- Monitoring ---------------------------------------------------------------------------


def test_due_and_overdue_undertakings_alert_and_escalate_without_changing_the_decision(
    client,
    case,
    authority,
    admin,
):
    institution, reviewer, app_id = case
    assert (
        approve(client, reviewer, authority, app_id, [condition(within_days=30)]).status_code == 202
    )

    scan(client, admin, days_from_now=20)  # inside the notice window
    due = [
        a for a in alerts(client, institution, status="all") if a["alert_type"] == "undertaking_due"
    ]
    assert len(due) == 1 and due[0]["severity"] == "medium"

    scan(client, admin, days_from_now=31)  # past the due date
    assert [
        a["severity"]
        for a in alerts(client, institution, status="all")
        if a["alert_type"] == "undertaking_due"
    ] == ["high"]
    overdue = [
        a
        for a in alerts(client, authority, status="all")
        if a["alert_type"] == "undertaking_overdue"
    ]
    assert len(overdue) == 1 and overdue[0]["severity"] == "high"

    scan(client, admin, days_from_now=39)  # overdue for longer than escalate_after_days
    escalated = [
        a
        for a in alerts(client, authority, status="all")
        if a["alert_type"] == "undertaking_overdue"
    ]
    assert escalated[0]["status"] == "escalated"
    assert get(client, reviewer, f"applications/{app_id}")["status"] == "approved"


def test_a_submitted_undertaking_is_a_reviewer_task_until_it_is_decided(
    client,
    case,
    authority,
    admin,
):
    institution, reviewer, app_id = case
    assert approve(client, reviewer, authority, app_id, [condition()]).status_code == 202
    [u] = rows(app_id)
    assert upload_evidence(client, institution, app_id, u.id).status_code == 201
    scan(client, admin)
    open_review = [
        a for a in alerts(client, reviewer, status="all") if a["alert_type"] == "undertaking_review"
    ]
    assert len(open_review) == 1 and open_review[0]["status"] == "active"

    assert (
        review(client, reviewer, app_id, u.id, "accept", "Matches the library list.").status_code
        == 200
    )
    scan(client, admin)
    resolved = [
        a for a in alerts(client, reviewer, status="all") if a["alert_type"] == "undertaking_review"
    ]
    assert resolved[0]["status"] == "resolved"


# --- Tasks --------------------------------------------------------------------------------


def test_the_institution_sees_its_next_condition_and_staff_see_the_review(
    client,
    case,
    authority,
):
    institution, reviewer, app_id = case
    assert approve(client, reviewer, authority, app_id, [condition()]).status_code == 202
    [u] = rows(app_id)
    next_step = json.dumps(get(client, institution, f"applications/{app_id}/next-action"))
    assert "Add the library titles noted by the committee" in next_step

    assert upload_evidence(client, institution, app_id, u.id).status_code == 201
    tasks = json.dumps(get(client, reviewer, "pending-tasks"))
    assert "Review evidence for 1 condition" in tasks


# --- Public verification ------------------------------------------------------------------


# --- Reports ------------------------------------------------------------------------------


def test_the_undertakings_export_is_neutralised_and_audited(
    client,
    case,
    authority,
    make_user,
):
    _, reviewer, app_id = case
    assert (
        approve(
            client, reviewer, authority, app_id, [condition(text="=1+1 library titles")]
        ).status_code
        == 202
    )

    res = client.get("/api/reports/undertakings.csv", headers=auth_headers(reviewer))
    assert res.status_code == 200, res.text
    assert "'=1+1 library titles" in res.content.decode("utf-8-sig")
    assert any(e["report"] == "undertakings" for e in exports())
    assert (
        client.get(
            "/api/reports/undertakings.csv", headers=auth_headers(make_user(UserRole.INSTITUTION))
        ).status_code
        == 403
    )


def test_public_verification_says_approved_with_conditions_without_the_conditions(
    client, make_user, make_institution, authority
):
    inst = make_institution("Conditional Institute")
    institution = make_user(UserRole.INSTITUTION, institution=inst)
    app_id = create(client, institution)
    submit(client, institution, app_id)
    reviewer = make_user(UserRole.REVIEWER)
    assert approve(client, reviewer, authority, app_id, [condition()]).status_code == 202

    body = client.get(f"/api/public/institutions/{inst.aicte_id}").json()
    assert body["institution"]["approvals"][0]["with_conditions"] is True
    assert "Add the library titles" not in json.dumps(body)


# --- Prefill ------------------------------------------------------------------------------


@pytest.fixture
def committee(make_user):
    return {
        "inst": make_user(UserRole.INSTITUTION),
        "reviewer": make_user(UserRole.REVIEWER),
        "committee": make_user(UserRole.COMMITTEE_OFFICER),
        "admin": make_user(UserRole.ADMIN),
        "authority": make_user(UserRole.COMPETENT_AUTHORITY),
    }


def test_a_committee_that_supports_with_conditions_is_passed_to_the_authority(client, committee):
    app_id = case_at(client, committee)
    complete_milestones(client, committee["reviewer"], app_id, "supports_with_conditions")
    assert advance(client, committee["reviewer"], app_id).status_code == 202
    advice = get(client, committee["authority"], f"applications/{app_id}/workflow")[
        "recommendation"
    ]
    assert advice["value"] == "supports_with_conditions"
    assert advice["recommendation"] == "approve"
