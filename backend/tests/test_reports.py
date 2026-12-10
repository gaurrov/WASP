"""Reports: CSV content and injection safety, filters, audited exports, region filter, scope."""

import csv
import io

import pytest
from sqlalchemy import select

from app.db import SessionLocal
from app.models import Institution, NotificationDelivery, User
from app.models.enums import DeliveryStatus, UserRole
from app.notifications.delivery import attempt_now
from tests.conftest import auth_headers
from tests.test_lease import submit_leased_case
from tests.test_queues import advance, clear_scrutiny, create, submit
from tests.test_workflow import get, post

EVIL = '=HYPERLINK("http://evil.example","click")'


@pytest.fixture
def world(client, make_user, make_institution):
    def institution(name, state="Tamil Nadu"):
        inst = make_institution(name)
        with SessionLocal() as db:
            db.get(Institution, inst.id).state = state
            db.commit()
        return inst

    return {
        "reviewer": make_user(UserRole.REVIEWER),
        "committee": make_user(UserRole.COMMITTEE_OFFICER),
        "admin": make_user(UserRole.ADMIN),
        "inst_user": make_user(UserRole.INSTITUTION),
        "institution": institution,
        "make_user": make_user,
    }


def case(client, world, name, state="Tamil Nadu", **over):
    inst = world["institution"](name, state)
    user = world["make_user"](UserRole.INSTITUTION, institution=inst)
    app_id = create(client, user, **over)
    submit(client, user, app_id)
    return app_id


def export(client, user, path, **params):
    return client.get(f"/api/reports/{path}", params=params, headers=auth_headers(user))


def table(res):
    assert res.status_code == 200, res.text
    assert res.content.startswith(b"\xef\xbb\xbf")  # byte-order mark
    return list(csv.DictReader(io.StringIO(res.content.decode("utf-8-sig"))))


def test_applications_csv_has_fixed_columns_and_neutralises_formulas(client, world):
    case(client, world, EVIL)
    case(client, world, "+cmd|' /C calc'!A0")
    res = export(client, world["reviewer"], "applications.csv")
    assert res.headers["content-type"].startswith("text/csv")
    assert "attachment" in res.headers["content-disposition"]
    rows = table(res)
    assert list(rows[0]) == [
        "reference", "institution", "aicte_id", "state", "application_type", "academic_year",
        "route", "status", "held_by_role", "held_by", "submitted_on", "decided_on", "days_in_stage",
    ]  # fmt: skip
    names = {r["institution"] for r in rows}
    assert "'" + EVIL in names and "'+cmd|' /C calc'!A0" in names
    assert not any(n.startswith(("=", "+", "-", "@")) for n in names)


def test_filters_narrow_the_export(client, world):
    case(client, world, "Chennai One", "Tamil Nadu")
    case(client, world, "Pune One", "Maharashtra", application_type="increase_in_intake")
    reviewer = world["reviewer"]
    assert len(table(export(client, reviewer, "applications.csv"))) == 2
    pune = table(export(client, reviewer, "applications.csv", state="maharashtra"))
    assert [r["institution"] for r in pune] == ["Pune One"]
    evc = table(export(client, reviewer, "applications.csv", route="scrutiny_evc"))
    assert [r["institution"] for r in evc] == ["Pune One"]
    assert table(export(client, reviewer, "applications.csv", status="approved")) == []
    assert table(export(client, reviewer, "applications.csv", date_from="2999-01-01")) == []
    bad = export(client, reviewer, "applications.csv", date_from="2026-12-31", date_to="2026-01-01")
    assert bad.status_code == 422


def test_an_export_is_itself_audited(client, world):
    case(client, world, "Chennai One")
    res = export(client, world["reviewer"], "applications.csv", state="Tamil Nadu")
    (event,) = _exports()
    assert event.actor_id == world["reviewer"].id
    assert event.payload["report"] == "applications" and event.payload["rows"] == 1
    assert event.payload["filters"] == {"state": "Tamil Nadu"}
    assert res.headers["x-row-count"] == "1"


def _exports():
    from app.models import WorkflowEvent

    with SessionLocal() as db:
        return db.scalars(
            select(WorkflowEvent).where(WorkflowEvent.event_type == "report_exported")
        ).all()


def test_the_audit_export_is_scoped_to_cases_the_caller_can_see(client, world):
    app_id = case(client, world, "Chennai One")
    committee, admin, reviewer = world["committee"], world["admin"], world["reviewer"]
    assert export(client, committee, "audit.csv", application_id=app_id).status_code == 404
    assert export(client, committee, "audit.csv").status_code == 403  # the whole log: admin only
    assert export(client, world["inst_user"], "audit.csv", application_id=app_id).status_code == 403
    rows = table(export(client, reviewer, "audit.csv", application_id=app_id))
    assert "application_submitted" in {r["event"] for r in rows}
    assert export(client, admin, "audit.csv").status_code == 200
    assert _exports()[-1].application_id is None


