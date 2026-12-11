# Architecture

How WASP is put together: the services, the case lifecycle, the data model, the audit trail, the
background jobs and the module reference. For the rules and reference tables, see
[RULES.md](RULES.md). For who may do what, see [SECURITY.md](SECURITY.md).

Everything here describes the code as it is. Anything unverified is marked as such.

---

## Services

```mermaid
flowchart LR
    UI["React app<br>built by Vite, no CDN"]
    API["FastAPI<br>under /api"]
    WORKER["Celery worker<br>queues documents, default, monitoring"]
    BEAT["Celery beat<br>scans, deliveries, 09:00 IST digest"]
    DB[("PostgreSQL 17 with pgvector<br>records, vectors, LangGraph checkpoints")]
    REDIS[("Redis<br>Celery broker")]
    S3[("SeaweedFS<br>S3-compatible object storage")]
    MOCK["Mock integrations<br>NSWS, DigiLocker, eSign, Sandes"]

    UI -->|"JSON with bearer token"| API
    API --> DB
    API --> S3
    API -->|"queue tasks"| REDIS
    BEAT -->|"schedule"| REDIS
    REDIS --> WORKER
    WORKER --> DB
    WORKER --> S3
    API --> MOCK
    WORKER --> MOCK
```

- The **API** validates input, enforces visibility and calls the domain modules. It never runs OCR
  or rule evaluation inline.
- The **worker** does the slow work: extraction, indexing, the case workflow and monitoring. Tasks
  are idempotent and use late acknowledgement, so a task from a crashed worker is redelivered
  safely.
- **Beat** triggers the scheduled scan, the notification delivery loop and the daily digest.
- Backend, worker and beat share one image (`wasp-backend:dev`).

---

## Case lifecycle

### Statuses and transitions

The status is stored as a string, so adding a value needs no migration
(`backend/app/models/enums.py`). The diagram shows the transitions the code makes.

```mermaid
stateDiagram-v2
    [*] --> draft: create
    draft --> submitted: submit
    clarification_requested --> submitted: resubmit
    submitted --> processing: extraction still running
    submitted --> needs_review: findings ready
    processing --> needs_review: findings ready
    submitted --> evc_review: findings clean, committee route
    processing --> evc_review: findings clean, committee route
    needs_review --> clarification_requested: request clarification
    evc_review --> clarification_requested: request clarification
    sac_shc_review --> clarification_requested: request clarification
    needs_review --> ready_for_decision: recommend
    needs_review --> evc_review: advance (committee route)
    evc_review --> sac_shc_review: advance (EVC and SAC/SHC route)
    evc_review --> ready_for_decision: advance (scrutiny and EVC route)
    sac_shc_review --> ready_for_decision: advance
    evc_review --> needs_review: revert
    sac_shc_review --> evc_review: revert
    ready_for_decision --> needs_review: revert (scrutiny only)
    ready_for_decision --> evc_review: revert (committee route)
    ready_for_decision --> approved: decide, approve
    ready_for_decision --> rejected: decide, reject
    rejected --> appeal_filed: institution appeals in the window
    rejected --> [*]: not appealed
    appeal_filed --> approved: appeal overturned
    appeal_filed --> closed: appeal upheld
    approved --> [*]
    closed --> [*]
```

Guards that the diagram does not show:

- **Clarification** needs the case to be at a reviewer stage (`needs_review`, `evc_review`,
  `sac_shc_review`) and a finding the reviewer has not already settled. It is not allowed at
  `ready_for_decision`.
- **Recommend** needs `needs_review`. Approval is only recommended for a scrutiny-only case with
  every finding reviewed.
- **Advance from `needs_review`** needs every finding reviewed and no confirmed deficiency left
  open. Advance from a committee stage needs every milestone of that stage recorded, in order.
- **Decide** needs `ready_for_decision` and only the competent authority may call it. An approval
  can carry conditions (undertakings), created in the same transaction as the decision.
- **Appeal** needs `rejected`, a stored appeal window that has not closed, and the institution's
  request. The appeal is decided only after a hearing date that is not in the future.
- **A `documents_changed` event** at a reviewer stage sends the case back through `processing`,
  then reruns only the affected rules (see Incremental re-validation below).

Every transition goes through `record_event()` in the same transaction as the change.

### Who acts at each stage

`queues.STAGE_OWNER` maps each status to the role that owns it. `owner_of()` is the one place that
answers "whose turn is it".

