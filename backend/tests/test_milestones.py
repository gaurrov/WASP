"""EVC and committee milestones: templates, ordering, the advance gate, privacy, alerts."""

import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import delete, select

from app import milestones as milestone_module
from app.db import SessionLocal
from app.models import Application, CaseMilestone, Document
from app.models.enums import UserRole
from app.workflow.affected import document_snapshot
from tests.conftest import (
    auth_headers,
    complete_milestones,
    milestone_payload,
    record_milestone,
    utc_today,
)
from tests.test_queues import (
    advance,
    assign,
    claim,
    clear_scrutiny,
    create,
    event_rows,
    event_types,
    hit,
    status_of,
    submit,
)
from tests.test_workflow import APPROVE, get, post

EVC_KINDS = ["visit_scheduled", "visit_completed", "report_uploaded", "recommendation"]
SAC_KINDS = ["hearing_scheduled", "hearing_held", "recommendation"]
TODAY = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)


@pytest.fixture
def world(client, make_user):
    return {
        "inst": make_user(UserRole.INSTITUTION),
        "reviewer": make_user(UserRole.REVIEWER),
        "reviewer2": make_user(UserRole.REVIEWER),
        "committee": make_user(UserRole.COMMITTEE_OFFICER),
        "admin": make_user(UserRole.ADMIN),
        "authority": make_user(UserRole.COMPETENT_AUTHORITY),
    }


def case_at(client, world, application_type="increase_in_intake", stages=1):
    """A case on the EVC route, advanced out of scrutiny. `stages=2` also leaves the EVC."""
    app_id = create(client, world["inst"], application_type=application_type)
    submit(client, world["inst"], app_id)
    clear_scrutiny(client, world["reviewer"], app_id)
    assert advance(client, world["reviewer"], app_id).status_code == 202
    return app_id


def view(client, user, app_id):
    return get(client, user, f"applications/{app_id}/milestones")


def current(client, user, app_id):
    """The milestones of the stage the case is in now, in its latest round."""
    seen = view(client, user, app_id)
    return [m for m in seen["items"] if m["current"] and m["stage"] == seen["stage"]]


# --- Templates ----------------------------------------------------------------------------


def test_entering_a_stage_opens_the_milestones_its_template_declares(client, world):
    app_id = case_at(client, world)
    assert status_of(client, world["admin"], app_id) == "evc_review"
    items = current(client, world["reviewer"], app_id)
    assert [m["kind"] for m in items] == EVC_KINDS
    assert {m["status"] for m in items} == {"pending"} and {m["round"] for m in items} == {1}
    assert items[0]["due_at"] is not None  # the visit is to be scheduled within the setting
    assert items[2]["due_at"] is None  # the report's deadline starts when the visit is done
    (opened,) = event_rows(app_id, "milestones_opened")
    assert opened.payload["kinds"] == EVC_KINDS and opened.payload["stage"] == "evc_review"
    assert view(client, world["reviewer"], app_id)["next_kind"] == "visit_scheduled"


def test_sac_shc_stage_gets_its_own_template_without_code_changes(client, world):
    app_id = case_at(client, world, "new_programme")
    complete_milestones(client, world["reviewer"], app_id)
    assert advance(client, world["reviewer"], app_id).status_code == 202
    assert status_of(client, world["admin"], app_id) == "sac_shc_review"
    assert [m["kind"] for m in current(client, world["reviewer"], app_id)] == SAC_KINDS
    # The hearing uses the same machinery, with its own date field.
    ok = record_milestone(client, world["reviewer"], app_id, "hearing_scheduled")
    assert ok.status_code == 201
    wrong = record_milestone(client, world["reviewer"], app_id, "visit_scheduled")
    assert wrong.status_code == 409  # a panel is confirmed only in the EVC review stage


