"""Illustrative fee and deposit ledger: integer paise, append-only, audited, and never decisive.

Every amount in fees.yaml is a placeholder, so these tests check the mechanics, not the numbers.
"""

# ruff: noqa: F811  (the `case` fixture is imported from test_workflow)
import csv
import dataclasses
import io
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app import fees
from app.api.fees import DISCLAIMER, PAYMENT_NOTICE
from app.audit import verify_chain
from app.checklists import APPLICATION_TYPES
from app.config import get_settings
from app.db import SessionLocal
from app.demo import ops
from app.integrations.payments import charge
from app.main import app as fastapi_app
from app.models import Application, FeeEntry, WorkflowEvent
from app.models.enums import ApplicationStatus, UserRole
from tests.conftest import auth_headers
from tests.test_applications import NEW_APP
from tests.test_integrations import approve, remote
from tests.test_workflow import case, get, post  # noqa: F401  (the fixture)

KEY = "pay-attempt-0001"


def spec(**changes) -> dict:
    base = {
        "code": "FEE-X",
        "version": 1,
        "status": "active",
        "application_type": "new_programme",
        "fee_paise": 100,
        "deposit_paise": 0,
        "norm_note": "Illustrative amounts, not AICTE's fee schedule.",
    }
    return {**base, **changes}


def ledger(client, user, app_id: str) -> dict:
    return get(client, user, f"applications/{app_id}/fees")


def entry_kinds(client, user, app_id: str) -> list[str]:
    return [e["kind"] for e in ledger(client, user, app_id)["entries"]]


def pay(client, user, app_id: str, key: str = KEY):
    return client.post(
        f"/api/applications/{app_id}/fees/pay",
        headers={**auth_headers(user), "Idempotency-Key": key},
    )


def admin_entry(client, admin, app_id: str, kind: str, amount: int, reason: str = "Test entry"):
    return post(
        client,
        admin,
        f"applications/{app_id}/fees/entries",
        {"kind": kind, "amount_paise": amount, "reason": reason},
    )


def set_case(app_id: str, **values) -> None:
    with SessionLocal() as db:
        application = db.get(Application, uuid.UUID(app_id))
        for field, value in values.items():
            setattr(application, field, value)
        db.commit()


# --- Schedule (no database) ---------------------------------------------------------------


@pytest.mark.parametrize("bad", [12.5, "100", True, -1, None])
def test_fee_amounts_must_be_non_negative_integer_paise(bad):
    with pytest.raises(ValueError):
        fees.parse_schedule([spec(fee_paise=bad)])


@pytest.mark.parametrize("bad", [12.5, "100", True, -1, None])
def test_deposit_amounts_must_be_non_negative_integer_paise(bad):
    with pytest.raises(ValueError):
        fees.parse_schedule([spec(deposit_paise=bad)])


def test_every_fee_entry_needs_a_norm_note():
    with pytest.raises(ValueError):
        fees.parse_schedule([spec(norm_note="")])


def test_duplicate_code_and_version_is_rejected():
    with pytest.raises(ValueError):
        fees.parse_schedule([spec(), spec()])


def test_unknown_application_type_is_rejected():
    with pytest.raises(ValueError):
        fees.parse_schedule([spec(application_type="no_such_type")])


def test_the_shipped_schedule_is_illustrative_and_prices_every_type():
    rules = fees.load_schedule()
    assert {r.application_type for r in rules if r.status == "active"} == set(APPLICATION_TYPES)
    assert all(r.provisional for r in rules)
    assert all("Illustrative" in r.norm_note for r in rules)


def test_a_fee_schedule_entry_can_be_read_by_code_and_version():
    current = fees.current_for("extension_of_approval")
    assert current is not None and current.version == 1
    assert fees.by_version(current.code, 1) == current
    assert fees.by_version(current.code, 99) is None


# --- Submission and deposit ---------------------------------------------------------------


def test_first_submission_raises_one_fee_due_with_the_schedule_version(client, case):  # noqa: F811
    institution, _, app_id = case
    body = get(client, institution, f"applications/{app_id}/fees")
    (entry,) = body["entries"]
    rule = fees.current_for("extension_of_approval")
    assert entry["kind"] == "fee_due"
    assert entry["amount_paise"] == rule.fee_paise
    assert (entry["schedule_code"], entry["schedule_version"]) == (rule.code, rule.version)
    assert body["summary"]["due_paise"] == rule.fee_paise


