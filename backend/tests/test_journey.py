"""Next action, journey, pending tasks and document validity, plus the fixes that came with them."""

# ruff: noqa: F811  (tests take the `world` fixture they import from test_milestones)

import uuid
from datetime import UTC, date, datetime, timedelta

from app.db import SessionLocal
from app.journey import pending_tasks
from app.models import Document, ExtractedFact, User
from app.models.enums import DocumentType, ProcessingStatus, UserRole
from tests.conftest import complete_milestones, record_milestone
from tests.test_milestones import case_at, world  # noqa: F401  (the fixture)
from tests.test_queues import advance, assign, claim, clear_scrutiny, create, hit, submit
from tests.test_workflow import APPROVE, get, post


def action(client, user, app_id) -> dict:
    return get(client, user, f"applications/{app_id}/next-action")


# --- Next action --------------------------------------------------------------------------


def test_a_draft_tells_the_institution_what_is_missing(client, world):
    app_id = create(client, world["inst"])
    na = action(client, world["inst"], app_id)
    assert na["kind"] == "act" and na["owner"]["role"] == "institution"
    assert "submit" in na["action"].lower() and "Faculty list (declaration)" in na["blocking"]
    # Staff can't open a draft; an admin sees that the institution holds it.
    assert hit(client, world["reviewer"], f"applications/{app_id}/next-action").status_code == 404
    admin = action(client, world["admin"], app_id)
    assert admin["kind"] == "wait" and admin["owner"]["role"] == "institution"


def test_scrutiny_next_action_for_each_role(client, world):
    app_id = create(client, world["inst"])
    submit(client, world["inst"], app_id)
    reviewer = action(client, world["reviewer"], app_id)
    assert reviewer["kind"] == "act" and reviewer["action"].startswith("Review ")
    assert reviewer["blocking"] and reviewer["due_at"]
    institution = action(client, world["inst"], app_id)
    assert institution["kind"] == "wait" and "checking your application" in institution["action"]
    assert institution["owner"] == {"role": "reviewer", "name": None}
    # Held by someone else: the other reviewer waits, and is told who holds it.
    assert claim(client, world["reviewer"], app_id).status_code == 200
    other = action(client, world["reviewer2"], app_id)
    assert other["kind"] == "wait" and "holds this case" in other["detail"]
    assert action(client, world["reviewer"], app_id)["kind"] == "act"
    clear_scrutiny(client, world["reviewer"], app_id)
    cleared = action(client, world["reviewer"], app_id)
    assert cleared["action"] == "Recommend approval or rejection" and cleared["blocking"] == []


def test_clarification_gives_the_institution_a_deadline_in_its_own_words(client, world):
    app_id = create(client, world["inst"])
    submit(client, world["inst"], app_id)
    finding = get(client, world["reviewer"], f"applications/{app_id}/findings")[0]
    body = {"message": "Please send the missing certificate.", "finding_ids": [finding["id"]]}
    assert (
        post(client, world["reviewer"], f"applications/{app_id}/clarification", body).status_code
        == 202
    )
    na = action(client, world["inst"], app_id)
    assert na["kind"] == "act" and na["action"].startswith("Respond to AICTE's clarification by ")
    assert na["detail"] == "Please send the missing certificate." and na["due_at"]
    staff = action(client, world["reviewer"], app_id)
    assert staff["kind"] == "wait" and staff["action"].startswith("Waiting for the institution")


def test_at_the_expert_visit_the_institution_is_not_told_a_reviewer_is_checking(client, world):
    """Regression: the institution once read 'a reviewer is going through the findings' here."""
    app_id = case_at(client, world)
    first = action(client, world["inst"], app_id)
    assert first["owner"]["role"] == "committee_officer" and first["kind"] == "wait"
    assert "reviewer" not in (first["action"] + first["detail"]).lower()
    assert "arranging a visit" in first["action"]
    assert (
        record_milestone(client, world["committee"], app_id, "visit_scheduled").status_code == 201
    )
    booked = action(client, world["inst"], app_id)
    assert booked["kind"] == "act" and booked["action"].startswith("Get ready for the visit on ")
    assert "panel of 3" in booked["detail"] and booked["due_at"]
    assert "A. Rao" not in str(booked)  # panel names stay internal


def test_committee_next_actions_walk_the_milestones(client, world):
    app_id = case_at(client, world)
    seen = []
    while True:
        na = action(client, world["committee"], app_id)
        seen.append(na["action"])
        assert na["kind"] == "act" and na["owner"]["role"] == "committee_officer"
        view = get(client, world["committee"], f"applications/{app_id}/milestones")
        if view["next_kind"] is None:
            break
        assert na["blocking"], "the remaining steps are listed"
        assert (
            record_milestone(client, world["committee"], app_id, view["next_kind"]).status_code
            == 201
        )
    assert seen[:3] == [
        "Schedule the expert visit",
        "Record that the visit took place",
        "Upload the visit report",
    ]
    assert seen[-1] == "Advance the case to the decision stage"
    reviewer = action(client, world["reviewer"], app_id)
    assert reviewer["kind"] == "wait" and reviewer["owner"]["role"] == "committee_officer"