def test_templates_are_validated_and_the_latest_active_version_wins():
    base = {
        "stage": "evc_review",
        "version": 1,
        "status": "active",
        "norm_note": "Illustrative.",
        "milestones": [{"kind": "a", "label": "A", "input": "recommendation"}],
    }
    v2 = {**base, "version": 2, "milestones": [{"kind": "b", "label": "B", "input": "report"}]}
    draft = {**base, "version": 3, "status": "draft"}
    templates = milestone_module.parse_templates([base, v2, draft])
    chosen = milestone_module.template_for("evc_review", templates)
    assert chosen and chosen.version == 2 and chosen.get("b")
    assert milestone_module.template_for("needs_review", templates) is None
    for bad in (
        {**base, "norm_note": ""},
        {**base, "milestones": [{"kind": "a", "label": "A", "input": "magic"}]},
        {**base, "milestones": [{"kind": "a", "label": "A", "input": "schedule"}]},
        {**base, "milestones": []},
        {**base, "stage": "not_a_stage"},
    ):
        with pytest.raises(ValueError):
            milestone_module.parse_templates([bad])
    with pytest.raises(ValueError):
        milestone_module.parse_templates([base, base])
    # The shipped file loads, and every template is provisional (it carries a norm_note).
    assert all(t.norm_note for t in milestone_module.load_templates())


# --- Order and validation -----------------------------------------------------------------


def test_milestones_must_be_recorded_in_order(client, world):
    app_id, reviewer = case_at(client, world), world["reviewer"]
    for kind in ("visit_completed", "report_uploaded", "recommendation"):
        res = record_milestone(client, reviewer, app_id, kind)
        assert res.status_code == 409, kind
        assert "first" in res.json()["detail"]
    assert record_milestone(client, reviewer, app_id, "visit_scheduled").status_code == 201
    assert record_milestone(client, reviewer, app_id, "report_uploaded").status_code == 409
    assert record_milestone(client, reviewer, app_id, "visit_completed").status_code == 201
    # A finished milestone can't simply be recorded again.
    assert record_milestone(client, reviewer, app_id, "visit_completed").status_code == 409
    assert record_milestone(client, reviewer, app_id, "recommendation").status_code == 409
    assert record_milestone(client, reviewer, app_id, "report_uploaded").status_code == 201


def test_inputs_are_validated(client, world, monkeypatch):
    app_id, reviewer = case_at(client, world), world["reviewer"]
    day = utc_today().isoformat()

    def post_json(kind, body):
        return record_milestone(client, reviewer, app_id, kind, body=body)

    # A visit is booked only through a panel: the milestone route refuses it, the panel validates.
    direct = client.post(
        f"/api/applications/{app_id}/milestones/visit_scheduled",
        json={"visit_date": day, "panel": ["A. Rao"]},
        headers=auth_headers(reviewer),
    )
    assert direct.status_code == 409
    confirm_url = f"/api/applications/{app_id}/panel/confirm"
    for body in (
        {"visit_date": day, "expert_ids": []},
        {"expert_ids": [str(uuid.uuid4())]},
        {"visit_date": "soon", "expert_ids": [str(uuid.uuid4())]},
    ):
        res = client.post(confirm_url, json=body, headers=auth_headers(reviewer))
        assert res.status_code == 422
    assert post_json("visit_scheduled", {"visit_date": day}).status_code == 201

    future = (TODAY + timedelta(days=1)).date().isoformat()
    assert post_json("visit_completed", {"visited_on": future}).status_code == 422
    assert post_json("visit_completed", {"visited_on": utc_today().isoformat()}).status_code == 201

    not_pdf = record_milestone(client, reviewer, app_id, "report_uploaded", pdf=b"plain text")
    assert not_pdf.status_code == 415
    no_file = client.post(
        f"/api/applications/{app_id}/milestones/report_uploaded",
        json={"note": "no file"},
        headers=auth_headers(reviewer),
    )
    assert no_file.status_code == 422
    monkeypatch.setattr("app.api.milestones.MAX_UPLOAD_BYTES", 10)
    assert record_milestone(client, reviewer, app_id, "report_uploaded").status_code == 413
    monkeypatch.undo()
    assert record_milestone(client, reviewer, app_id, "report_uploaded").status_code == 201

    short = {"value": "supports", "rationale": "Too short."}
    assert post_json("recommendation", short).status_code == 422
    bad_value = {**milestone_payload("recommendation"), "value": "approve"}
    assert post_json("recommendation", bad_value).status_code == 422
    assert post_json("recommendation", milestone_payload("recommendation")).status_code == 201
    raw = client.post(
        f"/api/applications/{app_id}/milestones/recommendation",
        content="{not json",
        headers={**auth_headers(reviewer), "content-type": "application/json"},
    )
    assert raw.status_code in (409, 422)  # already recorded, or unparseable: never a 500


