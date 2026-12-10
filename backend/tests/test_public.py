"""The public verification portal: allow-listed fields only, approved institutions only, and a
rate limit. Nothing here signs in."""

import re
from pathlib import Path

import pytest
import redis
from sqlalchemy import select
from starlette.requests import Request

from app.api.public import PublicApproval, PublicInstitution, PublicStats, PublicTrack
from app.config import get_settings
from app.db import SessionLocal
from app.models import Application, Institution, User
from app.models.enums import UserRole
from app.public import DISCLAIMER, TRACK_STAGES, case_reference
from app.ratelimit import MemoryStore, client_ip, set_store
from tests.conftest import complete_milestones, recommend_and_decide
from tests.test_queues import advance, clear_scrutiny, create, submit
from tests.test_workflow import APPROVE, post

SECRET_EMAIL = "principal-secret@abc-college.example"
REVIEWER_NAME = "Reviewer Zephyrine Quill"
LEAK_WORDS = [
    SECRET_EMAIL,
    REVIEWER_NAME,
    "faculty_count",
    "sanctioned_intake",
    "finding",
    "evidence",
    "document",
    "alert",
    "reviewer",
    "reason",
]


@pytest.fixture
def world(client, make_user, make_institution):
    def institution(name, state="Tamil Nadu", city="Chennai"):
        inst = make_institution(name)
        with SessionLocal() as db:
            row = db.get(Institution, inst.id)
            row.state, row.city, row.contact_email = state, city, SECRET_EMAIL
            db.commit()
        return inst

    reviewer = make_user(UserRole.REVIEWER)
    with SessionLocal() as db:
        db.get(User, reviewer.id).full_name = REVIEWER_NAME
        db.commit()
    return {
        "reviewer": reviewer,
        "committee": make_user(UserRole.COMMITTEE_OFFICER),
        "authority": make_user(UserRole.COMPETENT_AUTHORITY),
        "institution": institution,
        "make_user": make_user,
    }


def case_for(client, world, inst, *, until="submitted", **over):
    """A case for `inst`, taken as far as `until`: submitted, clarification, approved, rejected."""
    user = world["make_user"](UserRole.INSTITUTION, institution=inst)
    app_id = create(client, user, **over)
    if until == "draft":
        return app_id
    submit(client, user, app_id)
    if until == "submitted":
        return app_id
    reviewer = world["reviewer"]
    if until == "clarification":
        body = {"message": "Please upload the missing certificate.", "finding_ids": []}
        post(client, reviewer, f"applications/{app_id}/clarification", body)
        return app_id
    clear_scrutiny(client, reviewer, app_id)
    decision = APPROVE if until == "approved" else {"decision": "reject", "reason": "Not enough."}
    assert (
        recommend_and_decide(client, reviewer, world["authority"], app_id, decision).status_code
        == 202
    )
    return app_id


def get_public(client, path, **params):
    return client.get(f"/api/public/{path}", params=params)


def names(client, **params):
    return [i["name"] for i in get_public(client, "institutions", **params).json()["items"]]


# --- The allow-list -----------------------------------------------------------------------


def test_the_response_models_are_an_allow_list_that_fails_on_new_fields():
    """Adding a field to a public response must be a deliberate edit of this test."""
    assert set(PublicInstitution.model_fields) == {"name", "aicte_id", "city", "state", "approvals"}
    assert set(PublicApproval.model_fields) == {
        "application_type",
        "programme",
        "academic_year",
        "approved_on",
        "with_conditions",
    }
    assert set(PublicTrack.model_fields) == {
        "stage",
        "stage_index",
        "stages",
        "last_updated",
        "disclaimer",
    }
    assert set(PublicStats.model_fields) == {"approved_institutions", "by_state", "disclaimer"}