def test_decision_next_action_and_the_closed_case(client, world):
    app_id = case_at(client, world)
    complete_milestones(client, world["committee"], app_id)
    assert advance(client, world["committee"], app_id).status_code == 202
    na = action(client, world["authority"], app_id)
    assert na["kind"] == "act" and na["action"] == "Decide: the recommendation is to approve"
    assert "advice" in na["detail"]
    assert action(client, world["committee"], app_id)["kind"] == "wait"
    assert (
        post(client, world["authority"], f"applications/{app_id}/decision", APPROVE).status_code
        == 202
    )
    assert action(client, world["reviewer"], app_id)["action"] == "Decided: approved"
    assert action(client, world["reviewer"], app_id)["kind"] == "done"
    approved = action(client, world["inst"], app_id)
    assert approved["kind"] == "done" and approved["action"].startswith("Approved")


def test_next_action_visibility_is_the_case_visibility(client, world, make_user):
    app_id = create(client, world["inst"])
    other = make_user(UserRole.INSTITUTION)
    assert hit(client, other, f"applications/{app_id}/next-action").status_code == 404
    assert hit(client, other, f"applications/{app_id}/journey").status_code == 404
    assert hit(client, other, f"applications/{app_id}/document-validity").status_code == 404
    submit(client, world["inst"], app_id)  # in scrutiny: a committee officer can't see it
    for path in ("next-action", "journey", "document-validity"):
        assert hit(client, world["committee"], f"applications/{app_id}/{path}").status_code == 404
    missing = uuid.uuid4()
    assert hit(client, world["inst"], f"applications/{missing}/next-action").status_code == 404


# --- Journey ------------------------------------------------------------------------------


def stage(journey, key):
    return next(s for s in journey["stages"] if s["key"] == key)


def test_the_journey_follows_a_case_across_an_evc_route(client, world):
    app_id = create(client, world["inst"], application_type="increase_in_intake")
    draft = get(client, world["inst"], f"applications/{app_id}/journey")
    assert [s["key"] for s in draft["stages"]] == [
        "submitted",
        "needs_review",
        "evc_review",
        "ready_for_decision",
    ]
    assert stage(draft, "submitted")["state"] == "current"
    assert {s["state"] for s in draft["stages"][1:]} == {"upcoming"}

    submit(client, world["inst"], app_id)
    clear_scrutiny(client, world["reviewer"], app_id)
    j = get(client, world["reviewer"], f"applications/{app_id}/journey")
    assert (
        stage(j, "submitted")["state"] == "done" and stage(j, "needs_review")["state"] == "current"
    )
    assert advance(client, world["reviewer"], app_id).status_code == 202
    j = get(client, world["committee"], f"applications/{app_id}/journey")
    evc = stage(j, "evc_review")
    assert stage(j, "needs_review")["state"] == "done" and evc["state"] == "current"
    assert [m["state"] for m in evc["milestones"]] == ["current", "pending", "pending", "pending"]
    assert j["owner"]["role"] == "committee_officer" and evc["entered_at"]

    complete_milestones(client, world["committee"], app_id)
    assert advance(client, world["committee"], app_id).status_code == 202
    assert (
        post(client, world["authority"], f"applications/{app_id}/decision", APPROVE).status_code
        == 202
    )
    j = get(client, world["reviewer"], f"applications/{app_id}/journey")
    assert {s["state"] for s in j["stages"]} == {"done"}
    assert all(m["state"] == "done" for m in stage(j, "evc_review")["milestones"])
    assert stage(j, "ready_for_decision")["note"].startswith("Approved on ")
    assert j["owner"]["role"] == "none"


def test_a_clarification_round_keeps_the_case_in_scrutiny(client, world):
    app_id = create(client, world["inst"])
    submit(client, world["inst"], app_id)
    finding = get(client, world["reviewer"], f"applications/{app_id}/findings")[0]
    body = {"message": "Please send the missing certificate.", "finding_ids": [finding["id"]]}
    post(client, world["reviewer"], f"applications/{app_id}/clarification", body)
    j = get(client, world["inst"], f"applications/{app_id}/journey")
    scrutiny = stage(j, "needs_review")
    assert scrutiny["state"] == "current" and "institution" in scrutiny["note"]
    assert j["owner"]["role"] == "institution"