def test_rescheduling_is_allowed_until_the_visit_is_recorded_and_keeps_the_old_date(client, world):
    app_id, reviewer = case_at(client, world), world["reviewer"]
    first = {**milestone_payload("visit_scheduled"), "visit_date": str(utc_today() + timedelta(9))}
    later = {**first, "visit_date": utc_today().isoformat()}  # brought forward to today
    record_milestone(client, reviewer, app_id, "visit_scheduled", body=first)
    res = record_milestone(client, reviewer, app_id, "visit_scheduled", body=later)
    assert res.status_code == 201
    (event,) = event_rows(app_id, "milestone_rescheduled")
    assert event.payload["previous"]["date"] == first["visit_date"]
    assert event.payload["recorded"]["date"] == later["visit_date"]
    scheduled = current(client, reviewer, app_id)[0]
    assert scheduled["data"]["date"] == later["visit_date"]
    record_milestone(client, reviewer, app_id, "visit_completed")
    assert record_milestone(client, reviewer, app_id, "visit_scheduled").status_code == 409


def test_deadlines_follow_the_steps(client, world):
    app_id, reviewer = case_at(client, world), world["reviewer"]
    record_milestone(client, reviewer, app_id, "visit_scheduled")
    visit_completed = current(client, reviewer, app_id)[1]
    assert visit_completed["due_at"].startswith(
        (TODAY + timedelta(days=1)).date().isoformat()
    )  # end of visit day
    record_milestone(client, reviewer, app_id, "visit_completed")
    report = current(client, reviewer, app_id)[2]
    assert report["due_at"] is not None  # the report is due a set number of days after the visit


# --- The advance gate ---------------------------------------------------------------------


def test_the_stage_cannot_be_advanced_until_the_milestones_are_done(client, world):
    app_id, reviewer = case_at(client, world), world["reviewer"]
    res = advance(client, reviewer, app_id)
    assert res.status_code == 409
    for label in ("Visit scheduled", "Visit completed", "Visit report uploaded", "Recommendation"):
        assert label in res.json()["detail"]
    assert status_of(client, reviewer, app_id) == "evc_review"
    record_milestone(client, reviewer, app_id, "visit_scheduled")
    partial = advance(client, reviewer, app_id).json()["detail"]
    assert "Visit scheduled" not in partial and "Recommendation" in partial
    wf = get(client, reviewer, f"applications/{app_id}/workflow")
    assert wf["missing_milestones"] == [
        "Visit completed",
        "Visit report uploaded",
        "Recommendation",
    ]
    complete_milestones(client, reviewer, app_id)
    assert advance(client, reviewer, app_id).status_code == 202
    assert status_of(client, reviewer, app_id) == "ready_for_decision"
    assert get(client, reviewer, f"applications/{app_id}/workflow")["missing_milestones"] == []


def test_a_case_that_entered_the_stage_before_milestones_existed_is_still_gated(client, world):
    app_id = case_at(client, world)
    with SessionLocal() as db:
        db.execute(delete(CaseMilestone).where(CaseMilestone.application_id == app_id))
        db.commit()
    wf = get(client, world["reviewer"], f"applications/{app_id}/workflow")
    assert len(wf["missing_milestones"]) == 4  # nothing recorded is never "nothing missing"
    assert advance(client, world["reviewer"], app_id).status_code == 409
    assert [m["kind"] for m in current(client, world["reviewer"], app_id)] == EVC_KINDS


def test_the_workflow_node_refuses_to_skip_the_gate_too(client, world):
    """A stale advance request that slips past the API check is refused inside the workflow."""
    from app.workflow import runner

    app_id = case_at(client, world)
    runner.advance(
        app_id,
        {
            "type": "advance_stage",
            "reason": "Sneaking past.",
            "actor_id": str(world["reviewer"].id),
        },
    )
    assert status_of(client, world["reviewer"], app_id) == "evc_review"
    assert event_rows(app_id, "stage_advance_blocked")


def test_reverting_voids_open_milestones_and_re_entering_starts_a_new_round(client, world):
    app_id, reviewer = case_at(client, world), world["reviewer"]
    record_milestone(client, reviewer, app_id, "visit_scheduled")
    back = {"action": "revert", "reason": "Scrutiny needs another look."}
    assert post(client, reviewer, f"applications/{app_id}/stage", back).status_code == 202
    assert status_of(client, reviewer, app_id) == "needs_review"
    voided = event_rows(app_id, "milestone_voided")
    assert sorted(e.payload["kind"] for e in voided) == sorted(EVC_KINDS[1:])  # the open ones
    with SessionLocal() as db:
        rows = db.scalars(select(CaseMilestone).where(CaseMilestone.application_id == app_id)).all()
        assert {r.status.value for r in rows if r.kind != "visit_scheduled"} == {"voided"}
    assert advance(client, reviewer, app_id).status_code == 202
    items = current(client, reviewer, app_id)
    assert {m["round"] for m in items} == {2} and {m["status"] for m in items} == {"pending"}
    assert len(event_rows(app_id, "milestones_opened")) == 2
    # Round one's finished step stays as history, and the visit has to be arranged again.
    history = [m for m in view(client, reviewer, app_id)["items"] if not m["current"]]
    assert [(m["kind"], m["round"]) for m in history] == [("visit_scheduled", 1)]


