# Evaluation: iteration 002 (Sprints 1 to 3 built; 4 to 7 not started)

Evaluation mode: no Playwright MCP. I drove headless Chrome over CDP (real UI, stored token, screenshots at 1280 and 375) and the API with curl against http://127.0.0.1:8000/api. Screenshots: `gan-harness/screenshots/iter-002-e-*.png`. The simulated-date scans I ran created escalated alerts on the dev case; `rehearse` reset the data afterwards.

## Scores

| Criterion | Score | Weight | Weighted |
|---|---|---|---|
| Functionality | 4.5 | 0.40 | 1.80 |
| Craft | 7.5 | 0.25 | 1.88 |
| Design | 7.0 | 0.20 | 1.40 |
| Originality | 6.5 | 0.15 | 0.98 |

**Weighted total: 6.1 / 10**

Verdict: FAIL (threshold 7.0). No hard-constraint violation found. Functionality is still capped by the unbuilt spec: Sprints 4 to 7 (notifications, journey and next action, public portal, reports and the committee demo story) are missing, so the deck steps "notify", "pending tasks" and "public confidence" do not exist.

## Gates

| Gate | Result |
|---|---|
| pytest | PASS, 155 passed in 353.8s |
| ruff check and format | PASS, 87 files formatted |
| alembic check | PASS, no new upgrade operations |
| npm run build | PASS |
| preflight | PASS (one pre-existing handbook warning) |
| rehearse --times 1 | PASS, 6/6 planted issues caught (11.7s) |

Static greps: only `workflow/graph.py:184` assigns APPROVED or REJECTED (the `applications.py` hits only read the status). Three `interrupt(` nodes remain, unchanged. No raw Tailwind colour classes. No `uppercase` classes in the frontend.

## Verification of claimed fixes

| Claim | Result |
|---|---|
| Assignment is ownership | Fixed. A non-holder reviewer gets 409 naming the holder on milestones and decision. Committee gets 403 on decision and clarification. |
| `assigned_to` on summary | Fixed. `assigned_to` is present in the institution detail keys (null). |
| Committee dashboard scoping | Fixed, not exhaustively re-tested. The committee dashboard and queue render. |
| Responsive queue | Fixed. 375, 768 and 1280 all show no horizontal overflow (case pages measured). |
| Not-found states | Fixed. Earlier gen-time screenshots exist; I did not re-test. |
| Sentence-case copy | Mostly fixed. "Extension of approval 2026-27", "EVC stage" and "Scrutiny and EVC" are correct. |
| Sprint 3 milestones | Works, see below. |
| Advance gate | Fixed. Committee and admin both get 409 "Record the remaining milestones before advancing: ...". |
| `evc_report` doc type | Works. The institution gets 404 on the document and its content. The institution application and documents payload contain no report. |
| Recommendation advisory | Works. `does_not_support` leaves the status at `evc_review`. `approved` as a value gives 422. A static test covers the status assignment. |
| Committee alerts | Works. Simulated scans gave upcoming-visit (institution, low), then `milestone_due` (committee, high, overdue), then escalated. |

## What works

- Full path via the API: scheduled, completed, report PDF, recommendation, committee advance (202, `ready_for_decision`), reviewer approve. The audit trail reads coherently: `milestones_opened`, `case_claimed`, `milestone_completed`, `milestone_rescheduled` (with previous), `assignment_cleared`, `stage_advanced`, `application_decided`.
- Order skipping gives 409. A future `visited_on` gives 422. A bad kind gives 404. A text file as a report gives 415. A panel of zero names gives 422. Rescheduling after the visit gives 409. After advance, the committee officer gets 403 on re-advance and on milestones.
- The institution sees only the visit date and panel size. Milestone events are hidden from its timeline. No recommendation text leaks.
- The committee panel UI is clear. It shows the next milestone inline, a due chip, a disabled Advance button with the reason, and no review controls.
- 375px layout is clean on all four roles.

## Bugs

### Major
1. **Institution "Next step" is wrong at EVC.** In `evc_review` the institution sees "An AICTE reviewer is going through the findings." (`frontend/src/components/WorkflowPanel.tsx:103`), while the same page says the committee officer holds the case. It is keyed on `waiting_for` rather than owner and stage. Fix: derive the text from `owner_of` and the stage. This is what Sprint 5's next-action card should replace.
2. **A visit can be scheduled in the past.** `visit_date` 2020-01-01 returns 201, and `visit_completed` becomes instantly overdue (due 2020-01-02) with no warning. File: `backend/app/api/milestones.py` (schedule validation). Fix: reject past dates (or require a reason).
3. **`review_sla` fires for EVC and SAC/SHC stages.** After a simulated scan, the reviewer sees "Review due by 16 Dec: waiting for a reviewer's decision or clarification" for a case held by the committee, and the committee officer sees no SLA alert. `monitoring/obligations.py:32` (`AWAITING_REVIEW` includes `EVC_REVIEW` and `SAC_SHC_REVIEW`). It duplicates `milestone_due`. Fix: restrict to reviewer-owned stages.
4. **No notification delivery (Sprint 4).** Committee and institution alerts exist but nobody is told. No bell, outbox or retry. This is the main remaining gap in the "alert and notify" deck step.

### Minor
5. **`complete: false` after leaving the stage.** `GET /milestones` returns all milestones done but `"complete": false` and an empty `missing` once the case is at `ready_for_decision`. This confuses read-only history. `api/milestones.py` (~line 166).
6. **The committee stage side panel says "3 open findings, 0 not yet reviewed".** The three findings were overridden by a reviewer, so "open" is misleading.
7. **The institution timeline shows `route_overridden` with the admin's free-text reason** ("Visit needed for the demo."), and the route panel shows "Changed by WASP Admin" to the institution. The admin's name and reason may be internal. Carried over from iteration 1, unaddressed.
8. **The upcoming-visit alert silently resolves once the visit day passes without a completion.** It is deliberate, but the institution then has no signal, and the committee gets `milestone_due` only the next day.
9. **`NEXT_STEP` copy still uses "Expert Visit Committee (EVC)" and "Standing Appellate / Hearing Committee (SAC/SHC)".** Those are title case, against the sentence-case rule (`Dashboard.tsx:45`).
10. **A reviewer cannot act on a held case without reassigning first.** It is consistent with "ownership", but the committee officer gets no way to hand back except Release. Fine, but note the committee flow has no "ask the reviewer for help" path.

## Next iteration must

1. Fix bugs 1 to 3 and 5 to 6, with tests.
2. Build Sprint 4 fully:
   - migration for `notifications` and `notification_deliveries`
   - `notify()` with dedupe
   - dev mailbox channel and the failing-channel hook
   - `deliver_pending` with backoff and dead rows, using `SKIP LOCKED`
   - producers: alert raised, overdue and escalated, clarification, stage entry, assignment, milestone completed, revert and decision
   - bell, `/notifications` page, admin Delivery tab, `preflight` backlog line
3. Sprint 5: next-action card (replacing `NEXT_STEP`), journey, pending tasks, document validity.
4. Sprint 6 public portal, Sprint 7 reports and the committee second story in `rehearse`. Also extend `preflight`, `docs/DEMO.md` and README as each sprint lands.
5. Add a milestone test for past-date scheduling and a regression test for the institution next-step text at EVC.

## Not yet due (later sprints)

Notifications, journey and next-action, pending-task dashboard, document validity panel, public verification portal, reports and exports, region filter, committee story in `rehearse`.