| Status | Owner | What the owner does | Others who can act |
|---|---|---|---|
| `draft` | Institution | Add or remove documents, submit | Nobody else sees a draft, except admins |
| `clarification_requested` | Institution | Replace documents, resubmit | Nobody else |
| `submitted`, `processing` | System | Nothing; extraction and rules run | None |
| `needs_review` | Reviewer | Review findings, request clarification, recommend, advance on a committee route | Admin |
| `evc_review`, `sac_shc_review` | Committee officer | Record milestones, advance | Reviewer and admin can also advance, revert and request clarification. The competent authority cannot act here |
| `ready_for_decision` | Competent authority | Decide, revert one stage, review undertakings (waive is authority only) | Admin can revert. Reviewers are refused |
| `approved` | None | Nothing changes status; conditions stay open for evidence | Authority (approval order, e-sign), reviewer or admin (accept or reject evidence) |
| `rejected` | None | Institution may appeal within the window | Institution |
| `appeal_filed` | Competent authority | Set the hearing date, decide the appeal | None |
| `closed` | None | Nothing | None |

Assignment is ownership. While a person holds a case, only they or an administrator can act on it
as its owner. A holder who is deactivated, or no longer fits the stage, reads as unassigned, and
the assignment is cleared (audited as `assignment_cleared`).

### Routes and stage ladders

The route is derived from the application type and declared values by `routing.yaml`. The
applicant never chooses it. An administrator can override it while the case is in scrutiny.

| Route | Stage ladder after submission |
|---|---|
| `scrutiny_only` | needs_review, then ready_for_decision |
| `scrutiny_evc` | needs_review, evc_review, then ready_for_decision |
| `evc_sac_shc` | needs_review, evc_review, sac_shc_review, then ready_for_decision |

A case whose findings are all clean moves straight to the first committee stage on its route
(`evc_review`). A scrutiny-only case always waits for a reviewer's recommendation.

Application types and their provisional routes (see RULES.md for the entries and norm notes):

| Type | Route | Condition |
|---|---|---|
| Extension of approval | scrutiny_only | Below intake 300 (`ROUTE-EXT-001`); from 300, scrutiny_evc (`ROUTE-EXT-002`) |
| Increase in intake | scrutiny_evc | scrutiny_only when accredited is declared (`ROUTE-INT-002`) |
| New programme | evc_sac_shc | Always (`ROUTE-NEW-001`); a draft Tamil Nadu variant (`ROUTE-NEW-002`) is not used |
| New institution | evc_sac_shc | Always |
| Change of site | scrutiny_evc | Always |
| Merger of institutions | evc_sac_shc | Always |
| Conversion to co-education | scrutiny_only | Always |
| Reduction in intake | scrutiny_only | Always |

To add a routing entry, add a new `code` or a new `version`. Selection is the latest active version
of each code, then the highest priority that matches. Published versions are never edited.

### Interrupt nodes

LangGraph re-runs a paused node when it resumes, so a node that calls `interrupt()` must do nothing
else. Side effects live in separate nodes.

| Node | Waits for | Resumed by |
|---|---|---|
| `wait_for_extraction` | Document extraction to finish | Extraction task |
| `human_review` | A reviewer or authority action | Review, recommend, advance, revert, clarification, decide |
| `await_institution` | Resubmission | Submit |
| `await_appeal` | An appeal | Appeal filed |
| `await_appeal_decision` | The authority's appeal decision | Appeal decision |

Other nodes do the work: `evaluate` runs the rules, `recommend` records advice, `finalize` records
the decision and creates conditions, `transition_stage` moves along the ladder, `file_appeal` and
`decide_appeal` record the appeal steps.

### Incremental re-validation