def test_leaving_the_stage_through_a_clarification_voids_its_milestones(client, world):
    app_id, reviewer = case_at(client, world), world["reviewer"]
    finding = get(client, reviewer, f"applications/{app_id}/findings")[0]
    ask = {"message": "Please send the revised sheet.", "finding_ids": [finding["id"]]}
    assert post(client, reviewer, f"applications/{app_id}/clarification", ask).status_code == 202
    assert status_of(client, reviewer, app_id) == "clarification_requested"
    assert len(event_rows(app_id, "milestone_voided")) == 4


# --- Recommendations are advice -----------------------------------------------------------


@pytest.mark.parametrize("value", ["supports", "supports_with_conditions", "does_not_support"])
def test_no_recommendation_value_changes_the_status_or_decides_anything(client, world, value):
    app_id, reviewer = case_at(client, world), world["reviewer"]
    findings_before = get(client, reviewer, f"applications/{app_id}/findings")
    view_ = complete_milestones(client, reviewer, app_id, recommendation=value)
    recommendation = next(m for m in view_["items"] if m["kind"] == "recommendation")
    assert recommendation["data"]["value"] == value
    assert status_of(client, reviewer, app_id) == "evc_review"  # recording it moves nothing
    assert get(client, reviewer, f"applications/{app_id}/findings") == findings_before
    assert advance(client, reviewer, app_id).status_code == 202  # a person advances it
    assert status_of(client, reviewer, app_id) == "ready_for_decision"
    # Even "does not support" leaves the decision to the competent authority.
    authority = world["authority"]
    assert post(client, authority, f"applications/{app_id}/decision", APPROVE).status_code == 202
    assert status_of(client, reviewer, app_id) == "approved"


def test_only_the_workflow_decision_node_sets_approved_or_rejected():
    root = Path(__file__).resolve().parents[1] / "app"
    pattern = re.compile(r"\.status\s*=(?!=)\s*.*ApplicationStatus\.(APPROVED|REJECTED)")
    offenders = [
        str(p.relative_to(root))
        for p in root.rglob("*.py")
        if pattern.search(p.read_text(encoding="utf-8"))
    ]
    # finalize() assigns the status from a reviewer's decision event; nothing else may.
    assert offenders == [str(Path("workflow") / "graph.py")]


# --- Who sees what ------------------------------------------------------------------------


def test_institutions_learn_the_visit_date_and_nothing_the_committee_wrote(client, world):
    app_id, inst, reviewer = case_at(client, world), world["inst"], world["reviewer"]
    rationale = milestone_payload("recommendation")["rationale"]
    notes = "Labs inspected."
    complete_milestones(client, reviewer, app_id, recommendation="does_not_support")

    seen = view(client, inst, app_id)
    by_kind = {m["kind"]: m for m in seen["items"]}
    assert by_kind["visit_scheduled"]["data"]["panel_size"] == 3
    assert by_kind["visit_scheduled"]["data"]["date"]
    assert by_kind["recommendation"]["status"] == "done"  # done or pending is all they get
    assert by_kind["recommendation"]["data"] == {} and by_kind["report_uploaded"]["data"] == {}
    assert seen["missing"] == [] and seen["next_kind"] is None
    assert all(m["completed_by"] is None and m["due_at"] is None for m in seen["items"])

    # Nothing the committee wrote appears anywhere the institution can read.
    channels = [
        json.dumps(seen),
        json.dumps(get(client, inst, f"applications/{app_id}")),
        json.dumps(get(client, inst, f"applications/{app_id}/workflow")),
        json.dumps(get(client, inst, "queues")),
        json.dumps(get(client, inst, "alerts")),
    ]
    for text in channels:
        for secret in ("does_not_support", rationale, notes, "report.pdf", "A. Rao", "Iyer"):
            assert secret not in text, secret
    assert not {t for t in event_types(client, inst, app_id) if t.startswith("milestone")}


