"""Notifications: dedupe, recipients, the outbox lifecycle, isolation and the producers."""

# ruff: noqa: F811  (tests take the `world` fixture they import from test_milestones)

import threading
import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.config import get_settings
from app.db import SessionLocal
from app.models import Alert, Application, Notification, NotificationDelivery, User
from app.models.enums import DeliveryStatus, UserRole
from app.monitoring.scan import scan_all
from app.notifications import notify, resolve_recipients
from app.notifications import tasks as notification_tasks
from app.notifications.channels import ChannelError, DevMailbox, Message, set_outage
from app.notifications.delivery import backoff_seconds, claim_due, deliver_pending
from app.notifications.producers import daily_digest
from tests.conftest import complete_milestones
from tests.test_milestones import case_at, world  # noqa: F401  (the fixture)
from tests.test_queues import (
    advance,
    assign,
    claim,
    create,
    event_rows,
    hit,
    submit,
)
from tests.test_workflow import APPROVE, get, post


class Failing:
    name = "dev_mailbox"

    def __init__(self) -> None:
        self.calls = 0

    def send(self, message: Message) -> None:
        self.calls += 1
        raise ChannelError("Connection refused")


class Working:
    name = "dev_mailbox"

    def __init__(self, pause: float = 0.0) -> None:
        self.sent: list[Message] = []
        self.pause = pause

    def send(self, message: Message) -> None:
        time.sleep(self.pause)
        self.sent.append(message)


def mine(user: User, **where) -> list[Notification]:
    with SessionLocal() as db:
        q = select(Notification).where(Notification.recipient_user_id == user.id)
        for k, v in where.items():
            q = q.where(getattr(Notification, k) == v)
        return list(db.scalars(q.order_by(Notification.created_at)))


def deliveries() -> list[NotificationDelivery]:
    with SessionLocal() as db:
        return list(
            db.scalars(select(NotificationDelivery).order_by(NotificationDelivery.created_at))
        )


def one_notification(user: User, key: str = "k1") -> None:
    with SessionLocal() as db:
        notify(db, "test", [db.get(User, user.id)], title="Hello", body="Body", dedupe_key=key)
        db.commit()


def later(seconds: int = 0) -> datetime:
    return datetime.now(UTC) + timedelta(minutes=1, seconds=seconds)


# --- notify() -----------------------------------------------------------------------------


def test_the_same_dedupe_key_notifies_a_person_once(make_user):
    person, other = make_user(UserRole.REVIEWER), make_user(UserRole.REVIEWER)
    with SessionLocal() as db:
        recipients = [db.get(User, person.id), db.get(User, other.id)]
        first = notify(db, "t", recipients, title="A", body="b", dedupe_key="same")
        again = notify(db, "t", recipients, title="A", body="b", dedupe_key="same")
        db.commit()
    assert len(first) == 2 and again == []  # a repeat is a no-op, not an error
    assert len(mine(person)) == 1 and len(mine(other)) == 1
    assert len(deliveries()) == 2  # one outbox row each, and none for the repeat


def test_a_different_key_is_a_different_notification(make_user):
    person = make_user(UserRole.REVIEWER)
    one_notification(person, "a")
    one_notification(person, "b")
    assert len(mine(person)) == 2


def test_nobody_to_tell_is_recorded_not_raised(client, world):
    app_id = case_at(client, world)
    with SessionLocal() as db:
        application = db.get(Application, app_id)
        db.execute(
            User.__table__.update()
            .where(User.role == UserRole.COMMITTEE_OFFICER)
            .values(is_active=False)
        )
        people = resolve_recipients(db, application, "committee")
        assert people == []
        sent = notify(
            db, "t", people, title="Nobody", body="b", dedupe_key="x", application=application
        )
        assert sent == []
        db.commit()
    skipped = event_rows(app_id, "notification_skipped")
    assert skipped and skipped[-1].payload["title"] == "Nobody"
    admin = get(client, world["admin"], "notifications/outbox")
    assert any(s["title"] == "Nobody" for s in admin["skipped"])


