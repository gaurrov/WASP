# Evaluation: iteration 001 (Sprints 1 and 2 built, 3 to 7 not started)

Evaluation mode: no Playwright MCP tools were available. I drove headless Chrome over CDP with a small script (stored session token, real UI, screenshots) and exercised the API through the demo client inside the backend container. Screenshots are in `gan-harness/screenshots/iter-001-*.png`. Note: `http://localhost:5173` in a browser resolves to another project's Vite server on `[::1]:5173` (HOPE site). Use `http://127.0.0.1:5173` for WASP. This is an environment quirk, not an app bug.

## Scores

| Criterion | Score | Weight | Weighted |
|---|---|---|---|
| Functionality | 4.0 | 0.40 | 1.60 |
| Craft | 7.0 | 0.25 | 1.75 |
| Design | 6.5 | 0.20 | 1.30 |
| Originality | 6.0 | 0.15 | 0.90 |

**Weighted total: 5.6 / 10**

Verdict: FAIL (threshold 7.0). No hard-constraint violation found in the Sprint 1 and 2 code. Functionality is capped by the unbuilt spec: no milestones, notifications, journey, next action, public portal or reports (5 of 7 sprints).

- Functionality 4: Sprints 1 and 2 work end to end through the API and UI. The deck flow stops at "advance with nothing checked", and the EVC stage is only a label.
- Craft 7: all gates are green, and migrations are named and clean. Tests cover permissions and the claim race. Assignment is not enforced as ownership.
- Design 6.5: it matches the existing system and uses tokens. There is a real 768px overflow, the queue does not stack on mobile, and the missing-case page is a slow blank "Loading".
- Originality 6: provisional routing with a `norm_note`, and a route panel that explains itself. Everything else is still generic queue plumbing.

## Gate results

| Gate | Result | Final output |
|---|---|---|
| pytest | PASS | `122 passed in 204.64s` |
| ruff check and format | PASS | `All checks passed!` and `83 files already formatted` |
| alembic check | PASS | `No new upgrade operations detected.` |
| npm run build | PASS | `built in 1.69s` |
| preflight | PASS with 1 warning | all ok. `[warn] Handbook ... no handbook loaded` (pre-existing, documented) |
| rehearse --times 1 | PASS | `1/1 rehearsals passed; 6/6 planted issues caught` (11.9s) |

## What works

- The route is derived from versioned rules. `workflow_route` sent by an applicant is ignored: I sent `evc_sac_shc` and got `scrutiny_only`, rule `ROUTE-EXT-001`.
- The preview matches the stored route for all four type and intake combinations. Intake 300 on an extension of approval routes to EVC (`ROUTE-EXT-002`); the demo value of 120 stays at scrutiny only. Bad type, negative intake and an empty body each return 422, and a missing token returns 401.
- All routing entries are provisional with a `norm_note`. DOC-REQ-001 v2 was added and v1 is untouched. No APH clause numbers were invented.
- Admin route override: reason under 5 characters gives 422, an unchanged route gives 409, a bad enum gives 422. A reviewer, committee officer or institution gets 403. The override is audited.
- Queue groupings differ per role from the same data. A claim race with 4 parallel callers gave `[200, 409, 409, 409]`.
- Permissions are enforced server-side. A committee officer gets 403 on decision, review, clarification, route, evaluate, ai-brief and assign, and 403 on `/users` and `/routing/rules`. A case not visible to them returns 404, including claim and stage. A reviewer or admin cannot claim a held case (409). Assigning a committee officer to a scrutiny case gives 422.
- Drafts are 404 for reviewer and committee. The institution never sees the holder's name or id; `owner` is the role only.
- `assignment_cleared` is written on stage change, and the audit trail reads coherently.
- No new raw hex colours or new stamp-violet uses in the frontend diff. There are no CDN requests (the only origin was 127.0.0.1:5173). There are no console errors.

## Bugs and issues

### Critical
1. **The EVC stage can be passed with no checks (Sprint 3 gap, known).**
   - Reproduce: take a `scrutiny_evc` case (`increase_in_intake`), advance it to `evc_review`, claim it as committee@wasp.dev, then `POST /api/applications/{id}/stage {"action":"advance","reason":"no visit happened"}`. It returns 202 and the status becomes `ready_for_decision`.
   - The audit trail then reads "Advanced to Ready for decision: 'no visit happened'".
   - This is the core step 4 and 9 promise. Nothing records a visit, report or recommendation, so the committee officer role has no real function yet.
   - Fix: build Sprint 3 (milestones table, `ensure_stage_milestones`, gated advance with 409 listing missing milestones).