def test_the_report_is_a_committee_document_the_institution_cannot_open(client, world, make_user):
    app_id, inst, reviewer = case_at(client, world), world["inst"], world["reviewer"]
    complete_milestones(client, reviewer, app_id)
    report = next(
        m for m in view(client, reviewer, app_id)["items"] if m["kind"] == "report_uploaded"
    )["data"]
    doc_id = report["document_id"]
    for path in (
        f"documents/{doc_id}",
        f"documents/{doc_id}/content",
        f"documents/{doc_id}/pages/1.png",
    ):
        assert hit(client, inst, path).status_code == 404, path
        assert hit(client, reviewer, path).status_code == 200, path

    def docs(who):
        return {d["doc_type"] for d in get(client, who, f"applications/{app_id}")["documents"]}

    assert "evc_report" not in docs(inst) and "evc_report" in docs(reviewer)
    assert (
        get(client, inst, f"applications/{app_id}")["document_count"]
        == get(client, reviewer, f"applications/{app_id}")["document_count"]
    )
    assert hit(client, make_user(UserRole.INSTITUTION), f"documents/{doc_id}").status_code == 404
    assert hit(client, reviewer, f"documents/{doc_id}/reprocess", "post").status_code == 409


def test_the_report_is_not_evidence_and_does_not_re_run_the_checks(client, world):
    app_id, reviewer = case_at(client, world), world["reviewer"]
    before = get(client, reviewer, f"applications/{app_id}/workflow")
    findings_before = get(client, reviewer, f"applications/{app_id}/findings")
    complete_milestones(client, reviewer, app_id)
    after = get(client, reviewer, f"applications/{app_id}/workflow")
    assert after["round"] == before["round"] and after["waiting_for"] == "reviewer"
    assert get(client, reviewer, f"applications/{app_id}/findings") == findings_before
    with SessionLocal() as db:
        application = db.get(Application, app_id)
        report = db.scalar(select(Document).where(Document.application_id == app_id))
        assert report.doc_type.value == "evc_report" and report.processing_status.value == "done"
        assert str(report.id) not in document_snapshot(db, application)
    # The checklist, which DOC-REQ-001 uses, never lists it.
    detail = get(client, reviewer, f"applications/{app_id}")
    assert "evc_report" not in {c["doc_type"] for c in detail["checklist"]}
    assert detail["missing_required"] == [
        c["doc_type"] for c in detail["checklist"] if not c["satisfied"]
    ]


# --- Permissions --------------------------------------------------------------------------


def test_who_can_record_milestones(client, world):
    app_id = case_at(client, world)
    payload = milestone_payload("visit_scheduled")
    assert record_milestone(client, world["inst"], app_id, "visit_scheduled").status_code == 404
    assert (
        client.post(
            f"/api/applications/{app_id}/milestones/visit_scheduled", json=payload
        ).status_code
        == 401
    )
    assert (
        record_milestone(client, world["committee"], app_id, "visit_scheduled").status_code == 201
    )
    assert record_milestone(client, world["admin"], app_id, "visit_completed").status_code == 201
    done = view(client, world["admin"], app_id)["items"]
    assert done[0]["completed_by"] == "Test User" and done[0]["completed_at"]
    actors = {e.actor_id for e in event_rows(app_id, "milestone_completed")}
    assert actors == {world["committee"].id, world["admin"].id}
    assert hit(client, world["inst"], f"applications/{app_id}/milestones").status_code == 200


def test_isolation_and_out_of_stage_access(client, world, make_user):
    app_id = case_at(client, world)
    other_inst = make_user(UserRole.INSTITUTION)
    assert hit(client, other_inst, f"applications/{app_id}/milestones").status_code == 404
    assert record_milestone(client, other_inst, app_id, "visit_scheduled").status_code == 404
    # A scrutiny case is invisible to the committee officer: 404, not a way in.
    scrutiny = create(client, world["inst"], application_type="increase_in_intake")
    submit(client, world["inst"], scrutiny)
    assert hit(client, world["committee"], f"applications/{scrutiny}/milestones").status_code == 404
    assert (
        record_milestone(client, world["committee"], scrutiny, "visit_scheduled").status_code == 404
    )
    # The reviewer can see a scrutiny case, but it has no milestones to record.
    assert (
        record_milestone(client, world["reviewer"], scrutiny, "visit_scheduled").status_code == 409
    )
    assert view(client, world["reviewer"], scrutiny)["items"] == []
    # After the case moves on, the officer who handled it can read, but not record.
    complete_milestones(client, world["committee"], app_id)
    assert advance(client, world["committee"], app_id).status_code == 202
    assert (
        record_milestone(client, world["committee"], app_id, "visit_scheduled").status_code == 403
    )
    approve = post(client, world["committee"], f"applications/{app_id}/decision", APPROVE)
    assert approve.status_code == 403
    assert status_of(client, world["admin"], app_id) == "ready_for_decision"


