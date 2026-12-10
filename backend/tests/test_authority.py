"""The competent authority decides; reviewers recommend; a rejection can be appealed."""

import uuid
from datetime import UTC, datetime, timedelta

from app import synthetic
from app.db import SessionLocal
from app.models import Application
from app.models.enums import UserRole
from app.workflow.runner import advance as resume_case
from tests.conftest import complete_milestones, recommend_and_decide
from tests.test_applications import upload
from tests.test_milestones import case_at, world  # noqa: F401  (the fixture)
from tests.test_queues import advance
from tests.test_workflow import case, get, post  # noqa: F401  (the fixture)

REJECT = {"decision": "reject", "reason": "Faculty strength is below the norm."}
REC_REJECT = {"recommendation": "reject", "reason": "Faculty strength is below the norm."}
GROUNDS = "The faculty list was corrected after the visit and is attached."


def recommend(client, reviewer, app_id, body=REC_REJECT):
    return post(client, reviewer, f"applications/{app_id}/recommendation", body)


def rejected(client, reviewer, authority, app_id):
    assert recommend_and_decide(client, reviewer, authority, app_id, REJECT).status_code == 202
    assert get(client, reviewer, f"applications/{app_id}")["status"] == "rejected"


def test_only_the_authority_decides(client, case, authority, make_user):  # noqa: F811
    _, reviewer, app_id = case
    assert recommend(client, reviewer, app_id).status_code == 202
    assert get(client, reviewer, f"applications/{app_id}")["status"] == "ready_for_decision"

    admin = make_user(role=UserRole.ADMIN)
    for user in (reviewer, admin):
        assert post(client, user, f"applications/{app_id}/decision", REJECT).status_code == 403
    assert recommend(client, authority, app_id).status_code == 403
    # At the decision stage a reviewer can't move the case, clarify it, or touch its findings.
    stage = {"action": "advance", "reason": "Trying to skip the decision."}
    assert post(client, reviewer, f"applications/{app_id}/stage", stage).status_code == 403
    finding = get(client, reviewer, f"applications/{app_id}/findings")[0]
    ask = {"message": "Please send the papers.", "finding_ids": [finding["id"]]}
    assert post(client, reviewer, f"applications/{app_id}/clarification", ask).status_code == 409
    confirm = {"outcome": "confirm"}
    assert post(client, reviewer, f"findings/{finding['id']}/review", confirm).status_code == 409


def test_a_decision_that_departs_from_the_recommendation_needs_reasons(
    client,
    case,  # noqa: F811
    authority,
):
    institution, reviewer, app_id = case
    assert recommend(client, reviewer, app_id).status_code == 202
    approve = {"decision": "approve", "reason": ""}
    assert post(client, authority, f"applications/{app_id}/decision", approve).status_code == 422

    # A rejection always carries the authority's own grounds, even when it follows the advice:
    # the institution needs them to comply or appeal. The internal advice is never shown.
    res = post(client, authority, f"applications/{app_id}/decision", {"decision": "reject"})
    assert res.status_code == 422
    own = "The faculty list does not cover the declared intake."
    res = post(
        client, authority, f"applications/{app_id}/decision", {"decision": "reject", "reason": own}
    )
    assert res.status_code == 202
    decision = get(client, institution, f"applications/{app_id}/workflow")["decision"]
    assert decision["reason"] == own
    assert REC_REJECT["reason"] not in decision["reason"]
    (n,) = [
        x for x in get(client, institution, "notifications") if x["kind"] == "application_decided"
    ]
    assert own in n["body"] and REC_REJECT["reason"] not in n["body"]


def test_appeal_access(client, case, authority, make_user):  # noqa: F811
    institution, reviewer, app_id = case
    grounds = {"grounds": GROUNDS}
    # Only a rejected case can be appealed.
    assert post(client, institution, f"applications/{app_id}/appeal", grounds).status_code == 409

    rejected(client, reviewer, authority, app_id)
    other = make_user(UserRole.INSTITUTION)
    assert post(client, other, f"applications/{app_id}/appeal", grounds).status_code == 404
    assert post(client, institution, f"applications/{app_id}/appeal", grounds).status_code == 202
    assert get(client, reviewer, f"applications/{app_id}")["status"] == "appeal_filed"


