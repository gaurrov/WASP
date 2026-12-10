import uuid
from pathlib import Path

import pytest
from sqlalchemy import func, select

from app.db import SessionLocal
from app.lease import rule_params
from app.models import (
    Application,
    ComplianceRule,
    Finding,
    RegulatoryChunk,
    RegulatorySource,
    WorkflowEvent,
)
from app.models.enums import RuleStatus, UserRole
from app.rules import engine
from app.rules.engine import active_rules, check_params, sync_rules
from tests.conftest import auth_headers
from tests.test_rules import evaluated  # noqa: F401  (fixture)

RATIO = "FAC-RATIO-001"
LEASE = "LAND-LEASE-001"
INTERNAL = "FAC-DECL-001"
PROPOSED_PARAMS = {"max_students_per_faculty": 25, "programme_years": 4}
REASON = "Testing a looser ratio for the rule-change flow"


def propose(client, admin, code=RATIO, **body):
    body.setdefault("params", PROPOSED_PARAMS if code == RATIO else None)
    body.setdefault("reason", REASON)
    return client.post(f"/api/rules/{code}/proposals", json=body, headers=auth_headers(admin))


def live_rule(client, admin, code=RATIO) -> dict:
    rules = client.get("/api/rules", headers=auth_headers(admin)).json()
    live = [r for r in rules if r["rule_code"] == code and r["status"] in ("draft", "approved")]
    return max(live, key=lambda r: r["version"])


def make_chunk(source_type: str = "handbook") -> uuid.UUID:
    """A clause in the test database only. Its text is invented; no real norm is loaded."""
    with SessionLocal() as db:
        source = RegulatorySource(
            title="Test handbook",
            source_type=source_type,
            version="test",
            sha256="0" * 64,
            storage_key="test/handbook.pdf",
        )
        db.add(source)
        db.flush()
        chunk = RegulatoryChunk(source_id=source.id, text="Test clause text", page=1)
        db.add(chunk)
        db.commit()
        return chunk.id


def counts() -> tuple[int, int, int]:
    with SessionLocal() as db:
        return (
            db.scalar(select(func.count(Finding.id))),
            db.scalar(select(func.count(WorkflowEvent.id))),
            db.scalar(select(func.count(ComplianceRule.id))),
        )


# --- check_params (pure) -------------------------------------------------------------------

BASE = {"max_students_per_faculty": 20, "programme_years": 4, "warning_days": [365, 180]}


@pytest.mark.parametrize(
    "new",
    [
        {"max_students_per_faculty": 15, "programme_years": 4, "warning_days": [365, 180]},
        {"max_students_per_faculty": 15.5, "programme_years": 4, "warning_days": [1, 2]},
    ],
)
def test_check_params_accepts_same_shape(new):
    assert check_params(BASE, new) is None


@pytest.mark.parametrize(
    "new",
    [
        {"max_students_per_faculty": 15, "programme_years": 4},  # missing key
        {"max_students_per_faculty": 15, "programme_years": 4, "warning_days": [1], "x": 1},
        {"max_students_per_faculty": "15", "programme_years": 4, "warning_days": [1, 2]},
        {"max_students_per_faculty": True, "programme_years": 4, "warning_days": [1, 2]},
        {"max_students_per_faculty": -1, "programme_years": 4, "warning_days": [1, 2]},
        {"max_students_per_faculty": 15, "programme_years": 4, "warning_days": [1, 2, 3]},
        {"max_students_per_faculty": None, "programme_years": 4, "warning_days": [1, 2]},
    ],
)
def test_check_params_rejects_bad_shape(new):
    assert check_params(BASE, new) is not None


def test_check_params_rejects_changed_doc_type_or_field():
    base = {"doc_type": "faculty_list", "field": "faculty_count", "limit": 1}
    assert check_params(base, {**base, "doc_type": "land_document"}) is not None
    assert check_params(base, {**base, "field": "other"}) is not None


def test_check_params_recurses_into_nested_dicts():
    base = {"course_years": {"be": 4, "mtech": 2}}
    assert check_params(base, {"course_years": {"be": 3, "mtech": 2}}) is None
    assert check_params(base, {"course_years": {"be": 3}}) is not None
    assert check_params(base, {"course_years": {"be": "4", "mtech": 2}}) is not None


# --- proposals, approval and rejection -----------------------------------------------------


def test_same_admin_cannot_approve_own_proposal(client, make_user):
    admin = make_user(UserRole.ADMIN)
    proposal = propose(client, admin).json()
    res = client.post(f"/api/rules/{proposal['id']}/approve", json={}, headers=auth_headers(admin))
    assert res.status_code == 403