def test_a_held_case_can_only_be_worked_by_its_holder_or_an_admin(client, world):
    app_id = case_at(client, world)
    assert claim(client, world["committee"], app_id).status_code == 200
    held = record_milestone(client, world["reviewer"], app_id, "visit_scheduled")
    assert held.status_code == 409 and "Test User" in held.json()["detail"]
    assert advance(client, world["reviewer"], app_id).status_code == 409
    assert (
        record_milestone(client, world["committee"], app_id, "visit_scheduled").status_code == 201
    )
    assert record_milestone(client, world["admin"], app_id, "visit_completed").status_code == 201
    # A reviewer can hand it over; the new holder can act.
    assert assign(client, world["reviewer"], app_id, world["admin"]).status_code == 200
    assert (
        record_milestone(client, world["committee"], app_id, "report_uploaded").status_code == 409
    )


# --- Alerts -------------------------------------------------------------------------------


def scan(client, admin, days: int = 0) -> dict:
    as_of = (TODAY + timedelta(days=days)).isoformat()
    res = post(client, admin, "monitoring/scan", {"as_of": as_of})
    assert res.status_code == 200, res.text
    return res.json()


def alerts_of(client, user, kind, status="all"):
    found = get(client, user, f"alerts?status={status}")
    return [a for a in found if a["alert_type"] == kind]


def test_an_overdue_milestone_alerts_the_committee_and_escalates(client, world):
    app_id, admin = case_at(client, world), world["admin"]
    assert alerts_of(client, world["committee"], "milestone_due") == []  # nothing is due yet
    scan(client, admin, days=get_days("evc_schedule_days") - 1)  # inside the notice window
    (alert,) = alerts_of(client, world["committee"], "milestone_due")
    assert alert["audience"] == "committee" and alert["severity"] == "medium"
    assert alert["title"].startswith("Visit scheduled due by")
    assert alert["details"]["kind"] == "visit_scheduled"
    assert alerts_of(client, world["reviewer"], "milestone_due")  # staff see it too
    assert alerts_of(client, world["inst"], "milestone_due") == []  # never the institution's

    scan(client, admin, days=get_days("evc_schedule_days") + 1)
    (alert,) = alerts_of(client, world["committee"], "milestone_due")
    assert alert["status"] == "overdue" and alert["severity"] == "high"
    assert alert["title"].startswith("Visit scheduled overdue since")

    scan(client, admin, days=get_days("evc_schedule_days") + get_days("escalate_after_days") + 1)
    (alert,) = alerts_of(client, world["committee"], "milestone_due")
    assert alert["status"] == "escalated"
    # Re-running the scan at the same moment raises nothing new.
    assert scan(client, admin, days=get_days("evc_schedule_days") + 1)["raised"] == 0

    # Recording the milestone is what closes the alert, on the next scan.
    record_milestone(client, world["committee"], app_id, "visit_scheduled")
    scan(client, admin, days=get_days("evc_schedule_days") + 1)
    by_kind = {
        a["details"]["kind"]: a for a in alerts_of(client, world["committee"], "milestone_due")
    }
    assert by_kind["visit_scheduled"]["status"] == "resolved"
    # The next step has its own deadline (the visit day), and by now it has been missed.
    assert by_kind["visit_completed"]["status"] in ("overdue", "escalated")
    dedup_keys = _dedup_keys(app_id)
    assert f"milestone:{app_id}:evc_review:visit_scheduled:1" in dedup_keys


def get_days(setting: str) -> int:
    from app.config import get_settings

    return int(getattr(get_settings(), setting))


def _dedup_keys(app_id) -> set[str]:
    from app.models import Alert

    with SessionLocal() as db:
        return set(db.scalars(select(Alert.dedup_key).where(Alert.application_id == app_id)))