def test_a_closed_window_or_a_legacy_rejection_cannot_be_appealed(
    client,
    case,  # noqa: F811
    authority,
):
    institution, reviewer, app_id = case
    rejected(client, reviewer, authority, app_id)
    grounds = {"grounds": GROUNDS}
    with SessionLocal() as db:
        row = db.get(Application, uuid.UUID(app_id))
        past = datetime.now(UTC) - timedelta(days=1)
        row.decision = {**row.decision, "appeal_until": past.isoformat()}
        db.commit()
    res = post(client, institution, f"applications/{app_id}/appeal", grounds)
    assert res.status_code == 409 and "window closed" in res.json()["detail"]

    with SessionLocal() as db:
        row = db.get(Application, uuid.UUID(app_id))
        row.decision = {k: v for k, v in row.decision.items() if k != "appeal_until"}
        db.commit()
    assert post(client, institution, f"applications/{app_id}/appeal", grounds).status_code == 409


def test_overturned_appeal_approves_the_case(client, case, authority):  # noqa: F811
    institution, reviewer, app_id = case
    rejected(client, reviewer, authority, app_id)
    grounds = {"grounds": GROUNDS}
    assert post(client, institution, f"applications/{app_id}/appeal", grounds).status_code == 202

    # The decision waits for a hearing date, and the hearing must be held before deciding.
    overturn = {"outcome": "overturn", "reason": "The faculty list was verified at the hearing."}
    assert (
        post(client, authority, f"applications/{app_id}/appeal/decision", overturn).status_code
        == 409
    )
    today = datetime.now(UTC).date()
    assert (
        post(
            client,
            reviewer,
            f"applications/{app_id}/appeal/hearing",
            {"hearing_on": today.isoformat()},
        ).status_code
        == 403
    )
    later = {"hearing_on": (today + timedelta(days=3)).isoformat()}
    res = post(client, authority, f"applications/{app_id}/appeal/hearing", later)
    assert res.status_code == 422  # a hearing cannot be set in the future
    assert (
        post(client, authority, f"applications/{app_id}/appeal/decision", overturn).status_code
        == 409
    )

    hearing = {"hearing_on": today.isoformat()}
    assert (
        post(client, authority, f"applications/{app_id}/appeal/hearing", hearing).status_code == 200
    )
    assert (
        post(client, authority, f"applications/{app_id}/appeal/decision", overturn).status_code
        == 202
    )

    detail = get(client, institution, f"applications/{app_id}")
    assert detail["status"] == "approved"
    wf = get(client, institution, f"applications/{app_id}/workflow")
    assert wf["appeal"]["outcome"] == "overturn" and wf["decision"]["on_appeal"] is True
    # Staff advice never reaches the institution.
    assert wf["recommendation"] is None
    assert "recommendation_made" not in {e["event_type"] for e in wf["events"]}


def test_upheld_appeal_closes_the_case(client, case, authority):  # noqa: F811
    institution, reviewer, app_id = case
    rejected(client, reviewer, authority, app_id)
    grounds = {"grounds": GROUNDS}
    assert post(client, institution, f"applications/{app_id}/appeal", grounds).status_code == 202
    today = {"hearing_on": datetime.now(UTC).date().isoformat()}
    assert (
        post(client, authority, f"applications/{app_id}/appeal/hearing", today).status_code == 200
    )
    uphold = {"outcome": "uphold", "reason": "The original deficiencies still stand."}
    assert (
        post(client, authority, f"applications/{app_id}/appeal/decision", uphold).status_code == 202
    )
    assert get(client, institution, f"applications/{app_id}")["status"] == "closed"
    assert get(client, authority, f"applications/{app_id}")["status"] == "closed"


def test_a_legacy_ready_case_still_assigned_to_a_reviewer_can_be_decided(
    client,
    case,  # noqa: F811
    authority,
):
    """Legacy thread at the decision stage with no recommendation, still held by a reviewer."""
    institution, reviewer, app_id = case
    assert recommend(client, reviewer, app_id).status_code == 202
    with SessionLocal() as db:
        row = db.get(Application, uuid.UUID(app_id))
        row.recommendation = None
        row.assigned_to_id = reviewer.id
        db.commit()
    # No advice to follow, so a reason is required.
    assert (
        post(
            client, authority, f"applications/{app_id}/decision", {"decision": "reject"}
        ).status_code
        == 422
    )
    res = post(
        client,
        authority,
        f"applications/{app_id}/decision",
        {"decision": "reject", "reason": "Faculty strength is below the norm."},
    )
    assert res.status_code == 202
    assert get(client, institution, f"applications/{app_id}")["status"] == "rejected"


