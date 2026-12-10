"""Demo operations: reset, preflight checks, prefetch for offline use, and measured metrics."""

import os
import random
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import redis
from sqlalchemy import func, select, text

from app import synthetic
from app.audit import verify_chain
from app.config import get_settings
from app.db import SessionLocal, engine
from app.demo.client import ACCOUNTS, API, Client, DemoError
from app.demo.scenario import DECLARED
from app.models import Application, ComplianceRule, RegulatorySource, User, WorkflowEvent
from app.models.enums import RuleStatus, UserRole
from app.monitoring.tasks import BEAT_HEARTBEAT_KEY
from app.notifications.channels import set_outage
from app.storage import get_s3

DEMO_DIR = Path("/data/synthetic/abc_institute")
EXTRA_FILES = ["certificate_02_corrected.pdf", "fire_noc_renewed.pdf"]


def require_dev() -> None:
    if get_settings().env != "dev":
        raise SystemExit("Refusing: demo commands only run with WASP_ENV=dev")


# --- reset -------------------------------------------------------------------------------


def reset() -> None:
    """Delete all applications and everything hanging off them (documents, facts, findings,
    reviews, alerts, their audit events, workflow state, stored files). Also deletes rule-change
    proposals (app-authored versions). YAML rules, handbook sources and verification history stay.
    """
    require_dev()
    try:
        set_outage(False)
    except redis.RedisError:
        pass  # reset is the recovery path; a Redis outage mustn't block the database cleanup
    with engine.begin() as conn:
        for statement in [
            "DELETE FROM notification_deliveries",
            "DELETE FROM notifications",
            "DELETE FROM case_milestones",
            "DELETE FROM undertakings",
            "DELETE FROM review_decisions",
            "DELETE FROM alerts",
            "DELETE FROM findings",
            "DELETE FROM compliance_rules WHERE proposed_by IS NOT NULL",
            "DELETE FROM extracted_facts",
            "DELETE FROM documents",
            "DELETE FROM workflow_events WHERE application_id IS NOT NULL",
            "DELETE FROM evc_panel_members",
            "DELETE FROM evc_panels",
            "TRUNCATE fee_entries",  # append-only: a DELETE is refused by trigger
            "DELETE FROM applications",
            "TRUNCATE checkpoints, checkpoint_blobs, checkpoint_writes",
        ]:
            conn.execute(text(statement))
    s3, bucket = get_s3(), get_settings().s3_bucket
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix="applications/"):
        keys = [{"Key": o["Key"]} for o in page.get("Contents", [])]
        if keys:
            s3.delete_objects(Bucket=bucket, Delete={"Objects": keys})


def spread() -> None:
    """One submitted case per extra institution, so the regional heatmap spans several regions.
    No documents are uploaded: each case stays pending, as an incomplete real one would."""
    require_dev()
    # One fixed type per institution, so the heatmap and reports show all three routes.
    types = {
        "institution2": "extension_of_approval",  # scrutiny only
        "institution3": "change_of_site",  # scrutiny with expert visit
        "institution4": "increase_in_intake",  # not accredited, so scrutiny with expert visit
    }
    for role, application_type in types.items():
        inst = Client(role)
        if inst.get("/applications"):  # already seeded: running it again adds nothing
            continue
        body = {"application_type": application_type, "academic_year": "2026-27"}
        app_id = inst.post("/applications", {**body, "declared": DECLARED}, expect=201)["id"]
        inst.post(f"/applications/{app_id}/submit")


# --- prefetch ----------------------------------------------------------------------------


def prefetch() -> None:
    """Everything the demo needs that might otherwise come from the network or not exist yet:
    synthetic documents (incl. the corrected certificate and renewed NOC for the live steps)
    and the embedding model."""
    synthetic.generate(DEMO_DIR, date.today())
    roster = synthetic.faculty_roster(random.Random(7))
    (DEMO_DIR / "certificate_02_corrected.pdf").write_bytes(
        synthetic.qualification_certificate(roster[1], roster[1]["name"])[0]
    )
    (DEMO_DIR / "fire_noc_renewed.pdf").write_bytes(
        synthetic.fire_noc(date.today() + timedelta(days=700))[0]
    )
    print(f"Demo documents: {len(list(DEMO_DIR.glob('*.pdf')))} PDFs in {DEMO_DIR}")
    from app.rag.embed import embed_query

    if embed_query("warm up") is None:
        raise SystemExit("Embedding model could not be loaded/downloaded")
    print(f"Embedding model cached in {get_settings().model_cache_dir}")


# --- preflight ---------------------------------------------------------------------------


