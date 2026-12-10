"""Mock government integrations: deterministic, labelled, audited, never able to break a case."""

# ruff: noqa: F811  (tests take the `case` fixture they import from test_workflow)
import uuid
from datetime import UTC, datetime, timedelta

import pymupdf
import pytest
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.integrations import IntegrationError, call, digilocker, esign, nsws
from app.models import Application, NotificationDelivery, WorkflowEvent
from app.models.enums import DeliveryStatus, UserRole
from app.notifications import notify
from app.notifications.channels import enabled_channels
from app.notifications.delivery import deliver_pending
from tests.conftest import auth_headers, recommend_and_decide
from tests.test_applications import NEW_APP
from tests.test_queues import clear_scrutiny
from tests.test_workflow import APPROVE, case, get  # noqa: F401  (the fixture)


def integration_events() -> list[WorkflowEvent]:
    with SessionLocal() as db:
        rows = db.scalars(
            select(WorkflowEvent)
            .where(WorkflowEvent.event_type == "integration_call")
            .order_by(WorkflowEvent.created_at)
        ).all()
        return list(rows)


def remote(monkeypatch, adapter: str, mode: str = "sandbox", configured: bool = False) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, f"{adapter}_mode", mode)
    if configured:
        monkeypatch.setattr(settings, f"{adapter}_base_url", "https://example.invalid")
        monkeypatch.setattr(settings, f"{adapter}_api_key", "not-a-real-key")


def approve(client, reviewer, authority, app_id):
    clear_scrutiny(client, reviewer, app_id)
    return recommend_and_decide(client, reviewer, authority, app_id, APPROVE)


def set_declared(app_id: str, **values) -> None:
    with SessionLocal() as db:
        application = db.get(Application, app_id)
        application.declared = {**application.declared, **values}
        db.commit()


def test_mock_outputs_are_deterministic_and_labelled():
    lookup = nsws.lookup("NSW-100200")
    assert lookup == nsws.lookup("NSW-100200")
    assert lookup["mock"] is True and lookup["project"].startswith("MOCK project ")
    ack = nsws.push_status("NSW-100200", "approved", "EoA/2026-27/ABC123")
    assert ack == nsws.push_status("NSW-100200", "approved", "EoA/2026-27/ABC123")
    sig = esign.sign("ab" * 32, "Ravi Kumar")
    assert sig == esign.sign("ab" * 32, "Ravi Kumar")
    assert sig["mock"] is True and "not legally valid" in sig["certificate"]["subject"]
    first = digilocker.fetch("digilocker://mock/tnfrs/fire_noc")
    assert first["data"].startswith(b"%PDF")
    assert first["data"] == digilocker.fetch("digilocker://mock/tnfrs/fire_noc")["data"]
    assert first["issuer"] == "tnfrs" and first["mock"] is True


@pytest.mark.parametrize(
    "uri",
    [
        "https://example.com/fire_noc",
        "digilocker://mock/tnfrs/passport",
        "digilocker://x",
        "digilocker://mock/tnfrs/fire_noc\n",  # a trailing newline must not match
    ],
)
def test_unknown_digilocker_uris_are_errors(uri):
    with pytest.raises(IntegrationError):
        digilocker.fetch(uri)


def test_remote_modes_without_settings_are_not_configured(monkeypatch):
    remote(monkeypatch, "nsws")
    with SessionLocal() as db:
        result = call(db, "nsws", "lookup", nsws.lookup, nsws_id="NSW-100200")
        db.commit()
    assert result is None
    (event,) = integration_events()
    assert event.payload["outcome"] == "error"
    assert "not configured" in event.payload["error"]


def test_remote_modes_with_settings_say_the_contract_is_pending(monkeypatch):
    remote(monkeypatch, "nsws", configured=True)
    with SessionLocal() as db:
        assert call(db, "nsws", "lookup", nsws.lookup, nsws_id="NSW-100200") is None
        db.commit()
    (event,) = integration_events()
    assert "pending onboarding" in event.payload["error"]


def test_every_call_is_audited_once_with_its_mode_and_outcome():
    with SessionLocal() as db:
        result = call(db, "nsws", "lookup", nsws.lookup, nsws_id="NSW-100200")
        db.commit()
    assert result["mock"] is True
    (event,) = integration_events()
    payload = event.payload
    assert payload["adapter"] == "nsws" and payload["mode"] == "mock"
    assert payload["outcome"] == "ok" and payload["error"] is None
    assert len(payload["request_id"]) == 32


def test_calls_over_the_limit_are_rate_limited(monkeypatch):
    monkeypatch.setattr(get_settings(), "integration_calls_per_minute", 1)
    for _ in range(2):
        with SessionLocal() as db:
            call(db, "esign", "sign", esign.sign, payload_sha256="ab" * 32, signer="A")
            db.commit()
    outcomes = [e.payload["outcome"] for e in integration_events()]
    assert outcomes == ["ok", "rate_limited"]