### Major
2. **There are no notifications, journey, next-action card, document-validity panel, public portal or reports (Sprints 4 to 7).** Assignment and routing events are audit-only. The institution is never told anything, and committee officers always see an empty alerts list.
3. **Assignment is not ownership.** Reviewer2 held the case, yet the non-holder reviewer could still review findings and advance the case. The "assigned to me" queue therefore conveys nothing the server enforces.
   - Reproduce: `POST /assign` to reviewer2, then `POST /findings/{id}/review` as reviewer@wasp.dev returns 201.
   - Fix: require holder or admin for review, clarification and stage on an assigned case, or at least warn and audit it.
4. **Page-level horizontal overflow at 768px on the work queue.** `document.scrollWidth > innerWidth` was true, so the header bar ends at 768px while the table runs to about 858px (see `iter-001-reviewer-queue-768.png`). The queue table does not stack at 375px either (generator-state admits this). `frontend/src/pages/ApplicationsList.tsx`.
   - Fix: make the table container `overflow-x-auto` with `min-w-0`, and render stacked rows below `lg`.
5. **`ApplicationSummary` has no `assigned_to` field (spec Sprint 2).** `owner` carries the holder, but clients cannot tell "assigned to a person" from "role pool" without reading `owner.user_id`.
6. **The committee officer dashboard shows analytics for a case they no longer hold.** The tiles show "Ready for decision 1", "1 pending total" and "Tamil Nadu 1" while their queue is empty. It follows the "previously handled" rule but is confusing.
   - Fix: scope committee tiles to committee stages, or label them.

### Minor
7. **A missing or invisible case shows "Loading application…" for several seconds (react-query retries a 404), then a bare `ErrorText`.** Skip retries on 404 and use an `EmptyState` with a link back to the queue. `ApplicationDetail.tsx:110-115`. An unknown route (`*`) silently redirects to `/`; the rubric expects a 404 page.
8. **Copy: "Advanced to Evc review" in the audit trail.** It should be "EVC review". Application type labels are title case ("Extension of Approval", "Increase in Intake", "New Programme") against the sentence-case rule. `backend/app/checklists.py`.
9. **Audit trail copy for staffing.** "AICTE reviewer, second no longer holds the case: it moved to committee officer" reads clumsily. The assign note is shown inside quotes, so `<img src=x onerror=alert(1)>` is stored and displayed as text (escaped, so safe).
10. **The institution timeline exposes `route_overridden` with the admin's reason, plus alert events.** This is arguably fine, but confirm it is intended.
11. **Queue row layout.** "Increase in Intake 2026-27" wraps across three lines and the reference wraps mid-token (`IiI/2026-/27/D4D9FD`). Give the application column a wider minimum width.
12. **Double-reviewing a finding returns 201 twice.** This predates the delta, but the audit trail now shows three "Confirmed a finding" rows for one finding.
13. **A claim can come from a role mismatch in its error message.** A reviewer claiming an EVC case gets 403 "This case isn't in your queue", while an admin or reviewer claiming a held case gets 409. This is consistent enough; no change needed.
14. The preflight handbook warning is pre-existing and documented.

## Next iteration must

1. Fix issues 3, 4, 7 and 8 (assignment enforcement or an explicit decision, the 768 and 375 queue layout, the 404 state, label casing). Add tests for each.
2. Build **Sprint 3** fully:
   - `case_milestones` migration, stage templates in `routing.yaml`, `ensure_stage_milestones` called from `evaluate_rules` and `transition_stage`.
   - The milestone endpoints with order enforced (409).
   - An advance gate that lists missing milestones.
   - The `evc_report` document type, hidden from the institution (404).
   - The `milestone_due` and `evc_visit_upcoming` detectors plus the `committee` alert audience.
   - The committee panel and institution "Visit" notice in the UI.
   - A test that no recommendation value changes status.
3. Then **Sprint 4** (notifications outbox, retries, dedupe, bell and page, admin Delivery tab). Without it the deck's "alert and notify" step does not exist.
4. After that, **Sprint 5**: journey, next-action card, pending tasks and document validity. It also fixes the mobile stacking.
5. Add `assigned_to` to the summary, and extend `preflight` and `docs/DEMO.md` with the committee story as each sprint lands. Keep `rehearse` green.
6. Run each iteration's UI check against `127.0.0.1:5173`, and record a 375, 768 and 1280px screenshot of every new page.

## Screenshots (`gan-harness/screenshots/`)

- `iter-001-inst-new-application.png`: the "Where this will go" panel is clean, with a provisional badge and no route select.
- `iter-001-reviewer-queue.png` and `-768.png`: tabs with counts, a stage pill and a Claim / Assign column. The 768px view overflows.
- `iter-001-admin-case.png`: the approval route panel, the "Who has this case" panel and a coherent audit trail.
- `iter-001-inst-missing-case.png`: "Loading application…" only.
- Also saved: login, institution case and queue (1280 and 375), committee queue, dashboards and out-of-stage case, and the admin case at 375.
- `gan-harness/tmp/` holds my throwaway CDP script and job list. It is safe to delete.