def test_second_admin_approval_makes_the_new_version_live(client, make_user, make_institution):
    proposer, second = make_user(UserRole.ADMIN), make_user(UserRole.ADMIN)
    proposal = propose(client, proposer)
    assert proposal.status_code == 201, proposal.text
    body = proposal.json()
    assert body["status"] == "proposed"
    assert body["version"] == 2

    approved = client.post(
        f"/api/rules/{body['id']}/approve", json={}, headers=auth_headers(second)
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "draft"  # regulatory rule with no verified clause
    assert live_rule(client, second)["version"] == 2

    with SessionLocal() as db:  # a case with no findings yet picks up the new version
        fresh = Application(
            institution_id=make_institution().id,
            application_type="extension_of_approval",
            academic_year="2026-27",
        )
        db.add(fresh)
        db.flush()
        ratio = [r for r in active_rules(db, fresh) if r.rule_code == RATIO]
        assert [r.version for r in ratio] == [2]


def test_internal_rule_proposal_starts_approved(client, make_user):
    proposer, second = make_user(UserRole.ADMIN), make_user(UserRole.ADMIN)
    body = propose(client, proposer, code=INTERNAL, title="Declared faculty, reworded").json()
    approved = client.post(
        f"/api/rules/{body['id']}/approve", json={}, headers=auth_headers(second)
    )
    assert approved.json()["status"] == "approved"


def test_proposal_with_clause_is_cited_and_approved(client, make_user):
    proposer, second = make_user(UserRole.ADMIN), make_user(UserRole.ADMIN)
    chunk_id = make_chunk()
    body = propose(client, proposer, chunk_id=str(chunk_id)).json()
    assert body["source_id"] and body["source_page"] == 1
    approved = client.post(
        f"/api/rules/{body['id']}/approve", json={}, headers=auth_headers(second)
    )
    assert approved.json()["status"] == "approved"


def test_clause_on_internal_rule_is_refused(client, make_user):
    admin = make_user(UserRole.ADMIN)
    res = propose(client, admin, code=INTERNAL, chunk_id=str(make_chunk()))
    assert res.status_code == 409


@pytest.mark.parametrize(
    "params",
    [
        {"max_students_per_faculty": 15},  # missing key
        {"max_students_per_faculty": "15", "programme_years": 4},  # wrong type
        {"max_students_per_faculty": 15, "programme_years": 4, "doc_type": "x"},  # extra key
    ],
)
def test_bad_params_are_refused(client, make_user, params):
    admin = make_user(UserRole.ADMIN)
    assert propose(client, admin, params=params).status_code == 422


def test_unchanged_proposal_is_refused(client, make_user):
    admin = make_user(UserRole.ADMIN)
    base = live_rule(client, admin)["params"]
    assert propose(client, admin, params=base).status_code == 422


def test_unknown_rule_code_is_404(client, make_user):
    admin = make_user(UserRole.ADMIN)
    assert propose(client, admin, code="NO-SUCH-001").status_code == 404


def test_one_pending_proposal_per_code_then_reject_keeps_the_row(client, make_user):
    proposer, other = make_user(UserRole.ADMIN), make_user(UserRole.ADMIN)
    first = propose(client, proposer).json()
    assert propose(client, other).status_code == 409

    rejected = client.post(
        f"/api/rules/{first['id']}/reject",
        json={"reason": "Not yet supported by the handbook"},
        headers=auth_headers(other),
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    approve = client.post(f"/api/rules/{first['id']}/approve", json={}, headers=auth_headers(other))
    assert approve.status_code == 409


def test_proposal_for_stale_base_cannot_be_approved(client, make_user, tmp_path, monkeypatch):
    proposer, second = make_user(UserRole.ADMIN), make_user(UserRole.ADMIN)
    proposal = propose(client, proposer).json()

    # YAML publishes version 3, so the pending version 2 is based on a superseded version.
    newer = tmp_path / "rules.yaml"
    newer.write_text(
        "- code: FAC-RATIO-001\n  version: 3\n  title: Faculty ratio\n"
        "  evaluator: student_faculty_ratio\n  severity: high\n  internal: false\n"
        "  params: {max_students_per_faculty: 20, programme_years: 4}\n"
        "  required_evidence: [faculty_list.faculty_count]\n"
    )
    monkeypatch.setattr(engine, "RULES_FILE", Path(newer))
    with SessionLocal() as db:
        sync_rules(db)

    res = client.post(f"/api/rules/{proposal['id']}/approve", json={}, headers=auth_headers(second))
    assert res.status_code == 409
    assert "stale" in res.json()["detail"].lower()


# --- guards and pinning --------------------------------------------------------------------


def test_verify_refuses_a_proposed_row(client, make_user):
    admin = make_user(UserRole.ADMIN)
    proposal = propose(client, admin).json()
    res = client.post(
        f"/api/rules/{proposal['id']}/verify",
        json={"chunk_id": str(make_chunk())},
        headers=auth_headers(admin),
    )
    assert res.status_code == 409


def test_lease_params_ignore_a_proposed_change(client, make_user):
    admin = make_user(UserRole.ADMIN)
    base = live_rule(client, admin, LEASE)["params"]
    new = {**base, "warning_days": [v + 1 for v in base["warning_days"]]}
    propose(client, admin, code=LEASE, params=new)
    with SessionLocal() as db:
        assert rule_params(db) == base


def test_evaluated_case_keeps_its_version_after_approval(client, make_user, evaluated):  # noqa: F811
    proposer, second = make_user(UserRole.ADMIN), make_user(UserRole.ADMIN)
    user, app, _ = evaluated
    url = f"/api/applications/{app['id']}"
    before = client.get(f"{url}/findings", headers=auth_headers(user)).json()
    assert [f["rule"]["version"] for f in before if f["rule"]["code"] == RATIO] == [1]

    body = propose(client, proposer).json()
    client.post(f"/api/rules/{body['id']}/approve", json={}, headers=auth_headers(second))
    reviewer = make_user(UserRole.REVIEWER)
    assert client.post(f"{url}/evaluate", headers=auth_headers(reviewer)).status_code == 202

    after = client.get(f"{url}/findings", headers=auth_headers(user)).json()
    assert [f["rule"]["version"] for f in after if f["rule"]["code"] == RATIO] == [1]
    assert len({f["rule"]["code"] for f in after}) == len(after)


# --- simulator -----------------------------------------------------------------------------


def test_simulate_reports_transitions_and_writes_nothing(client, make_user, evaluated):  # noqa: F811
    admin = make_user(UserRole.ADMIN)
    _, app, _ = evaluated
    body = propose(client, admin).json()

    before = counts()
    res = client.get(
        f"/api/rules/{body['id']}/simulate",
        params={"application_id": app["id"]},
        headers=auth_headers(admin),
    )
    assert res.status_code == 200, res.text
    data = res.json()
    assert data["transitions"] == {"fail->pass": 1}
    case = data["cases"][0]
    assert (case["base_status"], case["draft_status"]) == ("fail", "pass")
    assert counts() == before


def test_simulate_is_404_for_unknown_proposal(client, make_user):
    admin = make_user(UserRole.ADMIN)
    res = client.get(f"/api/rules/{uuid.uuid4()}/simulate", headers=auth_headers(admin))
    assert res.status_code == 404


# --- sync ----------------------------------------------------------------------------------


def test_sync_leaves_app_authored_rows_alone(client, make_user):
    admin = make_user(UserRole.ADMIN)
    proposal = propose(client, admin).json()
    with SessionLocal() as db:
        sync_rules(db)
        row = db.get(ComplianceRule, uuid.UUID(proposal["id"]))
        assert row.status == RuleStatus.PROPOSED
        assert row.params == PROPOSED_PARAMS


def test_yaml_version_clashing_with_app_row_fails_fast(client, make_user, tmp_path, monkeypatch):
    admin = make_user(UserRole.ADMIN)
    propose(client, admin)  # app-authored version 2
    clash = tmp_path / "rules.yaml"
    clash.write_text(
        "- code: FAC-RATIO-001\n  version: 2\n  title: Faculty ratio\n"
        "  evaluator: student_faculty_ratio\n  severity: high\n  internal: false\n"
        "  params: {max_students_per_faculty: 20, programme_years: 4}\n"
    )
    monkeypatch.setattr(engine, "RULES_FILE", Path(clash))
    with SessionLocal() as db, pytest.raises(ValueError, match="authored in the app"):
        sync_rules(db)


def test_audit_events_are_recorded_without_an_application(client, make_user):
    proposer, second = make_user(UserRole.ADMIN), make_user(UserRole.ADMIN)
    body = propose(client, proposer).json()
    client.post(f"/api/rules/{body['id']}/approve", json={}, headers=auth_headers(second))
    with SessionLocal() as db:
        events = db.scalars(
            select(WorkflowEvent.event_type).where(
                WorkflowEvent.event_type.in_(["rule_change_proposed", "rule_change_approved"]),
                WorkflowEvent.application_id.is_(None),
            )
        ).all()
    assert sorted(events) == ["rule_change_approved", "rule_change_proposed"]


def test_check_params_rejects_non_finite_numbers():
    for bad in (float("nan"), float("inf"), float("-inf")):
        message = check_params({"x": 1.0}, {"x": bad})
        assert message is not None and "finite" in message


def test_check_params_negative_only_rejected_when_base_is_not_negative():
    assert check_params({"x": -1}, {"x": -2}) is None
    assert "not be negative" in check_params({"x": 1}, {"x": -1})


def test_empty_title_or_norm_note_is_refused(client, make_user):
    admin = make_user(UserRole.ADMIN)
    assert propose(client, admin, title="").status_code == 422
    assert propose(client, admin, norm_note="").status_code == 422


def test_approval_refuses_a_non_handbook_clause(client, make_user):
    proposer, second = make_user(UserRole.ADMIN), make_user(UserRole.ADMIN)
    body = propose(client, proposer, chunk_id=str(make_chunk("test"))).json()
    res = client.post(f"/api/rules/{body['id']}/approve", json={}, headers=auth_headers(second))
    assert res.status_code == 422
    assert "Cite a handbook clause" in res.json()["detail"]
