# Generator State: Iteration 001

## What Was Built

### Sprint 1 (route by rule): done
- `backend/app/routing.py` and `backend/app/routing.yaml`: versioned, provisional routing entries
  (`code`, `version`, `status`, `priority`, `applies_to` with `when` conditions and `states`, `route`,
  `reason`, `norm_note`). Selection is the latest active version per code, then highest priority; no
  match gives `scrutiny_only` with reason "No routing rule matched". The file validates itself on load
  (norm_note required, unique code and version). `ROUTE_STAGES` moved here from `workflow/graph.py`.
- Application types added (illustrative, labelled in the file header): `increase_in_intake`,
  `new_programme`. `DOC-REQ-001` has a new version 2 that covers them (v1 untouched).
- Migration `20261209_8d5e567dfdbf_application_routing_record.py`: `applications.routing` JSONB, nullable.
- `ApplicationCreate` no longer has `workflow_route` (ignored if sent). Route is derived on create,
  stored with rule code, version and reason, and audited as `route_assigned`.
- `POST /api/routing/preview` (any user), `GET /api/routing/rules` (reviewer, admin),
  `POST /api/applications/{id}/route` (admin only, reason of 5+ characters, only while the case is in
  scrutiny, 409 otherwise or if unchanged; audited as `route_overridden` with previous and new route).
- Frontend: route select removed from `NewApplication.tsx`; "Where this will go" panel
  (`components/RoutePanel.tsx`) with stages, reason, rule, and a "Provisional routing" disclosure showing
  the `norm_note`. Case file side panel "Approval route" with reason, provisional note, stage list, and
  an admin "Change route" form. Pre-routing applications read "Route chosen by applicant (before
  automatic routing)".

### Sprint 2 (queues and assignment): done
- `UserRole.COMMITTEE_OFFICER`; seed adds `committee@wasp.dev` ("EVC officer") and
  `reviewer2@wasp.dev` ("AICTE reviewer, second"). Both idempotent. Seeded in the running DB already.
- `backend/app/queues.py`: `STAGE_OWNER`, `owner_of()` (single source of truth; an inactive or
  role-mismatched assignee reads as unassigned), `clear_stale_assignment()` (called from
  `evaluate_rules`, `request_clarification`, `finalize`, `transition_stage`; writes
  `assignment_cleared`; transient system statuses keep the assignment), committee visibility SQL
  clause, waiting-since and due-date helpers.
- Migration `20261209_eec50e46bc68_application_assignee.py`: `applications.assigned_to_id` nullable,
  indexed, FK named explicitly (autogenerate left it unnamed, which would have broken the downgrade; the
  upgrade/downgrade/upgrade cycle was run).
- `GET /api/queues` (staff groups: assigned_to_me, unassigned, with_others, with_institution, decided;
  institution groups: with_you, with_aicte, decided), `POST .../claim` (row-locked; 409 on a second
  claim; the owning role or an admin), `POST .../assign` (reviewer, admin; assignee must be active and
  hold the stage's role or be an admin, else 422), `POST .../unassign`, `GET /api/users?role=`.
  Audited as `case_claimed`, `case_assigned`, `case_unassigned`.
- Committee officer visibility in `load_application`, `list_applications`, analytics and
  `alerts.visible()` (alerts: only audience `committee`, which no detector emits yet, so they see none).
  `POST /stage` allows committee officers only from a committee stage (403 otherwise, 404 if invisible).
  Every reviewer/admin-only endpoint still rejects them (403).
- Institutions never receive the holder's name or id (`owner` has the role only), never see staffing
  events in the audit trail, and get `due_at` only for their own clarification deadline.
- `ApplicationSummary` gained `owner`; `routing` too (Sprint 1).
- Frontend: `OwnerBadge`, `DueChip`, `QueueTabs` in `ui.tsx`; `pages/ApplicationsList.tsx` is now the work
  queue ("Work queue" for staff, "My queue" for committee officers, "Applications" for institutions);
  `components/CaseHolder.tsx` (Claim, Assign with a user select and optional note, Release) on queue rows
  and in the case file's "Who has this case" panel; nav and role label for the new role; committee
  officers get a "Committee stage" panel with only advance and revert, and read-only findings; dashboard
  "Needs your action" lists the caller's own queue; audit labels for the new events.

## What Changed This Iteration
- Everything above is new. The one existing test that picked a route at creation
  (`test_evc_sac_shc_route_revert_analytics_and_ai_brief`) now uses the admin override, since an
  applicant can no longer choose.
- Bug found by the new concurrency test and fixed: under `FOR UPDATE` an eagerly joined `assigned_to`
  can be stale after waiting on another transaction, so two simultaneous claims both succeeded. The lock
  is now on the id alone followed by `db.refresh()`.

## Tests
- Gates at the end of this iteration: pytest 122 passed, ruff clean, alembic check clean, npm run build ok,
  rehearse --times 1 passed (6/6 planted issues caught).
- New: `tests/test_routing.py` (selection, thresholds, state scope, fallback, latest version, priority,
  file validation, applicant route ignored, preview equals stored route, override audited and gated,
  403 for reviewer and institution, pre-routing null), `tests/test_queues.py` (ownership for every
  status, committee officer matrix, institution isolation, queues per role, claim race with threads,
  assign rules, unassign, assignment clearing, stale assignee, staff picker, alert scoping).

## Known Issues and Not Done
- Sprints 3 to 7 are not started: no EVC milestones, so a committee officer (and a reviewer) can advance
  from EVC or SAC/SHC without recorded milestones. This is the spec's Sprint 3 gate; nothing is gated yet.
- No notifications yet (Sprint 4), so assignment and routing events are audit-only.
- Committee officers see no alerts until Sprint 3 adds the `committee` audience detectors.
- The queue table scrolls horizontally on narrow screens rather than stacking (Sprint 5 covers mobile).
- Browser rendering was not checked with Playwright by the generator; the TypeScript build passes.
- Routing entries cannot be verified through any flow; they are always provisional (a could-have).
- Admin cannot create users (could-have).

## Demo logins (password `wasp1234`)
institution@wasp.dev, reviewer@wasp.dev, reviewer2@wasp.dev, committee@wasp.dev, admin@wasp.dev

To see a committee-stage case: as admin, create an application as the institution, change its route to
"Scrutiny and EVC" on the case file, submit, review and advance as reviewer, then sign in as
committee@wasp.dev. Or create an "Increase in Intake" application, which routes to EVC by rule.

## Dev Server
- URL: http://localhost:5173 (API http://localhost:8000/api, docs http://localhost:8000/docs)
- Status: running (docker compose)
- Command: docker compose up
