# Product Specification: WASP, from scrutiny tool to case-management system

> Generated from brief: "Make WASP (SIH26262, team TECH FNATIC) deliver the idea in the SIH presentation,
> iterating with generator/evaluator agents." This is a DELTA spec for an existing, working app. Nothing
> here replaces the scrutiny, evidence, rules or alert machinery already in the repo.

## Vision

The SIH deck promises an *Integrated AICTE Approval Workflow Automation, Compliance Monitoring and Alert
Management System*: a case arrives, the system works out which approval route applies, puts it in the right
person's queue, tracks the stage and the EVC milestones, watches deadlines and document validity, tells the
responsible party, and records everything until the case is advanced or closed. Today WASP does the
scrutiny half very well (evidence-linked findings, human review, clarification loop, expiry alerts). The
case-management half is thin: the applicant picks the route, there is one undifferentiated reviewer pool,
the EVC is a status label with no milestones, alerts are never delivered, and students and parents have
nothing to look at.

This delta closes those gaps so every box in the deck's flow chart has a working screen and an API behind it,
while the product keeps its character: a calm, plain-spoken case-file tool for regulators where AI extracts,
deterministic rules decide, and people approve.

## Ground truth about the current code (read before planning work)

- Backend: `backend/app/` (FastAPI routers in `api/`, SQLAlchemy models in `models/`, LangGraph graph in
  `workflow/graph.py`, scan and detectors in `monitoring/`, rules in `rules/`). Frontend: `frontend/src/`
  (pages, `components/ui.tsx` primitives, `index.css` tokens, typed client in `applications.ts`).
- `UserRole` is `institution | reviewer | admin`. Role columns are VARCHAR, so new enum values need no migration.
- `ApplicationCreate` accepts `workflow_route` from the institution and `NewApplication.tsx` shows a route
  selector. The graph's `ROUTE_STAGES` ladder (scrutiny_only, scrutiny_evc, evc_sac_shc) and
  `POST /applications/{id}/stage` (advance or revert, reason required) exist.
- `evaluate_rules` auto-advances to `ladder[1]` (EVC or ready for decision) when every finding is clean.
  `transition_stage` is a separate non-interrupt node. Any new stage side effect (milestone creation, assignee
  reset, notifications) belongs in those non-interrupt nodes, never inside a node that calls `interrupt()`.
- `human_review` is the single generic pause (`waiting_for == "reviewer"`) used for every staff stage. Keep it.
  "Which queue" is derived from status, not from a new graph node.
- Alerts: `Alert.audience` is `"institution"` or `"reviewer"`; `alerts.visible()` filters by it. Detectors live
  in `monitoring/obligations.py` (`DETECTORS` list), reconciled by `monitoring/scan.py`. Beat runs `scan_all`.
- Audit: `record_event()` appends a `WorkflowEvent` in the caller's transaction. Visibility: `load_application()`
  returns 404, not 403, for anything a user may not see.
- Demo accounts: institution@wasp.dev, reviewer@wasp.dev, admin@wasp.dev (password wasp1234), seeded by
  `app/seed.py`. The demo scenario (`app/demo/scenario.py`, stages draft, submitted, clarification,
  resubmitted, approved, renewed) drives the real API and must keep passing unchanged.

## Design direction (stay inside the existing system)

- **Palette**: use only the tokens in `frontend/src/index.css`: ink `#18263d`, paper `#f3f5f8`, sheet `#ffffff`,
  rule `#d9dee6`, muted `#5b6577`, status tones pass `#2f6b4f`, fail `#9b2c2c`, review `#8f5d0e` and their soft
  variants. Stamp violet `#4338a0` stays reserved for decisions, focus and the selected evidence. Do NOT use it
  for the stepper, queue tabs, bell badge or notification dots. Do not add a new accent colour; add a token to
  `index.css` only if a genuinely new status tone is needed, and use it through `ui.tsx`.
- **Typography**: Atkinson Hyperlegible Next (already bundled). Tabular numerals are on by default; keep it.
  Sentence-case copy everywhere, no all-caps labels, no marketing voice.
- **Layout philosophy**: dense but airy case-file pages: panels with a header rule, one main column plus a sticky
  side panel for "what happens next". Lists are tables or ruled rows, not card grids.