def test_an_approved_institution_is_listed_with_exactly_the_allow_listed_fields(client, world):
    inst = world["institution"]("Abc College of Engineering")
    case_for(client, world, inst, until="approved")
    page = get_public(client, "institutions").json()
    assert set(page) == {"items", "total", "limit", "offset", "disclaimer"}
    assert page["disclaimer"] == DISCLAIMER and page["total"] == 1
    (item,) = page["items"]
    assert set(item) == {"name", "aicte_id", "city", "state", "approvals"}
    assert item["name"] == "Abc College of Engineering" and item["aicte_id"] == inst.aicte_id
    assert (item["city"], item["state"]) == ("Chennai", "Tamil Nadu")
    (approval,) = item["approvals"]
    assert set(approval) == {
        "application_type",
        "programme",
        "academic_year",
        "approved_on",
        "with_conditions",
    }
    assert approval["application_type"] == "Extension of approval"
    assert (
        approval["programme"] == "B.E. Computer Science" and approval["academic_year"] == "2026-27"
    )
    assert approval["approved_on"]  # the day the reviewer decided
    detail = get_public(client, f"institutions/{inst.aicte_id}").json()
    assert set(detail) == {"institution", "disclaimer"} and detail["institution"] == item


def test_nothing_internal_leaks_into_any_public_response(client, world):
    """Inspect the raw text, so a field added anywhere in the payload is caught."""
    inst = world["institution"]("Abc College of Engineering")
    app_id = case_for(client, world, inst, until="approved")
    with SessionLocal() as db:
        application = db.get(Application, app_id)
        secrets = [str(application.id), str(application.institution_id), str(app_id)[:8]]
        secrets += [str(u.id) for u in db.scalars(select(User))]
    reference = case_reference(application)
    bodies = [
        get_public(client, "institutions").text,
        get_public(client, f"institutions/{inst.aicte_id}").text,
        get_public(client, "track", reference=reference, aicte_id=inst.aicte_id).text,
        get_public(client, "stats").text,
    ]
    for text in bodies:
        for word in [*LEAK_WORDS, *secrets]:
            assert word.lower() not in text.lower().replace(DISCLAIMER.lower(), ""), word
        assert "@" not in text


def test_only_approved_institutions_appear_and_pending_or_rejected_cases_never_leak(client, world):
    approved = world["institution"]("Approved Institute")
    pending = world["institution"]("Pending Institute")
    rejected = world["institution"]("Rejected Institute")
    asked = world["institution"]("Clarification Institute")
    draft = world["institution"]("Draft Institute")
    case_for(client, world, approved, until="approved")
    case_for(client, world, pending)
    case_for(client, world, rejected, until="rejected")
    case_for(client, world, asked, until="clarification")
    case_for(client, world, draft, until="draft")
    assert names(client) == ["Approved Institute"]
    assert names(client, q="Pending") == [] and names(client, q="Rejected") == []
    for other in (pending, rejected, asked, draft):
        res = get_public(client, f"institutions/{other.aicte_id}")
        assert res.status_code == 404
        assert other.name not in res.text
    stats = get_public(client, "stats").json()
    assert stats["approved_institutions"] == 1


def test_an_institution_with_a_later_pending_case_shows_only_the_approval(client, world):
    inst = world["institution"]("Mixed Institute")
    case_for(client, world, inst, until="approved")
    case_for(client, world, inst, academic_year="2027-28")  # submitted, not decided
    (item,) = get_public(client, "institutions").json()["items"]
    assert [a["academic_year"] for a in item["approvals"]] == ["2026-27"]


def test_an_unknown_institution_and_one_with_no_approval_look_the_same(client, world):
    pending = world["institution"]("Pending Institute")
    case_for(client, world, pending)
    known = get_public(client, f"institutions/{pending.aicte_id}")
    unknown = get_public(client, "institutions/NO-SUCH-ID")
    assert known.status_code == unknown.status_code == 404
    assert known.json() == unknown.json()


# --- Search -------------------------------------------------------------------------------


def test_search_filters_and_wildcards(client, world):
    chennai = world["institution"]("Anna Nagar Institute", "Tamil Nadu", "Chennai")
    pune = world["institution"]("Deccan Institute 100%_pure", "Maharashtra", "Pune")
    accent = world["institution"]("Édouard Technical College", "Kerala", "Kochi")
    case_for(client, world, chennai, until="approved")
    case_for(client, world, pune, until="approved", academic_year="2027-28")
    case_for(client, world, accent, until="approved")
    assert len(names(client)) == 3
    assert names(client, q="anna") == ["Anna Nagar Institute"]
    assert names(client, q=chennai.aicte_id) == ["Anna Nagar Institute"]
    assert names(client, state="maharashtra") == ["Deccan Institute 100%_pure"]
    assert names(client, academic_year="2027-28") == ["Deccan Institute 100%_pure"]
    assert names(client, q="Édouard") == ["Édouard Technical College"]
    # SQL wildcards are literal text, not patterns.
    assert names(client, q="%") == ["Deccan Institute 100%_pure"]
    assert names(client, q="_") == ["Deccan Institute 100%_pure"]
    assert names(client, q="100%_pure") == ["Deccan Institute 100%_pure"]
    assert names(client, q="'; DROP TABLE institutions; --") == []
    assert names(client, q="Anna", state="Kerala") == []


