# Security and access

Who can do what in WASP, how a case is kept from the wrong eyes, and what is not yet protected.
The matrix is built from the role guards in the API (`require_roles`) and the checks inside the
routers. The architecture is in [ARCHITECTURE.md](ARCHITECTURE.md).

This is a demonstration build. It has not been security-tested or reviewed by an outside party.

---

## Roles

| Code | Role | Account |
|---|---|---|
| I | Institution | Belongs to one institution. Sees only that institution's applications |
| R | Reviewer | Scrutiny and the recommendation. Sees the whole queue, except drafts |
| C | Committee officer | Committee stages only (EVC and SAC/SHC) |
| CA | Competent authority | Decides approvals and rejections, and appeals. Cannot review or recommend |
| A | Administrator | Everything R can do, plus route override, rule changes, experts, fee entries and outbox operations |

No endpoint creates an account. Accounts come from the seed (`python -m app.seed`) and the
database. A deactivated user is refused on the next request, even with a token that has not yet
expired.

---

## Permissions

Y means the role may call the endpoint. "own" means only for the institution's own applications
or the case the user holds. A dash means 403, or 404 where the case is not visible to the role.

| Capability | Endpoint | I | R | C | CA | A |
|---|---|---|---|---|---|---|
| Create a draft, upload, replace or delete documents, submit or resubmit | `/api/applications`, `…/documents`, `…/submit` | own | – | – | – | – |
| Upload evidence against a condition of approval | `…/documents` with `undertaking_id` | own | – | – | – | – |
| View a case | `/api/applications/{id}` | own | non-draft | committee stages, assigned or handled | non-draft | all |
| Claim an unassigned case | `…/claim` | – | Y | Y | Y | Y |
| Assign a case to a staff member | `…/assign` | – | Y | – | – | Y |
| Release a case | `…/unassign` | – | Y | own | own | Y |
| Review a finding (confirm or override) | `/api/findings/{id}/review` | – | Y | – | – | Y |
| Request clarification | `…/clarification` | – | Y | – | – | Y |
| Recommend an outcome | `…/recommendation` | – | Y | – | – | Y |
| Approve or reject, attach conditions | `…/decision` | – | – | – | Y | – |
| Advance or revert a stage | `…/stage` | – | Y, before decision | Y, committee stages only | Y, revert from ready only | Y |
| Appeal a rejection (within the window) | `…/appeal` | own | – | – | – | – |
| Set an appeal hearing, decide an appeal | `…/appeal/hearing`, `…/appeal/decision` | – | – | – | Y | – |
| Download the approval order | `…/approval-order.pdf` | with view | with view | with view | with view | with view |
| Sign the approval order (eSign, mock) | `…/approval-order/esign` | – | – | – | Y | – |
| Review conditions (accept or reject); waive | `…/undertakings/{id}/review` | – | Y | – | Y, waive too | Y |
| Record committee milestones | `…/milestones/{kind}` | – | Y | Y | – | Y |
| Upload the visit report | `…/milestones/report_uploaded` | 404 | Y | Y | – | Y |
| Suggest, confirm or drop an expert panel | `…/panel/*` | 404 | Y | Y | 404 | Y |
| Read the expert registry | `/api/experts` (GET) | – | – | Y | – | Y |
| Write the expert registry | `/api/experts` (POST, PATCH) | – | – | – | – | Y |
| Override the route | `…/route` | – | – | – | – | Y |
| Re-run extraction, re-evaluate | `/api/documents/{id}/reprocess`, `…/evaluate` | – | Y | – | – | Y |
| Pay a fee (mock) | `…/fees/pay` | own | – | – | – | – |
| Post fee ledger entries | `…/fees/entries` | – | – | – | – | Y |
| Staff CSV exports and summaries | `/api/reports/*` (except the audit log and the undertakings CSV) | – | Y | Y | Y | Y |
| Undertakings CSV | `/api/reports/undertakings.csv` | – | Y | – | Y | Y |
| Audit verify and evidence pack | `/api/reports/audit/verify`, `…/evidence-pack.zip` | – | Y | Y | Y | Y |
| Full audit log | `/api/reports/audit-log` | – | – | – | – | Y |
| Read rules; search and list handbooks | `/api/rules`, `/api/regulatory/*` (GET) | – | Y | – | – | Y |
| Propose, approve, reject or verify a rule; upload or re-ingest a handbook | `/api/rules/*` (POST), `/api/regulatory/sources` (POST) | – | – | – | – | Y, approver differs from proposer |
| Resolve an alert | `/api/alerts/{id}/resolve` | – | Y | – | – | Y |
| Acknowledge an alert | `/api/alerts/{id}/acknowledge` | own | Y | Y | Y | Y |
| Run a monitoring scan | `/api/monitoring/scan` | – | – | – | – | Y |
| Notification outbox, retry, integration status | `/api/notifications/outbox`, `…/retry`, `/api/integrations/status` | – | – | – | – | Y |
| AI brief | `…/ai-brief` | – | Y | – | – | Y |
| Staff list for assignment | `/api/users` | – | Y | – | – | Y |
| Public lookup and tracking | `/api/public/*` | anonymous | anonymous | anonymous | anonymous | anonymous |

Points that are easy to get wrong:

- **Only the competent authority decides.** A reviewer or admin can recommend. The decision
  endpoint refuses everyone else, and the stage endpoint refuses reviewers once a case is ready for
  decision.
- **Maker-checker applies to rules.** The proposer of a rule change is refused approval with 403.
  Cases keep the rule version they were pinned to.