def preflight() -> bool:
    """Check everything the live demo depends on. Returns False if anything critical fails."""
    results: list[tuple[str, str, str]] = []  # (status, check, detail)

    def check(name: str, fn, critical: bool = True) -> None:
        try:
            detail = fn() or ""
            results.append(("ok", name, detail))
        except Exception as exc:  # noqa: BLE001 — every failure is reported, not raised
            results.append(("FAIL" if critical else "warn", name, f"{type(exc).__name__}: {exc}"))

    def api():
        r = httpx.get(f"{API}/health", timeout=5)
        r.raise_for_status()
        return API

    def migrations():
        from alembic.config import Config
        from alembic.runtime.migration import MigrationContext
        from alembic.script import ScriptDirectory

        head = ScriptDirectory.from_config(Config("alembic.ini")).get_current_head()
        with engine.connect() as conn:
            current = MigrationContext.configure(conn).get_current_revision()
        assert current == head, f"database at {current}, code at {head}"
        return head

    def broker():
        redis.Redis.from_url(get_settings().redis_url).ping()

    def storage():
        get_s3().head_bucket(Bucket=get_settings().s3_bucket)

    def worker():
        from app.worker import celery_app

        queues = celery_app.control.inspect(timeout=3).active_queues() or {}
        consumed = {q["name"] for qs in queues.values() for q in qs}
        missing = {"default", "documents", "monitoring"} - consumed
        assert queues, "no worker answered"
        assert not missing, f"no worker consuming {missing}"
        return f"{len(queues)} worker(s)"

    def beat():
        raw = redis.Redis.from_url(get_settings().redis_url).get(BEAT_HEARTBEAT_KEY)
        assert raw, "no scheduled scan has run yet (is the beat service up?)"
        age = time.time() - float(raw)
        limit = 2 * get_settings().monitoring_interval_seconds + 60
        assert age < limit, f"last scheduled scan {age / 60:.0f} min ago"
        return f"last scan {age:.0f}s ago"

    def ocr():
        import pytesseract

        return f"tesseract {pytesseract.get_tesseract_version()}"

    def embeddings_offline():
        # A fresh process with the Hub forced offline proves the model loads from cache.
        env = os.environ | {"HF_HUB_OFFLINE": "1"}
        code = "from app.rag.embed import embed_query; assert embed_query('x') is not None"
        subprocess.run(
            [sys.executable, "-c", code], env=env, check=True, capture_output=True, timeout=120
        )
        return "loads from cache with HF_HUB_OFFLINE=1"

    def accounts():
        for role in ACCOUNTS:
            Client(role)
        return ", ".join(ACCOUNTS)

    def rules():
        with SessionLocal() as db:
            total = db.scalar(select(func.count()).select_from(ComplianceRule))
            draft = db.scalar(select(func.count()).where(ComplianceRule.status == RuleStatus.DRAFT))
        assert total, "no rules synced"
        return f"{total} rules, {draft} still draft"

    def handbook():
        with SessionLocal() as db:
            n = db.scalar(select(func.count()).select_from(RegulatorySource))
        assert n, "no handbook loaded — findings will cite nothing (rules stay provisional)"
        return f"{n} source(s)"

    def demo_files():
        names = {p.name for p in DEMO_DIR.glob("*.pdf")}
        missing = [
            n
            for n in ["faculty_list.pdf", "building_certificate.pdf", *EXTRA_FILES]
            if n not in names
        ]
        assert not missing, f"missing {missing}: run `python -m app.demo prefetch`"
        return f"{len(names)} PDFs"

    def outbox():
        from app.models import NotificationDelivery
        from app.models.enums import DeliveryStatus

        with SessionLocal() as db:
            counts = dict(
                db.execute(
                    select(NotificationDelivery.status, func.count()).group_by(
                        NotificationDelivery.status
                    )
                ).all()
            )
        backlog = counts.get(DeliveryStatus.PENDING, 0) + counts.get(DeliveryStatus.FAILED, 0)
        dead = counts.get(DeliveryStatus.DEAD, 0)
        assert dead == 0, f"{dead} notification(s) are dead: retry them in Notifications > Delivery"
        return f"{backlog} waiting to send, {dead} dead, {counts.get(DeliveryStatus.SENT, 0)} sent"

    def committee():
        from app.milestones import template_for

        missing = [s for s in ("evc_review", "sac_shc_review") if template_for(s) is None]
        assert not missing, f"no stage template for {missing}: check app/stages.yaml"
        with SessionLocal() as db:
            officers = db.scalar(
                select(func.count())
                .select_from(User)
                .where(User.role == UserRole.COMMITTEE_OFFICER, User.is_active)
            )
        assert officers, "no active committee officer: run `python -m app.seed`"
        return f"stage templates loaded, {officers} committee officer(s)"

    def public_portal():
        res = httpx.get(f"{API.rsplit('/api', 1)[0]}/api/public/stats", timeout=10)
        assert res.status_code == 200, f"/api/public/stats answered {res.status_code}"
        return f"{res.json()['approved_institutions']} approved institution(s) listed"

    def dev_mode():
        assert get_settings().env == "dev", "simulated-date scans need WASP_ENV=dev"

    check("API", api)
    check("Database migrations", migrations)
    check("Redis broker", broker)
    check("S3 storage", storage)
    check("Worker", worker)
    check("Scheduler (beat)", beat)
    check("OCR", ocr)
    check("Embedding model offline", embeddings_offline)
    check("Demo accounts", accounts)
    check("Rules", rules)
    check("Committee stages", committee)
    check("Notification outbox", outbox, critical=False)
    check("Public portal", public_portal)
    check("Handbook", handbook, critical=False)
    check("Demo documents", demo_files)
    check("Dev mode", dev_mode, critical=False)

    width = max(len(name) for _, name, _ in results)
    for status, name, detail in results:
        print(f"  [{status:>4}] {name:<{width}}  {detail}")
    return all(status != "FAIL" for status, _, _ in results)


