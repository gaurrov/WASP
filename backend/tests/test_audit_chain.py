"""Tamper-evident audit trail: per-case and null hash chains, the verify endpoint, evidence pack."""

import hashlib
import io
import json
import zipfile
from datetime import date

import pytest
from sqlalchemy import select, text

from app import synthetic
from app.audit import GENESIS, record_event, verify_chain
from app.config import get_settings
from app.db import SessionLocal
from app.demo import ops
from app.models import WorkflowEvent
from app.models.enums import UserRole
from tests import test_reports as reports_tests
from tests.conftest import auth_headers
from tests.test_applications import upload
from tests.test_queues import create, submit
from tests.test_reports import case, export

world = reports_tests.world  # the fixture, shared with the report tests


def events(application_id):
    with SessionLocal() as db:
        rows = db.scalars(
            select(WorkflowEvent)
            .where(WorkflowEvent.application_id.is_(None) if application_id is None
                   else WorkflowEvent.application_id == application_id)
            .order_by(WorkflowEvent.seq)
        ).all()  # fmt: skip
        return [
            {
                "id": str(e.id),
                "seq": e.seq,
                "prev": e.prev_hash,
                "hash": e.hash,
                "event_type": e.event_type,
                "payload": e.payload,
            }
            for e in rows
        ]


def check(application_id):
    with SessionLocal() as db:
        return verify_chain(db, application_id)


def run_sql(sql, **params):
    with SessionLocal() as db:
        db.execute(text(sql), params)
        db.commit()


def doc_case(client, world):
    inst = world["institution"]("Documents University")
    user = world["make_user"](UserRole.INSTITUTION, institution=inst)
    app_id = create(client, user)
    pdf, _ = synthetic.fire_noc(date.today())
    doc = upload(client, user, app_id, pdf, doc_type="fire_noc").json()
    submit(client, user, app_id)
    return app_id, user, doc, pdf


def test_a_submitted_case_chains_from_genesis(client, world):
    app_id = case(client, world, "Chain One")
    rows = events(app_id)
    assert len(rows) >= 2
    assert [r["seq"] for r in rows] == list(range(1, len(rows) + 1))
    assert rows[0]["prev"] == GENESIS
    assert all(rows[i]["prev"] == rows[i - 1]["hash"] for i in range(1, len(rows)))
    assert check(app_id)["intact"] is True


def test_events_recorded_in_one_transaction_chain_in_order(client, world):
    app_id = case(client, world, "Burst One")
    with SessionLocal() as db:
        for n in range(3):
            record_event(db, "note_added", application_id=app_id, n=n)
        db.commit()
    rows = events(app_id)
    assert [r["payload"]["n"] for r in rows[-3:]] == [0, 1, 2]
    assert check(app_id)["intact"] is True


def test_the_null_chain_is_its_own_valid_chain(client, world):
    case(client, world, "Unrelated Case")  # its events must not leak into the null chain
    with SessionLocal() as db:
        record_event(db, "system_started")
        record_event(db, "system_stopped")
        db.commit()
    rows = events(None)
    assert [r["seq"] for r in rows] == [1, 2]
    assert rows[0]["prev"] == GENESIS
    assert check(None)["intact"] is True


def test_payloads_round_trip_through_jsonb_without_false_tampering():
    with SessionLocal() as db:
        record_event(
            db,
            "numbers",
            ratio=0.1,
            big=1e300,
            whole=2.0,
            small=1e-300,
            nested={"b": [1, 2.5, None, True], "a": "Ünïcode ✓"},
        )
        db.commit()
    assert check(None)["intact"] is True


def test_editing_a_payload_is_reported_at_that_event(client, world):
    app_id = case(client, world, "Edit One")
    target = events(app_id)[1]
    run_sql(
        "UPDATE workflow_events SET payload = payload || '{\"tampered\": true}'::jsonb "
        "WHERE id = :id",
        id=target["id"],
    )
    result = check(app_id)
    assert result["intact"] is False
    assert result["broken"]["event_id"] == target["id"]
    assert result["broken"]["seq"] == target["seq"]
    assert result["broken"]["expected"] != result["broken"]["stored"]


