"""Role-specific queues, ownership, assignment and committee-officer visibility."""

import threading

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Application, User, WorkflowEvent
from app.models.enums import ApplicationStatus, UserRole
from app.queues import OwnerRole, owner_of, stage_owner
from tests.conftest import auth_headers, complete_milestones
from tests.test_applications import NEW_APP
from tests.test_workflow import get, post


def create(client, inst, **over):
    res = client.post("/api/applications", json={**NEW_APP, **over}, headers=auth_headers(inst))
    assert res.status_code == 201, res.text
    return res.json()["id"]


def submit(client, inst, app_id):
    assert post(client, inst, f"applications/{app_id}/submit").status_code == 200


def clear_scrutiny(client, reviewer, app_id):
    for f in get(client, reviewer, f"applications/{app_id}/findings"):
        if f["status"] in {"fail", "needs_review", "unable_to_determine"}:
            body = {"outcome": "override", "comment": "Verified offline."}
            assert post(client, reviewer, f"findings/{f['id']}/review", body).status_code == 201


def advance(client, user, app_id, reason="Moving the case along."):
    return post(
        client, user, f"applications/{app_id}/stage", {"action": "advance", "reason": reason}
    )


def hit(client, user, path, method="get"):
    """A raw response, for asserting on status codes."""
    return getattr(client, method)(f"/api/{path}", headers=auth_headers(user))


def claim(client, user, app_id):
    return post(client, user, f"applications/{app_id}/claim")


def assign(client, who, app_id, user, **extra):
    return post(client, who, f"applications/{app_id}/assign", {"user_id": str(user.id), **extra})


def event_rows(app_id, event_type):
    with SessionLocal() as db:
        return db.scalars(
            select(WorkflowEvent)
            .where(WorkflowEvent.application_id == app_id, WorkflowEvent.event_type == event_type)
            .order_by(WorkflowEvent.created_at)
        ).all()


def event_types(client, user, app_id):
    return {e["event_type"] for e in get(client, user, f"applications/{app_id}/workflow")["events"]}


def status_of(client, user, app_id):
    return get(client, user, f"applications/{app_id}")["status"]


@pytest.fixture
def world(client, make_user, make_institution):
    """One institution with a draft, a case in scrutiny and a case at EVC, plus every role."""
    inst = make_user(UserRole.INSTITUTION)
    other = make_user(UserRole.INSTITUTION)
    users = {
        "inst": inst,
        "other": other,
        "reviewer": make_user(UserRole.REVIEWER),
        "reviewer2": make_user(UserRole.REVIEWER),
        "committee": make_user(UserRole.COMMITTEE_OFFICER),
        "admin": make_user(UserRole.ADMIN),
        "authority": make_user(UserRole.COMPETENT_AUTHORITY),
    }
    draft = create(client, inst)
    scrutiny = create(client, inst)
    submit(client, inst, scrutiny)
    evc = create(client, inst)
    admin_override = {"route": "scrutiny_evc", "reason": "A visit is needed here."}
    assert (
        post(client, users["admin"], f"applications/{evc}/route", admin_override).status_code == 200
    )
    submit(client, inst, evc)
    clear_scrutiny(client, users["reviewer"], evc)
    assert advance(client, users["reviewer"], evc).status_code == 202
    assert status_of(client, users["admin"], evc) == "evc_review"
    return {**users, "draft": draft, "scrutiny": scrutiny, "evc": evc}


# --- Ownership ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "owner"),
    [
        ("draft", OwnerRole.INSTITUTION),
        ("clarification_requested", OwnerRole.INSTITUTION),
        ("submitted", OwnerRole.SYSTEM),
        ("processing", OwnerRole.SYSTEM),
        ("needs_review", OwnerRole.REVIEWER),
        ("ready_for_decision", OwnerRole.COMPETENT_AUTHORITY),
        ("appeal_filed", OwnerRole.COMPETENT_AUTHORITY),
        ("evc_review", OwnerRole.COMMITTEE_OFFICER),
        ("sac_shc_review", OwnerRole.COMMITTEE_OFFICER),
        ("approved", OwnerRole.NONE),
        ("rejected", OwnerRole.NONE),
        ("closed", OwnerRole.NONE),
    ],
)
def test_stage_ownership_covers_every_status(status, owner):
    assert stage_owner(ApplicationStatus(status)) == owner
    assert set(ApplicationStatus) == {
        ApplicationStatus(s)
        for s in [
            "draft",
            "submitted",
            "processing",
            "needs_review",
            "evc_review",
            "sac_shc_review",
            "clarification_requested",
            "ready_for_decision",
            "approved",
            "rejected",
            "appeal_filed",
            "closed",
        ]
    }