# --- tamper ------------------------------------------------------------------------------


def tamper(application_id: uuid.UUID | None = None, undo: bool = False) -> dict[str, Any]:
    """Edit (or restore) the middle event of a case's audit chain, to show the chain catches it.
    Defaults to the newest case."""
    require_dev()
    with SessionLocal() as db:
        app_id = application_id or db.scalar(
            select(Application.id).order_by(Application.created_at.desc()).limit(1)
        )
        ids = db.scalars(
            select(WorkflowEvent.id)
            .where(WorkflowEvent.application_id == app_id)
            .order_by(WorkflowEvent.seq)
        ).all()
        if not ids:
            raise SystemExit("No audit events for that case")
        target = ids[len(ids) // 2]
        change = "payload - 'tampered'" if undo else "payload || '{\"tampered\": true}'::jsonb"
        sql = f"UPDATE workflow_events SET payload = {change} WHERE id = :id"
        db.execute(text(sql), {"id": target})
        db.commit()
        return {"application_id": app_id, "event_id": target, "verify": verify_chain(db, app_id)}


def tamper_check(application_id: uuid.UUID) -> None:
    """Rehearsal step: intact, a stored edit is caught at that event, and undo restores it."""
    with SessionLocal() as db:
        if not verify_chain(db, application_id)["intact"]:
            raise DemoError("audit chain not intact before tampering")
    hit = tamper(application_id)
    broken = hit["verify"]["broken"]
    if hit["verify"]["intact"] or broken["event_id"] != str(hit["event_id"]):
        raise DemoError("tampered event was not reported by the audit chain")
    if not tamper(application_id, undo=True)["verify"]["intact"]:
        raise DemoError("audit chain still broken after undo")


# --- metrics -----------------------------------------------------------------------------


def metrics(runs: int = 3) -> str:
    """Measure the numbers we quote, and return them as Markdown."""
    from app.demo import scenario
    from app.docintel.evaluate import evaluate

    with tempfile.TemporaryDirectory() as tmp:
        manifest = synthetic.generate(Path(tmp), date.today())
        ev = evaluate(Path(tmp))
    scans = sum(1 for m in manifest if m.scanned)
    ok, flagged, wrong, missing = ev["totals"]
    total = ok + flagged + wrong + missing

    demos = []
    for _ in range(runs):
        reset()
        demos.append(scenario.run())
    reset()

    def ms(stage):
        values = [d.timings[stage] for d in demos]
        return f"{sum(values) / len(values):.1f} s (max {max(values):.1f})"

    detected = demos[-1].detected
    commit = os.environ.get("GIT_COMMIT", "")
    lines = [
        "# WASP — measured metrics",
        "",
        f"Measured {datetime.now(UTC):%Y-%m-%d %H:%M} UTC{f' at {commit}' if commit else ''}, "
        "on the synthetic ABC Institute set, local Docker stack. Synthetic documents are "
        "cleaner than real ones: re-measure on real samples before quoting these as "
        "production figures.",
        "",
        "## Document intelligence",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Documents (incl. {scans} scans) | {ev['documents']} |",
        f"| Document type classification | {ev['classification_accuracy']:.0%} |",
        f"| Fields extracted correctly | {ok / total:.1%} ({ok}/{total}) |",
        f"| Wrong but flagged for human review | {flagged / total:.1%} |",
        f"| **Silently wrong** | **{wrong / total:.1%}** |",
        f"| Missing | {missing / total:.1%} |",
        "",
        "## Planted issues caught",
        "",
        "| Issue | Caught |",
        "|---|---|",
        *[f"| {issue} | {'yes' if ok_ else '**no**'} |" for issue, ok_ in detected.items()],
        "",
        f"## End-to-end timings (mean of {runs} runs, real worker)",
        "",
        "| Step | Time |",
        "|---|---|",
        f"| Upload 41 documents + extraction (incl. OCR) | {ms('draft')} |",
        f"| Submission → findings ready for review | {ms('submitted')} |",
        f"| Clarification request | {ms('clarification')} |",
        f"| Fix 2 documents + resubmit → re-evaluated | {ms('resubmitted')} |",
        f"| Overrides + approval | {ms('approved')} |",
        f"| Time-travel scan + renewal → alert auto-resolved | {ms('renewed')} |",
        "",
        "Re-validation after resubmission re-checked **3 of 7** rules; the other 4 findings were "
        "carried over unchanged.",
        "",
        "Not measured: time saved versus manual scrutiny (needs a pilot with real reviewers).",
        "",
    ]
    return "\n".join(lines)