- **The competent authority can read reports and check the audit trail.** It can verify a case's
  chain and download its evidence pack; only an admin can verify the whole log.
- **Assignment is ownership.** Only the holder, or an admin, can act on a claimed case. Anyone else
  gets a 409 that names the holder.

---

## Case-level access

- `load_application()` is the one visibility check. It is used by every case endpoint.
- Anything a user may not see returns **404**, not 403, so a caller cannot tell whether a case
  exists.
- Institution users are matched on the institution's id. A draft is never shown to a reviewer or
  the competent authority.
- Committee officers see only cases at committee stages, cases assigned to them, and cases they
  have handled.
- Institutions never see internal events (assignments, milestone openings and similar). Their
  timeline is filtered by `queues.INTERNAL_EVENTS`.
- The visit report is an internal `evc_report` document, hidden from institutions. Milestone
  responses to institutions show only done or pending, plus the visit date and panel size.

---

## Public API

- `/api/public/*` needs no sign-in. Responses are built from explicit allow-listed fields
  (`public.py`). They include no findings, no documents and no names of reviewers.
- Only institutions with an approved application appear in search.
- Case tracking returns a coarse stage only. A wrong reference and AICTE ID pair gets the same 404
  as an unknown case, so references cannot be probed.
- **Rate limit.** Each client address gets `WASP_PUBLIC_RATE_LIMIT_PER_MINUTE` requests per minute
  (fixed window, counted in Redis). Beyond that, the response is 429 with `Retry-After`. If Redis is
  down, the pages stay up and the limit fails open.
- **Client address.** The socket peer is used, unless it is listed in `WASP_TRUSTED_PROXIES`. Only
  then is `X-Forwarded-For` read, and only the hops added by trusted proxies are believed. The
  proxy must append to the header; nginx's `$proxy_add_x_forwarded_for` does this.
- Search inputs have length limits (for example `q` up to 100 characters).

---

## Exports and spreadsheets

- CSV is UTF-8 with a byte-order mark and fixed columns.
- Any cell that starts with `=`, `+`, `-`, `@`, a tab or a carriage return is prefixed with an
  apostrophe (`reports.safe_cell`), so a spreadsheet cannot run it as a formula.
- Every export is written to the audit trail as `report_exported`, with who took it and how many
  rows.

---

## Integrity

- **Audit chain.** Each case's events form a hash chain, and writers are serialised by an advisory
  lock. Any edit inside the chain is detected at the event that was changed. See ARCHITECTURE.md.
- **Evidence pack.** A zip with the case, its chain, its findings and document hashes, so an
  outside reviewer can check the record without trusting the running system.
- **Fee ledger.** A database trigger refuses updates and deletes on `fee_entries`. Reconciliation
  compares the ledger with the audit events, so a line changed by other means is still flagged.
- **Documents.** Each upload is hashed (`sha256`). A file identical to a current document in the same
  application is refused with 409. Only PDF, PNG and JPEG are accepted.

---

## Mock integrations

- NSWS, DigiLocker, eSign, Sandes and the payment gateway are **mocks**. No code path reaches a
  real government endpoint or a real payment provider.
- Sandbox and production modes report "not configured" or "pending onboarding". Setting a real base
  URL or key has no effect, because no client exists in the code.
- The eSign signature is an HMAC over a public demo key. It proves nothing about the signer and
  must not be presented as a signature. It never changes a case's status.
- DigiLocker fetches a synthetic file from a `digilocker://mock/` address. It passes the normal
  upload checks and is labelled as fetched.

---

## Secrets and configuration

- Secrets come from `WASP_*` environment variables or `backend/.env`. `.env` is git-ignored.
- `WASP_JWT_SECRET` signs every session token. The default is a development value. **Set a random
  secret of at least 32 bytes outside dev.** Nothing stops the app from starting with the default.
- S3 credentials (`WASP_S3_*`) and SMTP credentials (`WASP_SMTP_*`) are read from the environment.
- LLM keys (`WASP_GEMINI_API_KEY`, `WASP_GROQ_API_KEY`) go in the git-ignored root `.env`, which
  Docker Compose passes to the backend. The key is sent in a request header, never in a URL, and
  neither keys nor prompts are logged. **With a key set, the reviewer brief and clarification
  draft send the open findings and the institution's name to that provider.** With no keys,
  nothing leaves the machine. The default models are free-tier, and Gemini's free tier may use
  prompts to improve Google's products: use a paid key before sending real institution data.
  The SeaweedFS file in `infra/` holds development credentials only.
- Dev-only behaviour is gated by `WASP_ENV=dev`: simulated-date scans (`as_of`), the dev mailbox
  outage switch, the early delivery attempt, and the demo commands `reset`, `load`, `spread`,
  `tamper` and `digest`.

---

## Known limitations

- **Tokens are not revocable.** A logout or a role change does not invalidate a token. Deactivating
  a user takes effect on the next request, but a token is valid until it expires
  (`WASP_JWT_TTL_MINUTES`, 480 by default).
- **Default JWT secret.** The application starts with the development secret if none is set.
- **No published chain head.** The audit chain can detect an edit, but not the removal of the newest
  events, unless a head hash is published outside the system. Nothing publishes it yet.
- **Dev-only endpoints exist in the same API.** They are refused outside `WASP_ENV=dev`, but they
  are present in the code and the OpenAPI schema.
- **No malware scanning** of uploaded files, and no virus check on download.
- **No penetration test, and no threat model** beyond what this document states.
