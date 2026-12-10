# Task M plan (ECC planner + doc-updater): documentation for the jury and maintainers

## Stale or incorrect statements to fix

### README.md
- **Says reviewers decide.** The code now has the competent authority decide (`api/workflow.py:49`).
  - ~40 "A reviewer… decides".
  - The diagram ~72-73 "Reviewer – approve or reject".
  - ~86: the workflow pauses only for a reviewer.
  - ~371-373: the reviewer owns "the final decision". `STAGE_OWNER` gives `ready_for_decision` and `appeal_filed` to the competent authority.
  - ~511: `POST /decision` lists R and A. It is CA only.
  - ~742-744: "One kind of decider. Any reviewer can approve or reject".
- **Rule counts.**
  - ~59 "3 of 7 rules": there are now 8 rules. The same text is hard-coded in `backend/app/demo/ops.py:~381`. Re-run `python -m app.demo metrics` before changing any number.
  - ~289-292: the current-rules list is missing LAND-LEASE-001.
- **Workflow description.**
  - ~306 `graph.py`: missing the recommend, appeal and stage-transition nodes.
  - ~312 events: missing `recommend`, `advance_stage`, `revert_stage`, `appeal_filed`, `decide_appeal`.
- **API table (~483-550).**
  - Missing endpoints:
    - workflow: `/recommendation`, `/appeal`, `/appeal/hearing`, `/appeal/decision`
    - approval order: `/approval-order.pdf`, `/approval-order/esign`
    - rules: `/rules/{code}/proposals`, `/rules/{id}/approve|reject|simulate`
    - reports: `/reports/audit/verify`, `/reports/applications/{id}/evidence-pack.zip`, `/reports/lease-risk(.csv)`, `/reports/undertakings.csv`
    - other: `GET /applications/{id}/panel`, `/integrations/status`, `/documents/digilocker`, and the fees endpoints
  - ~512 `/stage`: CA can also call it, but only to revert a case that is ready for decision.
- **Other stale text.**
  - ~100: sign-in has three roles; there are five.
  - ~143: "7-minute run sheet".
  - ~251: alerts are "used from M5".
  - ~334: the CLI list is missing `spread`, `digest`, `tamper`.
  - ~749-750: the rate limit uses the socket address. `trusted_proxies` now exists.
  - Accounts table (~126-134): `institution2-4@wasp.dev` are missing (`seed.py:26-35`).
  - Frontend table (~385-407): missing pages and components (ExpertsPage, NotificationsPage, ReportsPage, Verify*, NotFound, FeesPanel, PanelPlanner, ConditionsEditor, UndertakingsPanel, RegionHeatmap, …) and API clients (fees.ts, journey.ts, milestones.ts, notifications.ts, panels.ts, public.ts, reports.ts).
  - ~413/419: the docs list needs ARCHITECTURE, RULES and SECURITY.

### docs/DEMO.md
- Line 3 says the demo takes 7 minutes. The target is 5.
- Line 4 says "Every step… asserted by rehearse". That is false for the maker-checker, fees, integrations and tamper extras.
- ~49-51: "Two more accounts", followed by three names. `admin2` and `institution2-4` are missing.
- ~60/64: "Seven rules", "3 of 7".
- ~98: "a reviewer still approves or rejects".
- The second run sheet and the "Optional: committee story" section overlap.

### Other docs
- **`docs/PLAN.md`.** It is historical. Add a one-line banner saying it is the original build plan and has been superseded. Don't rewrite it.
- **`docs/METRICS.md`.**
  - It says "3 of 7" and carries an M6-era date.
  - Re-measure with `python -m app.demo metrics`, or add a note that it predates LAND-LEASE-001.
- **`gan-harness/build-report.md`.**
  - Line 50 says "reviewer decision", and issue 4 is now fixed.
  - Add a one-line banner saying it is a historical snapshot. Don't edit anything else.

## New and rewritten docs

### 1. `docs/ARCHITECTURE.md`
- **Components.** A mermaid flowchart:
  - React → FastAPI → Postgres+pgvector and Redis
  - Celery worker (queues `documents`, `default`, `monitoring`) and beat
  - SeaweedFS
  - the mock integrations
  
  Move the jobs table here from the README (~556-564).
- **Case-status state diagram.** Mermaid `stateDiagram-v2`, built from `enums.py` statuses, the `graph.py` edges, `routing.ROUTE_STAGES` and the API guards. Transitions:
  - `[*]→draft` (create)
  - `draft→submitted` and `clarification_requested→submitted`
  - `submitted→processing` (`wait_for_extraction`)
  - `submitted|processing→needs_review`, or straight to `ladder[1]` when every finding is clean and the route has a committee stage
  - `needs_review→ready_for_decision` (recommend)
  - `needs_review→evc_review→sac_shc_review→ready_for_decision` (advance, gated on milestones), plus revert one step
  - any reviewer-waiting stage → `clarification_requested`
  - `ready_for_decision→approved|rejected` (authority only)
  - `rejected→appeal_filed` (institution) → `approved` (overturn) or `closed` (uphold)
  
  Verify every transition against `api/workflow.py` (~269-470) and `graph.py`.
- **Who acts at each stage.** A table from `queues.STAGE_OWNER`.
- **Interrupt nodes.** `wait_for_extraction`, `human_review`, `await_institution`, `await_appeal` and `await_appeal_decision`. They only pause.
- **Data model.** Move the ER diagram from the README (~423-444) and add milestone, panel, undertaking, fee and notification.
- **Audit.** The hash chain: sha256 over the previous hash plus the canonical event, one chain per case under an advisory lock, `verify_chain`, the evidence pack, and the limit that removing the newest events goes undetected.
- **Notifications.** The outbox, delivery states and backoff, tiers, and the 09:00 IST digest (move the README section, ~204-216).
- **Monitoring.** The detectors in `obligations.DETECTORS` and the alert lifecycle.

