<div align="center">

<img src="docs/images/mark.svg" width="72" height="72" alt="WASP seal">

# WASP

**AICTE approval scrutiny, with the evidence attached.**

Workflow Automation System Project, built for Smart India Hackathon 2026, problem statement **SIH26262**<br>
*Integrated AICTE Approval Workflow Automation, Compliance Monitoring and Alert Management System*

[![CI](https://github.com/gaurrov/WASP/actions/workflows/ci.yml/badge.svg)](https://github.com/gaurrov/WASP/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-18263d)
![React 19](https://img.shields.io/badge/React-19-18263d)
![PostgreSQL + pgvector](https://img.shields.io/badge/PostgreSQL-pgvector-18263d)
![LangGraph](https://img.shields.io/badge/workflow-LangGraph-4338a0)
![Runs offline](https://img.shields.io/badge/runs-offline-2f6b4f)

[Quick start](#quick-start) &nbsp;|&nbsp; [Demo video](docs/demo_recording.mp4) &nbsp;|&nbsp; [Demo playbook](docs/DEMO.md) &nbsp;|&nbsp; [Measured results](docs/METRICS.md) &nbsp;|&nbsp; [Build plan](docs/PLAN.md) &nbsp;|&nbsp; [Module reference](#module-reference)

</div>

<br>

![An approved case in WASP: findings with evidence, and the reviewer's reasons](docs/images/case.png)

## What it does

Institutions applying to AICTE upload dozens of documents: faculty lists, degree certificates,
fire safety certificates, land and building records. Reviewers then check them by hand against
the Approval Process Handbook. WASP does the reading and the cross-checking, and leaves the
decision with people.

- **Reads every document, including scans.** Each extracted value keeps the page and position it
  came from, and how sure the reading is. Anything uncertain is flagged, never trusted.
- **Checks it against versioned rules.** Deterministic checks find missing documents, faculty
  without certificates, mismatched names, faculty shortfalls and expiring certificates. Rules that
  encode an AICTE norm cite the handbook clause, and stay *provisional* until someone verifies it.
- **Runs the case to a decision.** A reviewer confirms or overrides each finding, asks for a
  clarification, or decides. When the institution resubmits, only the checks its changes can
  affect run again.
- **Keeps watching after approval.** Expiring certificates, overdue responses and slow reviews
  become alerts that escalate over time and close only when the documents show the obligation is
  met.
- **Records everything.** Every upload, check, review, decision and alert is in the audit trail.

The principle throughout: **AI extracts and interprets, deterministic rules decide, people approve.**

## Results

Measured on the synthetic demo set with outbound internet blocked (details and caveats in
[docs/METRICS.md](docs/METRICS.md)):

| Measure | Result |
|---|---|
| Document type identified correctly | **100%** of 43 documents, including 3 scans |
| Fields read correctly | **99.4%**; the rest were flagged for a person, **0% silently wrong** |
| Planted problems caught | **6 of 6**: missing document, uncertified faculty, misspelled name, poor scan, faculty shortfall, expiring NOC |
| Re-checking after a fix | **3 of 7** rules re-run; the other findings carried over unchanged |
| Full demo story, end to end | about **8 seconds**, passing 5 of 5 rehearsals |

## How it works

```mermaid
flowchart LR
    A[Institution uploads<br>PDFs and scans] --> B[Document intelligence<br>PyMuPDF and Tesseract OCR]
    B --> C[(Extracted facts<br>value, page, box, confidence)]
    H[Approval Process Handbook] --> I[Clause index<br>keyword + semantic]
    C --> D[Rules engine<br>rules.yaml]
    I --> D
    D --> E[Findings<br>with evidence and citations]
    E --> F{Reviewer}
    F -- approve or reject --> G[Decision<br>and audit trail]
    F -- ask for clarification --> J[Institution fixes<br>and resubmits]
    J -- only affected rules re-run --> D
    G --> K[Monitoring<br>expiry, deadlines, SLAs]
    K --> L[Alerts that close<br>when the data says so]
```

1. **Upload.** Files go to S3-compatible storage. The type is verified from the file itself,
   duplicates are rejected, and a replacement creates a new version.
2. **Extraction.** Native PDF text is used where present and pages without text are OCR'd. A
   classifier checks each file is what the institution says it is.
3. **Evaluation.** On submission the case workflow waits for extraction, then runs the rules.
   Each finding records the facts it relied on and the handbook passages it cites.
4. **Review.** The workflow pauses for a reviewer. A clarification request pauses it again until
   the institution resubmits.
5. **Monitoring.** Scheduled and event-driven scans turn obligations into deduplicated alerts.
6. **Audit.** Every transition is an append-only event.

## Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/images/evidence.png" alt="Evidence viewer"><br><b>Evidence viewer.</b> Every value is boxed where it was read; uncertain readings are amber.</td>
    <td width="50%"><img src="docs/images/overview.png" alt="Reviewer overview"><br><b>Overview.</b> Cases by stage, the reviewer's work list, and open alerts.</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/case.png" alt="Case file"><br><b>Case file.</b> Findings, documents and audit trail, with the decision panel alongside.</td>
    <td width="50%"><img src="docs/images/sign-in.png" alt="Sign in"><br><b>Sign in.</b> Institution, reviewer and administrator roles.</td>
  </tr>
</table>

## Quick start

Requires Docker Desktop (Compose v2).

```bash
git clone https://github.com/gaurrov/WASP.git && cd WASP
docker compose up --build
```

| Service | URL |
|---|---|
| Web app | http://localhost:5173 |
| API and interactive docs | http://localhost:8000/docs |
| S3 storage (SeaweedFS) | http://localhost:8333 |
| PostgreSQL with pgvector | localhost:15432 (`wasp` / `wasp`; set `WASP_DB_PORT` in `.env` to change) |

If a container fails with *port is already allocated* or *ports are not available*, another program
on your machine holds that port: stop it, or for Postgres pick a free port with `WASP_DB_PORT`.

On first start the backend runs migrations, creates the storage bucket, syncs the rules and seeds
the demo accounts. The password for all of them is `wasp1234`.

| Role | Email | Can |
|---|---|---|
| Institution | institution@wasp.dev | Create applications, upload documents, submit, respond to clarifications |
| Reviewer | reviewer@wasp.dev | Work queue, claim and assign cases, findings, clarifications, recommendations, handbook search |
| Competent authority | authority@wasp.dev | Decides cases ready for decision and appeals (hearing date, uphold or overturn). Cannot review or recommend |
| Reviewer (second) | reviewer2@wasp.dev | The same, so cases have someone else to be assigned to |
| Committee officer | committee@wasp.dev | The queue of cases at an EVC or SAC/SHC stage; read-only findings; advance their own stage. Never reviews findings, clarifies, approves or rejects |
| Administrator | admin@wasp.dev | Everything a reviewer can, plus change a case's route, load handbooks and verify rules. Recommends and reverts like a reviewer, but never decides a case |
| Administrator (second) | admin2@wasp.dev | The same. Approves a change proposed by admin@wasp.dev, since a proposer cannot approve their own |

To try the full story with prepared documents:

```bash
docker compose exec backend python -m app.demo prefetch           # demo PDFs and the embedding model
docker compose exec backend python -m app.demo load --stage draft # an application, ready to submit
```

Then follow the 7-minute run sheet in [docs/DEMO.md](docs/DEMO.md).

## Tech stack

| Layer | Choice | Why |
|---|---|---|
| API | FastAPI, SQLAlchemy 2, Alembic, Pydantic | Typed endpoints and reviewed migrations |
| Workflow | LangGraph with a PostgreSQL checkpointer | Cases wait days for people and resume in any worker |
| Background work | Celery with Redis, Celery beat | OCR, indexing, workflow events and scheduled monitoring off the request path |
| Document intelligence | PyMuPDF, Tesseract OCR, Pillow | Native text where possible, OCR with per-word confidence where not |
| Retrieval | PostgreSQL full-text + pgvector, fastembed (`bge-small-en-v1.5`, ONNX) | Hybrid clause search that runs on a laptop, offline |
| Storage | PostgreSQL 17, SeaweedFS (S3-compatible) | One database for records and vectors; documents in object storage |
| Frontend | React 19, TypeScript, Vite, Tailwind CSS 4, TanStack Query | Self-hosted font and icons, so the UI works offline too |
| Delivery | Docker Compose, GitHub Actions | One command to run; CI on every push |

## Project layout

```
WASP/
├── backend/
│   ├── app/            FastAPI app and domain modules (see Module reference)
│   ├── alembic/        database migrations
│   └── tests/          pytest suite (isolated test database and bucket)
├── frontend/src/       React app: pages, components, typed API client
├── docs/               build plan, demo playbook, measured metrics, screenshots
├── infra/              service configuration (SeaweedFS credentials)
├── docker-compose.yml          the full stack
└── docker-compose.offline.yml  override that blocks internet access, for the venue
```

---

## Module reference

### Backend (`backend/app/`)

| Module | Responsibility | Entry points |
|---|---|---|
| `main.py` | FastAPI app, CORS, router registration | `uvicorn app.main:app` |
| `config.py` | All settings, read from `WASP_*` environment variables | `get_settings()` |
| `integrations/` | Mock NSWS, DigiLocker and eSign: each call is rate limited, audited as `integration_call`, and can never fail a case. `approval_order.py` renders the approval order PDF | `call()`, `status()`, `approval_order.render()` |
| `db.py` | SQLAlchemy engine and session factory | `get_db()` dependency, `SessionLocal` |
| `auth.py` | Password hashing (bcrypt), JWT issue/verify, role guard | `CurrentUser`, `require_roles(...)` |
| `storage.py` | S3 client and bucket bootstrap | `get_s3()`, `ensure_bucket()` |
| `worker.py` | Celery app, queue routing, eager mode for tests | `celery -A app.worker worker` |
| `audit.py` | Append-only event log written in the caller's transaction | `record_event(...)` |
| `checklists.py` | Required documents and a plain description per application type (**placeholder**, see limitations): the eight types in the routing table below | `APPLICATION_TYPES` |
| `routing.py` + `routing.yaml` | Derives the approval route from the application type, declared values and the institution's state. Versioned, provisional entries; no match falls back to `scrutiny_only`. Also owns the stage ladder of each route | `derive_route()`, `ROUTE_STAGES` |
| `queues.py` | Who holds a case: the stage-to-owner map, `owner_of()`, assignment clearing, committee-officer visibility, queue timing | `owner_of()`, `committee_visibility()` |
| `milestones.py` + `stages.yaml` | Committee stage templates (EVC: visit scheduled, visit completed, report uploaded, recommendation; SAC/SHC: hearing scheduled, hearing held, recommendation) and the one place milestones are opened or voided (`ensure_stage_milestones`). Entering a stage opens a new round; leaving early voids what was open. Templates are versioned and provisional, and a new stage needs no API change | `ensure_stage_milestones()`, `missing_milestones()` |
| `panels.py` + `panel_rules.yaml` | EVC visit panels: the versioned rules (provisional, with a `norm_note`), and a pure exact solver that suggests a panel for one case. Hard rules (no conflict, no blocked date, distinct affiliations, monthly load) are never relaxed; soft scores are region, discipline and spare load. Infeasible cases say why. `build_candidates()` is the only DB-touching part | `suggest()`, `validate()`, `active_rules()`, `build_candidates()` |
| `api/panels.py` + `models/panel.py` + `experts_seed.py` | Expert registry (admin CRUD, audited), suggest / confirm / drop-and-replace for a case in EVC review. Confirming books the visit through the milestone recorder and emails the experts (no login: `notify_email`). Experts are reference data and survive a demo reset | `/experts`, `/applications/{id}/panel/*` |
| `journey.py` | Where a case is, who holds it, what happens next and by when, all computed from status, audit events, milestones, findings and documents (nothing stored twice): `next_action()` (phrased for the viewer; an institution never hears about staffing), `build_journey()`, `pending_tasks()` (overdue, due this week, later, waiting on others). Admins act only on cases they hold themselves | `next_action()`, `build_journey()`, `pending_tasks()` |
| `undertakings.py` + `api/undertakings.py` | Conditions of approval: attached to an approval in the decision's own transaction (`create()`), evidenced by the institution against the condition, and accepted, sent back or waived by staff. Overdue is computed on read. Never changes an application's status | `create()`, `state()`, `/applications/{id}/undertakings` |
| `fees.py` + `fees.yaml` + `api/fees.py` + `models/fees.py` | Illustrative fee and deposit ledger per case, in integer paise. Append-only (trigger), each line audited. Amounts are placeholders, not AICTE's fee schedule. Money never decides an application | `raise_fee_due()`, `hold_deposit()`, `append()`, `summary()`, `/applications/{id}/fees` |
| `validity.py` | Certificate validity per current document. A missing, unparseable or low-confidence date is `unreadable`, never `valid` | `document_validity()` |
| `public.py` + `ratelimit.py` | What the public may learn (allow-listed fields only, approved institutions only, coarse tracking stage) and the per-IP fixed-window rate limit (Redis, injectable store, fails open) | `search_institutions()`, `track()`, `public_rate_limit` |
| `reports.py` + `regions.py` + `aicte_regions.yaml` | CSV exports (UTF-8 with BOM, fixed columns, cells starting with `=`, `+`, `-`, `@` get a leading quote), the summary behind the Reports page, and the state and region filters. Regions group states under the 8 AICTE regional offices; the mapping is provisional (`version` and `status` in the YAML) and any state no region covers shows as "Unmapped" | `csv_stream()`, `average_days_per_stage()`, `in_state()`, `in_region()`, `region_of()` |
| `seed.py` | Idempotent bootstrap: bucket, demo users, rules sync, checkpoint tables | `python -m app.seed` |
| `synthetic.py` | Deterministic synthetic document set with ground truth and planted issues (scans use seeded noise, so OCR results are reproducible) | `python -m app.synthetic` |

#### `notifications/` — messages and the outbox

| File | Does |
|---|---|
| `core.py` | `notify()` writes one in-app notification per recipient plus an outbox row per email channel, in the caller's transaction. The `dedupe_key` (which includes the recipient) is unique, so repeats are no-ops. `resolve_recipients()`: institution users; the holder, else the role pool; admins for escalations. Nobody to tell records `notification_skipped` (listed on the admin Delivery tab). A commit that queued mail enqueues delivery |
| `channels.py` | `DevMailbox` (default; nothing leaves the machine, the rendered email is kept on the delivery row) and `Smtp` (stdlib, used only when `WASP_SMTP_HOST` is set). Dev-only outage switch for demonstrating retries |
| `delivery.py` | `deliver_pending()`: `FOR UPDATE SKIP LOCKED`, exponential backoff, `dead` after `WASP_NOTIFY_MAX_ATTEMPTS`, each outcome audited; `retry_delivery()`; `attempt_now()` (dev only: one counted attempt without waiting, so *Gave up* can be shown in seconds) |
| `producers.py` | What is said and to whom: alert raised, due soon, overdue, escalated, reopened; `daily_digest()`, one summary per person per IST day of open alerts (the non-urgent ones are collected here, not sent at once); acknowledgement on submit; resubmission; clarification; stage entered or sent back; assignment; milestone recorded; decision |
| `tasks.py` | Celery tasks `app.notifications.deliver_pending` (queue `monitoring`, run by beat) and `app.notifications.daily_digest` (beat, 09:00 IST) |

A notification only tells someone what is already recorded; it never changes a case. Delivery
rows move `pending`, then `sent`, or `failed` (retried at `next_attempt_at`) and finally `dead`
until an administrator retries them in **Notifications > Delivery**.

#### `api/` — HTTP layer

Thin routers: validate input, enforce visibility, call domain modules, return Pydantic models.
Visibility rules live in `applications.load_application()` and are reused everywhere: institution
users see only their own applications, reviewers never see drafts, committee officers see only
cases at a committee stage (or assigned to them, or that they handled), admins see all; anything
not visible is a **404** (not 403) so existence isn't leaked.

| Router | Covers |
|---|---|
| `health.py` | liveness + database check |
| `auth.py` | login (OAuth2 password form), current user |
| `applications.py` | application types, create/list/detail, document upload/replace/delete, submit/resubmit |
| `documents.py` | extracted facts and page geometry, original file, rendered page PNGs, re-extraction |
| `findings.py` | findings with evidence, citations and latest review; re-evaluate |
| `regulatory.py` | handbook sources (upload, re-ingest), hybrid search, rules list, clause candidates, rule verification, maker-checker rule changes (propose, approve, reject, simulate) |
| `workflow.py` | case status and audit timeline, finding review, clarification request, stage advance/revert, approve/reject |
| `routing.py` | route preview, routing rules list, admin route override |
| `queues.py` | role-specific queues, claim / assign / unassign, staff picker |
| `milestones.py` | committee milestones: list, and record the next one in order (JSON, or a PDF for the visit report) |
| `panels.py` | EVC visit panels: suggest, confirm and replace (`/panel/suggest`, `/panel/confirm`, `/panel/members/{id}/drop`), and the expert registry (`/experts`). A visit is booked only through a confirmed panel (a plain `visit_scheduled` POST is 409). Panel size, matching and load limits are provisional config, not AICTE norms |
| `journey.py` | next action, journey, pending tasks and document validity (read-only views) |
| `notifications.py` | the caller's notifications, and the admin outbox, retry, dev-only early attempt and dev-mailbox outage switch |
| `public.py` | **No sign-in.** Institution lookup, case tracking by reference and AICTE ID, approved-institution counts. Explicit response models, rate limited |
| `reports.py` | Staff CSV exports (each audited as `report_exported`), the summary, and the admin audit log |

#### `models/` — persistence (SQLAlchemy 2, Alembic migrations in `backend/alembic/`)

| File | Tables |
|---|---|
| `identity.py` | `institutions` (tenants), `users` (role, optional institution) |
| `application.py` | `applications` (declared values, status, `routing` record, `assigned_to_id`, clarification, decision), `documents` (versions, extraction results, page geometry), `extracted_facts` (value, raw text, confidence, page, bbox) |
| `regulatory.py` | `regulatory_sources` (edition, effective dates, ingest status), `regulatory_chunks` (clause text, `vector(384)` embedding, generated `tsvector`), `compliance_rules` (versioned definitions, verification state, and app-authored change proposals with their decision) |
| `compliance.py` | `findings` (status, evidence fact ids, citation chunk ids, `is_current`), `review_decisions`, `alerts` (used from M5), `workflow_events` (audit log) |
| `enums.py` | All status enums, stored as VARCHAR so adding a value needs no migration |

#### `docintel/` — document intelligence

| File | Does |
|---|---|
| `text.py` | PDF/image → pages → **visual lines** of positioned words. Native text via PyMuPDF; pages with < 20 chars are OCR'd with Tesseract (per-word confidence). Words are grouped by vertical position so table rows and "Label: value" pairs stay on one line. Coordinates are PDF points. |
| `classify.py` | Weighted keyword classifier on page 1 → `(type, confidence)`. Stored next to the declared type; mismatches are flagged, never auto-corrected. |
| `fields.py` | Per-type labelled-field patterns (`FieldSpec`) plus a faculty-table parser. Each match keeps raw text, page, bbox and mean word confidence. A value that matches but won't parse (e.g. OCR's "25°07 /2021") is kept with confidence capped at 0.4 so it goes to review. |
| `dates.py` | Day-first date parsing for Indian certificate formats |
| `pipeline.py` | `process(bytes, mime, declared_type)` → text, classification, fields |
| `tasks.py` | Celery task: fetch from S3, run pipeline, replace facts (idempotent), notify the workflow |
| `evaluate.py` | Field-level accuracy against the synthetic set's ground truth (`python -m app.docintel.evaluate`) |

**To support a new document type:** add it to `models/enums.py:DocumentType`, keywords in
`classify.py`, `FieldSpec`s in `fields.py`, a generator + expected values in `synthetic.py`, and
(if required) a checklist entry in `checklists.py`.

#### `rag/` — regulatory retrieval

| File | Does |
|---|---|
| `chunk.py` | Splits a handbook into **clause-level** chunks using its own numbering (`2.3.1`, `Chapter III`, `Appendix 6`); long clauses split with overlap |
| `embed.py` | Local ONNX embeddings (fastembed, `BAAI/bge-small-en-v1.5`, 384-d). Optional: if the model can't load, search falls back to keyword-only |
| `search.py` | `hybrid_search()`: Postgres full-text + pgvector cosine, fused with reciprocal-rank fusion, filtered to sources **in force on the given date** |
| `tasks.py` | Celery ingestion task (idempotent) |
| `load.py` | CLI to ingest a PDF from disk |

#### `rules/` — compliance rules

| File | Does |
|---|---|
| `rules.yaml` | The rule set. **Internal** rules (data consistency) start approved; **regulatory** rules start as *draft* with a `norm_note` explaining where the numbers came from. |
| `evaluators.py` | One pure function per rule type: `(EvalContext, params) → Result`. Missing evidence returns `unable_to_determine`, never `pass`. |
| `context.py` | `EvalContext` (documents, facts, helpers) and `Result` (status, reason, evidence, `decisive` evidence) |
| `engine.py` | `sync_rules()` (yaml → DB, never un-verifies a rule, refuses a YAML version that clashes with an app-authored one), `build_context()` and `run_rule()` (shared by `evaluate()` and the simulator), `check_params()`, low-confidence guard, citation lookup, version pinning per case (a forced re-run keeps each case on its version; new versions apply to new cases) |

Current rules: `DOC-REQ-001` required documents · `DOC-TYPE-001` declared vs detected type ·
`FAC-DECL-001` declared vs listed faculty · `FAC-QUAL-001` faculty ↔ certificate matching (fuzzy
names, degree consistency) · `FAC-RATIO-001` student-faculty ratio *(draft)* · `FAC-CADRE-001`
cadre ratio *(draft)* · `FIRE-NOC-001` fire NOC validity and expiry warning *(draft)*.

**Low-confidence guard:** a pass/fail that rests on a fact below `WASP_LOW_CONFIDENCE_THRESHOLD`
becomes `needs_review`. Evaluators can mark which evidence is *decisive*, so e.g. "3 faculty have
no certificate" stays a definite failure even if a fourth name was read badly.

**To add a rule:** write an evaluator in `evaluators.py` (decorate with `@evaluator`), add an entry
to `rules.yaml` with `required_evidence` (used for incremental re-validation), and a test.
To change a rule's logic or numbers, add a **new version** rather than editing the old one.

#### `workflow/` — case workflow (LangGraph)

| File | Does |
|---|---|
| `graph.py` | The state machine: `wait_for_extraction → evaluate → human_review → (finalize | request_clarification → await_institution → …)`. Nodes that pause only call `interrupt()`; side effects live in separate nodes so resuming never repeats them. |
| `runner.py` | `advance(application_id, event)` starts or resumes a case under a per-case Postgres advisory lock; `status()` reports where it waits. Checkpoints use `langgraph-checkpoint-postgres`. |
| `affected.py` | Incremental re-validation: which rules can a document change affect (by declared evidence type, or because a finding cites a fact from a changed document) |
| `reviews.py` | Latest review decision per finding |
| `tasks.py` | `send_event()` → Celery task that advances the case |

Events: `None` (start), `documents_changed`, `reevaluate`, `request_clarification`, `resubmitted`,
`decide`. Unexpected events leave the case waiting where it is.

#### `monitoring/` — compliance monitoring and alerts

| File | Does |
|---|---|
| `obligations.py` | Detectors that derive what should be alerted on *now* from current data: **certificate expiry** (any extracted `valid_until`; medium within 90 days, high within 30, critical once expired), **clarification response** (the institution's deadline after a clarification request), **review SLA** (reviewer pool, from 2 days before the SLA). |
| `scan.py` | Reconciles alerts with obligations. One alert per obligation (`dedup_key`), so repeated scans update instead of duplicating. Lifecycle: `active → overdue → escalated`; `acknowledged` by a user; `resolved` **only when the obligation disappears from the data** (e.g. a renewed certificate is processed) or a reviewer records an alternative outcome; `reopened` if the condition returns (a manually resolved alert reopens only if things get worse). Every transition is an audit event. |
| `tasks.py` | `scan_all` (scheduled by Celery **beat**) and `scan_application` (event-driven: after extraction and every workflow transition) |

Renewals: outside draft/clarification, an institution may still **replace a document that an open
expiry alert points at** (recorded as `compliance_document_updated`); processing it clears the alert.

#### `demo/` — demo tooling

| File | Does |
|---|---|
| `scenario.py` | The demo story as asserted stages (`draft → submitted → clarification → resubmitted → approved → renewed`), driven through the real HTTP API and worker |
| `committee.py` | The second story, run after the first: a 300-seat extension whose route is derived as expert visit, claimed by the committee officer, four milestones, advance, approval, notification delivered, and a logged-out lookup that finds the institution (`intake → scrutiny → claimed → visit_booked → milestones → advanced → approved → undertaking → public`) |
| `client.py` | Minimal API client (per-role login) and polling helper |
| `ops.py` | `reset` (dev only; keeps users, rules, handbooks), `preflight` (API, migrations, Redis, S3, worker queues, beat heartbeat, OCR, embedding model **offline**, accounts, rules, handbook, demo files), `prefetch`, `metrics` |
| `__main__.py` | CLI: `python -m app.demo {prefetch,preflight,reset,load,rehearse,metrics}` |

`rehearse --times N` resets before each run and runs both stories N times, failing loudly at the
first unexpected result, and leaves the last run's data in place for `/verify`; `load --stage S` recovers a live demo at any point, and
`load --story committee --stage visit_booked` sets up the expert-visit demo (the visit is booked
for today, so it can truthfully be recorded as done today).

**To add a monitored obligation:** write a detector `(db, application, now) -> list[Obligation]`
in `obligations.py`, add it to `DETECTORS`, give it a stable `dedup_key`, and add a test.

**Routing configuration.** `app/routing.yaml` holds the entries (`code`, `version`, `status`,
`priority`, `applies_to` with optional `when` conditions on declared values and a `states` list,
`route`, `reason`, `norm_note`). Selection: the latest *active* version of each code, then the
highest priority that matches. Published versions are never edited: to change a threshold add
`version: 2`. Every entry is provisional (it carries a `norm_note` saying the mapping is
illustrative and not yet verified against the handbook).

**Application types and routes (illustrative, unverified against the APH 2024-27).** The applicant
never picks the route; the routing rule for the type and declared values sets it.

| Type | Route | Condition |
|---|---|---|
| Extension of approval | Scrutiny only | Below 300 intake (`ROUTE-EXT-001`); from 300, scrutiny with expert visit (`ROUTE-EXT-002`) |
| Increase in intake | Scrutiny with expert visit | Scrutiny only when accredited is declared (`ROUTE-INT-002`) |
| New programme | Scrutiny, expert visit and committee | Always |
| New institution | Scrutiny, expert visit and committee | Always |
| Change of site / location | Scrutiny with expert visit | Always |
| Merger of institutions | Scrutiny, expert visit and committee | Always |
| Conversion to co-education | Scrutiny only | Always |
| Reduction in intake | Scrutiny only | Always |

**To add a routing rule:** add an entry to `routing.yaml` (new `code`, or a new `version` of an
existing one) and a test in `tests/test_routing.py`. **To add an application type:** a checklist
and description in `checklists.py`, a routing entry in `routing.yaml`, and a case reference in
`TYPE_CODES` (`app/public.py`). Rules apply to every type unless their `applicability` says
otherwise; `DOC-REQ-001` v3 now applies to all types.

**Queues and ownership.** `queues.STAGE_OWNER` maps each status to an owner role (reviewer for
scrutiny and the final decision, committee officer for EVC and SAC/SHC, institution for drafts and
clarification, the system while checking). `owner_of(application)` is the one place that answers
"whose turn is it"; an assignee who is deactivated or no longer fits the stage reads as
unassigned. The assignment is cleared (and audited as `assignment_cleared`) when the case moves
to a stage its holder can't hold. Staffing events are hidden from institutions' audit trail.

### Frontend (`frontend/src/`)

React 19 + TypeScript + Vite + Tailwind 4, TanStack Query for server state, lucide icons.
The design is a case-file tool for regulators: cool paper and navy ink, with a single accent,
violet stamp ink, kept for decisions, focus and the evidence currently selected. The type is
Atkinson Hyperlegible Next, designed by the Braille Institute for legibility.

| File | Does |
|---|---|
| `main.tsx` | Routes and auth guard |
| `api.ts` | Fetch wrapper (bearer token, error parsing), login |
| `auth.tsx` | `AuthProvider` / `useAuth()` backed by `/auth/me` |
| `applications.ts` | Typed API client for every endpoint |
| `index.css` | Design tokens (Tailwind `@theme`): ink, paper, stamp violet, status tones; self-hosted font; focus and reduced-motion rules |
| `components/ui.tsx` | Shared primitives: buttons, panels, pills, notices, fields, page header, date and value formatting, case references, `OwnerBadge`, `DueChip`, `QueueTabs` |
| `pages/Login.tsx` | Sign-in, illustrated with a real finding; demo-account shortcuts in dev |
| `pages/Dashboard.tsx` | Overview: cases by stage, the reviewer's work list or the institution's applications and next steps, open alerts |
| `pages/ApplicationsList.tsx` | The work queue: tabs from `/queues` (staff: assigned to me, unassigned, with others, with institution, decided; institution: with you, with AICTE, decided), with claim and assign actions |
| `pages/NewApplication.tsx` | Create draft with declared values; the "Where this will go" panel shows the derived route live |
| `pages/ApplicationDetail.tsx` | The case file: header with reference, findings, documents (long groups collapse; files needing attention stay visible), audit trail, and a sticky panel for the next step |
| `pages/DocumentViewer.tsx` | **Evidence viewer**: page images with clickable bounding boxes per extracted value; `?fact=` preselects |
| `pages/RulesPage.tsx` | Rules, their norms and verification; find and verify clauses |
| `pages/HandbookPage.tsx` | Upload/index handbook editions; search them |
| `pages/AlertsPage.tsx` | Alert center (open / resolved / all); admin scan with optional simulated date |
| `components/AlertCard.tsx` | Alert with severity, status, due date; acknowledge / upload renewal / resolve with note |
| `components/RoutePanel.tsx` | `RoutePreviewPanel` (new application) and `RouteSummary` (case file, admin "Change route"), with the provisional note |
| `components/CaseHolder.tsx` | Claim, assign and release controls, used in queue rows and on the case file |
| `components/Layout.tsx` | Left rail with role-aware navigation and alert count; horizontal on small screens |
| `components/FindingsPanel.tsx` | Findings with evidence, citations, provisional/expiring badges, per-finding review |
| `components/WorkflowPanel.tsx` | Clarification and decision notices, the reviewer's decision panel, audit timeline |

### Infrastructure

| Path | Does |
|---|---|
| `docker-compose.yml` | Postgres 17 + pgvector, Redis, SeaweedFS (S3), backend, worker, **beat** (scheduler), frontend. Backend, worker and beat share one image. |
| `backend/Dockerfile` | Python 3.12 + uv + Tesseract |
| `docker-compose.offline.yml` | Override that blocks all outbound internet for the Python services (unreachable proxy, Hugging Face offline) to prove the demo needs none |
| `infra/seaweedfs-s3.json` | S3 credentials for SeaweedFS |
| `.github/workflows/ci.yml` | Backend (ruff, migrations, `alembic check`, pytest with Tesseract, S3 and cached model) and frontend (typecheck + build) |
| `data/` (git-ignored) | Synthetic documents, downloaded handbooks |
| `docs/` | `PLAN.md` (build plan), `DEMO.md` (demo playbook), `METRICS.md` (measured numbers) |

---

## Data model

```mermaid
erDiagram
    INSTITUTION ||--o{ USER : has
    INSTITUTION ||--o{ APPLICATION : files
    APPLICATION ||--o{ DOCUMENT : contains
    DOCUMENT ||--o{ EXTRACTED_FACT : yields
    APPLICATION ||--o{ FINDING : receives
    COMPLIANCE_RULE ||--o{ FINDING : produces
    FINDING ||--o{ REVIEW_DECISION : "reviewed in"
    APPLICATION ||--o{ ALERT : raises
    APPLICATION ||--o{ WORKFLOW_EVENT : records
    REGULATORY_SOURCE ||--o{ REGULATORY_CHUNK : "split into"
    COMPLIANCE_RULE }o--o| REGULATORY_SOURCE : "verified against"
```

- Findings are versioned: re-evaluation marks old findings `is_current = false`; incremental
  re-validation only replaces the affected rules' findings.
- Documents are versioned: a replacement is a new row (`supersedes_id`), the old one stays as
  evidence for earlier findings.
- LangGraph's own tables (`checkpoints*`) hold workflow state and are excluded from Alembic.

---

### Regions

`users.region` (a state name) is the hook for other AICTE regional offices. It is a default
filter, not a restriction: the work queue, analytics and reports accept `?state=`, the Reports
page starts on the signed-in user's own region, and staff can always widen it to every state.
To add a regional office, set `region` on its staff. No code changes. The demo seeds
`reviewer@wasp.dev` and `committee@wasp.dev` in Tamil Nadu.

### How to add a new process

A "process" is an application type with its own documents, route and stages. Each step is
configuration, with a test:

1. **Application type and checklist.** Add an `ApplicationType` in `backend/app/checklists.py`
   (its code, label and required documents). Reuse existing `DocumentType`s where you can.
2. **Routing entry.** Add an entry in `backend/app/routing.yaml` (new `code`, `version: 1`,
   `applies_to.application_type`, `route`, `reason`, and a `norm_note` saying the mapping is
   illustrative until verified). To change an existing entry add `version: 2`; never edit a
   published version. Add a case to `tests/test_routing.py`.
3. **Stage template.** If the route has a committee stage with its own steps, add (or version) a
   template in `backend/app/stages.yaml`. Milestones, the API and the screens follow the template;
   there is no API change.
4. **Rules.** Decide which rules apply to the new type in `backend/app/rules/rules.yaml`
   (`applies_to`). Add a new version of a rule rather than editing one.
5. **Detector.** For a new deadline or validity obligation, write a detector in
   `backend/app/monitoring/obligations.py` and add it to `DETECTORS`, with a stable `dedup_key`.
6. **Words.** Add the type's short code to `TYPE_CODES` (`app/public.py` and `caseRef` in
   `frontend/src/components/ui.tsx`) so its case reference reads well.
7. **Check.** `python -m app.demo preflight`, the tests, and a new story if it is demonstrable.

## API reference

All under `/api`; interactive docs at http://localhost:8000/docs. **I** = institution,
**R** = reviewer, **C** = committee officer (committee stages only), **A** = admin.

| Method | Path | Who | Purpose |
|---|---|---|---|
| GET | `/health` | — | Liveness + DB |
| POST | `/auth/login` | — | Get a JWT (form: `username`, `password`) |
| GET | `/auth/me` | any | Current user |
| GET | `/application-types` | any | Types and their document checklists |
| GET/POST | `/applications` | any / I | List visible applications / create a draft. The route is derived, never chosen: a `workflow_route` in the body is ignored |
| POST | `/routing/preview` | any | The route, stages, rule, reason and provisional flag for a type and declared values (powers "Where this will go") |
| GET | `/routing/rules` | R, A | Routing entries with versions and norm notes |
| POST | `/applications/{id}/route` | A | Override the derived route (reason required; only while the case is in scrutiny) |
| GET | `/queues` | any | The caller's queue in groups: staff get *assigned to me, unassigned, with others, with institution, decided*; institutions get *with you, with AICTE, decided* |
| POST | `/applications/{id}/claim` | R, C, A | Claim an unassigned case in your queue (409 if someone already holds it) |
| POST | `/applications/{id}/assign` | R, A | Assign to a user who holds the role that owns the current stage (422 otherwise) |
| POST | `/applications/{id}/unassign` | R, C, A | Release a case (reviewers and admins any case; others only their own) |
| GET | `/users?role=` | R, A | Active staff for assignment pickers: id, name, role |
| GET | `/applications/{id}` | any | Detail, current documents, checklist status |
| POST | `/applications/{id}/documents` | I | Upload (`file`, `doc_type`, optional `replaces_id`) |
| DELETE | `/applications/{id}/documents/{doc}` | I | Delete (drafts only) |
| POST | `/applications/{id}/submit` | I | Submit, or resubmit after clarification |
| GET | `/documents/{id}` | any | Extracted facts, page geometry, type mismatch |
| GET | `/documents/{id}/content` | any | Original file |
| GET | `/documents/{id}/pages/{n}.png` | any | Rendered page |
| POST | `/documents/{id}/reprocess` | R, A | Re-run extraction |
| GET | `/applications/{id}/findings` | any | Findings + evidence + citations + review |
| POST | `/applications/{id}/evaluate` | R, A | Full re-evaluation |
| GET | `/applications/{id}/workflow` | any | Where the case waits, round, audit events |
| POST | `/findings/{id}/review` | R, A | Confirm or override (override needs a comment) |
| POST | `/applications/{id}/clarification` | R, A | Ask the institution to fix findings |
| POST | `/applications/{id}/decision` | R, A | Approve or reject (approval blocked while findings are unreviewed or confirmed, or committee stages on the route are incomplete) |
| POST | `/applications/{id}/stage` | R, C, A | Advance to the next committee stage on the route (EVC, SAC/SHC) or revert one stage; reason required |
| GET | `/applications/{id}/ai-brief` | R, A | Advisory summary of open findings and a draft clarification notice (local LLM if enabled, else built from the findings) |
| GET | `/experts` | C, A | Expert registry, with load this month. Admins write: `POST /experts`, `PATCH /experts/{id}` (audited; no delete, deactivate instead) |
| POST | `/applications/{id}/panel/suggest` | R, C, A | Suggest a panel for a visit date (no side effects; EVC review only). Returns the suggestion with reasons, reserves and what was left out, or why no panel fits. Institutions get 404 |
| POST | `/applications/{id}/panel/confirm` | R, C, A | Confirm a panel: re-checks the hard rules (422 with `violations`), books the visit, emails each expert. A person confirms every panel |
| POST | `/applications/{id}/panel/members/{expert_id}/drop` | R, C, A | Mark a member unavailable; returns a replacement suggestion. Re-confirm to reschedule (409 once the visit is done) |
| GET | `/applications/{id}/milestones` | any | Committee milestones. Staff see everything recorded; institutions only done or pending, plus the visit date and panel size |
| POST | `/applications/{id}/milestones/{kind}` | R, C, A | Record a milestone, in order (409 otherwise). `report_uploaded` is a multipart PDF stored as an internal `evc_report` document (404 for institutions). Recommendations are advisory and never change the status |
| GET | `/applications/{id}/next-action` | any | Owner, whether it is your turn (`act`, `wait`, `done`), the action in plain words, due date and what blocks it |
| GET | `/applications/{id}/journey` | any | Stages along the route with state and entry date, committee milestones as sub-steps (institutions get no names or deadlines) |
| GET | `/applications/{id}/document-validity` | any | Each current certificate: `valid`, `expiring`, `expired` or `unreadable`, days left, document and fact ids for the evidence viewer |
| GET | `/pending-tasks` | any | Your actionable items grouped overdue, due this week, later, waiting on others |
| GET | `/notifications?unread=` | any | Your notifications (never anyone else's) |
| GET | `/notifications/unread-count` | any | Count for the bell |
| POST | `/notifications/{id}/read`, `/notifications/read-all` | any | Mark read (404 for someone else's) |
| GET | `/notifications/outbox` | A | Delivery counts, failed and dead rows with errors, latest dev-mailbox emails, notifications with nobody to tell |
| POST | `/notifications/deliveries/{id}/retry` | A | Put a failed or dead delivery back in the outbox |
| POST | `/notifications/deliveries/{id}/attempt` | A | Dev only: try a retrying delivery now. Counts as an attempt, so five on a broken mailbox end in `dead` |
| POST | `/notifications/dev-mailbox/outage` | A | Dev only: make the dev mailbox fail or recover |
| GET | `/public/institutions?q=&state=&academic_year=&limit=&offset=` | — | Institutions with an approved application: name, AICTE ID, city, state, and per approval the type, programme, year and date. `limit` is capped at 50 |
| GET | `/public/institutions/{aicte_id}` | — | One such institution (404 if unknown or nothing is approved) |
| GET | `/public/track?reference=&aicte_id=` | — | The coarse step of a case (Received, Under scrutiny, With the committee, Awaiting decision, Decided) and the date. A wrong pair is the same 404 as an unknown case |
| GET | `/public/stats` | — | Approved institutions by state (cacheable) |
| GET | `/reports/applications.csv`, `/reports/alerts.csv` | R, C, A | CSV exports. Filters `status`, `route`, `application_type`, `state`, `date_from`, `date_to`. Committee officers get only the cases they can see. Each export is audited |
| GET | `/reports/audit.csv?application_id=` | R, C, A | One case's audit trail as CSV (admins may omit the case for the whole log) |
| GET | `/reports/summary` | R, C, A | Average days per stage, cases by route, overdue milestones, review-time breaches, failing notifications |
| GET | `/reports/audit-log` | A | The audit trail, newest first, filtered by actor, case, event type and date, paged |
| GET | `/applications/analytics` | R, C, A | Submitted applications by stage and route, pending ones by age, counts by state |
| GET/POST | `/regulatory/sources` | R, A / A | List / upload a handbook edition |
| POST | `/regulatory/sources/{id}/reingest` | A | Re-index |
| GET | `/regulatory/search?q=` | R, A | Hybrid clause search |
| GET | `/rules` | R, A | Rules and verification state |
| GET | `/rules/{id}/candidates` | R, A | Handbook passages likely to contain the rule's norm |
| POST | `/rules/{id}/verify` | A | Pin a rule to the clause you confirmed |
| GET | `/alerts?status=&application_id=&tier=` | any | Alerts (`open`/`resolved`/`all`); `tier` is `notice`, `warning`, `imminent` or `overdue` (derived from the clock; thresholds provisional, not APH norms); institutions see their own institution-facing alerts |
| GET | `/alerts/summary` | any | Open alert counts for the nav badge |
| POST | `/alerts/{id}/acknowledge` | any | Acknowledge |
| POST | `/alerts/{id}/resolve` | R, A | Resolve with a note (alternative outcome) |
| POST | `/monitoring/scan` | A | Run the scan now; `as_of` (simulated date) only when `WASP_ENV=dev` |

---

## Background jobs

| Task | Queue | Triggered by |
|---|---|---|
| `app.docintel.process_document` | `documents` | upload, reprocess |
| `app.rag.ingest_source` | `documents` | handbook upload, re-ingest |
| `app.workflow.advance_case` | `default` | submit, resubmit, extraction finished, reviewer actions |
| `app.monitoring.scan_application` | `monitoring` | extraction finished, any workflow transition |
| `app.monitoring.scan_all` | `monitoring` | Celery beat, every `WASP_MONITORING_INTERVAL_SECONDS` |
| `app.notifications.deliver_pending` | `monitoring` | Celery beat every `WASP_NOTIFY_INTERVAL_SECONDS`, and right after a commit that queued mail |
| `app.notifications.daily_digest` | `monitoring` | Celery beat at 03:30 UTC (09:00 IST, no DST) |

Tasks are idempotent and use late acknowledgement, so a crashed worker's task is redelivered
safely. If Redis is down, uploads still succeed and documents stay `pending` until reprocessed.

---

## Government integrations (mock only)

Mock only - WASP has no access to NSWS, DigiLocker, eSign or Sandes. Sandbox and production modes raise "not configured" and contain no real clients.

- **NSWS.** An optional `nsws_id` on a new application is looked up, and a decision pushes the case status (both audited).
- **DigiLocker.** `POST /api/applications/{id}/documents/digilocker` fetches a synthetic `digilocker://mock/...` file and stores it through the normal upload checks. Its storage folder marks it as fetched, which a file upload cannot set.
- **eSign.** The competent authority can sign an approved decision (`approval-order/esign`). The signature is an HMAC with a public demo key and never changes the status.
- **Sandes.** An outbox channel that addresses the email.
- **Payments.** The fee ledger's pay button charges a mock gateway (see below).
- `GET /api/integrations/status` (admin) lists each adapter's mode and last audited call.

## Fees and deposits (illustrative)

**Every fee and deposit amount in this build is illustrative. They are placeholders, not AICTE's fee schedule, and must not be presented as one.** `backend/app/fees.yaml` prices each application type. Every entry carries a `norm_note`, and every screen shows the disclaimer.

- **Integer paise.** Amounts are stored and returned as integer paise (`*_paise`), with no floats in the backend path. Rupees are formatted only in the frontend.
- **Append-only.** A trigger refuses UPDATE and DELETE on `fee_entries`. The demo reset truncates the table before it deletes cases. Each line also writes a `fee_entry_recorded` event into the hash-chained audit trail. Reconciliation compares the two and flags `audit_mismatch`, so a hand-edited row is caught even if the trigger is bypassed.
- **Lifecycle.** A fee is raised on first submission at the current schedule version. A deposit is held on approval, or when an appeal is overturned, at the version the fee was raised under. Releases and refunds are manual admin entries with a reason.
- **The approval gate is off by default** (`WASP_FEE_GATES_APPROVAL=false`). When it is on, an approval is refused while a payment is due. It is off because placeholder amounts must not block a statutory decision. Only the competent authority decides.
- **Payments are a mock.** `POST /api/applications/{id}/fees/pay` charges the outstanding amount, which the server computes. It needs an `Idempotency-Key` header of 8 to 64 characters, and a repeated key returns the first payment.

Endpoints:

- `GET /api/applications/{id}/fees`: the ledger with running balance, the summary and its flags.
- `POST /api/applications/{id}/fees/pay`: institution only (mock).
- `POST /api/applications/{id}/fees/entries`: admin only. Payment, refund, deposit release or adjustment (an adjustment may be negative).
- `GET /api/reports/fees` (staff, `?mismatches=true` to list the mismatches) and `GET /api/reports/fees.csv`. Each export is audited as `report_exported`.

## Configuration

Settings come from `WASP_*` environment variables (or `backend/.env`); `docker-compose.yml`
provides dev defaults.

| Variable | Default | Meaning |
|---|---|---|
| `WASP_DATABASE_URL` | `postgresql+psycopg://wasp:wasp@localhost:15432/wasp` | Postgres |
| `WASP_DB_PORT` | `15432` | Host port Compose publishes Postgres on (read from the root `.env`) |
| `WASP_REDIS_URL` | `redis://localhost:6379/0` | Celery broker/result backend |
| `WASP_CELERY_EAGER` | `false` | Run tasks inline (tests) |
| `WASP_S3_ENDPOINT` / `_ACCESS_KEY` / `_SECRET_KEY` / `_BUCKET` | SeaweedFS dev values | Object storage |
| `WASP_JWT_SECRET` | dev-only value | **Set a random 32+ byte secret outside dev** |
| `WASP_JWT_TTL_MINUTES` | `480` | Token lifetime |
| `WASP_CORS_ORIGINS` | `["http://localhost:5173"]` | Allowed browser origins |
| `WASP_LOW_CONFIDENCE_THRESHOLD` | `0.80` | Below this, extracted values are flagged for review |
| `WASP_EMBEDDING_MODEL` / `_DIM` | `BAAI/bge-small-en-v1.5` / `384` | Must match each other and the migration |
| `WASP_MODEL_CACHE_DIR` | `/models` | Embedding model cache |
| `WASP_ENV` | `dev` | `dev` enables simulated-date monitoring scans |
| `WASP_MONITORING_INTERVAL_SECONDS` | `3600` (`300` in compose) | Scheduled scan interval |
| `WASP_EXPIRY_WARNING_DAYS` / `WASP_EXPIRY_URGENT_DAYS` | `90` / `30` | Certificate expiry → medium / high alert |
| `WASP_CLARIFICATION_RESPONSE_DAYS` | `15` | Institution's response deadline |
| `WASP_REVIEW_SLA_DAYS` | `7` | Reviewer's target time to act; also the due date on staff queue rows |
| `WASP_ESCALATE_AFTER_DAYS` | `7` | Overdue this long → escalated |
| `WASP_EVC_SCHEDULE_DAYS` | `10` | A committee stage's visit or hearing is to be scheduled within this many days of entering it |
| `WASP_EVC_REPORT_DAYS` | `7` | The visit report is due this many days after the visit |
| `WASP_MILESTONE_NOTICE_DAYS` | `2` | The committee is alerted this many days before a milestone falls due |
| `WASP_UNDERTAKING_NOTICE_DAYS` | `14` | Provisional, not an APH norm: an institution is reminded this many days before a condition of approval falls due |
| `WASP_NOTIFY_INTERVAL_SECONDS` | `60` | How often beat delivers pending messages |
| `WASP_NOTIFY_BACKOFF_SECONDS` / `_CAP_SECONDS` | `60` / `3600` | First retry delay, doubled each attempt, and its cap |
| `WASP_NOTIFY_MAX_ATTEMPTS` | `5` | Then the delivery is `dead` until an admin retries it |
| `WASP_NOTIFY_DELIVER_ON_COMMIT` | `true` | Enqueue delivery right after a commit that queued mail (tests turn it off) |
| `WASP_PUBLIC_RATE_LIMIT_PER_MINUTE` | `60` | Requests per minute per client address for `/api/public/*`; beyond it, 429 with `Retry-After`. Counts live in Redis; if Redis is down the pages stay up |
| `WASP_PUBLIC_BASE_URL` | `http://localhost:5173` | Prefix of the links inside emails |
| `WASP_SMTP_HOST` / `_PORT` / `_USER` / `_PASSWORD` / `_FROM` / `_STARTTLS` | empty / `587` / empty / empty / `wasp@localhost` / `true` | Setting the host switches the email channel from the dev mailbox to SMTP |
| `WASP_NSWS_MODE` / `WASP_DIGILOCKER_MODE` / `WASP_ESIGN_MODE` | `mock` | `mock` is offline and labelled. `sandbox` and `production` raise "not configured" or "pending onboarding"; no real client exists |
| `WASP_SANDES_MODE` | `off` | `mock` adds a Sandes channel to the outbox; `sandbox` or `production` make it fail, which demonstrates an outage |
| `WASP_NSWS_BASE_URL` / `_API_KEY` (same for `DIGILOCKER`, `ESIGN`, `SANDES`) | empty | Read only by future real clients; never defaulted |
| `WASP_INTEGRATION_CALLS_PER_MINUTE` | `30` | Per adapter; beyond it a call is audited as `rate_limited` |
| `WASP_PAYMENTS_MODE` | `mock` | Only `mock` is wired up; the fee payment is a labelled mock, and other modes return 502 |
| `WASP_FEE_DUE_DAYS` | `30` | Provisional, not a norm: a fee unpaid this long after submission is flagged overdue |
| `WASP_FEE_GATES_APPROVAL` | `false` | When `true`, approval is refused while a fee is due. Off by default (see Fees and deposits) |
| `WASP_INTEGRATION_TIMEOUT_SECONDS` | `10` | For future real clients; the mocks never wait |
| `OMP_THREAD_LIMIT` | `1` (compose) | One Tesseract thread per worker process |
| `WASP_STORAGE_BACKEND` / `WASP_LOCAL_STORAGE_DIR` | `s3` / `./data/documents` | `local` stores documents in a directory instead of S3 (running without Docker) |
| `WASP_LLM_ENABLED` / `WASP_LLM_MODEL_ID` / `WASP_LLM_MAX_NEW_TOKENS` | `false` / empty / `220` | Optional local LLM for the reviewer brief; needs `torch` and `transformers`, which the image doesn't include |

The optional document authenticity model (`app.agents.train_authenticity`) is only used when
`doc_authenticity.pt` exists in `WASP_MODEL_CACHE_DIR`; it needs `torch`, and its result is advisory
(it feeds the reviewer brief, never a rule).

---

## Development

Run backend commands **inside the container** so everyone uses the same Linux toolchain (this
also avoids Windows Application Control blocking native Python wheels on the host):

```bash
docker compose exec backend pytest -q
docker compose exec backend ruff check . && docker compose exec backend ruff format .
docker compose exec backend alembic revision --autogenerate -m "describe change"   # review it!
docker compose exec backend alembic upgrade head
```

- New backend dependency: `cd backend && uv add <package>`, then `docker compose build backend`
  (rebuilds the image the worker shares).
- Frontend: `cd frontend && npm install && npm run dev`, or use the compose service.
  `npm run build` typechecks and builds.
- Code changes reload automatically in the backend and frontend; restart the worker after
  backend changes: `docker compose restart worker`.

### Loading the AICTE handbook (needed for citations)

Download the official **Approval Process Handbook 2024-25 to 2026-27** PDF from
[aicte-india.org](https://www.aicte-india.org/bureaus/approval/ap_documents), then either upload
it as admin on the **Handbook** page, or put it at `./data/regulatory/APH_2024-27.pdf` and run:

```bash
docker compose exec backend python -m app.rag.load /data/regulatory/APH_2024-27.pdf \
  --title "AICTE Approval Process Handbook" --version 2024-27 \
  --effective-from 2024-07-01 --effective-to 2027-06-30
```

Then, as admin, open **Rules**, use *Find clause* on each draft rule, read the passages, and
*Verify* the clause that states the norm. If the handbook's number differs from the rule's
params, add a new rule version in `rules.yaml` instead of verifying.

### Running offline

Nothing at runtime needs the internet once images are built and `python -m app.demo prefetch`
has run (it caches the embedding model). To prove it:

```bash
docker compose -f docker-compose.yml -f docker-compose.offline.yml up -d --force-recreate
docker compose exec backend python -m app.demo rehearse --times 3
```

The frontend reinstalls packages only when `package-lock.json` changes, and keeps them in a named
volume, so it restarts offline too.

### Synthetic documents and extraction accuracy

```bash
docker compose exec backend python -m app.synthetic          # ./data/synthetic/abc_institute
docker compose exec backend python -m app.docintel.evaluate  # field-level accuracy vs ground truth
```

Current result: classification 100%, fields 99.4% correct, 0.6% wrong-but-flagged for review,
0% silently wrong (see [docs/METRICS.md](docs/METRICS.md)). Synthetic documents are cleaner than
real ones; re-measure on real samples.

---

## Testing and CI

- Tests use a separate `wasp_test` database and `wasp-test` bucket (created automatically) and run
  Celery tasks inline, so upload → extraction → workflow → findings is exercised end to end.
- `test_docintel.py` is an **extraction quality gate**: no field may be silently wrong.
- `test_workflow.py` runs the full demo cycle, including asserting that resubmission re-checks
  exactly the affected rules.
- `test_monitoring.py` covers deduplication, time-driven overdue/escalation (simulated scans),
  automatic resolution by renewal, manual resolution, clarification deadlines and review SLAs.
- `tests/fixtures.py` contains a *test-only* regulation PDF; it is not AICTE text.
- `python -m app.demo rehearse` is the end-to-end check against the *running* stack (real
  worker, beat, storage); run it before any demo.
- CI runs on every push and PR (see `.github/workflows/ci.yml`).

Branch from `main` (`feat/...`, `fix/...`), open a PR, CI must pass. One milestone may be several
small PRs; keep `main` demo-able.

---

## Known limitations

- **Handbook not loaded.** Regulatory rules stay *draft* (findings marked provisional) until the
  APH 2024-27 is ingested and each rule is verified against its clause.
- **Placeholder checklist.** `checklists.py` lists illustrative documents; replace with the APH list.
- **OCR confidence isn't a guarantee.** While tuning the synthetic poor scan, some noise/blur
  levels made Tesseract misread a name *with* high confidence. Cross-document checks (faculty
  list ↔ certificate) are the backstop; don't rely on the confidence threshold alone.
- **Pattern-based extraction.** Works on the layouts it was written for; real documents vary. An
  LLM fallback for fields the patterns miss is planned once a provider is chosen.
- **One kind of decider.** Any reviewer can approve or reject; production may want a separate
  approver role. The committee officer cannot decide, and a committee stage can't be advanced
  until its milestones are recorded.
- **Routing is illustrative.** Which application types need an expert visit, and the intake
  threshold, are placeholders marked provisional until verified against the handbook.
- **No real email provider.** Notifications are in-app and go to the dev mailbox. SMTP is wired
  (set `WASP_SMTP_HOST`) but untested against a real provider; there is no SMS or push.
- **Public pages are demonstration data.** They show a disclaimer, and the rate limit uses the
  socket address (behind a proxy, configure the proxy to pass the real client address through).
- **Time travel leaves traces.** Simulated-date scans (dev) persist alerts; `rehearse` or
  `load` resets them.
- **Approved applications aren't re-evaluated** when a renewal is uploaded: monitoring clears the
  alert, but findings stay as they were at decision time.


---

<div align="center">
<sub>Built for Smart India Hackathon 2026, SIH26262. The demo uses synthetic documents only; no real institution's records are included.</sub>
</div>