def test_raising_a_fee_twice_adds_nothing(client, case):  # noqa: F811
    institution, _, app_id = case
    with SessionLocal() as db:
        application = db.get(Application, uuid.UUID(app_id))
        assert fees.raise_fee_due(db, application, institution.id) is None
        db.commit()
    assert entry_kinds(client, institution, app_id) == ["fee_due"]


def test_a_new_schedule_version_leaves_existing_cases_alone(
    client,
    case,
    authority,
    monkeypatch,  # noqa: F811
):
    institution, reviewer, app_id = case
    before = ledger(client, institution, app_id)["summary"]["due_paise"]
    v1 = fees.current_for("extension_of_approval")
    v2 = dataclasses.replace(v1, version=2, fee_paise=v1.fee_paise + 7, deposit_paise=9999)
    monkeypatch.setattr(fees, "load_schedule", lambda: (v1, v2))
    second = client.post("/api/applications", json=NEW_APP, headers=auth_headers(institution))
    client.post(
        f"/api/applications/{second.json()['id']}/submit", headers=auth_headers(institution)
    )
    new_due = ledger(client, institution, second.json()["id"])["entries"][0]
    assert new_due["schedule_version"] == 2 and new_due["amount_paise"] == v2.fee_paise
    assert ledger(client, institution, app_id)["summary"]["due_paise"] == before
    approve(client, reviewer, authority, app_id)
    deposit = [
        e for e in ledger(client, institution, app_id)["entries"] if e["kind"] == "deposit_held"
    ]
    assert deposit and deposit[0]["schedule_version"] == 1
    assert deposit[0]["amount_paise"] == v1.deposit_paise


def test_an_approved_case_holds_the_deposit_from_its_schedule(
    client,
    case,
    authority,  # noqa: F811
):
    institution, reviewer, app_id = case
    assert approve(client, reviewer, authority, app_id).status_code == 202
    body = ledger(client, institution, app_id)
    assert (
        body["summary"]["deposit_held_paise"]
        == fees.current_for("extension_of_approval").deposit_paise
    )


# --- Append-only --------------------------------------------------------------------------


def test_a_raw_update_or_delete_of_a_fee_entry_is_refused(client, case):  # noqa: F811
    _, _, app_id = case
    with SessionLocal() as db:
        with pytest.raises(DBAPIError, match="append-only"):
            db.execute(text("UPDATE fee_entries SET amount_paise = 1"))
        db.rollback()
    with SessionLocal() as db:
        with pytest.raises(DBAPIError, match="append-only"):
            db.execute(text("DELETE FROM fee_entries"))
        db.rollback()


def test_no_fee_route_can_change_or_remove_an_entry():
    # The OpenAPI schema lists every included route; app.routes nests included routers.
    paths = fastapi_app.openapi()["paths"]
    methods = {(p, m.upper()) for p, ops in paths.items() if "/fees" in p for m in ops}
    assert methods == {
        ("/api/applications/{application_id}/fees", "GET"),
        ("/api/applications/{application_id}/fees/pay", "POST"),
        ("/api/applications/{application_id}/fees/entries", "POST"),
        ("/api/reports/fees", "GET"),
        ("/api/reports/fees.csv", "GET"),
    }


# --- Balances and states ------------------------------------------------------------------


def test_balances_move_through_due_paid_overpaid_and_refund(
    client,
    case,
    make_user,  # noqa: F811
):
    institution, _, app_id = case
    admin = make_user(UserRole.ADMIN)
    due = fees.current_for("extension_of_approval").fee_paise
    assert admin_entry(client, admin, app_id, "payment_received", 400_000).status_code == 201
    s = ledger(client, institution, app_id)["summary"]
    assert (s["status"], s["outstanding_paise"]) == ("due", due - 400_000)
    admin_entry(client, admin, app_id, "payment_received", due - 400_000)
    s = ledger(client, institution, app_id)["summary"]
    assert (s["status"], s["outstanding_paise"]) == ("paid", 0)
    # An overpayment is only recorded as an adjustment that lowers the amount due.
    admin_entry(client, admin, app_id, "adjustment", -100_000)
    s = ledger(client, institution, app_id)["summary"]
    assert (s["status"], s["outstanding_paise"]) == ("overpaid", -100_000)
    assert s["flags"]["refund_pending"] is True
    admin_entry(client, admin, app_id, "refund", 100_000)
    s = ledger(client, institution, app_id)["summary"]
    assert (s["status"], s["outstanding_paise"], s["flags"]["refund_pending"]) == ("paid", 0, False)