def test_recipients_follow_the_audience(client, world):
    app_id = case_at(client, world)
    with SessionLocal() as db:
        application = db.get(Application, app_id)
        ids = lambda people: {p.id for p in people}  # noqa: E731
        assert ids(resolve_recipients(db, application, "institution")) == {world["inst"].id}
        # Unassigned: the whole pool for the stage's role.
        assert ids(resolve_recipients(db, application, "committee")) == {world["committee"].id}
        assert ids(resolve_recipients(db, application, "reviewer")) == {
            world["reviewer"].id,
            world["reviewer2"].id,
        }
        assert ids(resolve_recipients(db, application, "owner")) == {world["committee"].id}
        # Escalations also reach the administrators.
        assert world["admin"].id in ids(
            resolve_recipients(db, application, "committee", escalate=True)
        )
    # Assigned: just the holder.
    assert claim(client, world["committee"], app_id).status_code == 200
    with SessionLocal() as db:
        application = db.get(Application, app_id)
        assert {p.id for p in resolve_recipients(db, application, "owner")} == {
            world["committee"].id
        }


# --- Outbox lifecycle ---------------------------------------------------------------------


def test_a_failing_channel_backs_off_and_then_the_delivery_is_dead(make_user):
    one_notification(make_user(UserRole.REVIEWER))
    settings = get_settings()
    channel = {"dev_mailbox": Failing()}
    now = later()
    expected_wait = [60, 120, 240, 480]
    for attempt in range(1, settings.notify_max_attempts):
        with SessionLocal() as db:
            result = deliver_pending(db, now, channel)
        assert (result.failed, result.dead) == (1, 0)
        (row,) = deliveries()
        assert row.status == DeliveryStatus.FAILED and row.attempts == attempt
        assert row.last_error == "Connection refused"
        wait = expected_wait[attempt - 1]
        assert row.next_attempt_at == now + timedelta(seconds=wait)
        with SessionLocal() as db:  # not due yet: nothing is attempted early
            assert deliver_pending(db, now + timedelta(seconds=wait - 1), channel).attempted == 0
        now += timedelta(seconds=wait)
    with SessionLocal() as db:
        assert deliver_pending(db, now, channel).dead == 1
    (row,) = deliveries()
    assert row.status == DeliveryStatus.DEAD and row.attempts == settings.notify_max_attempts
    assert row.next_attempt_at is None
    with SessionLocal() as db:  # dead rows are left alone
        assert deliver_pending(db, now + timedelta(days=30), channel).attempted == 0
    assert channel["dev_mailbox"].calls == settings.notify_max_attempts


def test_every_outcome_is_audited(make_user, client, world):
    app_id = case_at(client, world)
    with SessionLocal() as db:
        app = db.get(Application, app_id)
        (mine_,) = notify(
            db,
            "t",
            [db.get(User, world["inst"].id)],
            title="A",
            body="b",
            dedupe_key="audit",
            application=app,
        )
        db.commit()
    with SessionLocal() as db:
        deliver_pending(db, later(), {"dev_mailbox": Failing()})
        deliver_pending(db, later(3600), {"dev_mailbox": Working()})

    def about_mine(event_type: str) -> list:
        return [
            e
            for e in event_rows(app_id, event_type)
            if e.payload.get("notification_id") == str(mine_.id)
        ]

    assert any(e.payload["title"] == "A" for e in event_rows(app_id, "notification_created"))
    assert len(about_mine("notification_delivery_failed")) == 1
    assert len(about_mine("notification_delivered")) == 1


def test_the_backoff_is_capped(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "notify_backoff_seconds", 100)
    monkeypatch.setattr(settings, "notify_backoff_cap_seconds", 500)
    assert [backoff_seconds(n) for n in (1, 2, 3, 4, 5, 9)] == [100, 200, 400, 500, 500, 500]