- **New primitives (add to `components/ui.tsx`, reuse everywhere)**: `CaseJourney` (horizontal stage track with
  EVC milestones as sub-steps; current = ink, done = pass tone, overdue = fail tone, future = faint, final
  decision node may use stamp), `DueChip` (relative due or overdue text with tone), `QueueTabs`, `OwnerBadge`
  (who holds the case: Institution, Reviewer, Committee officer, with the person's name when assigned).
- **Anti-slop directives**: no gradient banners, no stock illustrations, no emoji, no generic "stat card"
  rows with big icons, no skeleton shimmer on every panel, no toast spam. Empty states say what to do next in
  one plain sentence. Every new screen needs loading, empty and error states using `EmptyState`, `Notice`,
  `ErrorText`.
- **Inspiration**: the existing case file page; GOV.UK "check progress" pages for the journey and public portal;
  Linear's inbox for the notification centre density (but in WASP's paper-and-ink style).
- **Offline**: no CDN assets, no remote fonts or icons. Icons come from `lucide-react`.

## Deck to feature traceability

| Deck step or promise | Status today | Delivered by |
|---|---|---|
| 1. Application or case received | Exists: draft, upload, submit, `application_submitted` event | Sprint 4 adds an acknowledgement notification to the institution and a notification to the queue |
| 2. Identify application type and approval route | Partial: type is chosen, route is chosen by the applicant | Sprint 1: route derived by versioned routing rules; applicant sees the result and the reason |
| 3. Assign to a role-specific queue | Missing: one reviewer pool | Sprint 2: committee officer role, stage-to-owner mapping, per-role queues, assignment and claiming |
| 4. Track approval stage and EVC milestone | Partial: stage label and advance/revert only | Sprint 3: EVC milestones (visit scheduled, visit done, report uploaded, recommendation); Sprint 5: case journey view |
| 5. Monitor compliance deadlines and document validity | Partial: certificate expiry, clarification deadline, reviewer SLA | Sprint 3: milestone deadlines and upcoming-visit alerts; Sprint 5: document validity panel |
| 6. Due, overdue or near expiry: generate alert and notify | Alerts exist, notification delivery does not | Sprint 4: outbox, retries, de-duplication, in-app notification centre, dev mailbox |
| 7. Institution or officer completes the action | Exists for institution and reviewer | Sprint 3 (committee officer actions); Sprint 5 (next-action card per case) |
| 8. Update status and audit trail | Exists | Every new state change in Sprints 1 to 7 goes through `record_event()` |
| 9. All stages complete? No: back to queue. Yes: advance or close | Partial | Sprint 3: stage advance gated on milestones, revert returns the case to the previous owner's queue with a notification; decision stays a human reviewer decision |
| Configurable rules, scales to other bureaus and regions | Rules versioned; routing and regions not configurable | Sprint 1 (routing config), Sprint 7 (region filter and scoped defaults) |
| Modules to add new processes, alerts, reporting | Partial | Sprint 1/3 (application types, routes and stage milestones declared in config), Sprint 7 (reports, "how to add a process" docs) |
| Missed notifications: retries, dedup, pending-task dashboard | Missing | Sprint 4 and Sprint 5 |
| Data sensitivity: RBAC, security, audits | RBAC for 3 roles, audit trail | Sprint 2 (4th role, queue-scoped visibility), Sprint 6 (public data minimisation), Sprint 7 (exports are audited) |
| AICTE officers: oversight, cases needing attention, fewer manual follow-ups | Analytics panels exist | Sprint 5 pending-task view, Sprint 7 reports |
| Institutions: missing info, compliance issues, next actions | Findings and alerts | Sprint 5 next-action card and document validity |
| Approval teams: progress, stages, pending tasks | Partial | Sprints 2, 3, 5 |
| Students, parents, public stakeholders: confidence | Missing | Sprint 6 public verification portal |

## Hard constraints (copied from CLAUDE.md; a violation fails the iteration)

1. AI extracts, deterministic rules decide, humans approve. No code path may set an application to approved or
   rejected except a reviewer decision through the workflow (`finalize` via `decide`). EVC recommendations,
   committee advances, routing and notifications never decide anything.
2. Missing or unreadable evidence is `unable_to_determine` or `needs_review`, never `pass`.
3. Rules and routing config are versioned: add a new version, never edit an existing one. Never invent APH clause
   numbers or norms. Anything that looks like an AICTE norm (thresholds, which types need an EVC) is marked
   provisional with a `norm_note` saying it is illustrative and unverified, exactly like the draft rules.
4. Every state change calls `record_event()` in the caller's transaction. Findings keep `evidence_fact_ids` and
   `source_chunk_ids`.