def test_a_committee_officer_exports_only_cases_in_their_queue(client, world):
    visible = case(client, world, "Visible", application_type="increase_in_intake")
    case(client, world, "Hidden", application_type="increase_in_intake")
    reviewer = world["reviewer"]
    clear_scrutiny(client, reviewer, visible)
    assert advance(client, reviewer, visible).status_code == 202
    rows = table(export(client, world["committee"], "applications.csv"))
    assert [r["institution"] for r in rows] == ["Visible"]
    summary = export(client, world["committee"], "summary").json()
    assert summary["applications"] == 1 and summary["notification_failures"] is None
    assert export(client, world["inst_user"], "applications.csv").status_code == 403
    assert export(client, world["inst_user"], "summary").status_code == 403


def test_alerts_csv_and_summary(client, world):
    case(client, world, "Chennai One")
    assert export(client, world["reviewer"], "alerts.csv").status_code == 200
    summary = export(client, world["admin"], "summary").json()
    assert summary["applications"] == 1
    assert (
        summary["by_route"][0]["route"] == "scrutiny_only" and summary["by_route"][0]["count"] == 1
    )
    assert {"failed", "dead"} == set(summary["notification_failures"])
    assert summary["sla_breaches"] == {"total": 0, "open": 0}
    assert export(client, world["admin"], "summary", state="Kerala").json()["applications"] == 0


def test_average_days_per_stage_comes_from_the_audit_trail(client, world):
    app_id = case(client, world, "Chennai One")
    reviewer = world["reviewer"]
    clear_scrutiny(client, reviewer, app_id)
    recommend = {"recommendation": "reject", "reason": "Faculty strength is below the norm."}
    assert (
        post(client, reviewer, f"applications/{app_id}/recommendation", recommend).status_code
        == 202
    )
    rows = export(client, reviewer, "summary").json()["stage_times"]
    labels = [s["label"] for s in rows]
    assert len(labels) == len(set(labels))  # submitted and processing share one row
    stages = {s["stage"]: s for s in rows}
    assert stages["submitted"]["cases"] == 1 and stages["submitted"]["average_days"] >= 0
    assert "needs_review" in stages and "ready_for_decision" in stages


def test_the_audit_log_is_admin_only_filtered_and_paged(client, world):
    app_id = case(client, world, "Chennai One")
    admin = world["admin"]
    for user in (world["reviewer"], world["committee"], world["inst_user"]):
        assert export(client, user, "audit-log").status_code == 403
    page = export(client, admin, "audit-log", limit=2).json()
    assert (
        len(page["items"]) == 2
        and page["total"] > 2
        and "application_submitted" in page["event_types"]
    )
    only = export(
        client, admin, "audit-log", application_id=app_id, event_type="application_submitted"
    )
    assert [e["event_type"] for e in only.json()["items"]] == ["application_submitted"]
    assert export(client, admin, "audit-log", limit=1000).status_code == 422


def test_queues_and_analytics_take_a_state_filter_that_widens_not_restricts(client, world):
    case(client, world, "Chennai One", "Tamil Nadu")
    case(client, world, "Pune One", "Maharashtra")
    reviewer = world["reviewer"]

    def queued(**params):
        groups = client.get("/api/queues", params=params, headers=auth_headers(reviewer)).json()
        return sum(len(g["items"]) for g in groups["groups"])

    assert queued() == 2 and queued(state="Maharashtra") == 1  # no state: every case is visible
    stats = client.get(
        "/api/applications/analytics",
        params={"state": "Tamil Nadu"},
        headers=auth_headers(reviewer),
    )
    assert stats.json()["total_submitted"] == 1
    listed = client.get(
        "/api/applications", params={"state": "Kerala"}, headers=auth_headers(reviewer)
    )
    assert listed.json() == []
    with SessionLocal() as db:
        db.get(User, reviewer.id).region = "Tamil Nadu"
        db.commit()
    me = client.get("/api/auth/me", headers=auth_headers(reviewer)).json()
    assert me["region"] == "Tamil Nadu" and queued() == 2  # a default for the screen, not a wall