def test_summary_shows_the_owner_role(client, world):
    assert get(client, world["reviewer"], f"applications/{world['scrutiny']}")["owner"] == {
        "role": "reviewer",
        "user_id": None,
        "name": None,
    }
    assert get(client, world["admin"], f"applications/{world['evc']}")["owner"]["role"] == (
        "committee_officer"
    )


# --- Committee officer visibility and permissions -----------------------------------------


def test_committee_officer_sees_only_committee_stage_cases(client, world):
    c = world["committee"]
    assert status_of(client, c, world["evc"]) == "evc_review"
    for key in ("draft", "scrutiny"):
        assert hit(client, c, f"applications/{world[key]}").status_code == 404
    assert {a["id"] for a in get(client, c, "applications")} == {world["evc"]}
    # Everything hanging off an invisible case is 404 too.
    for path in ("findings", "workflow"):
        assert hit(client, c, f"applications/{world['scrutiny']}/{path}").status_code == 404


def test_committee_officer_cannot_review_clarify_decide_or_evaluate(client, world):
    c, evc = world["committee"], world["evc"]
    findings = get(client, c, f"applications/{evc}/findings")  # read-only access is fine
    assert findings
    review = {"outcome": "confirm", "comment": None}
    assert post(client, c, f"findings/{findings[0]['id']}/review", review).status_code == 403
    ask = {"message": "Please fix this.", "finding_ids": [findings[0]["id"]]}
    assert post(client, c, f"applications/{evc}/clarification", ask).status_code == 403
    for decision in ("approve", "reject"):
        body = {"decision": decision, "reason": "Committee wants this."}
        assert post(client, c, f"applications/{evc}/decision", body).status_code == 403
    assert post(client, c, f"applications/{evc}/evaluate").status_code == 403
    route = {"route": "scrutiny_only", "reason": "Not allowed to."}
    assert post(client, c, f"applications/{evc}/route", route).status_code == 403
    assert status_of(client, world["admin"], evc) == "evc_review"


def test_committee_officer_cannot_reach_staff_only_endpoints(client, world):
    c = world["committee"]
    for path in ("rules", "regulatory/sources", "routing/rules", "users"):
        assert hit(client, c, path).status_code == 403, path
    assert hit(client, c, f"applications/{world['evc']}/ai-brief").status_code == 403


def test_committee_officer_advances_only_from_a_committee_stage(client, world):
    c, evc = world["committee"], world["evc"]
    # The scrutiny case is invisible, so this is a 404, never a way to leave scrutiny.
    assert advance(client, c, world["scrutiny"]).status_code == 404
    assert status_of(client, world["admin"], world["scrutiny"]) == "needs_review"
    assert advance(client, c, evc).status_code == 409  # the visit hasn't been recorded yet
    complete_milestones(client, c, evc)
    assert advance(client, c, evc).status_code == 202
    assert status_of(client, world["admin"], evc) == "ready_for_decision"
    # They handled it, so they can still read it, but it is no longer theirs to move.
    assert status_of(client, c, evc) == "ready_for_decision"
    assert advance(client, c, evc).status_code == 403
    approve = {"decision": "approve", "reason": "Fine by me."}
    assert post(client, c, f"applications/{evc}/decision", approve).status_code == 403


def test_committee_officer_sees_cases_assigned_to_them_outside_a_committee_stage(client, world):
    scrutiny = world["scrutiny"]
    with SessionLocal() as db:
        db.get(Application, scrutiny).assigned_to_id = world["committee"].id
        db.commit()
    assert status_of(client, world["committee"], scrutiny) == "needs_review"