def test_adjustments_move_the_amount_due_in_either_direction(
    client,
    case,
    make_user,  # noqa: F811
):
    institution, _, app_id = case
    admin = make_user(UserRole.ADMIN)
    due = fees.current_for("extension_of_approval").fee_paise
    admin_entry(client, admin, app_id, "adjustment", -due)
    assert ledger(client, institution, app_id)["summary"]["due_paise"] == 0
    admin_entry(client, admin, app_id, "adjustment", 1_000)
    assert ledger(client, institution, app_id)["summary"]["due_paise"] == 1_000


def test_a_refund_only_rejected_or_closed_case_with_a_held_deposit_is_flagged(
    client,
    case,
    authority,  # noqa: F811
):
    institution, reviewer, app_id = case
    approve(client, reviewer, authority, app_id)
    assert ledger(client, institution, app_id)["summary"]["flags"]["refund_pending"] is False
    set_case(app_id, status=ApplicationStatus.REJECTED)
    assert ledger(client, institution, app_id)["summary"]["flags"]["refund_pending"] is True


def test_an_unpaid_case_past_its_due_window_is_overdue(client, case):  # noqa: F811
    institution, _, app_id = case
    assert ledger(client, institution, app_id)["summary"]["flags"]["overdue"] is False
    set_case(app_id, submitted_at=datetime.now(UTC) - timedelta(days=40))
    assert ledger(client, institution, app_id)["summary"]["flags"]["overdue"] is True


# --- Money --------------------------------------------------------------------------------


@pytest.mark.parametrize("amount", [12.5, "100", True, 0, -5])
def test_payments_must_be_positive_integer_paise(client, case, make_user, amount):  # noqa: F811
    _, _, app_id = case
    admin = make_user(UserRole.ADMIN)
    assert admin_entry(client, admin, app_id, "payment_received", amount).status_code == 422


def test_an_adjustment_must_not_be_zero(client, case, make_user):  # noqa: F811
    _, _, app_id = case
    admin = make_user(UserRole.ADMIN)
    assert admin_entry(client, admin, app_id, "adjustment", 0).status_code == 422


def test_large_amounts_round_trip_as_exact_integers(client, case, make_user):  # noqa: F811
    institution, _, app_id = case
    admin = make_user(UserRole.ADMIN)
    due = fees.current_for("extension_of_approval").fee_paise
    big = 3_000_000_000  # above 2^31
    assert admin_entry(client, admin, app_id, "adjustment", big).status_code == 201
    assert ledger(client, institution, app_id)["summary"]["due_paise"] == due + big


def test_a_release_larger_than_the_held_deposit_is_refused(
    client,
    case,
    authority,
    make_user,  # noqa: F811
):
    institution, reviewer, app_id = case
    approve(client, reviewer, authority, app_id)
    admin = make_user(UserRole.ADMIN)
    held = ledger(client, institution, app_id)["summary"]["deposit_held_paise"]
    assert admin_entry(client, admin, app_id, "deposit_released", held + 1).status_code == 422
    assert admin_entry(client, admin, app_id, "deposit_released", held).status_code == 201


# --- Payment (mock gateway) and idempotency ----------------------------------------------


def test_the_mock_gateway_is_deterministic_and_labelled():
    first = charge(str(uuid.UUID(int=1)), KEY, 500)
    assert first == charge(str(uuid.UUID(int=1)), KEY, 500)
    assert first["mock"] is True and first["reference"].startswith("MOCKPAY-")
    assert first["amount_paise"] == 500


def test_institution_pays_the_server_computed_balance(client, case):  # noqa: F811
    institution, _, app_id = case
    due = fees.current_for("extension_of_approval").fee_paise
    assert ledger(client, institution, app_id)["can_pay"] is True
    res = pay(client, institution, app_id)
    assert res.status_code == 201, res.text
    assert res.json()["amount_paise"] == due
    assert ledger(client, institution, app_id)["summary"]["status"] == "paid"