def test_committee_officers_only_get_alerts_for_cases_they_can_see(client, world):
    app_id, admin = case_at(client, world), world["admin"]
    scan(client, admin, days=get_days("evc_schedule_days") + 1)
    assert alerts_of(client, world["committee"], "milestone_due", "open")
    assert get(client, world["committee"], "alerts/summary")["open"] >= 1
    record_milestone(client, world["committee"], app_id, "visit_scheduled")
    complete_milestones(client, world["committee"], app_id)
    assert advance(client, world["committee"], app_id).status_code == 202
    scan(client, admin, days=get_days("evc_schedule_days") + 1)
    # The case left the committee stage, so the milestone alerts resolved and nothing is open.
    assert alerts_of(client, world["committee"], "milestone_due", "open") == []


def test_an_upcoming_visit_tells_the_institution_until_it_happens(client, world):
    app_id, inst, admin = case_at(client, world), world["inst"], world["admin"]
    assert alerts_of(client, inst, "evc_visit_upcoming") == []
    record_milestone(client, world["committee"], app_id, "visit_scheduled")
    scan(client, admin)
    (alert,) = alerts_of(client, inst, "evc_visit_upcoming")
    assert alert["severity"] == "low" and alert["audience"] == "institution"
    assert alert["details"]["panel_size"] == 3 and alert["status"] == "active"
    assert "Rao" not in json.dumps(alert) and "Iyer" not in json.dumps(alert)
    assert (
        alerts_of(client, world["committee"], "evc_visit_upcoming") == []
    )  # theirs is milestone_due

    scan(client, admin)  # the same moment again: still one alert
    assert len(alerts_of(client, inst, "evc_visit_upcoming")) == 1

    record_milestone(client, world["committee"], app_id, "visit_completed")
    scan(client, admin)
    (alert,) = alerts_of(client, inst, "evc_visit_upcoming")
    assert alert["status"] == "resolved"  # it closes itself once the visit is recorded


def test_the_visit_notice_stops_once_the_day_has_passed(client, world):
    app_id, inst, admin = case_at(client, world), world["inst"], world["admin"]
    record_milestone(client, world["committee"], app_id, "visit_scheduled")
    scan(client, admin)
    assert alerts_of(client, inst, "evc_visit_upcoming", "open")
    scan(client, admin, days=10)
    assert alerts_of(client, inst, "evc_visit_upcoming", "open") == []


# --- Fixes from the iteration 2 evaluation ------------------------------------------------


def test_a_visit_cannot_be_scheduled_in_the_past(client, world):
    app_id = case_at(client, world)
    yesterday = (utc_today() - timedelta(days=1)).isoformat()
    past = {"visit_date": yesterday, "panel": ["A. Rao"]}
    res = record_milestone(client, world["committee"], app_id, "visit_scheduled", body=past)
    assert res.status_code == 422 and "past" in res.json()["detail"]
    today = {"visit_date": utc_today().isoformat(), "panel": ["A. Rao"]}
    ok = record_milestone(client, world["committee"], app_id, "visit_scheduled", body=today)
    assert ok.status_code == 201  # today is allowed
    # Rescheduling is held to the same rule.
    again = record_milestone(client, world["committee"], app_id, "visit_scheduled", body=past)
    assert again.status_code == 422
    # No milestone row changed.
    assert current(client, world["committee"], app_id)[0]["data"]["date"] == today["visit_date"]


def test_a_visit_cannot_be_recorded_as_done_before_the_day_it_was_booked_for(client, world):
    app_id, committee = case_at(client, world), world["committee"]
    booked = utc_today() + timedelta(days=5)
    body = {"visit_date": booked.isoformat(), "panel": ["A. Rao"]}
    assert (
        record_milestone(client, committee, app_id, "visit_scheduled", body=body).status_code == 201
    )
    # Today is before the booked day: the record would contradict the schedule.
    early = record_milestone(client, committee, app_id, "visit_completed")
    assert early.status_code == 422
    assert (
        "reschedule" in early.json()["detail"]
        and booked.strftime("%d %b %Y") in early.json()["detail"]
    )
    assert current(client, committee, app_id)[1]["status"] == "pending"  # nothing was recorded
    assert event_rows(app_id, "milestone_completed")[-1].payload["kind"] == "visit_scheduled"
    # Booking it for today makes the same record truthful.
    today = {"visit_date": utc_today().isoformat(), "panel": ["A. Rao"]}
    assert (
        record_milestone(client, committee, app_id, "visit_scheduled", body=today).status_code
        == 201
    )
    assert record_milestone(client, committee, app_id, "visit_completed").status_code == 201
    # And a hearing is held to the same rule.
    sac = case_at(client, world, "new_programme")
    complete_milestones(client, committee, sac)
    assert advance(client, world["reviewer"], sac).status_code == 202
    later = {"hearing_date": booked.isoformat(), "panel": ["C. Nair"]}
    assert (
        record_milestone(client, committee, sac, "hearing_scheduled", body=later).status_code == 201
    )
    assert record_milestone(client, committee, sac, "hearing_held").status_code == 422