After a resubmission, `workflow/affected.py` finds which rules a changed document can affect: by
the evidence type a rule declares, or because a current finding cites a fact from a changed
document. Only those rules run again. Other findings are carried over unchanged, and the workflow
state records which rules were re-checked. In the demo, 3 of 8 rules re-run and 5 findings carry
over.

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
    APPLICATION ||--o{ CASE_MILESTONE : "has"
    APPLICATION ||--o{ EVC_PANEL : "has"
    EVC_PANEL ||--o{ EVC_PANEL_MEMBER : "has"
    EXPERT ||--o{ EVC_PANEL_MEMBER : "serves on"
    APPLICATION ||--o{ UNDERTAKING : "conditions"
    APPLICATION ||--o{ FEE_ENTRY : "ledger"
    USER ||--o{ NOTIFICATION : receives
    NOTIFICATION ||--o{ NOTIFICATION_DELIVERY : "sent as"
    REGULATORY_SOURCE ||--o{ REGULATORY_CHUNK : "split into"
    COMPLIANCE_RULE }o--o| REGULATORY_SOURCE : "verified against"
```

- Findings are versioned. Re-evaluation marks old findings `is_current = false`, and incremental
  re-validation replaces only the affected rules' findings.
- Documents are versioned. A replacement is a new row (`supersedes_id`); the old one stays as
  evidence for earlier findings.
- The rule register is synced to the database at startup (`python -m app.seed`). A rule's
  verification state lives only in the database. Routing, stage templates, panel rules, fees and
  regions are read from their YAML files, which refuse duplicate versions at load.
- LangGraph's `checkpoint*` tables hold workflow state and are excluded from Alembic
  (`alembic/env.py`).
- The fee ledger is append-only: a trigger refuses `UPDATE` and `DELETE` on `fee_entries`.

---

## Audit trail

Every state change writes a `workflow_events` row in the caller's transaction (`audit.record_event`).

- **Hash chain.** Each event stores `sha256(previous_hash + canonical(event))`. Each case is its
  own chain. Writers take a Postgres advisory lock on the case, so two writers cannot fork a chain.
  Events with no case share a global chain.
- **Verification.** `audit.verify_chain` recomputes the chain and reports the first event that does
  not match. `GET /api/reports/audit/verify` runs it for staff, and `python -m app.demo tamper`
  edits an event on purpose to show the check fire.
- **Evidence pack.** `GET /api/reports/applications/{id}/evidence-pack.zip` bundles the case, its
  audit chain, findings and document hashes. `?files=true` adds the original documents.
- **Limit.** The chain is not anchored anywhere outside the database. Removing the newest events
  cannot be detected unless a head hash is published externally. Nothing publishes it yet.
- **Visibility.** Events in `queues.INTERNAL_EVENTS` (assignments, milestone openings and similar)
  are hidden from institutions' timelines.

---

## Background jobs

| Task | Queue | Triggered by |
|---|---|---|
| `app.docintel.process_document` | `documents` | Upload, reprocess |
| `app.rag.ingest_source` | `documents` | Handbook upload, re-ingest |
| `app.workflow.advance_case` | `default` | Submit, resubmit, extraction finished, reviewer actions |
| `app.monitoring.scan_application` | `monitoring` | Extraction finished, any workflow transition |
| `app.monitoring.scan_all` | `monitoring` | Celery beat, every `WASP_MONITORING_INTERVAL_SECONDS` |
| `app.notifications.deliver_pending` | `monitoring` | Celery beat every `WASP_NOTIFY_INTERVAL_SECONDS`, and after a commit that queued mail |
| `app.notifications.daily_digest` | `monitoring` | Celery beat at 03:30 UTC (09:00 IST, no DST) |

Slow OCR runs on its own queue, so alert delivery is not blocked behind it. If Redis is down,
uploads still succeed and documents stay `pending` until they are reprocessed.

---

## AI assistance and model routing

AI never decides. It reads documents (Tesseract OCR and pattern-based field extraction, each field
with a confidence and its place on the page), finds handbook clauses (local `fastembed` embeddings
in pgvector), and drafts advisory text that a person edits. Deterministic rules produce every
finding, and only the competent authority decides.

The advisory text comes from `app/agents/llm.py`. Each request is routed by complexity to keep
cost down, then falls back step by step:

```mermaid
flowchart LR
  T[Task + prompt] --> C{complexity}
  C -->|reviewer brief with 6+ open findings, or 2,000+ chars| H[Heavy list<br/>Gemini 3 Flash, then Groq gpt-oss-120b]
  C -->|everything else| L[Light list<br/>Gemini Flash-Lite, then Groq gpt-oss-20b]
  H --> X{answered?}
  L --> X
  X -->|no key, error, timeout or empty| M[Local model, if enabled]
  M -->|unavailable| F[Deterministic text from the findings]
```

- Providers without a key are skipped, so with no keys nothing leaves the machine.
- The heavy tier gets a larger output budget because thinking models spend part of it reasoning.
- Each cloud call logs provider, model, tier, token counts and latency (never the prompt or the
  key), which is enough to review spend per tier.
- Prompts tell the model to use only the facts in the findings and never to cite clauses or norms
  that aren't there.

## Notifications

`notifications/` holds messages and the outbox. A notification only tells someone what is already
recorded. It never changes a case.

| File | Does |
|---|---|
| `core.py` | `notify()` writes one in-app notification per recipient and an outbox row per email channel, in the caller's transaction. The `dedupe_key` includes the recipient and is unique, so repeats are no-ops. `resolve_recipients()` picks institution users, the holder or else the role pool, and admins for escalations. Nobody to tell records `notification_skipped` |
| `channels.py` | `DevMailbox` (the default: nothing leaves the machine, and the rendered email is kept on the delivery row) and `Smtp` (stdlib, used only when `WASP_SMTP_HOST` is set). Sandes is a channel here too, in mock mode |
| `delivery.py` | `deliver_pending()` takes rows with `FOR UPDATE SKIP LOCKED`, retries with exponential backoff and marks a row `dead` after `WASP_NOTIFY_MAX_ATTEMPTS`. Each outcome is audited. `retry_delivery()` requeues a failed or dead row. `attempt_now()` is dev only: one counted attempt without waiting |
| `producers.py` | What is said and to whom: alert raised, due soon, overdue, escalated, reopened; the daily digest; acknowledgement on submit; resubmission; clarification; stage entered or sent back; assignment; milestone recorded; decision |
| `tasks.py` | Celery tasks `app.notifications.deliver_pending` and `app.notifications.daily_digest` |

Delivery rows move `pending` to `sent`, or to `failed` (retried at `next_attempt_at`), and finally
to `dead`. Only an administrator can retry a dead row, from **Notifications > Delivery**. Non-urgent
alerts are collected into one digest per person per IST day rather than sent one by one.

---

## Monitoring and alerts

`monitoring/obligations.py` holds nine detectors. Each one derives what should be alerted on from
the current data:

| Detector | Obligation |
|---|---|
| `certificate_expiry` | A certificate's `valid_until` is near or past (medium within 90 days, high within 30, critical once expired) |
| `lease_cliff` | A leased campus whose last safe admission date is inside a warning window or past. A lease that cannot be read keeps a review alert open |
| `clarification_response` | The institution's response deadline after a clarification request |
| `review_sla` | A case waiting on a reviewer longer than the review SLA |
| `decision_sla` | A case waiting on the competent authority longer than the SLA |
| `committee_stage_sla` | The committee officer's deadline for a stage, counted from entering it |
| `milestone_due` | A committee milestone with a deadline, from shortly before it falls due until it is done. Overdue ones are high severity |
| `evc_visit_upcoming` | Tells the institution a booked expert visit is coming, until the day passes or the visit is recorded as done |
| `undertaking_due` | A condition of approval: the institution's to evidence before the due date, the authority's once it has passed |

`monitoring/scan.py` reconciles alerts with obligations. There is one alert per obligation
(`dedup_key`), so repeated scans update rather than duplicate. An alert's tier is computed on read
from the clock: `notice`, `warning`, `imminent` or `overdue`. The thresholds are provisional and are
not APH norms.

Alert statuses (`AlertStatus`): `scheduled`, `active`, `acknowledged`, `action_pending`, `overdue`,
`escalated`, `resolved`, `reopened`. An alert resolves **only when the obligation disappears from
the data** (for example, a renewed certificate is processed) or when a reviewer records an
alternative outcome. A resolved alert reopens if the condition returns.

Renewals: outside draft and clarification, an institution may replace a document that an open
expiry alert points at. The replacement is recorded as `compliance_document_updated`, and
processing it clears the alert.

Scans run on schedule (beat) and after every workflow transition. Simulated-date scans (`as_of`)
exist only when `WASP_ENV=dev`.

---

## Module reference

### Backend (`backend/app/`)

| Module | Responsibility | Entry points |
|---|---|---|
| `main.py` | FastAPI app, CORS, router registration | `uvicorn app.main:app` |
| `config.py` | All settings, read from `WASP_*` environment variables | `get_settings()` |
| `db.py` | SQLAlchemy engine and session factory | `get_db()`, `SessionLocal` |
| `auth.py` | Password hashing (bcrypt), JWT issue and verify, role guard | `CurrentUser`, `require_roles(...)` |
| `storage.py` | S3 client and bucket bootstrap | `get_s3()`, `ensure_bucket()` |
| `worker.py` | Celery app, queue routing, eager mode for tests | `celery -A app.worker worker` |
| `audit.py` | Hash-chained event log, written in the caller's transaction | `record_event()`, `verify_chain()` |
| `checklists.py` | Required documents and a description per application type. **Placeholders**, not the APH list | `APPLICATION_TYPES` |
| `routing.py` + `routing.yaml` | Derives the route from the type, declared values and state. Owns the stage ladder of each route | `derive_route()`, `ROUTE_STAGES` |
| `queues.py` | Who holds a case: `STAGE_OWNER`, `owner_of()`, assignment clearing, committee visibility | `owner_of()`, `committee_can_see()` |
| `milestones.py` + `stages.yaml` | Committee stage templates and the one place milestones open or void (`ensure_stage_milestones`). Entering a stage opens a new round; leaving early voids what was open | `ensure_stage_milestones()`, `missing_milestones()` |
| `panels.py` + `panel_rules.yaml` | EVC visit panels: versioned rules and an exact solver that suggests a panel. Hard rules (no conflict, no blocked date, distinct affiliations, monthly load) are never relaxed. Infeasible cases say why | `suggest()`, `validate()`, `build_candidates()` |
| `experts_seed.py` | Synthetic expert registry, upserted by email so reseeding changes nothing | `synthetic_experts()` |
| `journey.py` | Where a case is, who holds it, what happens next and by when, all computed on read | `next_action()`, `build_journey()`, `pending_tasks()` |
| `undertakings.py` | Conditions of approval: attached in the decision's transaction, evidenced by the institution, accepted, sent back or waived by staff. Overdue is computed on read. Never changes a status | `create()`, `state()` |
| `fees.py` + `fees.yaml` | Illustrative fee and deposit ledger per case, in integer paise. Append-only, each line audited. Money never decides an application | `raise_fee_due()`, `hold_deposit()`, `append()`, `summary()` |
| `approval_order.py` | Renders the approval order PDF | `render()` |
| `lease.py` | Lease cliff: last safe admission date = lease expiry minus the course length. Missing or unreadable evidence is never `ok` | `assess()`, `tier()` |
| `validity.py` | Certificate validity per current document. A missing, unparseable or low-confidence date is `unreadable`, never `valid` | `document_validity()` |
| `public.py` + `ratelimit.py` | What the public may learn (allow-listed fields, approved institutions only, coarse tracking stage) and the per-client rate limit (Redis, fails open) | `search_institutions()`, `track()`, `public_rate_limit` |
| `reports.py` + `regions.py` + `aicte_regions.yaml` | CSV exports, the summaries behind the Reports page, and state and region filters | `csv_stream()`, `safe_cell()`, `in_region()` |
| `docs.py` | Renders `docs/RULES.md` from the YAML registers | `render()` |
| `seed.py` | Idempotent bootstrap: bucket, demo users, rules sync, checkpoint tables | `python -m app.seed` |
| `synthetic.py` | Deterministic synthetic document set with ground truth and planted issues. Scans use seeded noise | `python -m app.synthetic` |

#### `notifications/`, `monitoring/`, `workflow/`, `rules/`

Described in the sections above. The file-level detail:

| File | Does |
|---|---|
| `workflow/graph.py` | The state machine (LangGraph) |
| `workflow/runner.py` | `advance(application_id, event)` starts or resumes a case under a per-case Postgres advisory lock. `status()` reports where it waits. Checkpoints use `langgraph-checkpoint-postgres` |
| `workflow/affected.py` | Incremental re-validation: which rules a changed document can affect |
| `workflow/reviews.py` | Latest review decision per finding |
| `workflow/tasks.py` | `send_event()`, the Celery task that advances a case |
| `rules/rules.yaml` | The rule set. See RULES.md |
| `rules/evaluators.py` | One pure function per rule type: `(EvalContext, params) → Result`. Missing evidence returns `unable_to_determine`, never `pass` |
| `rules/context.py` | `EvalContext` (documents, facts, helpers) and `Result` (status, reason, evidence, decisive evidence) |
| `rules/engine.py` | `sync_rules()` (YAML to database; never un-verifies a rule; refuses a YAML version that clashes with an app-authored one), `build_context()`, `run_rule()`, the low-confidence guard, citation lookup, and version pinning per case |
| `monitoring/obligations.py` | The detectors above, and `DETECTORS` |
| `monitoring/scan.py` | Reconciles alerts with obligations and runs the alert lifecycle |
| `monitoring/tasks.py` | `scan_all` (beat) and `scan_application` (event-driven) |

Low-confidence guard: a pass or fail that rests on a fact below `WASP_LOW_CONFIDENCE_THRESHOLD`
becomes `needs_review`. Evaluators can mark which evidence is *decisive*. A count of faculty with
no certificate stays a definite failure even if one name was read badly.

#### `api/`: HTTP layer

Thin routers. They validate input, enforce visibility, call domain modules and return Pydantic
models. Visibility lives in `applications.load_application()` and is reused everywhere:

- institution users see only their own applications;
- reviewers and competent authorities never see drafts;
- committee officers see only cases at a committee stage, cases assigned to them, or cases they handled;
- admins see everything;
- anything not visible is a **404**, not a 403, so existence is not leaked.

The endpoint list is in the API reference in the README, and at `/docs` on a running backend.

| Router | Covers |
|---|---|
| `health.py` | Liveness and database check |
| `auth.py` | Login (OAuth2 password form) and the current user |
| `applications.py` | Application types, create and list, documents, submit and resubmit, analytics, route override, users, the approval order |
| `documents.py` | Extracted facts, page geometry, original file, rendered page PNGs, reprocessing |
| `findings.py` | Findings with evidence, citations and the latest review; re-evaluation |
| `regulatory.py` | Handbook sources, hybrid search, rules, clause candidates, verification, and maker-checker rule changes |
| `workflow.py` | Status and audit timeline, finding review, clarification, stage advance and revert, recommendation, decision, approval order and e-sign, appeals, AI brief |
| `routing.py` | Route preview, routing entries, route override |
| `queues.py` | Queues, claim, assign, unassign |
| `milestones.py` | Committee milestones, in order; the visit report is a PDF stored as an internal `evc_report` |
| `panels.py` | Expert registry and EVC visit panels: suggest, confirm, drop a member |
| `undertakings.py` | Conditions of approval: list, accept, reject or waive |
| `fees.py` | Fee ledger: view, mock payment, admin entries |
| `alerts.py` | Alerts, the nav summary, acknowledge, resolve, monitoring scan |
| `journey.py` | Next action, journey, pending tasks, document validity |
| `notifications.py` | The caller's notifications, and the admin outbox |
| `public.py` | No sign-in: institution lookup, case tracking, statistics |
| `reports.py` | Staff CSV exports, summaries, the audit log, lease risk, fee reconciliation, evidence pack |

#### `models/`

| File | Tables |
|---|---|
| `identity.py` | `institutions`, `users` |
| `application.py` | `applications`, `documents`, `extracted_facts` |
| `regulatory.py` | `regulatory_sources`, `regulatory_chunks`, `compliance_rules` |
| `compliance.py` | `findings`, `review_decisions`, `alerts`, `workflow_events` |
| `milestone.py` | `case_milestones` |
| `panel.py` | `experts`, `evc_panels`, `evc_panel_members` |
| `undertaking.py` | `undertakings` |
| `fees.py` | `fee_entries` |
| `notification.py` | `notifications`, `notification_deliveries` |
| `enums.py` | Every status enum, stored as VARCHAR |

#### `docintel/`: document intelligence

| File | Does |
|---|---|
| `text.py` | PDF or image to pages to visual lines of positioned words. Native text via PyMuPDF. Pages with under 20 characters are OCR'd with Tesseract, with per-word confidence. Coordinates are PDF points |
| `classify.py` | Weighted keyword classifier on page 1. The result is stored next to the declared type, and a mismatch is flagged, never corrected |
| `fields.py` | Per-type labelled-field patterns (`FieldSpec`) and a faculty-table parser. A value that matches but will not parse is kept with confidence capped at 0.4, so it goes to review |
| `dates.py` | Day-first date parsing for Indian certificate formats |
| `pipeline.py` | `process(bytes, mime, declared_type)` to text, classification and fields |
| `tasks.py` | Celery task: fetch from storage, run the pipeline, replace facts (idempotent), notify the workflow |
| `evaluate.py` | Field-level accuracy against the synthetic ground truth (`python -m app.docintel.evaluate`) |

To support a new document type: add it to `DocumentType` in `models/enums.py`, add keywords in
`classify.py`, `FieldSpec`s in `fields.py`, a generator and expected values in `synthetic.py`, and
a checklist entry in `checklists.py` if it is required.

#### `rag/`: regulatory retrieval

| File | Does |
|---|---|
| `chunk.py` | Splits a handbook into clause-level chunks using its own numbering (`2.3.1`, `Chapter III`, `Appendix 6`). Long clauses split with overlap |
| `embed.py` | Local ONNX embeddings (fastembed, `BAAI/bge-small-en-v1.5`, 384 dimensions). If the model cannot load, search falls back to keywords |
| `search.py` | `hybrid_search()`: Postgres full-text and pgvector cosine, fused by reciprocal-rank fusion, filtered to sources in force on the given date |
| `tasks.py` | Idempotent Celery ingestion task |
| `load.py` | CLI to ingest a PDF from disk |

#### `integrations/` and payments (mock only)

Mock only. WASP has no access to NSWS, DigiLocker, eSign or Sandes. Each call goes through
`integrations.call()`, which rate-limits, catches every error and writes one `integration_call`
audit event in the caller's transaction. A failing integration returns nothing and never fails a
case.

| File | Does |
|---|---|
| `nsws.py` | Looks up an optional NSWS reference on a new application; a decision pushes the status (both audited) |
| `digilocker.py` | Fetches a synthetic `digilocker://mock/...` file for a document slot; it goes through the normal upload checks and is labelled as fetched |
| `esign.py` | Signs an approved decision with an HMAC over a public demo key. Never changes the status |
| `payments.py` | Deterministic mock charge reference for the fee ledger. No gateway is reached |
| `tasks.py` | Celery tasks for integration work |

Modes come from `WASP_NSWS_MODE`, `WASP_DIGILOCKER_MODE`, `WASP_ESIGN_MODE`, `WASP_SANDES_MODE` and
`WASP_PAYMENTS_MODE`. `sandbox` and `production` report "not configured" or "pending onboarding".
No real client exists in the code. `GET /api/integrations/status` (admin) lists each adapter's mode
and last audited call.

#### Fees and deposits (illustrative)

**Every fee and deposit amount is an illustrative placeholder, not AICTE's fee schedule.** See
RULES.md for the entries and their notes.

- Amounts are integer paise, with no floats in the backend path. Rupees are formatted only in the
  frontend.
- A fee is raised on first submission at the current schedule version. A deposit is held on
  approval, or when an appeal is overturned, at the version the fee was raised under. Releases and
  refunds are manual admin entries with a reason.
- Each line writes a `fee_entry_recorded` event to the audit chain. Reconciliation compares the
  ledger with those events and flags `audit_mismatch`, so a hand-edited row is caught even if the
  trigger is bypassed.
- The approval gate is off by default (`WASP_FEE_GATES_APPROVAL=false`). When on, an approval is
  refused while a payment is due.
- Payments are a mock. The institution's pay button charges the server-computed outstanding amount
  and needs an `Idempotency-Key` header of 8 to 64 characters. A repeated key returns the first
  payment.

#### `demo/`: demo tooling

| File | Does |
|---|---|
| `scenario.py` | The main story as asserted stages: draft, submitted, clarification, resubmitted, approved, renewed. Driven through the real HTTP API and worker |
| `committee.py` | The expert-visit story: intake, scrutiny, claimed, visit booked, milestones, advanced, approved, undertaking, public lookup |
| `client.py` | Minimal API client, one login per role, and a polling helper |
| `ops.py` | `reset` (dev only; keeps users, rules and handbooks), `preflight`, `prefetch`, `spread`, `metrics`, `tamper`, `digest` helpers |
| `__main__.py` | The CLI. The commands are listed in the README |

`rehearse --times N` resets before each run, runs both stories N times and stops at the first
unexpected result. It leaves the last run's data in place so `/verify` shows it. `load --stage S`
recovers a live demo at any point.

#### `frontend/src/`

React 19, TypeScript, Vite and Tailwind 4, with TanStack Query for server state and lucide icons.
Fonts and icons are npm packages bundled by Vite, so the UI works offline.

| Path | Does |
|---|---|
| `main.tsx` | Routes and the auth guard |
| `api.ts`, `auth.tsx` | Fetch wrapper (bearer token, error parsing), login, and `useAuth()` backed by `/auth/me` |
| `applications.ts`, `fees.ts`, `journey.ts`, `milestones.ts`, `notifications.ts`, `panels.ts`, `public.ts`, `reports.ts` | Typed API clients, one per area |
| `index.css` | Design tokens: ink, paper, the violet stamp accent (decisions, focus and selected evidence), status tones; self-hosted font; focus and reduced-motion rules |
| `components/ui.tsx` | Shared primitives: buttons, panels, pills, notices, fields, page header, date and value formatting, case references, `OwnerBadge`, `DueChip`, `QueueTabs` |
| `pages/Login.tsx`, `Verify.tsx`, `VerifyInstitution.tsx` | Sign-in with demo shortcuts in dev; the public verification pages |
| `pages/Dashboard.tsx` | Overview: cases by stage, the work list or the institution's applications, pending tasks, open alerts, the region heatmap |
| `pages/ApplicationsList.tsx` | Queues and claim and assign actions |
| `pages/NewApplication.tsx` | Create a draft; "Where this will go" shows the derived route live |
| `pages/ApplicationDetail.tsx` | The case file: findings, documents, journey, next action, conditions, fees, validity, audit trail and the decision panel |
| `pages/DocumentViewer.tsx` | Evidence viewer: page images with clickable boxes per extracted value; `?fact=` preselects one |
| `pages/RulesPage.tsx`, `HandbookPage.tsx` | Rules, norms and verification; handbook editions and search |
| `pages/AlertsPage.tsx`, `NotificationsPage.tsx` | Alert centre with an admin scan; notifications, the outbox and integration status for admins |
| `pages/ExpertsPage.tsx` | Expert registry (admin writes) |
| `pages/ReportsPage.tsx` | CSV exports, summaries, fee reconciliation, lease risk, the audit log |
| `pages/NotFound.tsx` | Unknown routes |
| `components/FindingsPanel.tsx` | Findings with evidence, citations, provisional and expiring badges, per-finding review, round summary |
| `components/WorkflowPanel.tsx` | Clarification and decision notices, the decision panel, audit timeline |
| `components/RoutePanel.tsx` | Route preview for a new application and the route summary on a case |
| `components/PanelPlanner.tsx`, `MilestonePanel.tsx`, `NextAction.tsx`, `TaskList.tsx` | Visit panel planning, committee milestones, the next action and pending tasks |
| `components/ConditionsEditor.tsx`, `UndertakingsPanel.tsx` | Approval conditions when deciding, and evidence against them |
| `components/FeesPanel.tsx`, `ValidityPanel.tsx` | Fee ledger and document validity |
| `components/RegionHeatmap.tsx` | Pending cases by AICTE region |
| `components/AlertCard.tsx`, `CaseHolder.tsx`, `Layout.tsx`, `PublicShell.tsx` | Alert cards, claim and assign controls, the role-aware navigation, the public layout |

Copy rules: plain sentence case, no all-caps labels. Use the tokens in `index.css` and the primitives
in `ui.tsx`, not raw Tailwind colours.

### Infrastructure

| Path | Does |
|---|---|
| `docker-compose.yml` | Postgres 17 with pgvector, Redis, SeaweedFS, backend, worker, beat and frontend |
| `docker-compose.offline.yml` | Override that blocks outbound internet for the Python services, to prove the demo needs none |
| `backend/Dockerfile` | Python 3.12, uv and Tesseract |
| `infra/seaweedfs-s3.json` | S3 credentials for SeaweedFS (development values) |
| `.github/workflows/ci.yml` | Backend: ruff, migrations, `alembic check`, pytest with Tesseract, S3 and a cached model. Frontend: typecheck and build |
| `data/` (git-ignored) | Synthetic documents and downloaded handbooks |

---

## Regions

`users.region` (a state name) is the hook for other AICTE regional offices. It is a default filter,
not a restriction: the work queue, analytics and reports accept `?state=`, the Reports page starts
on the user's own region, and staff can widen it to every state. The state-to-office mapping in
`aicte_regions.yaml` is provisional and not checked against an AICTE source. The UI says so
wherever regions appear.

---

## How to add a new process

A process is an application type with its own documents, route and stages. Each step is
configuration, with a test:

1. **Application type and checklist.** Add an `ApplicationType` in `backend/app/checklists.py`.
   Reuse existing `DocumentType`s where you can.
2. **Routing entry.** Add an entry in `backend/app/routing.yaml` (`code`, `version: 1`,
   `applies_to.application_type`, `route`, `reason`, and a `norm_note`). To change an existing
   entry, add `version: 2`. Add a case to `tests/test_routing.py`.
3. **Stage template.** If the route has a committee stage with its own steps, add or version a
   template in `backend/app/stages.yaml`. Milestones, the API and the screens follow the template.
4. **Rules.** Decide which rules apply in `backend/app/rules/rules.yaml` (`applicability`). Add a new
   version of a rule rather than editing one. The `add-rule` checklist is in
   `.claude/skills/add-rule/SKILL.md`.
5. **Detector.** For a new deadline or validity obligation, add a detector in
   `backend/app/monitoring/obligations.py`, add it to `DETECTORS`, and give it a stable `dedup_key`.
6. **Case references.** Add the type's short code to `TYPE_CODES` in `app/public.py` and to
   `caseRef` in `frontend/src/components/ui.tsx`.
7. **Check.** `python -m app.demo preflight`, the tests, and a new story if the process is to be
   demonstrated.