def test_the_same_key_twice_gives_one_payment(client, case):  # noqa: F811
    institution, _, app_id = case
    first = pay(client, institution, app_id).json()
    again = pay(client, institution, app_id)
    assert again.status_code == 200 and again.json()["reference"] == first["reference"]
    kinds = entry_kinds(client, institution, app_id)
    assert kinds.count("payment_received") == 1


def test_a_new_key_after_paying_in_full_is_a_conflict(client, case):  # noqa: F811
    institution, _, app_id = case
    assert pay(client, institution, app_id).status_code == 201
    assert pay(client, institution, app_id, key="pay-attempt-0002").status_code == 409


@pytest.mark.parametrize("key", [None, "short", "x" * 65])
def test_the_idempotency_key_is_required_and_bounded(client, case, key):  # noqa: F811
    institution, _, app_id = case
    headers = auth_headers(institution)
    if key is not None:
        headers["Idempotency-Key"] = key
    res = client.post(f"/api/applications/{app_id}/fees/pay", headers=headers)
    assert res.status_code == 422


def test_a_real_gateway_that_is_not_wired_up_is_a_502_with_no_payment(
    client,
    case,
    monkeypatch,  # noqa: F811
):
    institution, _, app_id = case
    remote(monkeypatch, "payments", "sandbox")
    assert pay(client, institution, app_id).status_code == 502
    assert "payment_received" not in entry_kinds(client, institution, app_id)


def test_the_pay_response_carries_the_mock_and_illustrative_notice(client, case):  # noqa: F811
    institution, _, app_id = case
    body = pay(client, institution, app_id).json()
    assert body["notice"] == PAYMENT_NOTICE
    assert "mock" in body["notice"].lower() and "illustrative" in body["notice"].lower()


def test_the_fee_report_carries_the_disclaimer(client, case, make_user):  # noqa: F811
    _, _, app_id = case
    reviewer = make_user(UserRole.REVIEWER)
    body = client.get("/api/reports/fees", headers=auth_headers(reviewer)).json()
    assert body["cases"][0]["reference"] and body["disclaimer"] == DISCLAIMER
    assert "illustrative" in body["disclaimer"].lower()


def test_a_refund_cannot_exceed_what_was_paid(client, case, make_user):  # noqa: F811
    institution, _, app_id = case
    admin = make_user(UserRole.ADMIN)
    pay(client, institution, app_id)  # paid in full, nothing refunded yet
    paid = ledger(client, institution, app_id)["summary"]["paid_paise"]
    assert admin_entry(client, admin, app_id, "refund", paid + 1).status_code == 422
    assert admin_entry(client, admin, app_id, "refund", paid).status_code == 201


def test_a_payment_cannot_exceed_the_outstanding_balance(client, case, make_user):  # noqa: F811
    institution, _, app_id = case
    admin = make_user(UserRole.ADMIN)
    outstanding = ledger(client, institution, app_id)["summary"]["outstanding_paise"]
    res = admin_entry(client, admin, app_id, "payment_received", outstanding + 1)
    assert res.status_code == 422
    assert "adjustment" in res.text
    assert admin_entry(client, admin, app_id, "payment_received", outstanding).status_code == 201


# --- Access -------------------------------------------------------------------------------


def test_another_institution_gets_404_on_the_ledger_and_on_pay(
    client,
    case,
    make_user,  # noqa: F811
):
    _, _, app_id = case
    stranger = make_user(UserRole.INSTITUTION)
    assert (
        client.get(f"/api/applications/{app_id}/fees", headers=auth_headers(stranger)).status_code
        == 404
    )
    assert pay(client, stranger, app_id).status_code == 404


def test_only_an_administrator_can_record_a_ledger_entry(client, case, make_user):  # noqa: F811
    institution, reviewer, app_id = case
    admin = make_user(UserRole.ADMIN)
    body = {"kind": "adjustment", "amount_paise": 100, "reason": "Test entry"}
    url = f"/api/applications/{app_id}/fees/entries"
    for user in (reviewer, institution):
        assert client.post(url, json=body, headers=auth_headers(user)).status_code == 403
    assert client.post(url, json=body, headers=auth_headers(admin)).status_code == 201