5. LangGraph nodes that call `interrupt()` do nothing else.
6. Synthetic data stays deterministic (seeded RNG, including image noise).
7. Frontend: offline, tokens from `index.css`, primitives from `ui.tsx`, sentence-case copy, stamp violet only
   for decisions, focus and selected evidence.
8. A model change ships with an Alembic migration that has been read (server defaults for non-null columns on
   existing tables). `alembic check`, `ruff check` and `ruff format --check` (line length 100), and
   `npm run build` must pass. The existing pytest suite and `python -m app.demo rehearse` must keep passing.
9. No heavy dependencies (no torch, no new services). Prefer stdlib and what is already installed.
10. Work on the current branch `feat/gan-harness-build`. Run backend commands in the container; restart
    `worker` and `beat` after backend changes.

## Roles and permissions (introduced in Sprint 2, referenced throughout)

| Capability | Institution | Reviewer | Committee officer (new) | Admin |
|---|---|---|---|---|
| Create, upload, submit, respond to clarification | own institution only | no | no | no |
| See application | own, any status | non-draft | only cases in a committee stage, or assigned to them, or they previously handled | all |
| Review findings, request clarification | no | yes | no (read-only findings) | yes |
| Record EVC / committee milestones | no | yes (to unblock) | yes | yes |
| Advance from a committee stage | no | yes | yes, only from their stage and only when milestones are complete | yes |
| Advance from scrutiny, approve or reject | no | yes | **never** | yes |
| Assign or reassign a case | no | yes | no | yes |
| Claim an unassigned case in their queue | no | yes | yes | yes |
| Override the derived route (reason required) | no | no | no | yes |
| Handbook, rules, verify norms | no | read | no | yes |
| Reports and exports | no | yes | their own stages only | yes |

Deny by default: existing endpoints use `require_roles(REVIEWER, ADMIN)`, so the new role is excluded until
explicitly allowed. Invisible cases are 404.

New demo accounts (seed, idempotent, password wasp1234): `committee@wasp.dev` ("EVC officer", role
`committee_officer`) and `reviewer2@wasp.dev` ("AICTE reviewer, second", role `reviewer`) so assignment has
someone to assign to.

## Sprint plan

Each sprint is one generator iteration. Priority tags: MUST = needed for the deck's flow to work end to end,
SHOULD = deck promise, COULD = only if iterations remain. Each sprint lists the API, the UI and the tests
that define "done". Tests go in `backend/tests/` and run eagerly like the existing ones. Every sprint must
also leave `python -m app.demo rehearse --times 1` passing.

### Sprint 1 (MUST): Intake and route derivation by configurable rules

Deck steps 1 and 2; "configurable rules".

Backend
- New `backend/app/routing.py` plus `backend/app/rules/routing.yaml` (or `backend/app/routing.yaml`; pick one and
  document it). Each entry has `code`, `version`, `status` (draft or active), `applies_to` (application type, optional
  conditions on `declared` values such as `sanctioned_intake >= N`, optional `states` list), `route`
  (a `WorkflowRoute`), `reason` text, and `norm_note` stating the mapping is illustrative and not yet verified
  against the handbook. Selection: the highest-priority matching active entry, with the latest version of its
  code winning; no match falls back to `scrutiny_only` with reason "No routing rule matched". Never edit a
  published version; add `version: 2`.
- Broaden `checklists.py` with two or three more illustrative application types that reuse existing
  `DocumentType`s (for example an increase in intake and a new programme), each labelled illustrative in the file
  header comment. `extension_of_approval` must still route to `scrutiny_only` for the demo's declared values so the
  existing story is unchanged (choose any conditional threshold so the demo application stays below it, and
  assert that in a test).
- Migration: `applications.routing` JSONB nullable: `{rule_code, version, reason, derived_at, overridden_by,
  override_reason, provisional}`. Existing rows stay null and display as "Route chosen by applicant (before
  automatic routing)".
- `ApplicationCreate` no longer accepts the applicant's `workflow_route`; a supplied value is ignored (and a
  test proves it). Route is derived at creation, stored with the rule code, version and reason, and recorded via
  `record_event("route_assigned", ...)`.
- `POST /api/routing/preview` (any authenticated user): body `{application_type, academic_year?, declared}` ->
  `{route, stages: [status...], rule_code, version, reason, provisional}`. `GET /api/routing/rules` (staff): the
  table of rules with versions.
