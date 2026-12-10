"""Alert tiers: how close an alert is to its due date, what notifies at once, and the digest."""

# ruff: noqa: F811  (tests take the `world` fixture they import from test_milestones)

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.db import SessionLocal
from app.models import Alert, Application, WorkflowEvent
from app.models.enums import AlertStatus, Severity
from app.monitoring import scan as scan_module
from app.monitoring.obligations import Obligation, alert_tier
from app.monitoring.scan import scan_all
from app.notifications.producers import daily_digest
from app.worker import celery_app
from tests.test_milestones import world  # noqa: F401  (the fixture)
from tests.test_notifications import mine
from tests.test_queues import create, submit
from tests.test_workflow import get, post

T0 = datetime(2026, 12, 1, 12, tzinfo=UTC)


def alert_due_in(days: float = 10, status: AlertStatus = AlertStatus.ACTIVE) -> Alert:
    return Alert(created_at=T0, due_at=T0 + timedelta(days=days), status=status)


@pytest.mark.parametrize(
    ("days_in", "tier"),
    [(4.9, "notice"), (5.0, "warning"), (7.9, "warning"), (8.0, "imminent"), (10.0, "imminent")],
)
def test_tier_follows_the_share_of_the_window_used(days_in, tier):
    assert alert_tier(alert_due_in(), T0 + timedelta(days=days_in)) == tier


def test_a_day_past_the_due_date_is_overdue():
    assert alert_tier(alert_due_in(), T0 + timedelta(days=10.01)) == "overdue"


def test_no_tier_without_a_due_date_or_once_resolved():
    assert alert_tier(Alert(created_at=T0, due_at=None, status=AlertStatus.ACTIVE), T0) is None
    assert alert_tier(alert_due_in(status=AlertStatus.RESOLVED), T0) is None


def test_escalated_and_overdue_status_are_overdue_whatever_the_clock():
    assert alert_tier(alert_due_in(status=AlertStatus.ESCALATED), T0) == "overdue"
    assert alert_tier(alert_due_in(status=AlertStatus.OVERDUE), T0) == "overdue"


def scan_at(moment: datetime) -> None:
    with SessionLocal() as db:
        scan_all(db, moment)
        db.commit()


def digest_at(moment: datetime) -> int:
    with SessionLocal() as db:
        sent = daily_digest(db, moment)
        db.commit()
    return sent


def clarification_alert(client, world) -> Alert:
    """A clarification request raises an institution alert with a 15-day response window."""
    app_id = create(client, world["inst"])
    submit(client, world["inst"], app_id)
    finding = get(client, world["reviewer"], f"applications/{app_id}/findings")[0]
    body = {"message": "Send the certificate.", "finding_ids": [finding["id"]]}
    post(client, world["reviewer"], f"applications/{app_id}/clarification", body)
    with SessionLocal() as db:
        alert = db.scalar(select(Alert).where(Alert.alert_type == "clarification_response"))
        assert alert is not None
        db.expunge(alert)
        return alert


def test_a_clarification_alert_is_collected_not_sent_at_once(client, world):
    clarification_alert(client, world)
    assert not mine(world["inst"], kind="alert_raised")


def test_an_alert_past_eighty_percent_of_its_window_notifies_once(client, world):
    alert = clarification_alert(client, world)
    imminent = alert.created_at + timedelta(days=12)  # 12 of 15 days: 80%
    scan_at(imminent)
    (note,) = mine(world["inst"], kind="alert_imminent")
    assert note.title.startswith("Due soon: ")
    scan_at(imminent)
    assert len(mine(world["inst"], kind="alert_imminent")) == 1


def test_a_digest_summarises_open_alerts_once_per_day(client, world):
    alert = clarification_alert(client, world)
    now = datetime.now(UTC)
    assert digest_at(now) == 1
    (digest,) = mine(world["inst"], kind="alert_digest")
    assert digest.link == "/alerts"
    assert alert.title in digest.body
    assert "Notice" in digest.body  # just raised, so the notice tier
    assert digest_at(now) == 0
    assert len(mine(world["inst"], kind="alert_digest")) == 1
    assert not mine(world["reviewer"], kind="alert_digest")  # the alert is for the institution


def test_digests_are_per_ist_day(client, world):
    clarification_alert(client, world)
    assert digest_at(datetime(2026, 12, 10, 18, 29, tzinfo=UTC)) == 1  # 23:59 IST
    assert digest_at(datetime(2026, 12, 10, 18, 31, tzinfo=UTC)) == 1  # 00:01 IST next day
    assert len(mine(world["inst"], kind="alert_digest")) == 2


