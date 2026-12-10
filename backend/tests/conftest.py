"""Tests run against a separate `wasp_test` database and bucket so they never touch dev data.

The environment is rewritten before any `app` import, because settings are cached on first use.
"""

import os
import uuid

_base_url = os.environ.get(
    "WASP_DATABASE_URL", "postgresql+psycopg://wasp:wasp@localhost:15432/wasp"
)
_server_url, _, _ = _base_url.rpartition("/")
os.environ["WASP_DATABASE_URL"] = f"{_server_url}/wasp_test"
os.environ["WASP_S3_BUCKET"] = "wasp-test"
os.environ["WASP_CELERY_EAGER"] = "true"  # run document processing inline
# Mail is delivered by explicit deliver_pending() calls in tests, not as a side effect of commits.
os.environ["WASP_NOTIFY_DELIVER_ON_COMMIT"] = "false"

from collections.abc import Callable, Iterator  # noqa: E402
from datetime import UTC, date, datetime  # noqa: E402

import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app.auth import create_access_token, hash_password  # noqa: E402
from app.db import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base, Expert, Institution, User  # noqa: E402
from app.models.enums import UserRole  # noqa: E402
from app.notifications.channels import MemoryOutageFlag, set_outage_flag  # noqa: E402
from app.ratelimit import MemoryStore, set_store  # noqa: E402
from app.rules.engine import sync_rules  # noqa: E402
from app.storage import ensure_bucket  # noqa: E402
from app.workflow.runner import setup_checkpointer  # noqa: E402
from tests.fixtures import report_pdf  # noqa: E402

PASSWORD = "test-password"


def utc_today() -> date:
    """The app dates milestones in UTC, so tests must count days the same way."""
    return datetime.now(UTC).date()


@pytest.fixture(scope="session", autouse=True)
def test_database() -> Iterator[None]:
    admin = create_engine(f"{_server_url}/postgres", isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        if not conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = 'wasp_test'")):
            conn.execute(text("CREATE DATABASE wasp_test"))
        # Held for the whole run: a second run on wasp_test would truncate the first one's data.
        if not conn.scalar(text("SELECT pg_try_advisory_lock(26262)")):
            admin.dispose()
            pytest.exit(
                "Another pytest run is using wasp_test; wait for it to finish.", returncode=3
            )
        command.upgrade(Config("alembic.ini"), "head")
        setup_checkpointer()
        ensure_bucket()
        yield
    admin.dispose()
    engine.dispose()


@pytest.fixture(autouse=True)
def clean_tables() -> Iterator[None]:
    with SessionLocal() as db:
        sync_rules(db)  # rules are reference data; tests (e.g. verification) may change them
    yield
    tables = ", ".join(
        [t.name for t in Base.metadata.sorted_tables]
        + ["checkpoints", "checkpoint_blobs", "checkpoint_writes"]  # LangGraph case state
    )
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} CASCADE"))


@pytest.fixture(autouse=True)
def rate_limit_store() -> Iterator[MemoryStore]:
    """Each test counts public requests in its own memory, never in the shared Redis."""
    store = MemoryStore()
    set_store(store)
    yield store


@pytest.fixture(autouse=True)
def outage_flag() -> Iterator[MemoryOutageFlag]:
    """The simulated mailbox outage lives in memory per test, never in the shared Redis."""
    flag = MemoryOutageFlag()
    set_outage_flag(flag)
    yield flag


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def make_institution() -> Callable[..., Institution]:
    counter = iter(range(1, 10_000))

    def _make(name: str = "Test Institute") -> Institution:
        with SessionLocal() as db:
            institution = Institution(name=name, aicte_id=f"TEST-{next(counter):04d}")
            db.add(institution)
            db.commit()
            return institution

    return _make