- `POST /api/applications/{id}/route` (admin only): `{route, reason}` (reason at least 5 chars). Allowed only
  while the application has not left scrutiny; 409 if the current status is not on the new route's ladder.
  Audited as `route_overridden` with previous and new route.
- `ApplicationSummary` and `ApplicationDetail` expose `routing`.

Frontend
- `NewApplication.tsx`: remove the route select. Add a side panel "Where this will go" that calls
  `/routing/preview` as type and declared values change, showing the stage list in plain words, the reason, and a
  "provisional routing" badge with the `norm_note` on expand.
- `ApplicationDetail` header shows the route with its reason; admin sees "Change route" (reason required).
- `ROUTE_LABELS` and stage labels are reused; no new colours.

Tests: routing selection (each type, threshold boundary, state-scoped rule, no-match fallback, latest version
wins), applicant `workflow_route` ignored, preview matches the route stored on create, admin override audited and
blocked past scrutiny, reviewer and institution get 403 on override, existing workflow tests untouched.

Definition of done: an institution cannot choose the route; the form shows the derived route live; the demo
story still passes; `routing` appears in the audit trail.

### Sprint 2 (MUST): Role-specific queues, committee officer, assignment

Deck step 3; RBAC.

Backend
- `UserRole.COMMITTEE_OFFICER = "committee_officer"`. Seed `committee@wasp.dev` and `reviewer2@wasp.dev`.
- Stage ownership config (same file as routing, or a small `queues.py` constant): `needs_review` and
  `ready_for_decision` -> reviewer; `evc_review` and `sac_shc_review` -> committee_officer;
  `clarification_requested` -> institution; `draft` -> institution; `submitted` and `processing` -> system;
  decided -> none. One function `owner_of(application) -> Owner` is the single source of truth; reuse it in the
  queues API, the UI and notifications.
- Migration: `applications.assigned_to_id` nullable FK to users, indexed. Assignment is cleared when the case
  moves to a stage owned by a different role (inside `transition_stage` and `evaluate_rules`, with a
  `record_event("assignment_cleared")`).
