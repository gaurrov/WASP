import pytest

from app.config import get_settings
from app.demo import ops, scenario


def test_stages_cover_the_story_in_order():
    assert scenario.STAGES == [
        "draft",
        "submitted",
        "clarification",
        "resubmitted",
        "approved",
        "renewed",
    ]
    assert all(callable(getattr(scenario.Demo, s)) for s in scenario.STAGES)


def test_destructive_demo_commands_refuse_outside_dev(monkeypatch):
    monkeypatch.setattr(get_settings(), "env", "production")
    with pytest.raises(SystemExit):
        ops.reset()
    with pytest.raises(ValueError):
        scenario.run(until="nope")


def test_the_committee_story_follows_the_main_story_and_is_complete():
    from app.demo import committee

    assert committee.STAGES == [
        "intake",
        "scrutiny",
        "claimed",
        "visit_booked",
        "milestones",
        "advanced",
        "approved",
        "public",
    ]
    assert all(callable(getattr(committee.CommitteeStory, s)) for s in committee.STAGES)
    with pytest.raises(ValueError):
        committee.run(until="nope")


def test_the_demo_visit_can_be_recorded_as_done_on_the_day_it_is_booked():
    """The committee story books the visit for today so the live demo can finish it truthfully."""
    from app.api.milestones import parse_occurred
    from app.milestones import template_for
    from tests.conftest import utc_today

    definition = template_for("evc_review").get("visit_completed")
    today = utc_today()
    assert parse_occurred(definition, {"visited_on": today.isoformat()}, ("Visit scheduled", today))


def test_load_committee_keep_does_not_reset(monkeypatch):
    from types import SimpleNamespace

    from app.demo import __main__ as cli
    from app.demo import committee

    resets = []
    monkeypatch.setattr(ops, "reset", lambda: resets.append(1))
    monkeypatch.setattr(committee, "run", lambda until: SimpleNamespace(app_id=1))
    monkeypatch.setattr(
        "sys.argv",
        ["app.demo", "load", "--story", "committee", "--stage", "visit_booked", "--keep"],
    )
    assert cli.main() == 0
    assert resets == []


def test_rehearse_resets_only_before_each_run(monkeypatch):
    from types import SimpleNamespace

    from app.demo import __main__ as cli
    from app.demo import committee

    resets = []
    tampered = []
    monkeypatch.setattr(ops, "reset", lambda: resets.append(1))
    monkeypatch.setattr(ops, "tamper_check", tampered.append)
    monkeypatch.setattr(
        scenario, "run", lambda: SimpleNamespace(app_id="case", timings={}, detected={})
    )
    monkeypatch.setattr(committee, "run", lambda: SimpleNamespace(timings={}, detected={}))
    assert cli.rehearse(2) == 0
    assert len(resets) == 2
    assert tampered == ["case", "case"]


def test_reset_clears_the_outage():
    from app.notifications.channels import outage_active, set_outage

    set_outage(True)
    ops.reset()
    assert not outage_active()