def alert_types(app_id, audience=None):
    with SessionLocal() as db:
        from app.models import Alert

        rows = db.scalars(select(Alert).where(Alert.application_id == app_id))
        return {a.alert_type for a in rows if a.status.value != "resolved"}


def scan_at(days: int, start: datetime | None = None) -> None:
    from app.monitoring.scan import scan_all

    with SessionLocal() as db:
        scan_all(db, (start or datetime.now(UTC)) + timedelta(days=days))
        db.commit()


def test_the_review_sla_is_not_raised_for_committee_stages(client, world):
    app_id = case_at(client, world)
    scan_at(6)
    types = alert_types(app_id)
    assert "review_sla" not in types  # that is the reviewer's alert
    assert "committee_stage_sla" in types
    mine = get(client, world["committee"], "alerts")
    assert [a["alert_type"] for a in mine] == ["committee_stage_sla"]
    assert mine[0]["audience"] == "committee" and "Committee stage due by" in mine[0]["title"]
    reviewer_alerts = [a["alert_type"] for a in get(client, world["reviewer"], "alerts")]
    assert "review_sla" not in reviewer_alerts


def test_a_milestone_deadline_replaces_the_stage_deadline_instead_of_duplicating_it(client, world):
    app_id = case_at(client, world)
    scan_at(6)
    assert "committee_stage_sla" in alert_types(app_id)
    scan_at(9)  # the visit milestone is now inside its notice window
    types = alert_types(app_id)
    assert "milestone_due" in types and "committee_stage_sla" not in types


def test_the_reviewer_still_gets_the_sla_in_reviewer_stages(client, world):
    app_id = create(client, world["inst"])
    submit(client, world["inst"], app_id)
    scan_at(6)
    assert alert_types(app_id) >= {"review_sla"}
    assert "committee_stage_sla" not in alert_types(app_id)


def test_the_complete_flag_still_reads_true_after_the_case_leaves_the_stage(client, world):
    app_id = case_at(client, world)
    assert view(client, world["committee"], app_id)["complete"] is False
    complete_milestones(client, world["committee"], app_id)
    assert view(client, world["committee"], app_id)["complete"] is True
    assert advance(client, world["committee"], app_id).status_code == 202
    after = view(client, world["reviewer"], app_id)
    assert after["stage"] is None and after["missing"] == []
    assert after["complete"] is True


def test_the_institution_never_sees_the_admins_route_override_reason_or_name(client, world):
    app_id = create(client, world["inst"])
    reason = "Visit needed for the demo."
    res = post(
        client,
        world["admin"],
        f"applications/{app_id}/route",
        {"route": "scrutiny_evc", "reason": reason},
    )
    assert res.status_code == 200
    staff = get(client, world["admin"], f"applications/{app_id}")["routing"]
    assert (
        staff["overridden"] and staff["override_reason"] == reason and staff["overridden_by_name"]
    )
    detail = get(client, world["inst"], f"applications/{app_id}")["routing"]
    assert detail["overridden"] is True
    assert detail["override_reason"] is None and detail["overridden_by"] is None
    assert detail["overridden_by_name"] is None
    for path in (
        f"applications/{app_id}",
        f"applications/{app_id}/workflow",
        "applications",
        "queues",
    ):
        assert reason not in hit(client, world["inst"], path).text, path
    events = get(client, world["inst"], f"applications/{app_id}/workflow")["events"]
    overridden = [e for e in events if e["event_type"] == "route_overridden"]
    assert overridden and overridden[0]["actor"] is None
    assert set(overridden[0]["payload"]) == {"previous_route", "route"}
    staff_events = get(client, world["admin"], f"applications/{app_id}/workflow")["events"]
    assert any(e["payload"].get("reason") == reason for e in staff_events)