def test_a_broken_nsws_never_fails_case_creation(client, make_user, monkeypatch):
    remote(monkeypatch, "nsws")
    institution = make_user(UserRole.INSTITUTION)
    body = {**NEW_APP, "declared": {**NEW_APP["declared"], "nsws_id": "NSW-100200"}}
    res = client.post("/api/applications", json=body, headers=auth_headers(institution))
    assert res.status_code == 201, res.text
    assert res.json()["declared"]["nsws_id"] == "NSW-100200"
    assert any(e.payload["outcome"] == "error" for e in integration_events())


def test_nsws_ids_are_validated(client, make_user):
    institution = make_user(UserRole.INSTITUTION)
    body = {**NEW_APP, "declared": {**NEW_APP["declared"], "nsws_id": "no good!"}}
    assert (
        client.post("/api/applications", json=body, headers=auth_headers(institution)).status_code
        == 422
    )


def test_a_broken_nsws_never_stops_a_decision(client, case, authority, monkeypatch):  # noqa: F811
    _, reviewer, app_id = case
    remote(monkeypatch, "nsws")
    set_declared(app_id, nsws_id="NSW-100200")
    assert approve(client, reviewer, authority, app_id).status_code == 202
    assert get(client, reviewer, f"applications/{app_id}")["status"] == "approved"
    pushes = [e for e in integration_events() if e.payload["op"] == "push_status"]
    assert [e.payload["outcome"] for e in pushes] == ["error"]


def test_a_decision_pushes_status_to_nsws_in_mock_mode(client, case, authority):  # noqa: F811
    _, reviewer, app_id = case
    set_declared(app_id, nsws_id="NSW-100200")
    assert approve(client, reviewer, authority, app_id).status_code == 202
    pushes = [e for e in integration_events() if e.payload["op"] == "push_status"]
    assert [e.payload["outcome"] for e in pushes] == ["ok"]
    assert str(pushes[0].application_id) == app_id


def test_without_an_nsws_id_nothing_is_pushed(client, case, authority):  # noqa: F811
    _, reviewer, app_id = case
    assert approve(client, reviewer, authority, app_id).status_code == 202
    assert not [e for e in integration_events() if e.payload["op"] == "push_status"]


def test_sandes_is_off_by_default_and_joins_the_outbox_when_on(monkeypatch):
    assert [c.name for c in enabled_channels()] == ["dev_mailbox"]
    monkeypatch.setattr(get_settings(), "sandes_mode", "mock")
    assert [c.name for c in enabled_channels()] == ["dev_mailbox", "sandes"]


def test_a_failing_sandes_leaves_the_email_delivered(monkeypatch, make_user):
    settings = get_settings()
    monkeypatch.setattr(settings, "sandes_mode", "sandbox")
    monkeypatch.setattr(settings, "notify_max_attempts", 2)
    user = make_user(UserRole.REVIEWER)
    with SessionLocal() as db:
        notify(db, "test", [user], title="Hello", body="Body", dedupe_key="sandes-1")
        db.commit()
    now = datetime.now(UTC)
    with SessionLocal() as db:
        result = deliver_pending(db, now)
    assert (result.sent, result.failed) == (1, 1)
    with SessionLocal() as db:
        result = deliver_pending(db, now + timedelta(days=1))
        rows = {d.channel: (d.status, d.attempts) for d in db.scalars(select(NotificationDelivery))}
    assert result.dead == 1
    assert rows == {"dev_mailbox": (DeliveryStatus.SENT, 1), "sandes": (DeliveryStatus.DEAD, 2)}


def test_digilocker_fetch_creates_a_document_with_its_source(client, make_user):
    institution = make_user(UserRole.INSTITUTION)
    app = client.post("/api/applications", json=NEW_APP, headers=auth_headers(institution)).json()
    body = {"uri": "digilocker://mock/tnfrs/fire_noc", "doc_type": "fire_noc"}
    res = client.post(
        f"/api/applications/{app['id']}/documents/digilocker",
        json=body,
        headers=auth_headers(institution),
    )
    assert res.status_code == 201, res.text
    assert res.json()["source"] == "Fetched from DigiLocker (mock)"
    assert res.json()["doc_type"] == "fire_noc"


def test_a_bad_digilocker_uri_is_a_502_and_writes_no_document(client, make_user):
    institution = make_user(UserRole.INSTITUTION)
    app = client.post("/api/applications", json=NEW_APP, headers=auth_headers(institution)).json()
    body = {"uri": "digilocker://mock/tnfrs/passport", "doc_type": "fire_noc"}
    res = client.post(
        f"/api/applications/{app['id']}/documents/digilocker",
        json=body,
        headers=auth_headers(institution),
    )
    assert res.status_code == 502
    assert get(client, institution, f"applications/{app['id']}")["documents"] == []
    assert [e.payload["outcome"] for e in integration_events()] == ["error"]