def test_an_overdue_milestone_shows_as_overdue_to_staff_only(client, world):
    app_id = case_at(client, world)
    with SessionLocal() as db:
        from sqlalchemy import update

        from app.models import CaseMilestone

        db.execute(
            update(CaseMilestone)
            .where(CaseMilestone.application_id == app_id, CaseMilestone.kind == "visit_scheduled")
            .values(due_at=datetime.now(UTC) - timedelta(days=2))
        )
        db.commit()
    staff = stage(get(client, world["committee"], f"applications/{app_id}/journey"), "evc_review")
    assert staff["milestones"][0]["state"] == "overdue" and staff["milestones"][0]["due_at"]
    inst = stage(get(client, world["inst"], f"applications/{app_id}/journey"), "evc_review")
    assert inst["milestones"][0]["state"] == "current" and inst["milestones"][0]["due_at"] is None


def test_the_institutions_journey_has_no_names_deadlines_or_committee_notes(client, world):
    app_id = case_at(client, world)
    assert claim(client, world["committee"], app_id).status_code == 200
    assert (
        record_milestone(client, world["committee"], app_id, "visit_scheduled").status_code == 201
    )
    raw = hit(client, world["inst"], f"applications/{app_id}/journey").text
    for private in ("A. Rao", "B. Iyer", "Test User", 'due_at": "20'):
        assert private not in raw
    j = get(client, world["inst"], f"applications/{app_id}/journey")
    visit = stage(j, "evc_review")["milestones"][0]
    assert visit["state"] == "done" and visit["date"]  # the date is the institution's to know
    assert j["owner"] == {"role": "committee_officer", "name": None}
    staff = get(client, world["reviewer"], f"applications/{app_id}/journey")
    assert staff["owner"]["name"] == "Test User"


# --- Pending tasks ------------------------------------------------------------------------


def tasks_for(user, days: int = 0) -> dict[str, list[dict]]:
    with SessionLocal() as db:
        result = pending_tasks(db, db.get(User, user.id), datetime.now(UTC) + timedelta(days=days))
        return {g.key: [i.model_dump() for i in g.items] for g in result.groups}


def test_staff_tasks_group_by_urgency_with_simulated_dates(client, world):
    app_id = create(client, world["inst"])
    submit(client, world["inst"], app_id)
    now = tasks_for(world["reviewer"])
    assert [i["application_id"] for i in now["later"] + now["due_this_week"]] == [uuid.UUID(app_id)]
    assert now["overdue"] == [] and now["waiting_on_others"] == []
    soon = tasks_for(world["reviewer"], days=6)  # inside the week before the 7-day SLA
    assert len(soon["due_this_week"]) == 1
    late = tasks_for(world["reviewer"], days=9)
    assert len(late["overdue"]) == 1 and late["overdue"][0]["action"].startswith("Review ")
    # The committee officer has nothing here, and the other reviewer's list matches (a pool).
    assert all(not v for v in tasks_for(world["committee"]).values())
    assert len(tasks_for(world["reviewer2"], days=9)["overdue"]) == 1
    # Once held by someone else, it is waiting for others on the second reviewer's list.
    assert claim(client, world["reviewer"], app_id).status_code == 200
    other = tasks_for(world["reviewer2"], days=9)
    assert other["overdue"] == [] and len(other["waiting_on_others"]) == 1
    assert other["waiting_on_others"][0]["owner"]["name"] == "Test User"


def test_committee_tasks_and_the_institution_with_aicte(client, world):
    app_id = case_at(client, world)
    mine = tasks_for(world["committee"])
    (item,) = mine["later"] + mine["due_this_week"]
    assert item["action"] == "Schedule the expert visit" and item["due_at"]
    assert tasks_for(world["reviewer"])["waiting_on_others"][0]["application_id"] == uuid.UUID(
        app_id
    )
    inst = tasks_for(world["inst"])
    (waiting,) = inst["waiting_on_others"]
    assert waiting["owner"] == {"role": "committee_officer", "name": None}
    assert all(not inst[k] for k in ("overdue", "due_this_week", "later"))


def test_institution_tasks_show_what_it_must_do(client, world, make_user):
    draft = create(client, world["inst"])
    scrutiny = create(client, world["inst"])
    submit(client, world["inst"], scrutiny)
    tasks = tasks_for(world["inst"])
    todo = tasks["later"] + tasks["due_this_week"]
    assert [i["application_id"] for i in todo] == [uuid.UUID(draft)]
    assert [i["application_id"] for i in tasks["waiting_on_others"]] == [uuid.UUID(scrutiny)]
    other = tasks_for(make_user(UserRole.INSTITUTION))  # another institution sees none of it
    assert all(not v for v in other.values())
    assert get(client, world["inst"], "pending-tasks")["view"] == "institution"
    assert get(client, world["reviewer"], "pending-tasks")["view"] == "staff"