def test_a_committee_does_not_support_blocks_an_unreasoned_approval(client, world, authority):  # noqa: F811
    app_id = case_at(client, world)
    complete_milestones(client, world["committee"], app_id, recommendation="does_not_support")
    assert advance(client, world["committee"], app_id).status_code == 202
    with SessionLocal() as db:
        advice = db.get(Application, uuid.UUID(app_id)).recommendation
    assert advice["recommendation"] == "reject" and advice["source"] == "committee"
    approve = {"decision": "approve", "reason": ""}
    assert post(client, authority, f"applications/{app_id}/decision", approve).status_code == 422


def test_appeal_uploads_are_accepted_without_re_evaluation(client, case, authority):  # noqa: F811
    institution, reviewer, app_id = case
    rejected(client, reviewer, authority, app_id)
    assert (
        post(client, institution, f"applications/{app_id}/appeal", {"grounds": GROUNDS}).status_code
        == 202
    )
    appeal_before = get(client, authority, f"applications/{app_id}/workflow")["appeal"]
    evaluated = lambda: [  # noqa: E731
        e
        for e in get(client, authority, f"applications/{app_id}/workflow")["events"]
        if e["event_type"] == "application_evaluated"
    ]
    count = len(evaluated())
    pdf, _ = synthetic.building_certificate()
    res = upload(
        client, institution, app_id, pdf, doc_type="building_certificate", filename="new.pdf"
    )
    assert res.status_code == 201
    detail = get(client, authority, f"applications/{app_id}")
    assert detail["status"] == "appeal_filed"
    assert len(evaluated()) == count
    wf = get(client, authority, f"applications/{app_id}/workflow")
    assert wf["appeal"] == appeal_before


def test_stray_events_during_an_appeal_change_nothing(client, case, authority):  # noqa: F811
    institution, reviewer, app_id = case
    rejected(client, reviewer, authority, app_id)
    # Waiting for an appeal: stray events loop without touching the decision.
    for event in ({"type": "noop"}, {"type": "documents_changed"}):
        resume_case(app_id, event)
    assert get(client, institution, f"applications/{app_id}")["status"] == "rejected"

    assert (
        post(client, institution, f"applications/{app_id}/appeal", {"grounds": GROUNDS}).status_code
        == 202
    )
    # Waiting for the decision: strays and a repeated appeal change nothing either.
    for event in (
        {"type": "noop"},
        {"type": "documents_changed"},
        {"type": "appeal_filed", "grounds": GROUNDS, "actor_id": str(institution.id)},
    ):
        resume_case(app_id, event)
    today = {"hearing_on": datetime.now(UTC).date().isoformat()}
    assert (
        post(client, authority, f"applications/{app_id}/appeal/hearing", today).status_code == 200
    )
    for event in ({"type": "noop"}, {"type": "documents_changed"}):
        resume_case(app_id, event)
    uphold = {"outcome": "uphold", "reason": "The original deficiencies still stand."}
    assert (
        post(client, authority, f"applications/{app_id}/appeal/decision", uphold).status_code == 202
    )
    types = [
        e["event_type"] for e in get(client, authority, f"applications/{app_id}/workflow")["events"]
    ]
    assert types.count("appeal_filed") == 1 and types.count("appeal_decided") == 1
    assert get(client, institution, f"applications/{app_id}")["status"] == "closed"


def test_schedule_hearing_rejects_a_future_date_with_422(client, case, authority):  # noqa: F811
    institution, reviewer, app_id = case
    rejected(client, reviewer, authority, app_id)
    assert (
        post(client, institution, f"applications/{app_id}/appeal", {"grounds": GROUNDS}).status_code
        == 202
    )
    future = (datetime.now(UTC).date() + timedelta(days=1)).isoformat()
    res = post(client, authority, f"applications/{app_id}/appeal/hearing", {"hearing_on": future})
    assert res.status_code == 422