def test_reviewers_never_see_drafts_and_institutions_stay_isolated(client, world):
    for who in ("reviewer", "reviewer2"):
        assert hit(client, world[who], f"applications/{world['draft']}").status_code == 404
        queue = get(client, world[who], "queues")
        assert world["draft"] not in {i["id"] for g in queue["groups"] for i in g["items"]}
    other = world["other"]
    for key in ("draft", "scrutiny", "evc"):
        assert hit(client, other, f"applications/{world[key]}").status_code == 404
        for action in ("claim", "unassign"):
            res = hit(client, other, f"applications/{world[key]}/{action}", "post")
            assert res.status_code == 403
    assert all(not g["items"] for g in get(client, other, "queues")["groups"])


# --- Queues per role ----------------------------------------------------------------------


def ids(queue, key):
    return {i["id"] for g in queue["groups"] if g["key"] == key for i in g["items"]}


def find(queue, app_id):
    return next(i for g in queue["groups"] for i in g["items"] if i["id"] == app_id)


def test_queues_differ_by_role_from_the_same_data(client, world):
    reviewer = get(client, world["reviewer"], "queues")
    assert reviewer["view"] == "staff"
    keys = ["assigned_to_me", "unassigned", "with_others", "with_institution", "decided"]
    assert [g["key"] for g in reviewer["groups"]] == keys
    assert ids(reviewer, "unassigned") == {world["scrutiny"]}
    assert ids(reviewer, "with_others") == {world["evc"]}  # the committee's case
    assert ids(reviewer, "assigned_to_me") == set()

    committee = get(client, world["committee"], "queues")
    assert ids(committee, "unassigned") == {world["evc"]}
    assert all(not g["items"] for g in committee["groups"] if g["key"] != "unassigned")

    institution = get(client, world["inst"], "queues")
    assert institution["view"] == "institution"
    assert [g["key"] for g in institution["groups"]] == ["with_you", "with_aicte", "decided"]
    assert ids(institution, "with_you") == {world["draft"]}
    assert ids(institution, "with_aicte") == {world["scrutiny"], world["evc"]}
    assert find(institution, world["scrutiny"])["due_at"] is None  # SLAs are internal

    admin = get(client, world["admin"], "queues")
    assert ids(admin, "unassigned") == {world["scrutiny"], world["evc"]}


def test_queue_items_carry_due_and_waiting_times(client, world):
    item = find(get(client, world["reviewer"], "queues"), world["scrutiny"])
    assert item["waiting_since"] and item["due_at"] and item["due_at"] > item["waiting_since"]
    assert item["routing"]["rule_code"] and item["owner"]["role"] == "reviewer"


def test_institution_never_sees_who_holds_the_case(client, world):
    reviewer, scrutiny = world["reviewer"], world["scrutiny"]
    assert claim(client, reviewer, scrutiny).status_code == 200
    detail = get(client, world["inst"], f"applications/{scrutiny}")
    assert detail["owner"] == {"role": "reviewer", "user_id": None, "name": None}
    item = find(get(client, world["inst"], "queues"), scrutiny)
    assert item["owner"]["name"] is None and item["owner"]["user_id"] is None
    assert "case_claimed" not in event_types(client, world["inst"], scrutiny)
    assert "case_claimed" in event_types(client, reviewer, scrutiny)


# --- Claim, assign, unassign --------------------------------------------------------------


def test_claim_moves_the_case_into_my_queue_and_is_audited(client, world):
    reviewer, scrutiny = world["reviewer"], world["scrutiny"]
    res = claim(client, reviewer, scrutiny)
    assert res.status_code == 200
    assert res.json()["owner"]["user_id"] == str(reviewer.id)
    mine = get(client, reviewer, "queues")
    assert ids(mine, "assigned_to_me") == {scrutiny} and scrutiny not in ids(mine, "unassigned")
    assert scrutiny in ids(get(client, world["reviewer2"], "queues"), "with_others")
    (event,) = event_rows(scrutiny, "case_claimed")
    assert event.actor_id == reviewer.id and event.payload["assignee_id"] == str(reviewer.id)


