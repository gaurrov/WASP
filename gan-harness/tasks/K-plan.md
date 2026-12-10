# Task K plan (ECC planner + architect): competent authority, appeals and a closed state

The plan reuses `ready_for_decision` and the existing `human_review` interrupt, with role gates in the API. It adds a `recommend` node and an appeal tail after rejection. The hearing is a date stored in `application.appeal`, not a separate state.

## Current graph (`backend/app/workflow/graph.py`)
- **Nodes.**
  - `wait_for_extraction` (interrupt `extraction`, ~69-87)
  - `evaluate` (~90)
  - `human_review` (interrupt `reviewer`, ~143)
  - `request_clarification` (~148)
  - `await_institution` (interrupt `institution`, ~184)
  - `finalize` (~189), which goes to END
  - `transition_stage` (~220)
- **`after_review` router (~276-295).** It handles `decide`, `request_clarification`, `advance_stage`/`revert_stage`, `reevaluate`/`documents_changed`, and loops on anything else.
- **Resume payloads (`api/workflow.py`).**
  - `decide` {decision, reason, actor_id} (~308)
  - stage {type, reason, actor_id} (~269)
  - clarification (~203)
- **`ReviewDecision`.** A per-finding confirm/override record. It stays as it is.
- **Statuses.** Stored as VARCHAR(32) with no check constraint, so adding enum values needs no migration.

## Decisions
- **New statuses.** Add only `appeal_filed` (owner: authority) and `closed` (no owner).
- **Reviewer recommendation.** Approve or reject, only from `needs_review`.
  - Approve only on the `scrutiny_only` route, with the review gates moved from `decide`.
  - Reject on any route.
- **Committee routes.** The existing `recommendation` milestone is the recommendation. It is copied into `application.recommendation` on advance into `ready_for_decision`.
  - `supports*` → approve.
  - `does_not_support` → reject.
- **Clean scrutiny-only cases** now stop at `needs_review`, so a person always recommends. Today they jump to `ready_for_decision` at `graph.py` ~118-120.
- **Final and appeal decisions** are for `competent_authority` only. Admins are excluded, which keeps the powers separate. Admins can still assign.
- **Out of scope.** Closing approved cases, an appeal story in the demo script, a hearing-date notification, and auto-closing rejections whose appeal window has passed.

## Step 1: role, model, migration and config
- **`models/enums.py`.** Add `COMPETENT_AUTHORITY = "competent_authority"`, `APPEAL_FILED` and `CLOSED`.
- **`models/application.py`.** Add two nullable JSONB columns:
  - `recommendation`: {recommendation, reason, by, at, source}
  - `appeal`: {grounds, filed_by, filed_at, hearing_on, outcome, reason, decided_by, decided_at}
- **Migration.** Autogenerate "recommendation and appeal". It should contain only the two add_columns, with no backfill. Read it before applying.
- **`config.py`.** `appeal_window_days: int = 30  # provisional, not an APH norm`.
- **Accounts.**
  - `seed.py`: add `("authority@wasp.dev", "Competent authority", UserRole.COMPETENT_AUTHORITY, None)`.
  - `demo/client.py`: add `"authority": "authority@wasp.dev"`.

## Step 2: graph (`workflow/graph.py`)
- **`evaluate`.** Use `ladder[1]` only if everything is clean and `ladder[1] != READY_FOR_DECISION`; otherwise `NEEDS_REVIEW`.
- **New `recommend` node** (side effects only), with an edge `recommend → human_review`:
  - set the status to READY_FOR_DECISION and set `application.recommendation`
  - `clear_stale_assignment`
  - `record_event("recommendation_made", from/to, recommendation, reason)`
  - `ensure_stage_milestones`
  - `producers.stage_entered` (tells the authority pool)
- **`transition_stage`.**
  - On advance into READY_FOR_DECISION, set `application.recommendation` from the DONE `recommendation` milestone of the previous stage (data {value, rationale}).
  - On revert out of it, set it to None.
- **`finalize`.**
  - Add `recommendation` and `agrees_with_recommendation` to the `application_decided` event.
  - On reject, store `decision["appeal_until"] = decided_at + appeal_window_days`. Legacy rejections without this key cannot be appealed.
- **`after_finalize`.** Approve → END; reject → `await_appeal`.
- **New interrupt-only nodes.**
  - `await_appeal` ({"waiting_for": "appeal"})
  - `await_appeal_decision` ({"waiting_for": "appeal_decision"})
- **Their routers.**
  - `appeal_filed` → `file_appeal`; anything else loops.
  - `decide_appeal` → `decide_appeal`; anything else loops.
  - The loop includes the `documents_changed` events that appeal uploads send. They must not re-run evaluation.