@pytest.fixture
def make_user(make_institution) -> Callable[..., User]:
    counter = iter(range(1, 10_000))

    def _make(
        role: UserRole = UserRole.REVIEWER,
        is_active: bool = True,
        institution: Institution | None = None,
    ) -> User:
        if role == UserRole.INSTITUTION and institution is None:
            institution = make_institution()
        with SessionLocal() as db:
            user = User(
                email=f"{role.value}-{next(counter)}@test.dev",
                full_name="Test User",
                password_hash=hash_password(PASSWORD),
                role=role,
                is_active=is_active,
                institution_id=institution.id if institution else None,
            )
            db.add(user)
            db.commit()
            return user

    return _make


def auth_headers(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user)}"}


def milestone_payload(kind: str, recommendation: str = "supports") -> dict:
    """A valid body for each milestone kind in app/stages.yaml (the report is a file)."""
    today = utc_today()
    return {
        "visit_scheduled": {
            "visit_date": today.isoformat(),
            "panel": ["A. Rao", "B. Iyer"],
        },
        "hearing_scheduled": {
            "hearing_date": today.isoformat(),
            "panel": ["C. Nair"],
        },
        "visit_completed": {"visited_on": today.isoformat(), "notes": "Labs inspected."},
        "hearing_held": {"held_on": today.isoformat()},
        "recommendation": {
            "value": recommendation,
            "rationale": "The facilities match what the institution declared.",
        },
    }[kind]


def seed_experts(n: int = 3, state: str = "Tamil Nadu") -> list[str]:
    """Fresh experts with a computer-science discipline, so each panel starts from zero load."""
    ids = []
    with SessionLocal() as db:
        for _ in range(n):
            tag = uuid.uuid4().hex[:10]
            expert = Expert(
                name=f"Expert {tag}",
                email=f"{tag}@experts.example",
                home_state=state,
                disciplines=["cse"],
                coi_institution_ids=[],
                coi_names=[],
                blocked=[],
                is_active=True,
            )
            db.add(expert)
            db.flush()
            ids.append(str(expert.id))
        db.commit()
    return ids


def record_milestone(client, user: User, app_id, kind: str, **kwargs):
    """POST one milestone; `report_uploaded` sends a PDF, the rest send JSON. A visit is booked
    only through a confirmed panel, so `visit_scheduled` confirms one with fresh experts."""
    path = f"/api/applications/{app_id}/milestones/{kind}"
    if kind == "report_uploaded":
        files = {"file": ("report.pdf", kwargs.get("pdf") or report_pdf(), "application/pdf")}
        return client.post(path, files=files, headers=auth_headers(user))
    body = kwargs.get("body") or milestone_payload(kind, kwargs.get("recommendation", "supports"))
    if kind == "visit_scheduled":
        panel = {"visit_date": body["visit_date"], "expert_ids": seed_experts()}
        return client.post(
            f"/api/applications/{app_id}/panel/confirm", json=panel, headers=auth_headers(user)
        )
    return client.post(path, json=body, headers=auth_headers(user))


def complete_milestones(client, user: User, app_id, recommendation: str = "supports") -> dict:
    """Record every remaining milestone of the case's committee stage, in order."""
    while True:
        res = client.get(f"/api/applications/{app_id}/milestones", headers=auth_headers(user))
        assert res.status_code == 200, res.text
        view = res.json()
        if view["next_kind"] is None:
            return view
        done = record_milestone(
            client, user, app_id, view["next_kind"], recommendation=recommendation
        )
        assert done.status_code == 201, done.text


def recommend_and_decide(client, reviewer: User, authority: User, app_id, decision: dict):
    """Scrutiny-only case: the reviewer recommends the outcome, then the authority decides."""
    res = client.post(
        f"/api/applications/{app_id}/recommendation",
        json={
            "recommendation": decision["decision"],
            "reason": decision.get("reason") or "Recommending this outcome.",
        },
        headers=auth_headers(reviewer),
    )
    assert res.status_code == 202, res.text
    return client.post(
        f"/api/applications/{app_id}/decision", json=decision, headers=auth_headers(authority)
    )


@pytest.fixture
def authority(make_user) -> User:
    return make_user(UserRole.COMPETENT_AUTHORITY)
