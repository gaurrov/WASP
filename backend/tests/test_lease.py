import uuid
from datetime import date, timedelta
from types import SimpleNamespace as NS

from app import synthetic
from app.lease import assess, course_years, minus_years, tier
from app.models.enums import DocumentType, FindingStatus, UserRole
from app.rules.context import EvalContext
from app.rules.engine import guard_low_confidence
from app.rules.evaluators import lease_covers_course_duration
from tests.conftest import auth_headers
from tests.fixtures import demo_documents
from tests.test_applications import NEW_APP, upload

TODAY = date(2026, 12, 10)
THRESHOLD = 0.8
PARAMS = {"course_years": {"be": 4, "mtech": 2}, "warning_days": [365, 180, 90]}
PROGRAMME = "B.E. Computer Science"
DOC = uuid.uuid4()


def fact(name, value, confidence=0.99, raw=None):
    return NS(
        id=uuid.uuid4(),
        document_id=DOC,
        field_name=name,
        value=value,
        raw_text=raw or str(value),
        confidence=confidence,
        page=1,
    )


def land_context(facts, programme=PROGRAMME, land=True):
    documents = [NS(id=DOC, doc_type=DocumentType.LAND_DOCUMENT)] if land else []
    application = NS(declared={"programme": programme}, academic_year="2026-27")
    return EvalContext(application, documents, facts, TODAY, THRESHOLD)


def expiry_on(d: date, confidence=0.99):
    return fact("lease_expiry", d.isoformat(), confidence)


def test_course_years_reads_first_word_only():
    assert course_years("B.E. Computer Science", PARAMS["course_years"]) == 4
    assert course_years("M.Tech. VLSI", PARAMS["course_years"]) == 2
    assert course_years("Law", PARAMS["course_years"]) is None
    assert course_years("", PARAMS["course_years"]) is None
    assert course_years(None, PARAMS["course_years"]) is None


def test_minus_years_falls_back_from_29_february():
    assert minus_years(date(2031, 5, 10), 4) == date(2027, 5, 10)
    assert minus_years(date(2028, 2, 29), 3) == date(2025, 2, 28)


def test_tier_boundaries_follow_the_smallest_window():
    windows = PARAMS["warning_days"]
    expected = {
        365: "within_365",
        366: "ok",
        181: "within_365",
        180: "within_180",
        91: "within_180",
        90: "within_90",
        0: "within_90",
        -1: "breached",
    }
    for days, want in expected.items():
        assert tier(TODAY + timedelta(days=days), TODAY, windows) == want, days


def test_owned_land_has_no_lease_status():
    assert assess(PROGRAMME, {"tenure": fact("tenure", "sale")}, PARAMS, TODAY, THRESHOLD) is None


def test_lease_without_readable_expiry_is_unreadable_not_ok():
    facts = {"tenure": fact("tenure", "lease")}
    status = assess(PROGRAMME, facts, PARAMS, TODAY, THRESHOLD)
    assert status.tier == "unreadable"


def test_unclear_tenure_without_expiry_is_unknown():
    assert assess(PROGRAMME, {}, PARAMS, TODAY, THRESHOLD).tier == "unknown"


def test_garbled_expiry_is_unreadable():
    facts = {"lease_expiry": fact("lease_expiry", None, raw="25°07/2031")}
    assert assess(PROGRAMME, facts, PARAMS, TODAY, THRESHOLD).tier == "unreadable"


def test_low_confidence_expiry_is_unreadable_however_far_off():
    facts = {"lease_expiry": expiry_on(date(2040, 1, 1), confidence=0.5)}
    assert assess(PROGRAMME, facts, PARAMS, TODAY, THRESHOLD).tier == "unreadable"


def test_unknown_course_is_flagged_not_guessed():
    facts = {"lease_expiry": expiry_on(date(2031, 5, 10))}
    assert assess("Law", facts, PARAMS, TODAY, THRESHOLD).tier == "unknown_course"


def test_evaluator_owned_land_is_not_applicable():
    ctx = land_context([fact("tenure", "sale")])
    assert lease_covers_course_duration(ctx, PARAMS).status == FindingStatus.NOT_APPLICABLE


def test_evaluator_without_land_document_is_unknown():
    assert lease_covers_course_duration(land_context([], land=False), PARAMS).status == (
        FindingStatus.UNABLE_TO_DETERMINE
    )


def test_evaluator_passes_when_lease_covers_the_course():
    ctx = land_context([fact("tenure", "lease"), expiry_on(date(2031, 5, 10))])
    result = lease_covers_course_duration(ctx, PARAMS)
    assert result.status == FindingStatus.PASS
    assert result.details["t_cliff"] == "2027-05-10"
    assert result.details["admission_date"] == "2026-07-01"


def test_evaluator_fails_when_the_cliff_is_before_admission():
    ctx = land_context([fact("tenure", "lease"), expiry_on(date(2028, 6, 1))])
    assert lease_covers_course_duration(ctx, PARAMS).status == FindingStatus.FAIL


def test_evaluator_missing_expiry_on_a_lease_needs_review():
    ctx = land_context([fact("tenure", "lease")])
    assert lease_covers_course_duration(ctx, PARAMS).status == FindingStatus.NEEDS_REVIEW


def test_evaluator_unknown_course_needs_review():
    ctx = land_context([expiry_on(date(2031, 5, 10))], programme="Law")
    assert lease_covers_course_duration(ctx, PARAMS).status == FindingStatus.NEEDS_REVIEW


def test_low_confidence_tenure_downgrades_a_pass_to_needs_review():
    ctx = land_context([fact("tenure", "lease", confidence=0.4), expiry_on(date(2031, 5, 10))])
    result = guard_low_confidence(lease_covers_course_duration(ctx, PARAMS), THRESHOLD)
    assert result.status == FindingStatus.NEEDS_REVIEW


def lease_expiry_for(days_to_cliff: int) -> date:
    """An expiry whose four-year-earlier cliff falls `days_to_cliff` days from today."""
    cliff = date.today() + timedelta(days=days_to_cliff)
    return cliff.replace(year=cliff.year + 4)


def submit_leased_case(client, make_user, days_to_cliff: int):
    """A submitted demo application whose land is a lease, not the sale deed."""
    institution = make_user(UserRole.INSTITUTION)
    app = client.post("/api/applications", json=NEW_APP, headers=auth_headers(institution))
    app_id = app.json()["id"]
    lease = synthetic.land_document(lease_expiry_for(days_to_cliff))[0]
    for filename, doc_type, pdf in demo_documents(date.today()):
        if doc_type == "land_document":
            pdf = lease
        upload(client, institution, app_id, pdf, doc_type=doc_type, filename=filename)
    client.post(f"/api/applications/{app_id}/submit", headers=auth_headers(institution))
    return institution, app_id