def test_deleting_a_middle_event_breaks_the_next_link(client, world):
    app_id = case(client, world, "Delete One")
    rows = events(app_id)
    run_sql("DELETE FROM workflow_events WHERE id = :id", id=rows[1]["id"])
    result = check(app_id)
    assert result["intact"] is False
    assert result["broken"]["seq"] == rows[2]["seq"]


def test_verify_endpoint_access_for_one_case(client, world, make_user):
    app_id = case(client, world, "Access One")
    url = "/api/reports/audit/verify"
    inst_user = world["make_user"](UserRole.INSTITUTION, institution=world["institution"]("X"))
    assert export(client, inst_user, "audit/verify", application_id=app_id).status_code == 403
    stranger = make_user(UserRole.COMMITTEE_OFFICER)
    assert export(client, stranger, "audit/verify", application_id=app_id).status_code == 404
    res = client.get(
        url, params={"application_id": app_id}, headers=auth_headers(world["reviewer"])
    )
    assert res.status_code == 200
    assert res.json()["intact"] is True
    assert res.json()["documents"]["mismatched"] == []


def test_verify_whole_log_is_admin_only(client, world):
    case(client, world, "Whole Log One")
    url = "/api/reports/audit/verify"
    assert client.get(url, headers=auth_headers(world["reviewer"])).status_code == 403
    res = client.get(url, headers=auth_headers(world["admin"]))
    assert res.status_code == 200
    body = res.json()
    assert body["intact"] is True
    assert body["chains"] >= 1
    assert body["events"] >= 2


def test_a_changed_document_hash_is_listed_as_mismatched(client, world):
    app_id, user, doc, _ = doc_case(client, world)
    url = "/api/reports/audit/verify"
    run_sql("UPDATE documents SET sha256 = :h WHERE id = :id", h="f" * 64, id=doc["id"])
    res = client.get(
        url, params={"application_id": app_id}, headers=auth_headers(world["reviewer"])
    )
    body = res.json()
    assert body["documents"]["checked"] >= 1
    assert [m["id"] for m in body["documents"]["mismatched"]] == [doc["id"]]
    assert body["intact"] is False


def test_evidence_pack_has_the_case_record_and_document_hashes(client, world):
    app_id, user, doc, _ = doc_case(client, world)
    url = f"/api/reports/applications/{app_id}/evidence-pack.zip"
    res = client.get(url, params={"files": "false"}, headers=auth_headers(world["reviewer"]))
    assert res.status_code == 200
    assert res.headers["cache-control"] == "no-store"
    zf = zipfile.ZipFile(io.BytesIO(res.content))
    names = set(zf.namelist())
    assert {"case.json", "events.json", "findings.json", "documents.json"} <= names
    assert "verification.json" in names
    assert not any(n.startswith("files/") for n in names)
    documents = json.loads(zf.read("documents.json"))
    assert [d["sha256"] for d in documents] == [doc["sha256"]]
    events_json = json.loads(zf.read("events.json"))
    assert events_json[-1]["event_type"] == "evidence_pack_exported"


def test_evidence_pack_with_files_includes_the_bytes(client, world):
    app_id, user, doc, pdf = doc_case(client, world)
    url = f"/api/reports/applications/{app_id}/evidence-pack.zip"
    res = client.get(url, params={"files": "true"}, headers=auth_headers(world["reviewer"]))
    zf = zipfile.ZipFile(io.BytesIO(res.content))
    member = next(n for n in zf.namelist() if n.startswith(f"files/{doc['id']}-"))
    assert hashlib.sha256(zf.read(member)).hexdigest() == doc["sha256"]


def test_evidence_pack_is_staff_only(client, world):
    app_id, user, _, _ = doc_case(client, world)
    url = f"/api/reports/applications/{app_id}/evidence-pack.zip"
    assert client.get(url, headers=auth_headers(user)).status_code == 403


def test_tamper_refuses_outside_dev(monkeypatch):
    monkeypatch.setattr(get_settings(), "env", "production")
    with pytest.raises(SystemExit):
        ops.tamper()