def test_pagination_clamps_the_limit(client, world):
    for i in range(3):
        case_for(client, world, world["institution"](f"Institute {i}"), until="approved")
    page = get_public(client, "institutions", limit=2).json()
    assert [len(page["items"]), page["total"], page["limit"]] == [2, 3, 2]
    second = get_public(client, "institutions", limit=2, offset=2).json()
    assert [i["name"] for i in second["items"]] == ["Institute 2"]
    assert get_public(client, "institutions", limit=100000).json()["limit"] == 50
    assert get_public(client, "institutions", limit=0).status_code == 422
    assert get_public(client, "institutions", offset=-1).status_code == 422


# --- Tracking -----------------------------------------------------------------------------


def reference_of(app_id):
    with SessionLocal() as db:
        return case_reference(db.get(Application, app_id))


def test_tracking_returns_a_coarse_stage_and_a_date_only(client, world):
    inst = world["institution"]("Tracked Institute")
    app_id = case_for(client, world, inst)
    res = get_public(client, "track", reference=reference_of(app_id), aicte_id=inst.aicte_id)
    assert res.status_code == 200
    body = res.json()
    assert set(body) == {"stage", "stage_index", "stages", "last_updated", "disclaimer"}
    assert body["stage"] == "Under scrutiny" and body["stages"] == TRACK_STAGES
    assert res.headers["cache-control"] == "no-store"
    lower = get_public(
        client, "track", reference=reference_of(app_id).lower(), aicte_id=inst.aicte_id
    )
    assert lower.status_code == 200  # references are typed by hand


def test_tracking_follows_the_case_through_every_coarse_stage(client, world, make_user):
    inst = world["institution"]("Tracked Institute")
    user = make_user(UserRole.INSTITUTION, institution=inst)
    reviewer = world["reviewer"]
    app_id = create(client, user, application_type="increase_in_intake")

    def stage():
        res = get_public(client, "track", reference=reference_of(app_id), aicte_id=inst.aicte_id)
        return res.json()["stage"] if res.status_code == 200 else res.status_code

    assert stage() == 404  # a draft has not been received
    submit(client, user, app_id)
    assert stage() == "Under scrutiny"
    clear_scrutiny(client, reviewer, app_id)
    assert advance(client, reviewer, app_id).status_code == 202
    assert stage() == "With the committee"
    complete_milestones(client, world["committee"], app_id)
    assert advance(client, world["committee"], app_id).status_code == 202
    assert stage() == "Awaiting decision"
    authority = world["authority"]
    assert post(client, authority, f"applications/{app_id}/decision", APPROVE).status_code == 202
    assert stage() == "Decided"


def test_a_rejected_case_reads_decided_and_the_outcome_is_not_published(client, world):
    inst = world["institution"]("Rejected Institute")
    app_id = case_for(client, world, inst, until="rejected")
    res = get_public(client, "track", reference=reference_of(app_id), aicte_id=inst.aicte_id)
    assert res.json()["stage"] == "Decided"
    assert "reject" not in res.text.lower() and "approv" not in res.text.lower()


def test_a_tracking_mismatch_is_the_same_as_unknown(client, world):
    mine = world["institution"]("Mine")
    other = world["institution"]("Other")
    app_id = case_for(client, world, mine)
    case_for(client, world, other)
    real = reference_of(app_id)
    answers = [
        get_public(client, "track", reference=real, aicte_id=other.aicte_id),  # wrong institution
        get_public(client, "track", reference=real, aicte_id="NO-SUCH-ID"),
        get_public(client, "track", reference="EoA/2026-27/ZZZZZZ", aicte_id=mine.aicte_id),
        get_public(client, "track", reference="nonsense", aicte_id=mine.aicte_id),
    ]
    assert {a.status_code for a in answers} == {404}
    assert len({a.text for a in answers}) == 1
    assert {a.headers["cache-control"] for a in answers} == {"no-store"}
    assert get_public(client, "track", reference=real).status_code == 422  # both are required