- **`file_appeal` node** (edge to `await_appeal_decision`):
  - REJECTED → APPEAL_FILED; set `appeal`
  - `record_event("appeal_filed")`
  - `stage_entered` (tells the authority)
- **`decide_appeal` node** (then END):
  - Overturn → APPROVED, with a new `decision` {decision: "approve", reason, decided_by, decided_at, on_appeal: true}.
  - Uphold → CLOSED.
  - Then update `appeal`, `record_event("appeal_decided", outcome, reason)`, `clear_stale_assignment`, `producers.appeal_decided`.
- **`after_review`.** Add `case "recommend"`. Update the module docstring diagram.
- **`runner.py`.** Update the `waiting_for` comment.

## Step 3: API (`api/workflow.py` and others)
- **Roles.** `Authority = require_roles(COMPETENT_AUTHORITY)`. Add the authority to `StageActor`.
- **New `POST /applications/{id}/recommendation`** (Staff). Body: {recommendation, reason ≥5}.
  - The status must be NEEDS_REVIEW (409 otherwise).
  - Move the approve gates here from `decide`. Approve only on scrutiny_only.
  - Send {"type": "recommend", ...}.
- **`decide`.**
  - Authority only, and the status must be READY_FOR_DECISION.
  - `DecisionIn.reason` becomes optional (default "").
  - If there is no recommendation or the decision disagrees with it, a reason of at least 5 characters is required (422). If the authority agrees, the reason defaults to the recommendation's reason.
  - Keep the unreviewed and confirmed-deficiency guards for approval.
  - Pass `recommendation` and `agrees_with_recommendation`.