def test_trying_a_failed_delivery_early_counts_attempts_until_it_is_dead(
    client, world, monkeypatch
):
    from app.config import get_settings
    from app.notifications import channels

    case(client, world, "Chennai One")  # queues acknowledgement mail
    with SessionLocal() as db:
        from app.notifications.delivery import deliver_pending

        class Down:
            name = "dev_mailbox"

            def send(self, message):
                raise channels.ChannelError("down")

        deliver_pending(db, channels={"dev_mailbox": Down()})
        delivery = db.scalars(select(NotificationDelivery)).first()
        assert delivery.status == DeliveryStatus.FAILED and delivery.attempts == 1
        for _ in range(get_settings().notify_max_attempts - 1):
            attempt_now(db, delivery, {"dev_mailbox": Down()})
        assert delivery.status == DeliveryStatus.DEAD
        assert delivery.attempts == get_settings().notify_max_attempts
        db.commit()
    admin = world["admin"]
    res = post(client, admin, f"notifications/deliveries/{delivery.id}/attempt")
    assert res.status_code == 409  # only a retrying delivery can be tried early
    monkeypatch.setattr(get_settings(), "env", "prod")
    assert post(client, admin, f"notifications/deliveries/{delivery.id}/attempt").status_code == 403
    assert get(client, admin, "notifications/outbox")["counts"]["dead"] == 1


def test_lease_risk_register_is_staff_only_and_exportable(client, make_user, world):
    institution, app_id = submit_leased_case(client, make_user, 150)
    (row,) = client.get("/api/reports/lease-risk", headers=auth_headers(world["reviewer"])).json()
    assert row["application_id"] == app_id and row["tier"] == "within_180"
    assert row["programme"] == "B.E. Computer Science" and row["course_years"] == 4

    denied = client.get("/api/reports/lease-risk", headers=auth_headers(institution))
    assert denied.status_code == 403

    (line,) = table(export(client, world["reviewer"], "lease-risk.csv"))
    assert line["tier"] == "within_180"
    (event,) = _exports()
    assert event.payload["report"] == "lease-risk"


def test_lease_risk_skips_cases_without_a_land_document(client, make_user, world):
    submit_leased_case(client, make_user, 150)
    case(client, world, "No land")  # no land document, so nothing to assess
    rows = client.get("/api/reports/lease-risk", headers=auth_headers(world["reviewer"])).json()
    assert [r["tier"] for r in rows] == ["within_180"]


def test_region_filters_queues_reports_and_analytics_and_is_audited(client, world):
    case(client, world, "Chennai One", "Tamil Nadu")  # southern
    case(client, world, "Pune One", "Maharashtra")  # western
    case(client, world, "Atlantis One", "Atlantis")  # not in any region
    reviewer = world["reviewer"]

    def get(path, **params):
        return client.get(path, params=params, headers=auth_headers(reviewer))

    assert get("/api/reports/summary", region="southern").json()["region"] == "southern"
    assert get("/api/reports/summary", region="southern").json()["applications"] == 1
    assert get("/api/reports/summary", region="unmapped").json()["applications"] == 1
    assert get("/api/reports/summary", region="atlantis").status_code == 422
    stats = get("/api/applications/analytics", region="southern").json()
    assert [r["code"] for r in stats["by_region"] if r["total"]] == ["southern"]
    southern = next(r for r in stats["by_region"] if r["code"] == "southern")
    assert southern["states"][0]["state"] == "Tamil Nadu"
    unmapped = next(
        r for r in get("/api/applications/analytics").json()["by_region"] if r["code"] == "unmapped"
    )
    assert [s["state"] for s in unmapped["states"]] == ["Atlantis"]
    assert get("/api/queues", region="western").status_code == 200
    export(client, world["admin"], "applications.csv", region="southern")
    assert _exports()[-1].payload["filters"]["region"] == "southern"


def test_a_state_variant_with_case_and_spaces_lands_in_one_row(client, world):
    case(client, world, "Chennai One", "Tamil Nadu")
    case(client, world, "Chennai Two", "  tamil NADU ")
    stats = client.get(
        "/api/applications/analytics",
        params={"region": "southern"},
        headers=auth_headers(world["reviewer"]),
    ).json()
    southern = next(r for r in stats["by_region"] if r["code"] == "southern")
    assert southern["total"] == 2
    assert [s["total"] for s in southern["states"]] == [2]
    assert southern["states"][0]["state"] == "Tamil Nadu"


def test_application_type_filter_narrows_exports_and_is_audited(client, world):
    case(client, world, "Chennai One")
    case(client, world, "Pune One", "Maharashtra", application_type="change_of_site")
    reviewer = world["reviewer"]
    site = table(export(client, reviewer, "applications.csv", application_type="change_of_site"))
    assert [r["institution"] for r in site] == ["Pune One"]
    summary = client.get(
        "/api/reports/summary",
        params={"application_type": "change_of_site"},
        headers=auth_headers(reviewer),
    )
    assert summary.json()["applications"] == 1
    assert export(client, reviewer, "applications.csv", application_type="nope").status_code == 422
    export(client, world["admin"], "applications.csv", application_type="change_of_site")
    assert _exports()[-1].payload["filters"]["application_type"] == "change_of_site"