def test_digests_on_the_same_ist_day_send_once(client, world):
    clarification_alert(client, world)
    assert digest_at(datetime(2026, 12, 10, 3, 0, tzinfo=UTC)) == 1  # 08:30 IST
    assert digest_at(datetime(2026, 12, 10, 17, 0, tzinfo=UTC)) == 0  # 22:30 IST, same day
    assert len(mine(world["inst"], kind="alert_digest")) == 1


def test_the_digest_runs_at_0900_ist(client, world):
    schedule = celery_app.conf.beat_schedule["alerts-digest"]["schedule"]
    assert schedule.hour == {3} and schedule.minute == {30}


def test_an_empty_digest_sends_nothing_and_records_no_skip(client, world):
    assert digest_at(datetime.now(UTC)) == 0
    with SessionLocal() as db:
        skipped = db.scalar(
            select(func.count())
            .select_from(WorkflowEvent)
            .where(WorkflowEvent.event_type == "notification_skipped")
        )
    assert skipped == 0


@pytest.fixture
def scripted(monkeypatch, client, world):
    """Replace the detectors with a deadline the test controls, on one fresh application."""
    obligations: list[Obligation] = []
    monkeypatch.setattr(scan_module, "obligations_for", lambda db, app, now: list(obligations))
    app_id = create(client, world["inst"])
    with SessionLocal() as db:
        app = db.get(Application, uuid.UUID(app_id))
        institution_id, application_id = app.institution_id, app.id

    def set_deadline(at: datetime | None, severity: Severity = Severity.HIGH) -> None:
        obligations[:] = (
            []
            if at is None
            else [
                Obligation(
                    dedup_key="test:deadline",
                    institution_id=institution_id,
                    application_id=application_id,
                    alert_type="review_sla",
                    audience="institution",
                    severity=severity,
                    title="Scripted deadline",
                    message="A scripted deadline.",
                    due_at=at,
                )
            ]
        )

    return set_deadline


def alert_notes(user) -> list[str]:
    return sorted(n.kind for n in mine(user) if n.kind.startswith("alert_"))


def test_an_alert_raised_past_eighty_percent_notifies_once(scripted, client, world):
    base = datetime.now(UTC)
    scripted(base + timedelta(days=10))
    scan_at(base + timedelta(days=9))
    assert alert_notes(world["inst"]) == ["alert_imminent"]


def test_an_alert_raised_past_its_due_date_notifies_once(scripted, client, world):
    base = datetime.now(UTC)
    scripted(base + timedelta(days=10))
    scan_at(base + timedelta(days=11))
    assert alert_notes(world["inst"]) == ["alert_overdue"]


def test_a_critical_alert_raised_at_notice_still_notifies_at_once(scripted, client, world):
    base = datetime.now(UTC)
    scripted(base + timedelta(days=30), Severity.CRITICAL)
    scan_at(base)
    assert alert_notes(world["inst"]) == ["alert_raised"]


def test_a_reopened_alert_due_soon_says_only_that_it_reopened(scripted, client, world):
    base = datetime.now(UTC)
    scripted(base + timedelta(days=10))
    scan_at(base)  # raised at notice: silent
    scripted(None)
    scan_at(base + timedelta(days=1))  # condition gone: resolved
    scripted(base + timedelta(days=10))
    scan_at(base + timedelta(days=9))  # back, at 90% of its window
    assert alert_notes(world["inst"]) == ["alert_reopened"]


def tier_and_status(moment: datetime) -> tuple[str | None, AlertStatus]:
    with SessionLocal() as db:
        alert = db.scalar(select(Alert).where(Alert.dedup_key == "test:deadline"))
        return alert_tier(alert, moment), alert.status


def test_a_rescheduled_overdue_alert_counts_down_from_the_new_date(scripted, client, world):
    base = datetime.now(UTC)
    scripted(base + timedelta(days=10))
    scan_at(base)
    scan_at(base + timedelta(days=11))  # overdue
    scripted(base + timedelta(days=30))  # the deadline moves later
    scan_at(base + timedelta(days=11))
    assert tier_and_status(base + timedelta(days=11)) == ("notice", AlertStatus.ACTIVE)
    scan_at(base + timedelta(days=26))  # 26 of the new 30 days
    assert alert_notes(world["inst"]) == ["alert_imminent", "alert_overdue"]
    with SessionLocal() as db:
        rescheduled = db.scalar(
            select(func.count())
            .select_from(WorkflowEvent)
            .where(WorkflowEvent.event_type == "alert_rescheduled")
        )
    assert rescheduled == 1