- Endpoints:
  - `GET /api/queues` (reviewer, committee officer, admin; institution gets its own variant): returns groups
    `assigned_to_me`, `unassigned` (in the caller's role queue), `with_others`, `with_institution`, each with
    application summaries, `owner`, `due_at` (SLA or clarification deadline), `waiting_since`. Committee officers
    only ever see committee stages.
  - `POST /api/applications/{id}/assign` (reviewer, admin): `{user_id, note?}`; assignee must be active and
    hold the role that owns the current stage, else 422. `POST /api/applications/{id}/claim` (the owner role):
    claims an unassigned case; 409 if already assigned. `POST /api/applications/{id}/unassign`.
    All audited (`case_assigned`, `case_claimed`, `case_unassigned`).
  - `GET /api/users?role=` (staff) for pickers: id, full name, role only.
- `load_application()`: committee officers see an application only if it is in a committee stage, assigned
  to them, or they have a prior `stage_advanced` / milestone event on it; everything else is 404. `list_applications`,
  `analytics`, and `alerts.visible()` apply the same rule. Reviewers still never see drafts.
- `POST /applications/{id}/stage` may be called by a committee officer only for committee stages (see Sprint 3
  gate) and never from `needs_review`. Findings review, clarification and decision endpoints stay reviewer/admin.
- Extend `ApplicationSummary` with `owner` (`{role, user_id, name}`), `assigned_to`.

Frontend
- Layout role label for the new role ("Committee officer"). Nav for committee officers: Overview, My queue,
  Alerts, Notifications (when Sprint 4 lands). Staff "Review queue" becomes "Work queue" with `QueueTabs`:
  Assigned to me, Unassigned, With others, With institution. Rows show reference, institution, route, current stage,
  `OwnerBadge`, waiting time, and a `DueChip`. Row actions: Claim; reviewer/admin also Assign (a small popover
  with a user select and optional note).
- `ApplicationDetail` side panel shows who holds the case and Claim / Assign controls.
- Institution view of the same page: "With you" and "With AICTE" grouping, with the owner role named (not the person).

Tests: matrix test over role x endpoint x status (committee officer cannot review, decide, advance from scrutiny,
see out-of-stage cases; institution isolation across two institutions; reviewer cannot see drafts), assign rules
(wrong-role assignee 422, claim race returns 409), assignment cleared on stage change, queues content per role,
audit events written.

Definition of done: logging in as reviewer, committee officer and institution gives three different queues from
the same data; permissions enforced server-side, not just hidden.

### Sprint 3 (MUST): EVC milestones and the committee workbench

Deck steps 4, 5, 7, 9.

Backend
- Stage templates declared in config (same yaml as routes): `evc_review` -> `visit_scheduled`,
  `visit_completed`, `report_uploaded`, `recommendation`; `sac_shc_review` -> `hearing_scheduled`, `hearing_held`,
  `recommendation`. Adding a stage template must need no code change in the API.
- Migration: `case_milestones` table: `id`, `application_id` (indexed), `stage`, `kind`, `status`
  (`pending | done | voided`), `round`, `due_at`, `completed_at`, `completed_by`, `data` JSONB, timestamps.
  Create the set when a case enters a stage, via one helper `ensure_stage_milestones(db, application)` called
  from `evaluate_rules` (auto-advance into EVC) and `transition_stage`, with `record_event("milestones_opened")`.
  Reverting out of a stage voids its open milestones (`milestone_voided` event); re-entering opens a new round.
- Due dates from settings with defaults: `WASP_EVC_SCHEDULE_DAYS=10` (visit to be scheduled after entering),
  `WASP_EVC_REPORT_DAYS=7` (report after visit). Document them in README's configuration table.
- Endpoints (reviewer, committee officer for their stages, admin; case must be waiting for a human):
  - `GET /api/applications/{id}/milestones`.
  - `POST /api/applications/{id}/milestones/{kind}`: body depends on kind. `visit_scheduled`: `visit_date`,
    `panel` (list of names, at least one), `notes?`; rescheduling before the visit is allowed and audited with the
    previous date. `visit_completed`: `visited_on` (not in the future), `notes?`; requires the schedule.
    `report_uploaded`: multipart PDF; requires the visit; stored as a `Document` of new type `evc_report`
    (add to `DocumentType`; no migration needed) that does NOT enter the institution checklist, does NOT trigger
    re-evaluation, and is NOT readable by the institution (404 on `/documents/{id}` and `/content` for that
    role). `recommendation`: `value` in `supports | supports_with_conditions | does_not_support` and `rationale`
    (at least 20 chars); requires the report. Order is enforced (409 otherwise). Every completion is audited with the
    actor.
  - `POST /applications/{id}/stage` advance from `evc_review` / `sac_shc_review` returns 409 listing the
    missing milestones. Revert needs a reason and notifies the previous owner (Sprint 4).
- The recommendation is advisory input. `does_not_support` does not reject, block, or alter findings; the final
  decision remains a reviewer's `decide`. A test must prove no recommendation value changes `Application.status`
  except via the advance endpoint a human calls.
- Monitoring: add detectors in `obligations.py`: `milestone_due` (audience `committee`, due date from
  the milestone; high severity once overdue, escalates through the existing lifecycle) and `evc_visit_upcoming`
  (audience `institution`, low severity, due = visit date, shows from schedule until `visit_completed`, resolves
  automatically). Add `committee` as an alert audience: `alerts.visible()` gives it to committee officers
  and staff. Re-use dedup keys of the form `milestone:{app}:{stage}:{kind}:{round}`.
- Institution-visible milestone data: visit date, panel size, and done/pending only. Never the recommendation,
  rationale or report.

Frontend
- `ApplicationDetail`: a "Committee stage" panel for cases in `evc_review` / `sac_shc_review` (and read-only history
  for later): milestone list with state, due chip, actor, and an inline form for the next available milestone
  (date pickers, panel input, file picker, radio for recommendation). The advance button is disabled with a plain
  reason when milestones are incomplete. Reviewer and decision panel show the recommendation as "EVC recommendation
  (advisory)" next to the findings, never styled as a decision.
- Institution view: a "Visit" notice with the date once scheduled.
- Committee officer sees a read-only findings panel (no review controls).

Tests: milestone ordering and validation, template-driven creation for both stages, voiding on revert and fresh round
on re-entry, advance gated until complete, institution cannot read report or recommendation, report document not
counted by `DOC-REQ-001` and does not retrigger evaluation, overdue milestone raises a committee alert that
escalates under a simulated scan, upcoming-visit alert resolves on completion, committee officer cannot approve.

Definition of done: a case on the scrutiny_evc route walks scrutiny -> EVC milestones -> ready for decision, a
reviewer approves, and the audit trail tells the whole story.

### Sprint 4 (MUST): Notifications: outbox, retries, de-duplication, notification centre

Deck steps 6 and "missed notifications".

Backend
- Migration: `notifications` (id, recipient_user_id, institution_id nullable, application_id nullable, alert_id
  nullable, kind, title, body, link, `dedupe_key` unique, created_at, read_at) and `notification_deliveries`
  (id, notification_id, channel, status `pending | sent | failed | dead`, attempts, next_attempt_at, last_error,
  sent_at). A `notifications` row is the in-app message and is visible immediately. A delivery row per extra channel
  is the outbox.
- `app/notifications/` module: `notify(db, kind, recipients, ..., dedupe_key)` writes in the caller's transaction
  (inserting a duplicate `dedupe_key` is a no-op, never an error); `resolve_recipients(application, audience)`
  (institution users; assignee else role pool; admins for escalations); a `Channel` protocol with `DevMailbox` (default;
  records the email body in the delivery row so it can be shown to admins offline) and `Smtp` (stdlib `smtplib`,
  enabled only when `WASP_SMTP_HOST` is set); `deliver_pending(db, now)` with exponential backoff
  (`WASP_NOTIFY_BACKOFF_SECONDS` base, capped), `WASP_NOTIFY_MAX_ATTEMPTS` (default 5) then `dead`, each outcome audited
  via `record_event`.
- Producers (each uses a deterministic `dedupe_key`): alert raised, overdue, escalated, reopened (hook in `scan.py` next
  to its `_event` calls); clarification requested; resubmitted; case entered a stage (to that queue); case assigned;
  milestone completed (to the case holder); revert (to previous owner); decision made (to the institution);
  acknowledgement on submit. Repeated scans must not create repeat notifications.
- Celery: task `app.notifications.deliver_pending`, queue `monitoring`, run by beat every `WASP_NOTIFY_INTERVAL_SECONDS`
  (default 60) and enqueued right after commits that create deliveries. Add the module to `worker.include`. Delivery must
  be safe to run twice concurrently (use `FOR UPDATE SKIP LOCKED`).
- Endpoints: `GET /api/notifications?unread=` (mine), `GET /api/notifications/unread-count`,
  `POST /api/notifications/{id}/read`, `POST /api/notifications/read-all`; admin: `GET /api/notifications/outbox`
  (counts by status, recent failed or dead with error) and `POST /api/notifications/deliveries/{id}/retry`.
  Users only ever see their own notifications (404 otherwise).
- Preflight (`app/demo/ops.py`) reports outbox backlog and dead count.

Frontend
- Notification bell item in the nav rail with unread badge, and a `/notifications` page: ruled list, unread marker
  (ink dot, not stamp violet), title, plain-language body, relative time, link to the case, "Mark all as read".
  Empty state: "Nothing needs your attention."
- Admin-only "Delivery" tab on that page: counts by status, failed and dead rows with the error and a Retry button;
  dev-mailbox preview of the last emails.
- The existing alert nav badge stays; the bell is separate (alerts are obligations, notifications are messages).

Tests: dedupe (same key twice gives one row), repeated scan creates no new notification, recipient resolution per
audience, retry/backoff/dead lifecycle with a failing channel, concurrent delivery safety (two calls, one send),
user isolation, read and read-all, producers fire for clarification, stage entry, assignment and decision.

Definition of done: raising an expiry alert produces an in-app notification for the institution and a dev-mailbox
delivery; breaking the channel shows retries then a dead row in the admin Delivery tab; retry succeeds after the
channel is fixed.

### Sprint 5 (MUST): Case journey, next action, pending tasks, document validity

Deck steps 4, 5, 7 and the "dashboard for pending tasks".

Backend
- `GET /api/applications/{id}/next-action` (any role who can see the case): `{owner, action, detail, due_at, kind,
  blocking: [...]}` computed server-side from status, workflow waiting state, open findings, milestones and
  clarification (examples: institution in clarification: "Respond to AICTE's clarification by 12 Jan"; reviewer with
  unreviewed findings: "Review 3 open findings"; committee officer at evc_review: "Schedule the visit").
- `GET /api/applications/{id}/journey`: stages along the route with state (`done | current | upcoming`), entered_at,
  and milestone sub-steps. Built from `workflow_events` and milestones, not stored twice.
- `GET /api/pending-tasks` (role-aware): the caller's actionable items grouped `overdue`, `due_this_week`, `later`,
  `waiting_on_others`; each item has application, action text, owner, due_at, link. Institutions get their own
  institution's items.
- `GET /api/applications/{id}/document-validity`: every current document with an extracted `valid_until`: status
  `valid | expiring | expired | unreadable`, days remaining, document id, fact id (so the UI can open the evidence
  viewer on the date). Unreadable or low-confidence dates are `unreadable`, never `valid`.

Frontend
- `CaseJourney` on `ApplicationDetail` for all roles: stages, EVC milestones as sub-steps, dates, current owner.
- "Next action" card at the top of the side panel, replacing the ad-hoc `NEXT_STEP` strings (keep the exported
  map only if something else still imports it).
- Dashboard rewrite for the pending-task idea: staff overview shows Overdue, Due this week, Waiting on others,
  beside the existing analytics; the institution overview shows "What you need to do" with due chips and "Coming up".
  Existing analytics panels stay.
- "Document validity" panel on the case file, rows link to `/documents/:id?fact=` (evidence viewer).
- Mobile (below 1024px): journey collapses to a vertical list; tables become stacked rows.

Tests: next-action for each status and role, journey from a full demo run (including a clarification round and an EVC
route), pending-task grouping with simulated dates, validity classification including unreadable dates and a renewed
certificate, role visibility (404s).

Definition of done: opening any case answers "where is it, who holds it, what must happen next and by when" in one
glance, for each of the three roles.

### Sprint 6 (SHOULD): Public verification portal for students, parents and the public

Deck "students/parents/public stakeholders get confidence".

Backend (`app/api/public.py`, no authentication, mounted at `/api/public`)
- `GET /api/public/institutions?q=&state=&academic_year=` and `GET /api/public/institutions/{aicte_id}`: only
  institutions with at least one `approved` application. Returned fields: name, AICTE id, city, state, and per approved
  application: application type label, programme, academic year, approval date. NEVER: findings, documents, alerts,
  declared faculty or intake figures, contact email, users, rejected or pending cases, reviewer names, internal ids.
  Use an explicit response model (allow-list), not a serialised ORM object.
- `GET /api/public/track?reference=&aicte_id=`: applicant tracking by case reference and the institution's AICTE id.
  Returns a coarse stage only (Received, Under scrutiny, With the committee, Awaiting decision, Decided) and last-updated
  date. Any mismatch returns the same 404 as unknown, so references cannot be enumerated.
- `GET /api/public/stats`: counts of approved institutions by state. Cacheable.
- Rate limit per IP (Redis fixed window, 60 per minute, injectable store, fails open if Redis is down), 429 on excess.
  Pagination (`limit` max 50). Responses carry a `disclaimer` string: "Demonstration data from WASP. This is not an official
  AICTE record."

Frontend
- Public routes `/verify` and `/verify/:aicteId` outside `RequireAuth` and without the staff rail (a slim header with the
  WASP seal and a "Staff sign in" link). Search box, state filter, results as ruled rows, detail page, "Track an application"
  form. Plain language, large type, the disclaimer always visible, works with no JS errors when logged out.
- Link "Check an institution's approval status" on the login page.

Tests: allow-list shape test that fails if a new field is added to the response unintentionally, only approved institutions
appear, a seeded rejected and a pending case never leak (inspect the raw JSON for names, emails, ids), tracking mismatch
equals unknown, rate limit 429, search filters.

Definition of done: a logged-out visitor can find the demo's approved institution, and the response body contains nothing
beyond the allow-list.

### Sprint 7 (MUST for docs and demo, SHOULD for reports): Reporting, demo integration, hardening

Backend
- `GET /api/reports/applications.csv`, `/reports/alerts.csv`, `/reports/audit.csv?application_id=`: staff only
  (committee officers see only cases they can see). Filters: status, route, state, date range. Streamed, UTF-8 with BOM,
  fixed column order, cells beginning with `=`, `+`, `-`, `@` are prefixed with a single quote (CSV injection). Each export
  writes `record_event("report_exported", filters, rows)`.
- `GET /api/reports/summary`: average days per stage, count by route, overdue milestones, SLA breaches, notification failures.
  Computed from `workflow_events`. Feeds the Reports page.
- Region support: optional `users.region` (migration); `?state=` filter on queues, analytics, reports; a user's region is a
  default filter, not a visibility restriction. Document in README as the configuration hook for other AICTE regional offices.

Frontend
- `/reports` page (staff): filters, download buttons, summary table, link from the nav. Admin-only audit log view with
  filters (actor, application, event type, date) paged.

Demo and docs (MUST)
- Extend `app/demo/scenario.py` with a second story run by `rehearse` after the main one: a `scrutiny_evc`
  application (applicant cannot pick the route; assert the derived route) through assignment, claim by the committee officer,
  all four milestones, advance, approval, notifications delivered, and the public lookup finding the institution. The
  original six stages must stay as they are. `rehearse --times 3` must pass; the second story adds under 15 s.
- Update `docs/DEMO.md` with the committee story (a short second run sheet), `README.md` (module reference, API reference,
  configuration table, roles table, remove the resolved "Single decision role" and "In-app alerts only" limitations and
  restate what remains: no real email provider, no APH loaded), and a "How to add a new process" section (application type,
  checklist, routing entry, stage template, detector).

Tests: CSV content and injection escaping, filter correctness, audit export is itself audited, region filter, committee
officer export scope, demo scenario test in `tests/test_demo.py`.

Definition of done: all checklist commands in the rubric pass from a clean `docker compose up --build`, and the docs match
the app.

### Could-haves (only if iterations remain after Sprint 7)

1. Admin "People" page and `POST/PATCH /api/admin/users` to create committee officers and reviewers and deactivate accounts.
2. Admin verification flow for routing entries (mirror the rule verification UI).
3. Keyboard shortcuts in the work queue (j/k, c to claim) with a visible help dialog.
4. Per-user notification preferences (mute email, keep in-app).
5. Printable case summary (print stylesheet, no PDF dependency).

## Technical stack (unchanged, no new services)

- Frontend: React 19, TypeScript, Vite, Tailwind 4, TanStack Query, lucide-react, React Router. New API modules go in
  `frontend/src/` next to `applications.ts` (for example `queues.ts`, `notifications.ts`, `public.ts`), typed.
- Backend: FastAPI, SQLAlchemy 2, Alembic, Celery with Redis and beat, LangGraph with Postgres checkpointer. YAML via the
  existing loader.
- New backend dependencies: none expected. If one is unavoidable, follow CLAUDE.md (`uv add`, rebuild image).

## Non-goals

- Real email or SMS providers, push notifications, WhatsApp. (SMTP is optional wiring; the dev mailbox is the demo.)
- Loading the official APH, inventing clause numbers, or marking any norm verified without an admin.
- Integration with the real AICTE portal, SSO, Aadhaar or DigiLocker.
- Multi-language UI, mobile apps, payments and fees, document e-signatures.
- Changing the rules engine, extraction pipeline, evidence viewer or the incremental re-validation design.
- Letting any recommendation, routing rule, committee action or notification decide an application.
- Load testing at national scale, Kubernetes, Kafka.
- Public exposure of any non-approved case data.

## Evaluation criteria (summary; the full rubric is `gan-harness/eval-rubric.md`)

### Functionality (weight 0.4)
The deck's nine-step flow works in the running app for three roles, end to end, including the second committee story.
Critical flows: submit -> derived route -> queue -> assignment -> EVC milestones -> notification -> advance -> approval;
overdue milestone -> alert -> notification -> retry; logged-out public lookup.

### Craft (weight 0.25)
Migrations reviewed, tests meaningful, ruff and build clean, audit events for every state change, constraints from CLAUDE.md
honoured, no regressions in the existing suite or `rehearse`.

### Design Quality (weight 0.2)
New screens are indistinguishable in style from existing ones, use tokens and `ui.tsx`, handle empty, loading, error and
narrow-screen states, and keep stamp violet for decisions only.

### Originality (weight 0.15)
Features fit this regulator's problem (EVC visits, queue ownership, provisional routing, advisory recommendations, evidence
links) rather than generic ticketing widgets; the "provisional, verified by a human" ethos is carried into routing.

## Edge cases the generator must handle

- Application created before Sprint 1 has no `routing`; the UI and API must not crash.
- A case reverted from EVC to scrutiny with open milestones; a case whose route is overridden while in scrutiny.
- Assignee deactivated or role changed: case shows "Unassigned" and returns to the pool.
- Two users claim at once; two workers deliver the same notification; scan re-run at the same instant.
- Notification recipient set is empty (no committee officers yet): record a `notification_skipped` audit event and surface it
  to admins, do not raise.
- Missing or unreadable `valid_until`: shown as unreadable, never valid.
- A report PDF upload that is not a PDF or exceeds 25 MB reuses the existing upload validation (415, 413).
- Public endpoint with a huge `limit`, SQL wildcard characters in `q`, unicode in names.