- **`update_stage`.** At READY_FOR_DECISION, only the authority or an admin may act, and the authority may only revert (403 otherwise).
- **`request_clarification`.** 409 at READY_FOR_DECISION or APPEAL_FILED.
- **New `POST /applications/{id}/appeal`** (InstitutionUser; `load_application` already gives 404 for another institution's case). Body: {grounds, 20-4000 characters}.
  - Requires REJECTED, `runner.status(...).waiting_for == "appeal"`, and `now <= decision["appeal_until"]`. Otherwise 409 "The appeal window closed on …".
  - Send {"type": "appeal_filed"}.
- **New `POST /applications/{id}/appeal/hearing`** (Authority). Body: {hearing_on: date}.
  - Requires APPEAL_FILED.
  - Reassign `appeal` with `hearing_on`, `record_event("appeal_hearing_scheduled")`, and commit. This is a data change, not a status change.
- **New `POST /applications/{id}/appeal/decision`** (Authority). Body: {outcome uphold|overturn, reason ≥5}.
  - Requires APPEAL_FILED, `waiting_for == "appeal_decision"`, `require_case_actor`, and `hearing_on` set and on or before today (409 otherwise).
  - Send `decide_appeal`.
- **`WorkflowOut`.**
  - Add `recommendation` (None for institutions) and `appeal`.
  - `_event_out` strips the recommendation keys from `application_decided` for institutions.
- **`api/applications.py`.**
  - Treat the authority like a reviewer, so it never sees drafts (~203, ~454).
  - Add the authority to the analytics roles (~527).
  - Use `DECIDED`, and count CLOSED as rejected (~553/578).
  - `upload_document`: also allow APPEAL_FILED, for new files only (no `replaces_id`).
- **`api/queues.py`.**
  - Add the authority to the staff roles.
  - In `get_queues`, limit the authority to `AUTHORITY_STAGES`.

## Step 4: ownership, journey, public tracking, notifications, SLAs
- **`queues.py`.**
  - `OwnerRole.COMPETENT_AUTHORITY`.
  - `STAGE_OWNER`: READY_FOR_DECISION and APPEAL_FILED → authority; CLOSED → NONE.
  - Add the authority to `STAFF_OWNERS`.
  - Add CLOSED to `DECIDED`.
  - Add `AUTHORITY_STAGES`.
  - Add `recommendation_made` to `INTERNAL_EVENTS`.
- **`journey.py`.**
  - **Staff, READY_FOR_DECISION:** "Decide: the recommendation is …; give reasons if you disagree".
  - **Staff, APPEAL_FILED:** "Schedule the hearing", then "Decide the appeal".
  - **Institution, READY_FOR_DECISION:** keeps its wait message.
  - **Institution, APPEAL_FILED:** "Your appeal is with AICTE (hearing on …)".
  - **Institution, rejected with an open `appeal_until`:** "Appeal by {date}", with that due date.
  - **Institution, CLOSED:** "Appeal upheld; the case is closed".
  - **`build_journey`:** the last step is owned by the authority; add an "Appeal" step when `appeal` is set.
- **`public.py`.** TRACK_STAGES: `APPEAL_FILED: 3`, `CLOSED: 4`. Without these, tracking raises a KeyError.
- **Notifications.**
  - `producers.py`: `STAGE_PHRASE[APPEAL_FILED] = "an appeal"`.
  - New `appeal_decided()`, modelled on `decision_made`, sent to the institution with dedupe key `appeal:{id}:{at}`.
  - `notifications/core.py`: add "authority" to `AUDIENCE_ROLE`, and use `role in STAFF_OWNERS`.
- **`monitoring/obligations.py`.**
  - Add APPEAL_FILED to MONITORED.
  - Remove READY_FOR_DECISION from AWAITING_REVIEW.
  - Add a `decision_sla` detector for AUTHORITY_STAGES using `_sla_obligation(..., "authority", "decision_sla", "Decision")`, and register it.
  - No change to `stages.yaml`.

## Step 5: frontend
- **`api.ts` and `applications.ts`.**
  - Add the role, the statuses and the owner.
  - Add `recommendApplication`, `fileAppeal`, `scheduleAppealHearing` and `decideAppeal`.
  - Add `Workflow.recommendation` and `appeal`.
- **Status maps and labels.**
  - `ui.tsx`: the `STATUS` map (exhaustive) and labels.
  - `Dashboard.tsx`: NEXT_STEP entries, an Appeals tile, and Decided includes closed.
  - `Layout.tsx`, `CaseHolder.tsx`, `ReportsPage.tsx`.
- **`WorkflowPanel.tsx`.**
  - **Reviewer:** "Recommend approval…" / "Recommend rejection…" at needs_review.
  - **New `AuthorityActions`, ready_for_decision:** a recommendation note, an optional reason when agreeing, and Revert.
  - **`AuthorityActions`, appeal_filed:** a hearing date, then Uphold / Overturn.
  - **Institution:** "Appeal…" on its rejected case while `appeal_until` is in the future, with grounds and optional uploads.
- **Rules.** Stamp violet only on the decision buttons, sentence case throughout.

## Step 6: demo and docs
- **`demo/scenario.py`.** The reviewer posts `/recommendation` and waits for ready_for_decision. Then `Demo.authority` posts `/decision` approve with no reason, and the step checks that the reason was defaulted.
- **`demo/committee.py`.**
  - The reviewer's `/decision` now returns 403.
  - The owner role is competent_authority.
  - The authority decides, agreeing with "supports with conditions".
- **`docs/DEMO.md`.** "The reviewer recommends, the authority decides", with an authority window (authority@wasp.dev). Remove "a separate approver role" from the future-work text.
- **`README.md`.** Add an authority row to the roles table. The reviewer row says "recommendations".
- **`CLAUDE.md`.** "No code path may set an application to approved, rejected or closed except a competent authority's decision (final or on appeal) through the workflow. Reviewers and committees only recommend."

## Step 7: tests
- **Existing tests.**
  - Update about 21 `/decision` calls (test_workflow, journey, milestones, monitoring, notifications, public, queues).
  - Add a `recommend_and_decide(client, reviewer, authority, app_id, decision)` helper in `conftest.py`.
  - Add an authority to the world fixtures.
  - Update the parametrised table and status set in `test_queues.py` (~101-130).
- **New `tests/test_authority.py`.**
  - **Role gates.**
    - A reviewer posting `/decision`, the authority posting `/recommendation`, and an admin posting `/decision` each get 403.
    - A reviewer's `/stage` or `/clarification` at ready_for_decision is refused.
  - **Decision reasons.**
    - Disagreeing with no reason gets 422.
    - Agreeing with no reason gets 202, with the reason copied.
    - A committee `does_not_support` followed by approve requires a reason.
  - **Appeal access.**
    - Another institution's case: 404.
    - A case that isn't rejected: 409.
    - A legacy rejection: 409.
    - A window in the past: 409.
  - **Appeal decision timing.** Deciding with no hearing date: 409. A future hearing date: 409.
  - **Overturn.** The case becomes approved, appears on public `/verify`, and the institution is notified.
  - **Uphold.** The case becomes closed, public tracking says "Decided", and the next action says closed.
  - **Appeal upload.** It keeps the case at appeal_filed, with no `application_evaluated`.
  - **Interrupt purity.** A stray `{"type": "noop"}` to both appeal interrupts, resumed twice, still records `appeal_filed` and `appeal_decided` exactly once.
  - **Audit.** Every new event exists. Institutions never see `recommendation_made` or the recommendation fields.
  - **SLA.** `decision_sla` is raised for ready_for_decision and appeal_filed, with audience authority.

**Order.** 1 → 2 and 3 together → 4 → 7 (backend green) → 5 → 6.

## Risks
- Excluding admins from the final decision is a policy choice.
- `WorkflowOut.finished` stays false for rejected cases now, so check the frontend code that uses it.
- When the authority reverts a case on an EVC route that was recommended for rejection from scrutiny, it goes to the last committee stage.
