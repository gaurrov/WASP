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
    from datetime import date

    from app.api.milestones import parse_occurred
    from app.milestones import template_for

    definition = template_for("evc_review").get("visit_completed")
    today = date.today()
    assert parse_occurred(definition, {"visited_on": today.isoformat()}, ("Visit scheduled", today))