def test_admin_retry_revives_a_dead_delivery_and_it_is_sent(client, make_user):
    admin = make_user(UserRole.ADMIN)
    one_notification(make_user(UserRole.REVIEWER))
    broken = {"dev_mailbox": Failing()}
    now = later()
    for _ in range(get_settings().notify_max_attempts):
        with SessionLocal() as db:
            deliver_pending(db, now, broken)
        now += timedelta(hours=2)
    (row,) = deliveries()
    assert row.status == DeliveryStatus.DEAD

    box = get(client, admin, "notifications/outbox")
    assert box["counts"]["dead"] == 1 and box["problems"][0]["last_error"] == "Connection refused"
    res = post(client, admin, f"notifications/deliveries/{row.id}/retry")
    assert res.status_code == 200 and res.json()["status"] == "pending"
    with SessionLocal() as db:
        assert deliver_pending(db, later(), {"dev_mailbox": Working()}).sent == 1
    assert deliveries()[0].status == DeliveryStatus.SENT
    assert post(client, admin, f"notifications/deliveries/{row.id}/retry").status_code == 409
    assert post(client, admin, f"notifications/deliveries/{row.id.hex[:0]}0/retry").status_code in (
        404,
        422,
    )


def test_two_workers_never_send_the_same_message(make_user):
    one_notification(make_user(UserRole.REVIEWER))
    now = later()
    holder, other = SessionLocal(), SessionLocal()
    try:
        assert len(claim_due(holder, now)) == 1  # the first worker has locked it
        counter = Working()
        assert deliver_pending(other, now, {"dev_mailbox": counter}).attempted == 0
        assert counter.sent == []
        assert deliver_pending(holder, now, {"dev_mailbox": counter}).sent == 1
        assert len(counter.sent) == 1
    finally:
        holder.close()
        other.close()


