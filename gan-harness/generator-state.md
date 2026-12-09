# Generator State: Iteration 002

## What Was Built

Sprints 1 and 2 as in iteration 001 (routing by rule, queues, committee officer role, assignment), plus:

### Sprint 3 (EVC milestones): done
- `backend/app/stages.yaml` + `backend/app/milestones.py`: versioned, provisional stage templates
  (`evc_review`, `sac_shc_review`); inputs `schedule`, `occurred`, `report`, `recommendation`; deadlines
  from settings (`WASP_EVC_SCHEDULE_DAYS`, `WASP_EVC_REPORT_DAYS`, `WASP_MILESTONE_NOTICE_DAYS`).
  `ensure_stage_milestones()` is called from `evaluate_rules`, `request_clarification`, `finalize` and
  `transition_stage` (non-interrupt nodes), after the main audit event. Entering a stage opens a new round,
  leaving voids open milestones (`milestone_voided`), a case already in a stage with no rows is healed.
- Migration `20261209_8bed7b9ce1de_case_milestones.py`: new table, named FKs and unique constraint,
  server defaults; up/down/up and `alembic check` clean.
- `api/milestones.py`: `GET /applications/{id}/milestones`, `POST .../milestones/{kind}` (JSON, or multipart
  PDF for `report_uploaded`; 415/413 reuse the upload rules). Order enforced (409), reschedule until the visit
  is done, report replaceable until the recommendation, validation 422.
- Advance gate: `POST /stage` returns 409 listing missing milestones; the workflow node refuses too
  (`stage_advance_blocked`). `WorkflowOut.missing_milestones` for the UI. No rows counts as everything missing.
- `evc_report` document type: not on any checklist, excluded from rule evaluation, document snapshots and
  counts, `processing_status=done` on creation, 404 for institutions on detail/content/pages, reprocess 409.
- Recommendation is advisory: no code path changes status; a test runs all three values and a static test
  checks only `workflow/graph.py` assigns APPROVED/REJECTED.
- Institutions get done/pending, visit date and panel size only. Milestone events are internal (hidden
  from the institution timeline).
- Detectors `milestone_due` (audience `committee`, medium then high when overdue, escalates) and
  `evc_visit_upcoming` (institution, low; stops when the visit is recorded or the day has passed; message has no names).
- Frontend: `MilestonePanel` (committee stage panel with inline forms, reschedule, history), `VisitNotice` for
  institutions, `RecommendationNote` "EVC recommendation (advisory)" in the decision panel, advance disabled with
  reason, `milestones.ts`.

### Fixes from feedback-001
- Assignment is ownership: `require_case_actor` (409 naming the holder) on review, clarification, decision,
  stage, evaluate and milestone recording. Unassigned cases: any role the endpoint allows. Admin always.
  UI disables controls and explains.
- `assigned_to` on `ApplicationSummary` (staff only). Committee analytics and dashboard tiles scoped to their queue.
- Queue is stacked cards below 1024px, wider application column; 404 states (case, document, unknown route);
  react-query no longer retries 4xx.
- Copy: application type labels sentence case, audit trail uses status labels ("EVC stage"), clearer
  assignment-cleared text, "For reviewers" pill no longer uses stamp violet.
- Repeating an identical finding review returns 200 and writes no event.

## Known Issues / Not Done
- Sprint 4 (notifications) not started; Sprints 5 to 7 not started. Committee alerts exist but nothing is delivered.
- `preflight` not extended; `rehearse` has no committee story yet (Sprint 7).
- The visit-upcoming alert stops after the visit day even if completion wasn't recorded (deliberate).
- Gen-time screenshots in `gan-harness/screenshots/iter-002-*.png` (queue 375/768/1280, case pages, 404).

## Demo logins (password `wasp1234`)
institution@wasp.dev, reviewer@wasp.dev, reviewer2@wasp.dev, committee@wasp.dev, admin@wasp.dev
The dev stack holds one case at the EVC stage with the visit scheduled (see docs/DEMO.md committee story).

## Dev Server
- URL: http://127.0.0.1:5173 (API http://localhost:8000/api)
- Status: running (docker compose)
