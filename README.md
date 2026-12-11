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

[Quick start](#quick-start) &nbsp;|&nbsp; [Demo video](docs/demo_recording.mp4) &nbsp;|&nbsp; [Demo script](docs/DEMO.md) &nbsp;|&nbsp; [Architecture](docs/ARCHITECTURE.md) &nbsp;|&nbsp; [Rules](docs/RULES.md) &nbsp;|&nbsp; [Security](docs/SECURITY.md) &nbsp;|&nbsp; [Measured results](docs/METRICS.md)

</div>

<br>

![An approved case in WASP: findings with evidence, and the reviewer's reasons](docs/images/case.png)

## What it does

Institutions applying to AICTE upload dozens of documents: faculty lists, degree certificates,
fire safety certificates, land and building records. Reviewers then check them by hand against
the Approval Process Handbook. WASP does the reading and the cross-checking. People make the
decisions.

- **Reads every document, including scans.** Each extracted value keeps the page and position it
  came from, and how sure the reading is. Anything uncertain is flagged, never trusted.
- **Checks it against versioned rules.** Deterministic checks find missing documents, faculty
  without certificates, mismatched names, faculty shortfalls, expiring certificates and land leases
  that end before a course does. Rules that encode an AICTE norm cite the handbook clause, and stay
  *provisional* until someone verifies it.
- **Runs the case to a decision.** A reviewer confirms or overrides each finding, asks for a
  clarification, and recommends. A competent authority decides. When the institution resubmits,
  only the checks its changes can affect run again.
- **Keeps watching after approval.** Expiring certificates, overdue responses and slow reviews
  become alerts that escalate over time and close only when the documents show the obligation is
  met.
- **Records everything.** Every upload, check, review, decision and alert is in a hash-chained audit
  trail that can be verified and exported.

The principle throughout: **AI extracts and interprets, deterministic rules decide the findings,
and people recommend and decide.**

## Results

Measured on the synthetic demo set (`python -m app.demo metrics`, run 2026-12-10). The details and
caveats are in [docs/METRICS.md](docs/METRICS.md).

| Measure | Result |
|---|---|
| Document type identified correctly | **100%** of 43 documents, including 3 scans |
| Fields read correctly | **99.4%** (169 of 170); the one other value was flagged for a person, **0% silently wrong** |
| Planted problems caught | **6 of 6**: missing document, uncertified faculty, misspelled name, poor scan, faculty shortfall, expiring NOC |
| Re-checking after a fix | **3 of 8** rules re-run; the other 5 findings carried over unchanged |
| Demo steps, end to end | about **9 seconds** of step time in one measured run, with the worker running |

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
    F -- recommend --> G{Competent authority}
    G -- approve or reject --> M[Decision<br>and audit trail]
    F -- ask for clarification --> J[Institution fixes<br>and resubmits]
    J -- only affected rules re-run --> D
    M --> K[Monitoring<br>expiry, deadlines, SLAs]
    K --> L[Alerts that close<br>when the data says so]
```

1. **Upload.** Files go to S3-compatible storage. The type is checked from the file itself,
   duplicates are refused, and a replacement creates a new version.
2. **Extraction.** Native PDF text is used where it exists, and pages without text are OCR'd. A
   classifier checks each file is what the institution says it is.
3. **Evaluation.** On submission the workflow waits for extraction, then runs the rules. Each finding
   records the facts it relied on and the handbook passages it cites.
4. **Review.** A reviewer works the findings, may request a clarification, and recommends. The
   competent authority decides.
5. **Monitoring.** Scheduled and event-driven scans turn obligations into deduplicated alerts.
6. **Audit.** Every change is an append-only, hash-chained event.

The full lifecycle, with every status transition, is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/images/evidence.png" alt="Evidence viewer"><br><b>Evidence viewer.</b> Every value is boxed where it was read; uncertain readings are amber.</td>
    <td width="50%"><img src="docs/images/overview.png" alt="Reviewer overview"><br><b>Overview.</b> Cases by stage, the reviewer's work list, and open alerts.</td>
  </tr>
  <tr>
    <td width="50%"><img src="docs/images/case.png" alt="Case file"><br><b>Case file.</b> Findings, documents and audit trail, with the decision panel alongside.</td>
    <td width="50%"><img src="docs/images/sign-in.png" alt="Sign in"><br><b>Sign in.</b> Institution, reviewer, committee, authority and administrator roles.</td>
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
| Institution | institution@wasp.dev | Create applications, upload documents, submit, respond to clarifications, appeal a rejection, pay fees (mock) |
| Institution (three more) | institution2@wasp.dev, institution3@wasp.dev, institution4@wasp.dev | The same, for other institutions, used by the regional heatmap |
| Reviewer | reviewer@wasp.dev | Work queue, claim and assign cases, review findings, request clarifications, recommend. Cannot decide |
| Reviewer (second) | reviewer2@wasp.dev | The same, so cases have someone else to be assigned to |
| Committee officer | committee@wasp.dev | Cases at an EVC or SAC/SHC stage: visit panels, milestones, advance or revert. Cannot review findings, clarify, recommend or decide |
| Competent authority | authority@wasp.dev | Decides cases ready for decision, e-signs the approval order, sets appeal hearings and decides appeals. Cannot review or recommend |
| Administrator | admin@wasp.dev | Everything a reviewer can do, plus route override, rule changes, experts, fee entries and the notification outbox. Cannot decide a case |
| Administrator (second) | admin2@wasp.dev | The same. Approves a rule change proposed by admin@wasp.dev, since a proposer cannot approve their own |

To try the full story with prepared documents:

```bash
docker compose exec backend python -m app.demo prefetch           # demo PDFs and the embedding model
docker compose exec backend python -m app.demo load --stage draft # an application, ready to submit
```

Then follow the five-minute script in [docs/DEMO.md](docs/DEMO.md).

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
│   ├── app/            FastAPI app and domain modules (see docs/ARCHITECTURE.md)
│   ├── alembic/        database migrations
│   └── tests/          pytest suite (isolated test database and bucket), test_docs.py
├── frontend/src/       React app: pages, components, typed API client
├── docs/               demo script, architecture, rules, security, metrics, screenshots
├── infra/              service configuration (SeaweedFS credentials)
├── docker-compose.yml          the full stack
└── docker-compose.offline.yml  override that blocks internet access, for the venue
```

## Configuration

Settings come from `WASP_*` environment variables (or `backend/.env`). `docker-compose.yml` provides
development defaults. **Set a random secret of at least 32 bytes for `WASP_JWT_SECRET` outside dev.**

| Variable | Default | Meaning |
|---|---|---|
| `WASP_DATABASE_URL` | `postgresql+psycopg://wasp:wasp@localhost:15432/wasp` | Postgres |
| `WASP_DB_PORT` | `15432` | Host port Compose publishes Postgres on (read from the root `.env`) |
| `WASP_REDIS_URL` | `redis://localhost:6379/0` | Celery broker and result backend |
| `WASP_CELERY_EAGER` | `false` | Run tasks inline (tests) |
| `WASP_S3_ENDPOINT` / `_ACCESS_KEY` / `_SECRET_KEY` / `_BUCKET` | SeaweedFS dev values | Object storage |
| `WASP_JWT_SECRET` | dev-only value | **Set a random 32+ byte secret outside dev** |
| `WASP_JWT_TTL_MINUTES` | `480` | Token lifetime. Tokens cannot be revoked before they expire |
| `WASP_CORS_ORIGINS` | `["http://localhost:5173"]` | Allowed browser origins |
| `WASP_TRUSTED_PROXIES` | `[]` | Proxy addresses whose `X-Forwarded-For` is believed for rate limiting |
| `WASP_LOW_CONFIDENCE_THRESHOLD` | `0.80` | Below this, extracted values are flagged for review |
| `WASP_EMBEDDING_MODEL` / `_DIM` | `BAAI/bge-small-en-v1.5` / `384` | Must match each other and the migration |
| `WASP_MODEL_CACHE_DIR` | `/models` | Embedding model cache |
| `WASP_ENV` | `dev` | `dev` enables simulated-date scans and the demo-only endpoints |
| `WASP_MONITORING_INTERVAL_SECONDS` | `3600` (`300` in compose) | Scheduled scan interval |
| `WASP_EXPIRY_WARNING_DAYS` / `WASP_EXPIRY_URGENT_DAYS` | `90` / `30` | Certificate expiry → medium / high alert |
| `WASP_CLARIFICATION_RESPONSE_DAYS` | `15` | Institution's response deadline |
| `WASP_REVIEW_SLA_DAYS` | `7` | Reviewer's target time to act; also the due date on staff queue rows |
| `WASP_ESCALATE_AFTER_DAYS` | `7` | Overdue this long → escalated |
| `WASP_EVC_SCHEDULE_DAYS` | `10` | A committee stage's visit or hearing is to be scheduled within this many days of entering it |
| `WASP_EVC_REPORT_DAYS` | `7` | The visit report is due this many days after the visit |
| `WASP_MILESTONE_NOTICE_DAYS` | `2` | The committee is alerted this many days before a milestone falls due |
| `WASP_UNDERTAKING_NOTICE_DAYS` | `14` | Provisional, not an APH norm: an institution is reminded this many days before a condition falls due |
| `WASP_NOTIFY_INTERVAL_SECONDS` | `60` | How often beat delivers pending messages |
| `WASP_NOTIFY_BACKOFF_SECONDS` / `_CAP_SECONDS` | `60` / `3600` | First retry delay, doubled each attempt, and its cap |
| `WASP_NOTIFY_MAX_ATTEMPTS` | `5` | Then the delivery is `dead` until an admin retries it |
| `WASP_NOTIFY_DELIVER_ON_COMMIT` | `true` | Enqueue delivery right after a commit that queued mail (tests turn it off) |
| `WASP_PUBLIC_RATE_LIMIT_PER_MINUTE` | `60` | Requests per minute per client address for `/api/public/*`; beyond it, 429 with `Retry-After`. Counts live in Redis; if Redis is down the pages stay up |
| `WASP_PUBLIC_BASE_URL` | `http://localhost:5173` | Prefix of the links inside emails |
| `WASP_SMTP_HOST` / `_PORT` / `_USER` / `_PASSWORD` / `_FROM` / `_STARTTLS` | empty / `587` / empty / empty / `wasp@localhost` / `true` | Setting the host switches the email channel from the dev mailbox to SMTP |
| `WASP_NSWS_MODE` / `WASP_DIGILOCKER_MODE` / `WASP_ESIGN_MODE` | `mock` | `mock` is offline and labelled. `sandbox` and `production` report "not configured" or "pending onboarding"; no real client exists |
| `WASP_SANDES_MODE` | `off` | `mock` adds a Sandes channel to the outbox; `sandbox` or `production` make it fail, which demonstrates an outage |
| `WASP_NSWS_BASE_URL` / `_API_KEY` (same for `DIGILOCKER`, `ESIGN`, `SANDES`) | empty | Read only by future real clients; never defaulted |
| `WASP_INTEGRATION_CALLS_PER_MINUTE` | `30` | Per adapter; beyond it a call is audited as `rate_limited` |
| `WASP_INTEGRATION_TIMEOUT_SECONDS` | `10` | For future real clients; the mocks never wait |
| `WASP_PAYMENTS_MODE` | `mock` | Only `mock` is wired up; other modes return 502 |
| `WASP_FEE_DUE_DAYS` | `30` | Provisional, not a norm: a fee unpaid this long after submission is flagged overdue |
| `WASP_FEE_GATES_APPROVAL` | `false` | When `true`, approval is refused while a fee is due. Off by default: placeholder amounts must not block a decision |
| `WASP_STORAGE_BACKEND` / `WASP_LOCAL_STORAGE_DIR` | `s3` / `./data/documents` | `local` stores documents in a directory instead of S3 (running without Docker) |
| `WASP_GEMINI_API_KEY` / `WASP_GROQ_API_KEY` | empty | Cloud models (free tiers) for the reviewer brief and clarification draft. Put them in the root `.env` (git-ignored). A provider without a key is skipped |
| `WASP_LLM_LIGHT_MODELS` / `WASP_LLM_HEAVY_MODELS` | `gemini:gemini-2.5-flash-lite,groq:openai/gpt-oss-20b` / `gemini:gemini-3-flash-preview,groq:openai/gpt-oss-120b,gemini:gemini-2.5-flash-lite` | `provider:model` lists, tried in order. Check the ids against each provider's current model list |
| `WASP_LLM_HEAVY_MIN_ITEMS` / `WASP_LLM_HEAVY_MIN_CHARS` | `6` / `2000` | Cost routing: a reviewer brief over 6+ open findings, or any prompt of 2,000+ characters, uses the heavy list; everything else the light one |
| `WASP_LLM_ENABLED` / `WASP_LLM_MODEL_ID` / `WASP_LLM_MAX_NEW_TOKENS` | `false` / empty / `220` | Optional local LLM, tried after the cloud models; needs `torch` and `transformers`, which the image doesn't include |
| `OMP_THREAD_LIMIT` | `1` (compose) | One Tesseract thread per worker process |

The optional document authenticity model (`app.agents.train_authenticity`) is only used when
`doc_authenticity.pt` exists in `WASP_MODEL_CACHE_DIR`. Its result is advisory: it feeds the
reviewer brief and never a rule.

## Development

Run backend commands **inside the container**, so everyone uses the same Linux toolchain:

```bash
docker compose exec backend pytest -q
docker compose exec backend sh -c "ruff check . && ruff format --check ."
docker compose exec backend alembic revision --autogenerate -m "describe change"   # review it!
docker compose exec backend alembic upgrade head
```

- New backend dependency: `cd backend && uv add <package>`, then `docker compose build backend`
  (rebuilds the image the worker shares).
- Frontend: `cd frontend && npm install && npm run dev`, or use the compose service.
  `npm run build` typechecks and builds.
- Code changes reload automatically in the backend and frontend. Restart the worker and beat after
  backend changes: `docker compose restart worker beat`.
- The rules register is generated: after changing a YAML register, regenerate
  `docs/RULES.md` with `docker compose exec -T backend python -m app.docs > docs/RULES.md`.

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
has run, because it caches the embedding model. To prove it:

```bash
docker compose -f docker-compose.yml -f docker-compose.offline.yml up -d --force-recreate
docker compose exec backend python -m app.demo rehearse --times 3
```

### Demo and extraction tooling

```bash
docker compose exec backend python -m app.demo {prefetch,preflight,reset,load,rehearse,metrics,spread,digest,tamper}
docker compose exec backend python -m app.synthetic          # ./data/synthetic/abc_institute
docker compose exec backend python -m app.docintel.evaluate  # field-level accuracy vs ground truth
```

`rehearse --times N` is the end-to-end check against the *running* stack. It resets the demo data
first, so run it on a demo machine, not on data you want to keep. `preflight` diagnoses a broken
stack. `python -m app.demo --help` lists every command and its flags.

---

## Testing and CI

- Tests use a separate `wasp_test` database and `wasp-test` bucket (created automatically) and run
  Celery tasks inline, so upload → extraction → workflow → findings is exercised end to end.
- `test_docintel.py` is an **extraction quality gate**: no field may be silently wrong.
- `test_workflow.py` runs the full demo cycle, including asserting that resubmission re-checks
  exactly the affected rules.
- `test_docs.py` keeps the docs honest: `docs/RULES.md` must match the generator, and every API
  path, repository path and demo command named in the docs must exist. It skips when `docs/` is not
  present, which is the case inside the backend container; CI runs it.
- `tests/fixtures.py` contains a *test-only* regulation PDF; it is not AICTE text.
- CI runs on every push and pull request (see `.github/workflows/ci.yml`).

Branch from `main` (`feat/...`, `fix/...`), open a pull request, and CI must pass. Keep `main`
demo-able.

## API

All endpoints are under `/api`. The full list, with request bodies, is at http://localhost:8000/docs.
The role for each endpoint is in [docs/SECURITY.md](docs/SECURITY.md). The ones that matter most:

| Action | Endpoint | Who |
|---|---|---|
| Create a draft, submit or resubmit | `POST /api/applications`, `POST /api/applications/{id}/submit` | Institution |
| Claim, assign | `POST /api/applications/{id}/claim`, `…/assign` | Reviewer (assign: reviewer, admin) |
| Review a finding | `POST /api/findings/{id}/review` | Reviewer, admin |
| Request a clarification | `POST /api/applications/{id}/clarification` | Reviewer, admin |
| Recommend | `POST /api/applications/{id}/recommendation` | Reviewer, admin |
| Approve or reject | `POST /api/applications/{id}/decision` | Competent authority only |
| Advance or revert a committee stage | `POST /api/applications/{id}/stage` | Reviewer, committee officer, admin; authority to revert at decision |
| Appeal a rejection | `POST /api/applications/{id}/appeal` | Institution |
| Record a committee milestone | `POST /api/applications/{id}/milestones/{kind}` | Reviewer, committee officer, admin |
| Propose, approve or reject a rule change | `POST /api/rules/{code}/proposals`, `…/approve`, `…/reject` | Admin; approver must differ from the proposer |
| Staff reports and exports | `GET /api/reports/*` | Reviewer, committee officer, admin (audit log: admin) |
| Public lookup | `GET /api/public/institutions`, `GET /api/public/track` | Anyone, rate limited |

## Known limitations

- **Handbook not loaded.** Regulatory rules stay *draft* (findings marked provisional) until the
  APH 2024-27 is ingested and each rule is verified against its clause.
- **Placeholders.** The checklists, the routing, the stage templates, the expert-panel numbers, the
  fee amounts and the region mapping are illustrative and provisional, and say so on screen. The
  fee amounts are not AICTE's schedule.
- **OCR confidence isn't a guarantee.** On a deliberately degraded scan, Tesseract once misread a
  name with high confidence. Cross-document checks (faculty list against certificate) are the
  backstop. Don't rely on the confidence threshold alone.
- **Pattern-based extraction.** It works on the layouts it was written for. Real documents vary. An
  LLM fallback for fields the patterns miss is planned, once a provider is chosen.
- **One decider.** Only the competent authority decides, with no second approver. A committee stage
  can't be advanced until its milestones are recorded.
- **Mock integrations only.** NSWS, DigiLocker, eSign, Sandes and the payment gateway are mocks. The
  eSign signature is an HMAC over a public demo key and proves nothing about the signer.
- **No real email provider.** Notifications are in-app and go to the dev mailbox. SMTP is wired
  (set `WASP_SMTP_HOST`) but untested against a real provider. There is no SMS or push.
- **Public pages are demonstration data.** They show a disclaimer. The rate limit uses the socket
  address unless `WASP_TRUSTED_PROXIES` is set behind a proxy.
- **Security.** Tokens cannot be revoked before they expire, and the app starts with a development
  JWT secret unless one is set. The competent authority cannot open the audit verification or the
  evidence pack. The full list is in [docs/SECURITY.md](docs/SECURITY.md).
- **Time travel leaves traces.** Simulated-date scans (dev) persist alerts. `rehearse` or `load`
  resets them.
- **Approved applications aren't re-evaluated** when a renewal is uploaded. Monitoring clears the
  alert, but the findings stay as they were at decision time.

---

<div align="center">
<sub>Built for Smart India Hackathon 2026, SIH26262. The demo uses synthetic documents only; no real institution's records are included.</sub>
</div>