def test_concurrent_delivery_sends_once(make_user):
    one_notification(make_user(UserRole.REVIEWER))
    channel = Working(pause=0.2)
    now = later()
    results: list[int] = []

    def run() -> None:
        with SessionLocal() as db:
            results.append(deliver_pending(db, now, {"dev_mailbox": channel}).sent)

    threads = [threading.Thread(target=run) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(channel.sent) == 1 and sorted(results) == [0, 1]


def test_a_missing_channel_counts_as_a_failure(make_user):
    one_notification(make_user(UserRole.REVIEWER))
    with SessionLocal() as db:
        assert deliver_pending(db, later(), {}).failed == 1
    assert "not configured" in deliveries()[0].last_error


def test_the_dev_mailbox_fails_during_a_simulated_outage_and_recovers(client, make_user):
    admin = make_user(UserRole.ADMIN)
    try:
        res = post(client, admin, "notifications/dev-mailbox/outage", {"broken": True})
        assert res.status_code == 200
        with pytest.raises(ChannelError):
            DevMailbox().send(Message("a@b.c", "s", "b"))
        assert get(client, admin, "notifications/outbox")["outage_simulated"] is True
    finally:
        set_outage(False)
    DevMailbox().send(Message("a@b.c", "s", "b"))
    reviewer = make_user(UserRole.REVIEWER)
    assert (
        post(client, reviewer, "notifications/dev-mailbox/outage", {"broken": True}).status_code
        == 403
    )


def test_committing_queued_mail_triggers_delivery(monkeypatch, make_user):
    monkeypatch.setattr(get_settings(), "notify_deliver_on_commit", True)
    triggered: list[int] = []
    monkeypatch.setattr(notification_tasks, "request_delivery", lambda: triggered.append(1))
    one_notification(make_user(UserRole.REVIEWER))
    assert triggered == [1]
    with SessionLocal() as db:  # a transaction that queued nothing triggers nothing
        db.execute(select(func.count()).select_from(Notification))
        db.commit()
    assert triggered == [1]


# --- The notification centre --------------------------------------------------------------


def test_users_only_see_and_change_their_own_notifications(client, make_user):
    a, b = make_user(UserRole.REVIEWER), make_user(UserRole.REVIEWER)
    one_notification(a, "a1")
    one_notification(a, "a2")
    one_notification(b, "b1")
    assert len(get(client, a, "notifications")) == 2 and len(get(client, b, "notifications")) == 1
    assert get(client, a, "notifications/unread-count") == {"unread": 2}
    (theirs,) = mine(b)
    assert hit(client, a, f"notifications/{theirs.id}/read", "post").status_code == 404
    assert get(client, b, "notifications/unread-count") == {"unread": 1}

    first = mine(a)[0]
    read = hit(client, a, f"notifications/{first.id}/read", "post")
    assert read.status_code == 200 and read.json()["read_at"]
    assert get(client, a, "notifications/unread-count") == {"unread": 1}
    assert len(get(client, a, "notifications?unread=true")) == 1
    assert post(client, a, "notifications/read-all").json() == {"marked": 1}
    assert get(client, a, "notifications/unread-count") == {"unread": 0}
    assert get(client, b, "notifications/unread-count") == {"unread": 1}  # b is untouched


def test_the_outbox_is_admin_only(client, world):
    for who in ("inst", "reviewer", "committee"):
        assert hit(client, world[who], "notifications/outbox").status_code == 403
        assert (
            hit(
                client, world[who], f"notifications/deliveries/{world['inst'].id}/retry", "post"
            ).status_code
            == 403
        )
    assert hit(client, world["admin"], "notifications/outbox").status_code == 200


# --- Producers ----------------------------------------------------------------------------


def kinds(user: User) -> list[str]:
    return [n.kind for n in mine(user)]


def test_submitting_acknowledges_and_puts_the_case_in_the_reviewers_queue(client, world):
    app_id = create(client, world["inst"])
    submit(client, world["inst"], app_id)
    assert "application_received" in kinds(world["inst"])
    for reviewer in (world["reviewer"], world["reviewer2"]):
        (n,) = [x for x in mine(reviewer) if x.kind == "stage_entered"]
        assert n.link == f"/applications/{app_id}" and "scrutiny" in n.body
    assert kinds(world["committee"]) == []  # not their queue
    # Each notification also queued an email in the outbox.
    assert {d.channel for d in deliveries()} == {"dev_mailbox"}


def test_a_clarification_notifies_the_institution_and_the_response_notifies_the_asker(
    client, world
):
    app_id = create(client, world["inst"])
    submit(client, world["inst"], app_id)
    finding = get(client, world["reviewer"], f"applications/{app_id}/findings")[0]
    body = {"message": "Please send the missing certificate.", "finding_ids": [finding["id"]]}
    assert (
        post(client, world["reviewer"], f"applications/{app_id}/clarification", body).status_code
        == 202
    )
    (n,) = [x for x in mine(world["inst"]) if x.kind == "clarification_requested"]
    assert (
        "Please send the missing certificate." in n.body
        and "AICTE needs a clarification" in n.title
    )
    submit(client, world["inst"], app_id)
    assert "application_resubmitted" in kinds(world["reviewer"])
    assert "application_resubmitted" not in kinds(world["reviewer2"])  # only the one who asked


def test_assignment_notifies_the_assignee_but_not_yourself(client, world):
    app_id = case_at(client, world)
    assert (
        assign(
            client, world["reviewer"], app_id, world["committee"], note="Please lead."
        ).status_code
        == 200
    )
    (n,) = [x for x in mine(world["committee"]) if x.kind == "case_assigned"]
    assert "assigned" in n.title
    assert assign(client, world["admin"], app_id, world["admin"]).status_code == 200
    assert kinds(world["admin"]).count("case_assigned") == 0


def test_entering_a_committee_stage_notifies_the_committee_queue(client, world):
    app_id = case_at(client, world)
    (n,) = [x for x in mine(world["committee"]) if x.kind == "stage_entered"]
    assert "expert visit" in n.body and n.application_id.hex == app_id.replace("-", "")


def test_a_milestone_notifies_the_holder_and_reverting_notifies_the_previous_owner(client, world):
    app_id = case_at(client, world)
    assert claim(client, world["committee"], app_id).status_code == 200
    from tests.conftest import record_milestone

    # The reviewer unblocks a step on the committee officer's case: the holder hears about it.
    assert assign(client, world["reviewer"], app_id, world["committee"]).status_code == 200
    assert record_milestone(client, world["admin"], app_id, "visit_scheduled").status_code == 201
    assert "milestone_recorded" in kinds(world["committee"])
    assert "milestone_recorded" not in kinds(world["admin"])  # not told about their own action

    revert = {"action": "revert", "reason": "The scrutiny missed a document."}
    assert (
        post(client, world["committee"], f"applications/{app_id}/stage", revert).status_code == 202
    )
    sent_back = [x for x in mine(world["reviewer"]) if x.kind == "stage_reverted"]
    assert sent_back and "missed a document" in sent_back[0].body


def test_a_decision_notifies_the_institution(client, world):
    app_id = case_at(client, world)
    complete_milestones(client, world["committee"], app_id)
    assert advance(client, world["committee"], app_id).status_code == 202
    assert (
        post(client, world["authority"], f"applications/{app_id}/decision", APPROVE).status_code
        == 202
    )
    (n,) = [x for x in mine(world["inst"]) if x.kind == "application_decided"]
    assert n.title == "Your application was approved" and n.body == APPROVE["reason"]


# --- Alerts and repeated scans ------------------------------------------------------------


def test_alerts_notify_their_audience_and_repeated_scans_add_nothing(client, world):
    case_at(client, world)
    start = datetime.now(UTC)

    def scan(days: int) -> None:
        with SessionLocal() as db:
            scan_all(db, start + timedelta(days=days))
            db.commit()

    scan(6)  # 6 of the stage's 7 days: due soon, so it notifies at once
    assert len(mine(world["committee"], kind="alert_imminent")) == 1
    scan(6)
    scan(6)
    assert len(mine(world["committee"], kind="alert_imminent")) == 1

    scan(9)  # the visit milestone is due soon: its own alert takes over
    scan(12)  # and is overdue
    overdue = mine(world["committee"], kind="alert_overdue")
    assert len(overdue) >= 1
    count = len(mine(world["committee"]))
    scan(12)
    scan(12)
    assert len(mine(world["committee"])) == count
    scan(30)  # long overdue: escalated, and the administrator is told as well
    assert mine(world["admin"], kind="alert_escalated")
    n_admin = len(mine(world["admin"]))
    scan(30)
    assert len(mine(world["admin"])) == n_admin


def test_an_institution_alert_notifies_the_institution_with_a_link(client, world):
    app_id = create(client, world["inst"])
    submit(client, world["inst"], app_id)
    finding = get(client, world["reviewer"], f"applications/{app_id}/findings")[0]
    body = {"message": "Send the certificate.", "finding_ids": [finding["id"]]}
    post(client, world["reviewer"], f"applications/{app_id}/clarification", body)
    with SessionLocal() as db:
        alert = db.scalar(select(Alert).where(Alert.alert_type == "clarification_response"))
        assert alert is not None
    assert not mine(world["inst"], kind="alert_raised")  # a notice: collected into the digest
    with SessionLocal() as db:
        assert daily_digest(db, datetime.now(UTC)) == 1
        db.commit()
    (digest,) = mine(world["inst"], kind="alert_digest")
    assert alert.title in digest.body and digest.link == "/alerts"
    assert not mine(world["reviewer"], kind="alert_digest")  # an institution task isn't theirs