def test_second_claim_is_a_409(client, world):
    scrutiny = world["scrutiny"]
    assert claim(client, world["reviewer"], scrutiny).status_code == 200
    again = claim(client, world["reviewer2"], scrutiny)
    assert again.status_code == 409 and "already" in again.json()["detail"]
    assert claim(client, world["reviewer"], scrutiny).status_code == 409


def test_simultaneous_claims_have_exactly_one_winner(client, world):
    scrutiny = world["scrutiny"]
    barrier = threading.Barrier(2)
    results: list[int] = []

    def attempt(user):
        barrier.wait()
        results.append(claim(client, user, scrutiny).status_code)

    threads = [
        threading.Thread(target=attempt, args=(world[k],)) for k in ("reviewer", "reviewer2")
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [200, 409]
    assert len(event_rows(scrutiny, "case_claimed")) == 1


def test_claim_requires_the_owning_role_and_a_visible_case(client, world):
    scrutiny, evc = world["scrutiny"], world["evc"]
    # A committee officer can't see (so can't claim) a scrutiny case: 404, not 403.
    assert claim(client, world["committee"], scrutiny).status_code == 404
    # A reviewer sees the committee's case but it isn't theirs to claim.
    assert claim(client, world["reviewer"], evc).status_code == 403
    assert claim(client, world["inst"], scrutiny).status_code == 403
    # The committee officer can claim their own queue; an admin can claim anything staff-owned.
    assert claim(client, world["committee"], evc).status_code == 200
    assert claim(client, world["admin"], scrutiny).status_code == 200


def test_cases_outside_a_staff_queue_cannot_be_claimed(client, world):
    # Reviewers can't see drafts at all; an admin can, but a draft is the institution's.
    assert claim(client, world["admin"], world["draft"]).status_code == 409


def test_assign_checks_the_assignee_holds_the_stage_role(client, world):
    scrutiny, evc, reviewer = world["scrutiny"], world["evc"], world["reviewer"]
    ok = assign(client, reviewer, scrutiny, world["reviewer2"], note="Please take this one")
    assert ok.status_code == 200 and ok.json()["owner"]["user_id"] == str(world["reviewer2"].id)
    assert assign(client, reviewer, scrutiny, world["committee"]).status_code == 422
    assert assign(client, reviewer, evc, world["reviewer2"]).status_code == 422
    assert assign(client, reviewer, evc, world["committee"]).status_code == 200
    assert assign(client, reviewer, scrutiny, world["inst"]).status_code == 422
    assert assign(client, reviewer, scrutiny, world["admin"]).status_code == 200  # admins fit any
    ghost = {"user_id": "00000000-0000-0000-0000-000000000000"}
    assert post(client, reviewer, f"applications/{scrutiny}/assign", ghost).status_code == 422
    # Only reviewers and admins assign.
    for who in (world["committee"], world["inst"]):
        assert assign(client, who, evc, world["committee"]).status_code == 403
    first = event_rows(scrutiny, "case_assigned")[0]
    assert first.payload["note"] == "Please take this one" and first.actor_id == reviewer.id


def test_assign_rejects_an_inactive_assignee(client, make_user, world):
    gone = make_user(UserRole.REVIEWER, is_active=False)
    res = assign(client, world["reviewer"], world["scrutiny"], gone)
    assert res.status_code == 422


def test_clarification_hands_the_case_to_the_institution_and_drops_the_assignment(client, world):
    reviewer, scrutiny = world["reviewer"], world["scrutiny"]
    assert claim(client, reviewer, scrutiny).status_code == 200
    first = get(client, reviewer, f"applications/{scrutiny}/findings")[0]
    ask = {"message": "Please upload the missing papers.", "finding_ids": [first["id"]]}
    assert post(client, reviewer, f"applications/{scrutiny}/clarification", ask).status_code == 202
    detail = get(client, reviewer, f"applications/{scrutiny}")
    assert detail["status"] == "clarification_requested"
    assert detail["owner"] == {"role": "institution", "user_id": None, "name": None}
    assert assign(client, reviewer, scrutiny, world["reviewer2"]).status_code == 409
    assert event_rows(scrutiny, "assignment_cleared")


def test_unassign_rules(client, world):
    scrutiny, evc = world["scrutiny"], world["evc"]
    assert post(client, world["reviewer"], f"applications/{scrutiny}/unassign").status_code == 409
    claim(client, world["reviewer"], scrutiny)
    # Reviewers can release a colleague's case.
    assert post(client, world["reviewer2"], f"applications/{scrutiny}/unassign").status_code == 200
    assert event_rows(scrutiny, "case_unassigned")
    # A committee officer may only release their own case.
    assign(client, world["admin"], evc, world["committee"])
    assert post(client, world["committee"], f"applications/{evc}/unassign").status_code == 200
    claim(client, world["admin"], evc)
    assert post(client, world["committee"], f"applications/{evc}/unassign").status_code == 403


# --- Assignment follows the case ----------------------------------------------------------


def test_assignment_is_cleared_when_the_case_changes_owner(client, world):
    reviewer, committee, admin = world["reviewer"], world["committee"], world["admin"]
    app_id = create(client, world["inst"])
    route = {"route": "scrutiny_evc", "reason": "Visit needed."}
    post(client, admin, f"applications/{app_id}/route", route)
    submit(client, world["inst"], app_id)
    claim(client, reviewer, app_id)
    # Re-checking keeps the reviewer's hold: scrutiny to scrutiny is the same owner.
    assert post(client, reviewer, f"applications/{app_id}/evaluate").status_code in (200, 202)
    assert get(client, reviewer, f"applications/{app_id}")["owner"]["user_id"] == str(reviewer.id)
    clear_scrutiny(client, reviewer, app_id)
    assert advance(client, reviewer, app_id).status_code == 202
    detail = get(client, reviewer, f"applications/{app_id}")
    assert detail["status"] == "evc_review"
    assert detail["owner"] == {"role": "committee_officer", "user_id": None, "name": None}
    # The committee officer claims, then the case goes forward to the final decision stage.
    assert claim(client, committee, app_id).status_code == 200
    complete_milestones(client, committee, app_id)
    assert advance(client, committee, app_id).status_code == 202
    detail = get(client, reviewer, f"applications/{app_id}")
    assert detail["status"] == "ready_for_decision" and detail["owner"]["user_id"] is None
    assert len(event_rows(app_id, "assignment_cleared")) == 2
    with SessionLocal() as db:
        assert db.get(Application, app_id).assigned_to_id is None
    # Reverting hands it back to the committee.
    back = {"action": "revert", "reason": "Back to the visit."}
    assert post(client, world["authority"], f"applications/{app_id}/stage", back).status_code == 202
    assert status_of(client, reviewer, app_id) == "evc_review"


def test_a_deactivated_or_reassigned_assignee_reads_as_unassigned(client, world):
    scrutiny, reviewer = world["scrutiny"], world["reviewer"]
    claim(client, reviewer, scrutiny)
    with SessionLocal() as db:
        db.get(User, reviewer.id).is_active = False
        db.commit()
    detail = get(client, world["admin"], f"applications/{scrutiny}")
    assert detail["owner"] == {"role": "reviewer", "user_id": None, "name": None}
    assert scrutiny in ids(get(client, world["reviewer2"], "queues"), "unassigned")
    assert claim(client, world["reviewer2"], scrutiny).status_code == 200
    # A role change that no longer fits the stage has the same effect.
    with SessionLocal() as db:
        db.get(User, world["reviewer2"].id).role = UserRole.COMMITTEE_OFFICER
        db.commit()
    assert get(client, world["admin"], f"applications/{scrutiny}")["owner"]["user_id"] is None
    with SessionLocal() as db:
        assert owner_of(db.get(Application, scrutiny)).user_id is None


# --- Pickers and alerts -------------------------------------------------------------------


def test_staff_picker_lists_staff_only(client, world):
    reviewer = world["reviewer"]
    everyone = get(client, reviewer, "users")
    assert {u["role"] for u in everyone} <= {
        "reviewer",
        "committee_officer",
        "admin",
        "competent_authority",
    }
    assert set(everyone[0]) == {"id", "full_name", "role"}
    only = get(client, reviewer, "users?role=committee_officer")
    assert [u["id"] for u in only] == [str(world["committee"].id)]
    assert hit(client, reviewer, "users?role=institution").status_code == 422
    assert hit(client, world["inst"], "users").status_code == 403
    assert client.get("/api/users").status_code == 401


def test_committee_officer_gets_scoped_analytics_and_no_review_alerts(client, world):
    analytics = get(client, world["committee"], "applications/analytics")
    assert analytics["total_submitted"] == 1 and analytics["by_stage"] == {"evc_review": 1}
    assert get(client, world["committee"], "alerts") == []
    assert get(client, world["committee"], "alerts/summary")["open"] == 0


# --- Assignment is ownership --------------------------------------------------------------


def first_open_finding(client, user, app_id):
    findings = get(client, user, f"applications/{app_id}/findings")
    return next(
        f for f in findings if f["status"] in {"fail", "needs_review", "unable_to_determine"}
    )


def test_a_held_case_can_only_be_worked_by_its_holder_or_an_admin(client, world):
    scrutiny, reviewer, reviewer2 = world["scrutiny"], world["reviewer"], world["reviewer2"]
    assert assign(client, reviewer, scrutiny, reviewer2).status_code == 200
    finding = first_open_finding(client, reviewer, scrutiny)
    review = {"outcome": "confirm", "comment": None}
    ask = {"message": "Please send the papers.", "finding_ids": [finding["id"]]}

    # The non-holder is told who holds it, for every stage-owner action.
    blocked = [
        post(client, reviewer, f"findings/{finding['id']}/review", review),
        post(client, reviewer, f"applications/{scrutiny}/clarification", ask),
        advance(client, reviewer, scrutiny),
        post(
            client,
            reviewer,
            f"applications/{scrutiny}/recommendation",
            {"recommendation": "approve", "reason": "Everything is fine."},
        ),
        post(client, reviewer, f"applications/{scrutiny}/evaluate"),
    ]
    assert [r.status_code for r in blocked] == [409] * 5
    assert all(world_name in r.json()["detail"] for r in blocked for world_name in ("holds",))
    assert get(client, reviewer, f"applications/{scrutiny}/findings")  # reading is still fine
    assert status_of(client, reviewer, scrutiny) == "needs_review"

    # The holder and an admin can act.
    assert post(client, reviewer2, f"findings/{finding['id']}/review", review).status_code == 201
    assert (
        post(client, world["admin"], f"findings/{finding['id']}/review", review).status_code == 200
    )
    # Releasing the case (any reviewer can) hands the work back to the pool.
    assert post(client, reviewer, f"applications/{scrutiny}/unassign").status_code == 200
    again = {"outcome": "override", "comment": "Verified offline."}
    assert post(client, reviewer, f"findings/{finding['id']}/review", again).status_code == 201


def test_an_unassigned_case_can_be_worked_by_any_reviewer(client, world):
    scrutiny, finding = world["scrutiny"], None
    finding = first_open_finding(client, world["reviewer"], scrutiny)
    review = {"outcome": "override", "comment": "Verified offline."}
    assert (
        post(client, world["reviewer2"], f"findings/{finding['id']}/review", review).status_code
        == 201
    )


def test_a_committee_case_held_by_the_officer_is_not_the_reviewers_to_advance(client, world):
    evc = world["evc"]
    assert claim(client, world["committee"], evc).status_code == 200
    res = advance(client, world["reviewer"], evc)
    assert res.status_code == 409 and "holds this case" in res.json()["detail"]
    back = {"action": "revert", "reason": "Not mine to revert."}
    assert post(client, world["reviewer"], f"applications/{evc}/stage", back).status_code == 409
    assert post(client, world["admin"], f"applications/{evc}/stage", back).status_code == 202


def test_repeating_the_same_review_records_and_audits_it_once(client, world):
    scrutiny, reviewer = world["scrutiny"], world["reviewer"]
    finding = first_open_finding(client, reviewer, scrutiny)
    review = {"outcome": "confirm", "comment": None}
    assert post(client, reviewer, f"findings/{finding['id']}/review", review).status_code == 201
    assert post(client, reviewer, f"findings/{finding['id']}/review", review).status_code == 200
    reviewed = [
        e
        for e in event_rows(scrutiny, "finding_reviewed")
        if e.payload["finding_id"] == finding["id"]
    ]
    assert len(reviewed) == 1
    changed = {"outcome": "override", "comment": "Checked the original certificate."}
    assert post(client, reviewer, f"findings/{finding['id']}/review", changed).status_code == 201


# --- The summary says who holds the case --------------------------------------------------


def test_summary_carries_assigned_to_for_staff_only(client, world):
    scrutiny, reviewer = world["scrutiny"], world["reviewer"]
    assert get(client, reviewer, f"applications/{scrutiny}")["assigned_to"] is None
    assert claim(client, reviewer, scrutiny).status_code == 200
    expected = {"user_id": str(reviewer.id), "name": "Test User", "role": "reviewer"}
    assert get(client, reviewer, f"applications/{scrutiny}")["assigned_to"] == expected
    assert find(get(client, world["admin"], "queues"), scrutiny)["assigned_to"] == expected
    assert (
        next(a for a in get(client, reviewer, "applications") if a["id"] == scrutiny)["assigned_to"]
        == expected
    )
    # Institutions never learn who it is, only the role that holds it.
    assert get(client, world["inst"], f"applications/{scrutiny}")["assigned_to"] is None
    assert find(get(client, world["inst"], "queues"), scrutiny)["assigned_to"] is None
    # A holder who no longer fits reads as unassigned.
    with SessionLocal() as db:
        db.get(User, reviewer.id).is_active = False
        db.commit()
    assert get(client, world["admin"], f"applications/{scrutiny}")["assigned_to"] is None


def test_committee_dashboard_numbers_describe_the_committee_queue_only(client, world):
    c, evc = world["committee"], world["evc"]
    complete_milestones(client, c, evc)
    assert advance(client, c, evc).status_code == 202
    # They handled the case, so they can still open it, but it is no longer in their queue,
    # and their analytics no longer count it as a pending case.
    assert status_of(client, c, evc) == "ready_for_decision"
    analytics = get(client, c, "applications/analytics")
    assert analytics["total_submitted"] == 0 and analytics["pending_count"] == 0
    assert analytics["by_stage"] == {}
    assert all(r["total"] == 0 for r in analytics["by_region"])  # zero rows are still listed


def test_application_type_labels_use_sentence_case():
    from app.checklists import APPLICATION_TYPES

    for t in APPLICATION_TYPES.values():
        assert t.label == t.label[0].upper() + t.label[1:].lower(), t.label


def test_analytics_always_lists_all_eight_regions_in_order(client, world):
    analytics = get(client, world["reviewer"], "applications/analytics")
    assert [r["code"] for r in analytics["by_region"][:8]] == [
        "central",
        "eastern",
        "north_western",
        "northern",
        "south_central",
        "southern",
        "south_western",
        "western",
    ]
    assert analytics["regions_provisional"] is True and analytics["regions_note"]


def test_region_filter_narrows_the_queue(client, world):
    reviewer = world["reviewer"]
    app_id = create(client, world["inst"])  # the fixture institution has no state: unmapped
    submit(client, world["inst"], app_id)

    def queued(path):
        return {i["id"] for g in get(client, reviewer, path)["groups"] for i in g["items"]}

    assert app_id in queued("queues?region=unmapped")
    assert app_id not in queued("queues?region=southern")


def test_region_filter_does_not_widen_committee_scope(client, world):
    committee = world["committee"]

    def ids(path):
        return {i["id"] for g in get(client, committee, path)["groups"] for i in g["items"]}

    assert ids("queues?region=unmapped") == {world["evc"]}
    assert ids("queues?region=southern") == set()