# --- Document validity --------------------------------------------------------------------


def add_certificate(
    app_id, value, *, confidence=0.97, raw=None, current=True, fact=True, status=None
):
    """A fire NOC row with (or without) a valid_until fact, written directly."""
    with SessionLocal() as db:
        from app.models import Application

        application = db.get(Application, app_id)
        doc = Document(
            application_id=application.id,
            institution_id=application.institution_id,
            doc_type=DocumentType.FIRE_NOC,
            filename=f"noc-{uuid.uuid4().hex[:6]}.pdf",
            storage_key=f"test/{uuid.uuid4()}",
            sha256="0" * 64,
            mime_type="application/pdf",
            is_current=current,
            processing_status=status or ProcessingStatus.DONE,
        )
        db.add(doc)
        db.flush()
        if fact:
            db.add(
                ExtractedFact(
                    document_id=doc.id,
                    application_id=application.id,
                    field_name="valid_until",
                    value=value,
                    raw_text=raw or str(value),
                    confidence=confidence,
                    page=1,
                    extractor="test",
                )
            )
        db.commit()
        return doc.id


def validity(client, user, app_id):
    return get(client, user, f"applications/{app_id}/document-validity")


def in_days(n: int) -> str:
    return (date.today() + timedelta(days=n)).isoformat()


def test_validity_classifies_each_certificate(client, world):
    app_id = create(client, world["inst"])
    add_certificate(app_id, in_days(400))
    add_certificate(app_id, in_days(40))
    add_certificate(app_id, in_days(-5))
    rows = validity(client, world["inst"], app_id)
    assert [r["status"] for r in rows] == ["expired", "expiring", "valid"]
    expired, expiring, valid = rows
    assert expired["days_remaining"] == -5 and "Expired on" in expired["note"]
    assert expiring["days_remaining"] == 40 and valid["days_remaining"] == 400
    assert all(r["fact_id"] and r["document_id"] and r["page"] == 1 for r in rows)
    assert validity(client, world["reviewer"], create_submitted(client, world)) == []


def create_submitted(client, world) -> str:
    app_id = create(client, world["inst"])
    submit(client, world["inst"], app_id)
    return app_id


def test_an_unreadable_date_is_never_shown_as_valid(client, world):
    app_id = create(client, world["inst"])
    add_certificate(app_id, "the 5th of nevember", raw="5 Nevember 2031")  # cannot be parsed
    add_certificate(app_id, in_days(900), confidence=0.41)  # parsed, but the reader was unsure
    add_certificate(app_id, None, fact=False)  # no date found at all
    add_certificate(app_id, None, fact=False, status=ProcessingStatus.PENDING)  # not read yet
    rows = validity(client, world["inst"], app_id)
    assert len(rows) == 4 and {r["status"] for r in rows} == {"unreadable"}
    for r in rows:
        assert r["valid_until"] is None and r["days_remaining"] is None
    notes = " ".join(r["note"] for r in rows)
    assert (
        "couldn't be read" in notes
        and "low confidence" in notes
        and "hasn't been read yet" in notes
    )
    low = next(r for r in rows if r["read_as"] == in_days(900))
    assert low["fact_id"]  # the evidence viewer can open the date


def test_a_renewed_certificate_replaces_the_old_one(client, world):
    app_id = create(client, world["inst"])
    add_certificate(app_id, in_days(-10), current=False)  # superseded by the renewal
    add_certificate(app_id, in_days(700))
    rows = validity(client, world["inst"], app_id)
    assert [r["status"] for r in rows] == ["valid"]


def test_an_approved_case_asks_the_institution_to_renew_an_expiring_certificate(client, world):
    app_id = case_at(client, world)
    complete_milestones(client, world["committee"], app_id)
    advance(client, world["committee"], app_id)
    post(client, world["authority"], f"applications/{app_id}/decision", APPROVE)
    add_certificate(app_id, in_days(20))
    na = action(client, world["inst"], app_id)
    assert na["kind"] == "act" and na["action"].startswith("Renew your Fire safety NOC before ")
    assert na["due_at"]
    unreadable_app = case_at(client, world)  # an unreadable date is not a renewal prompt either
    assert action(client, world["inst"], unreadable_app)["kind"] == "wait"


def test_assigned_cases_say_who_holds_them_to_staff_only(client, world):
    app_id = case_at(client, world)
    assert assign(client, world["reviewer"], app_id, world["committee"]).status_code == 200
    assert "Test User" in str(get(client, world["reviewer"], f"applications/{app_id}/journey"))
    assert "Test User" not in str(get(client, world["inst"], f"applications/{app_id}/next-action"))