def test_digilocker_fetch_is_refused_once_the_case_is_locked(client, case):  # noqa: F811
    institution, _, app_id = case
    body = {"uri": "digilocker://mock/tnfrs/fire_noc", "doc_type": "fire_noc"}
    res = client.post(
        f"/api/applications/{app_id}/documents/digilocker",
        json=body,
        headers=auth_headers(institution),
    )
    assert res.status_code == 409


def test_esign_needs_an_approved_case_and_only_the_authority(client, case, authority):  # noqa: F811
    _, reviewer, app_id = case
    url = f"/api/applications/{app_id}/approval-order/esign"
    assert client.post(url, headers=auth_headers(authority)).status_code == 409
    assert approve(client, reviewer, authority, app_id).status_code == 202
    assert client.post(url, headers=auth_headers(reviewer)).status_code == 403
    res = client.post(url, headers=auth_headers(authority))
    assert res.status_code == 200, res.text
    assert res.json()["esign"]["mock"] is True
    assert client.post(url, headers=auth_headers(authority)).status_code == 409
    assert get(client, reviewer, f"applications/{app_id}")["status"] == "approved"


def test_the_approval_order_is_deterministic_and_only_for_approved_cases(
    client,
    case,  # noqa: F811
    authority,
):
    _, reviewer, app_id = case
    url = f"/api/applications/{app_id}/approval-order.pdf"
    assert client.get(url, headers=auth_headers(reviewer)).status_code == 409
    assert approve(client, reviewer, authority, app_id).status_code == 202
    first = client.get(url, headers=auth_headers(reviewer))
    assert first.status_code == 200 and first.content.startswith(b"%PDF")
    assert first.content == client.get(url, headers=auth_headers(reviewer)).content
    text = "".join(page.get_text() for page in pymupdf.open(stream=first.content))
    assert "not an official AICTE record" in text


def test_the_integrations_status_is_admin_only_and_lists_five_adapters(client, make_user):
    admin = make_user(UserRole.ADMIN)
    reviewer = make_user(UserRole.REVIEWER)
    assert client.get("/api/integrations/status", headers=auth_headers(reviewer)).status_code == 403
    body = get(client, admin, "integrations/status")
    names = ["nsws", "digilocker", "esign", "sandes", "payments"]
    assert [a["adapter"] for a in body["adapters"]] == names
    assert all(a["mode"] == "mock" for a in body["adapters"] if a["adapter"] != "sandes")
    assert body["adapters"][3]["mode"] == "off"
    assert body["notice"] == "Mock integrations - no real government access"


def test_a_normal_upload_named_like_a_fetch_has_no_source(client, make_user):
    institution = make_user(UserRole.INSTITUTION)
    app = client.post("/api/applications", json=NEW_APP, headers=auth_headers(institution)).json()
    pdf = digilocker.fetch("digilocker://mock/tnfrs/fire_noc")["data"]
    files = {"file": ("digilocker_tnfrs_fire_noc.pdf", pdf, "application/pdf")}
    res = client.post(
        f"/api/applications/{app['id']}/documents",
        files=files,
        data={"doc_type": "fire_noc"},
        headers=auth_headers(institution),
    )
    assert res.status_code == 201, res.text
    assert res.json()["source"] is None


def test_the_limit_is_per_institution(monkeypatch):
    monkeypatch.setattr(get_settings(), "integration_calls_per_minute", 1)
    first, second = uuid.uuid4(), uuid.uuid4()
    for institution in (first, first, second):
        with SessionLocal() as db:
            call(
                db,
                "esign",
                "sign",
                esign.sign,
                institution_id=institution,
                payload_sha256="ab" * 32,
                signer="A",
            )
            db.commit()
    assert [e.payload["outcome"] for e in integration_events()] == ["ok", "rate_limited", "ok"]


def test_digilocker_over_the_limit_is_a_429(client, make_user, monkeypatch):
    monkeypatch.setattr(get_settings(), "integration_calls_per_minute", 1)
    institution = make_user(UserRole.INSTITUTION)
    app = client.post("/api/applications", json=NEW_APP, headers=auth_headers(institution)).json()
    url = f"/api/applications/{app['id']}/documents/digilocker"
    body = {"uri": "digilocker://mock/tnfrs/fire_noc", "doc_type": "fire_noc"}
    assert client.post(url, json=body, headers=auth_headers(institution)).status_code == 201
    res = client.post(url, json=body, headers=auth_headers(institution))
    assert res.status_code == 429
    assert (
        res.json()["detail"] == "Too many requests to the DigiLocker mock; try again in a minute."
    )