### 2. `docs/RULES.md` (generated register plus prose)
- **Generator.** New `backend/app/docs.py`, run as `python -m app.docs`, prints markdown to stdout. Regenerate with `docker compose exec -T backend python -m app.docs > docs/RULES.md`.
- **Tables.**
  - `rules.yaml`: code, version, title, evaluator, severity, applicability, status, provisional, norm_note. The status comes from the YAML; a rule with no explicit status is approved if `internal: true`, otherwise draft (`engine.py` ~56).
  - `routing.yaml`: code, version, status, priority, applies_to, route, norm_note.
  - `stages.yaml` templates.
  - `panel_rules.yaml`.
  - `fees.yaml`: amounts rendered from paise, with the "illustrative" banner.
  - `aicte_regions.yaml`: version, status, region → states.
- **"Provisional" column.** "Yes, not verified against APH 2024-27" unless the rule is internal. Admin verification lives in the database, so the doc describes the shipped state.
- **Prose (hand-written).**
  - Versions are immutable; add a version instead of editing.
  - Maker-checker: propose, simulate, then a second admin approves or rejects. The proposer gets 403. Cases keep their pinned version.
  - Verifying a rule against a clause.
  - A pointer to the add-rule skill.

### 3. `docs/SECURITY.md`
- **Permissions matrix.** Capabilities by role (I, R, C, CA, A), built from the `require_roles` lines (`grep -n "require_roles\|@router" backend/app/api/*.py`). Verify each line:
  - Only CA decides, e-signs, schedules an appeal hearing and decides an appeal.
  - On `/stage`, CA can only revert from ready-for-decision, and C acts only at committee stages.
  - Only an admin overrides a route, verifies rules, manages experts, adds fee entries, scans and uses the outbox.
  - Only the institution appeals and pays.
  - Resolving alerts is R and A.
  - Reports: check exactly which roles reach which reports.
- **Case-level access.** `load_application` returns 404, not 403. Institutions never see internal events (`queues.INTERNAL_EVENTS`).
- **Public API.** Allow-listed fields, the rate limit, `trusted_proxies` and X-Forwarded-For handling.
- **CSV.** The formula guard.
- **Integrity.** The audit chain and the append-only trigger on the fee ledger.
- **Mock integrations.** No real access.
- **Secrets.** `WASP_JWT_SECRET`, the S3 and SMTP keys. `.env` is not committed.
- **Known limitations.**
  - JWT TTL with no revocation.
  - The dev-only endpoints.
  - No published chain head.
  - CA's access to the audit verify and the evidence pack, if confirmed missing.

### 4. `docs/DEMO.md` (rewrite as one coherent jury script)
- **Prep.**
- **Accounts.** One table with all 11 users.
- **Main path, 5:00.**
  1. Institution: evidence, then submit.
  2. Reviewer claims and reviews the findings (provisional badge).
  3. Clarification, then resubmit (the "3 of N" re-check).
  4. Recommend.
  5. The authority decides.
  6. An alert, time travel, and the renewal auto-closes it.
- **Optional extras (A-I).** Committee/EVC panel, routing/queues/region heatmap, public `/verify`, notifications outbox and digest, mock integrations, conditions and undertakings, fees, tamper-evident audit, maker-checker.
  - Fold the duplicate committee sections into one extra driven by `load --story committee --stage visit_booked`.
  - Mark which extras `rehearse` actually asserts.
- **Recovery and Q&A.** Keep them. Update the "not built" answer: SMS, notice of the appeal hearing date, real portal integrations, testing on real documents.
- **Commands confirmed to exist:** `prefetch`, `preflight`, `reset`, `spread`, `digest`, `load --story --stage --keep`, `rehearse --times`, `metrics --runs`, `tamper --application --undo`.

### 5. README (trim to about 300 lines)
- **Keep.**
  - The pitch, with re-measured results.
  - How it works, with the diagram fixed: Reviewer recommends, then Authority decides.
  - Quick start, the full accounts table, tech stack, project layout, configuration, development, and the corrected known limitations.
- **Move.** The module reference, data model and jobs tables go to ARCHITECTURE.md.
- **API reference.** A link to `/docs` plus a short table of role-sensitive endpoints.
- **Links.** Add the new docs.

## Verification
- **New `backend/tests/test_docs.py`.** It skips when `../docs` isn't reachable (the container doesn't mount it; CI runs pytest from `backend` with the whole repo checked out). It checks:
  1. `docs/RULES.md` equals `app.docs.render()`.
  2. Every `` `/api/...` `` or `` `/path` `` written in the README and docs matches a route in `app.main.app.routes`, once `{param}` segments are normalised.
  3. Every backticked repo path (`*.py`, `*.yaml`, `*.tsx`, `docs/*`) exists.
  4. Every `app.demo <cmd>` and its flags exist in the `__main__.py` parser.
- **Manual checks.**
  - Run `rehearse --times 1` and `metrics` to confirm the "3 of N" figure.
  - `grep -niE "reviewer.{0,40}(approve|decide)" README.md docs/*.md` should have no stale hits.
  - Render the mermaid diagrams. There's no renderer offline, so at least check the syntax by eye.