# --- Stats --------------------------------------------------------------------------------


def test_stats_count_approved_institutions_by_state(client, world):
    for name, state in [("A", "Tamil Nadu"), ("B", "Tamil Nadu"), ("C", "Kerala")]:
        case_for(client, world, world["institution"](name, state), until="approved")
    case_for(client, world, world["institution"]("Pending", "Kerala"))
    res = get_public(client, "stats")
    assert "max-age" in res.headers["cache-control"]
    body = res.json()
    assert body["approved_institutions"] == 3
    assert body["by_state"] == [
        {"state": "Kerala", "institutions": 1},
        {"state": "Tamil Nadu", "institutions": 2},
    ]
    assert body["disclaimer"] == DISCLAIMER


# --- Rate limit ---------------------------------------------------------------------------


def test_requests_over_the_limit_get_429(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "public_rate_limit_per_minute", 5)
    store = MemoryStore()
    set_store(store)
    codes = [get_public(client, "stats").status_code for _ in range(7)]
    assert codes == [200] * 5 + [429] * 2
    blocked = get_public(client, "institutions")
    assert blocked.status_code == 429 and int(blocked.headers["retry-after"]) >= 1
    assert "Too many requests" in blocked.json()["detail"]


def test_the_limit_is_per_client_address(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "public_rate_limit_per_minute", 2)
    forged = {"X-Forwarded-For": "203.0.113.9"}
    for _ in range(2):
        assert client.get("/api/public/stats", headers=forged).status_code == 200
    # A forged forwarding header does not buy a fresh bucket.
    assert (
        client.get("/api/public/stats", headers={"X-Forwarded-For": "198.51.100.1"}).status_code
        == 429
    )


def test_behind_a_trusted_proxy_each_forwarded_client_gets_its_own_bucket(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "public_rate_limit_per_minute", 2)
    monkeypatch.setattr(get_settings(), "trusted_proxies", ["testclient"])
    for ip in ("203.0.113.9", "198.51.100.1"):
        for _ in range(2):
            res = client.get("/api/public/stats", headers={"X-Forwarded-For": ip})
            assert res.status_code == 200


@pytest.mark.parametrize(
    ("peer", "xff", "expected"),
    [
        ("10.0.0.2", "203.0.113.9", "203.0.113.9"),  # trusted proxy: the forwarded client
        ("10.0.0.2", "1.1.1.1, 203.0.113.9", "203.0.113.9"),  # forged leftmost hop is ignored
        ("10.0.0.2", "203.0.113.9, 10.0.0.2", "203.0.113.9"),  # trusted hops are skipped
        ("10.0.0.2", "", "10.0.0.2"),  # no header: the peer
        ("10.0.0.2", "not-an-ip", "10.0.0.2"),  # junk can't mint a bucket
        ("198.51.100.7", "203.0.113.9", "198.51.100.7"),  # untrusted peer: header ignored
    ],
)
def test_client_ip_trusts_forwarded_for_only_from_proxies(monkeypatch, peer, xff, expected):
    monkeypatch.setattr(get_settings(), "trusted_proxies", ["10.0.0.2"])
    headers = [(b"x-forwarded-for", xff.encode())] if xff else []
    request = Request({"type": "http", "client": (peer, 1234), "headers": headers})
    assert client_ip(request) == expected


def test_a_redis_outage_does_not_take_the_public_pages_down(client):
    class Broken:
        def hit(self, key: str, window_seconds: int) -> int:
            raise redis.ConnectionError("down")

    set_store(Broken())
    assert get_public(client, "stats").status_code == 200


def test_the_staff_endpoints_still_need_a_sign_in(client):
    assert client.get("/api/applications").status_code == 401
    assert client.get("/api/notifications").status_code == 401
    # And the public ones need none.
    assert get_public(client, "stats").status_code == 200


def test_public_code_never_touches_an_applications_status():
    import app.api.public as api
    import app.public as logic

    for module in (api, logic):
        source = Path(module.__file__).read_text()
        assert "APPROVED" not in source.replace("ApplicationStatus.APPROVED", "")
        assert not re.search(r"\.status\s*=(?!=)", source) and "setattr" not in source