def test_the_fee_reports_are_staff_only(client, case, make_user):  # noqa: F811
    institution, reviewer, _ = case
    for path in ("reports/fees", "reports/fees.csv"):
        assert client.get(f"/api/{path}", headers=auth_headers(institution)).status_code == 403
        assert client.get(f"/api/{path}", headers=auth_headers(reviewer)).status_code == 200


# --- Export and audit ---------------------------------------------------------------------


def test_the_csv_quotes_formula_text_and_its_balance_matches_the_summary(
    client,
    case,
    make_user,  # noqa: F811
):
    _, _, app_id = case
    admin = make_user(UserRole.ADMIN)
    admin_entry(client, admin, app_id, "adjustment", 500, reason="=2+3 reconciliation note")
    res = client.get("/api/reports/fees.csv", headers=auth_headers(admin))
    assert res.status_code == 200
    rows = list(csv.reader(io.StringIO(res.content.decode("utf-8-sig"))))
    header, body = rows[0], rows[1:]
    assert "running_outstanding_paise" in header and "amount_paise" in header
    reason_col = header.index("reason")
    assert any(r[reason_col] == "'=2+3 reconciliation note" for r in body)
    running = int(body[-1][header.index("running_outstanding_paise")])
    assert running == ledger(client, admin, app_id)["summary"]["outstanding_paise"]


def test_every_entry_is_audited_and_the_chain_stays_intact(client, case, make_user):  # noqa: F811
    institution, _, app_id = case
    admin = make_user(UserRole.ADMIN)
    admin_entry(client, admin, app_id, "adjustment", 100)
    with SessionLocal() as db:
        events = db.scalar(
            select(func.count())
            .select_from(WorkflowEvent)
            .where(
                WorkflowEvent.application_id == uuid.UUID(app_id),
                WorkflowEvent.event_type == "fee_entry_recorded",
            )
        )
        assert events == len(ledger(client, institution, app_id)["entries"])
        assert verify_chain(db, uuid.UUID(app_id))["intact"] is True


def test_a_hand_edited_entry_is_flagged_as_an_audit_mismatch(
    client,
    case,
    make_user,  # noqa: F811
):
    institution, _, app_id = case
    admin = make_user(UserRole.ADMIN)
    with SessionLocal() as db:
        db.execute(text("ALTER TABLE fee_entries DISABLE TRIGGER fee_entries_no_update_delete"))
        db.execute(
            text(
                "UPDATE fee_entries SET amount_paise = amount_paise + 1 WHERE application_id = :a"
            ),
            {"a": uuid.UUID(app_id)},
        )
        db.execute(text("ALTER TABLE fee_entries ENABLE TRIGGER fee_entries_no_update_delete"))
        db.commit()
    assert ledger(client, institution, app_id)["summary"]["flags"]["audit_mismatch"] is True
    res = client.get("/api/reports/fees?mismatches=true", headers=auth_headers(admin))
    assert [r["reference"] for r in res.json()["cases"]]  # the mismatched case is listed


def test_exporting_the_fee_report_is_recorded_once(client, make_user):
    admin = make_user(UserRole.ADMIN)
    client.get("/api/reports/fees.csv", headers=auth_headers(admin))
    with SessionLocal() as db:
        events = db.scalars(
            select(WorkflowEvent).where(WorkflowEvent.event_type == "report_exported")
        ).all()
        assert [e.payload["report"] for e in events] == ["fees"]


# --- Approval gate and demo reset ---------------------------------------------------------


def test_the_gate_is_off_by_default_so_an_unpaid_case_can_be_approved(
    client,
    case,
    authority,  # noqa: F811
):
    _, reviewer, app_id = case
    assert get_settings().fee_gates_approval is False
    assert approve(client, reviewer, authority, app_id).status_code == 202


def test_with_the_gate_on_an_unpaid_case_cannot_be_approved(
    client,
    case,
    authority,
    monkeypatch,  # noqa: F811
):
    _, reviewer, app_id = case
    monkeypatch.setattr(get_settings(), "fee_gates_approval", True)
    assert approve(client, reviewer, authority, app_id).status_code == 409


def test_the_demo_reset_clears_ledger_rows(client, case):  # noqa: F811
    _, _, app_id = case
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(FeeEntry)) > 0
    ops.reset()
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(FeeEntry)) == 0
