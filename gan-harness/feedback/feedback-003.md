# Evaluation: iteration 003 (Sprints 1 to 5 built; 6 and 7 not started)

Evaluation mode: no Playwright MCP. I drove headless Chrome over CDP (real UI, stored token, screenshots at 1280 and 375, innerText dumps) and the API with curl against http://127.0.0.1:8000/api. Screenshots: `gan-harness/screenshots/iter-003-*.png`. My simulated-date scans (15 and 20 Dec) and the case walk to approval changed the seeded case; `rehearse` reset the data at the end.

## Scores

| Criterion | Score | Weight | Weighted |
|---|---|---|---|
| Functionality | 5.5 | 0.40 | 2.20 |
| Craft | 7.5 | 0.25 | 1.88 |
| Design | 7.5 | 0.20 | 1.50 |
| Originality | 7.5 | 0.15 | 1.13 |

**Weighted total: 6.7 / 10**

Verdict: FAIL (threshold 7.0). No hard-constraint violation found. Functionality is held down by the unbuilt spec: no public portal (deck "public confidence"), no reports and exports, no committee second story in `rehearse`, no region filter. Everything built through Sprint 5 works end to end in the live app, and it is the strongest iteration so far.

## Gates

| Gate | Result |
|---|---|
| pytest | PASS, 203 passed in 447.9s |
| ruff check and format | PASS, 100 files formatted |
| alembic check | PASS, no new upgrade operations |
| npm run build | PASS |
| preflight | PASS (one pre-existing handbook warning; now reports "0 waiting to send, 0 dead, 6 sent") |
| rehearse --times 1 | PASS, 6/6 planted issues caught, 8.9s (run last, reset the data) |

Static greps: `workflow/graph.py:195` is the only assignment of APPROVED or REJECTED. Three `interrupt(` nodes remain, each at the top of its own node. No raw Tailwind colour classes, no `uppercase`. `rules.yaml` gained `DOC-REQ-001` version 2 (a new version, v1 untouched). No CDN assets.

## Verification of claimed fixes

| Claim | Result |
|---|---|
| Institution next step keyed on owner and stage | Fixed. At EVC the institution sees "Get ready for the visit on 13 Dec 2026". After the visit it sees "The committee is writing up its findings". After approval it sees "Renew your Fire safety NOC before 08 Jan 2027". |
| Past visit dates rejected | Fixed for scheduling (test at `test_milestones.py:584`). Related gap: see bug 1. |
| Review SLA only on reviewer stages, committee SLA suppressed under a milestone alert | Not exhaustively re-tested. A scan at 15 Dec gave one committee alert and no `review_sla` duplicate. |
| `complete` true after leaving the stage | Not re-tested. |
| Committee panel wording | Fixed: "3 findings flagged at scrutiny, all reviewed." |
| Institution gets `overridden: true` only | Fixed in the API. The institution payload shows `overridden_by: null`, `overridden_by_name: null`, `override_reason: null`. The UI says "AICTE changed this route during scrutiny." Staff still see "Changed by WASP Admin: Visit needed for the demo." |
| Sentence-case `NEXT_STEP` | Fixed. The map was replaced by the next-action card. |
| Sprint 4 outbox, backoff, dead, dedupe | Works. See below. |
| Sprint 4 dev-only outage switch | Works. Admin only; 403 outside dev (`api/notifications.py:229`). |
| Sprint 4 bell, notifications page, Delivery tab | Works. Unread badge is ink, unread dot is ink, "Mark all as read" is present. |
| Sprint 5 next-action, journey, pending tasks, validity | Works for institution, committee officer and reviewer. See below. |

## What works

- **Outage flow, live.** Outage on, then unassign and assign: a `case_assigned` delivery went to `failed`, attempts 1, `next_attempt_at` +60s, last error "The dev mailbox is switched off (simulated outage)". "Retry now" while still broken gave failed with attempts 1 again. Four more `deliver_pending` runs at later simulated times gave `dead` at attempt 5. Outage off and retry gave `sent`. Retrying a sent delivery gives 409. Every outcome is audited.
- **Dedupe.** Scans at the same instant and one hour later added no notifications. Only the first scan (overdue milestone) produced committee notifications: `alert_raised` and `alert_overdue`. The dedupe key includes the recipient.
- **Isolation.** The institution sees only its own three messages. The committee officer and reviewers see only theirs. Marking another user's notification read gives 404 for the institution and the reviewer. `/notifications/outbox` gives 403 for institution and committee. The unread count was correct per user.
- **Staff content does not reach the institution.** The institution next-action, journey and pending tasks show no officer name, no recommendation and no panel names (only "panel of 3"). The journey has no committee notes.
- **Full deck flow.** Committee completes the milestones (report PDF, `does_not_support` recommendation), then advances (202). The reviewer sees "Approve or reject the application: Read the committee's recommendation first. It is advice, and the decision is yours." The committee officer gets 403 on decision and the institution gets 403. A reviewer who does not hold the case gets 409 naming the holder. The reviewer approves (202), the status becomes `approved`, and the institution gets "Your application was approved" with the reason. The `does_not_support` advice did not change the status.
- **Validity.** `validity.py` classifies a missing, unparseable or low-confidence date as `unreadable` (no `valid_until`, `read_as` only), and a pending document as unreadable. A row links to the evidence viewer through `fact_id`. `test_an_unreadable_date_is_never_shown_as_valid` exists. The seeded Fire NOC shows "Expiring soon" consistently in the rule finding and the validity panel.
- **UI.** The journey (horizontal at desktop, vertical at 375) puts the stage, owner, milestones and due chips on one strip. The "What happens next" card is clear. The committee overview has Pending tasks beside the analytics. The notifications page at 375 is clean with no overflow. All measured pages have no horizontal overflow at 375 or 1280. The admin Delivery tab shows counts (waiting, retrying, gave up, sent), failed rows with Retry now, and a mailbox preview.
- **Tests.** 203 tests, including concurrent delivery (two threads, one send), backoff cap, dead then retried, audit of every outcome, user isolation and producers. `README` and `docs/DEMO.md` cover notifications and the journey.

## Bugs

### Major

1. **A visit can be recorded as completed before it was scheduled to happen.** `visit_completed` with `visited_on` 2026-12-08, five days before the scheduled 13 Dec visit, returned 201. Only a future date is refused. `backend/app/api/milestones.py:233-236` (`parse_occurred` knows nothing about the scheduled `visit_date`). This is evidence integrity for a regulator: a completed milestone can contradict the schedule, and it silently clears the `visit_completed` alert. Fix: for `visit_completed`, reject `visited_on` earlier than the scheduled date or require a note; add a test. The seeded case (visit in 4 days) makes the demo unable to complete the visit truthfully, so seed the visit in the past or tell the demo script to use "reschedule".
2. **Sprint 6 and Sprint 7 are absent.** No `/api/public`, no `/verify`, no `/reports`, no CSV export, no `report_exported` audit event, no region filter, no committee story in `rehearse`. The deck steps "public confidence" and "reports" cannot be shown. This is the main reason Functionality is 5.5.

### Minor

3. **"Dead" can't be demonstrated live without an env change.** `retry_delivery` resets `attempts` to 0 and the backoff is 60s doubling, so reaching `dead` takes about 15 minutes, or a `.env` change plus a restart. The state is only reachable through code in a 5-minute demo. `notifications/delivery.py:104-110`. Fix: a dev-only "fail fast" setting exposed on the switch (for example outage mode that also sets backoff to 1s), or show the attempts remaining on the row.
4. **Stamp violet on ordinary links.** `NotificationsPage.tsx:127` ("Open the case"), `ValidityPanel.tsx:46`, `MilestonePanel.tsx:244`, `ApplicationDetail.tsx:421,490` and `RulesPage.tsx:130` use `text-stamp` for navigation links. CLAUDE.md reserves stamp for decisions, focus and selected evidence. `ValidityPanel` is arguably evidence, but "Open the case" is not. Older code does the same, so it is a drift rather than a new break. Fix: add a `link` token in `index.css` and use it.
5. **Institution sees "Committee officer, Unassigned"** in the journey header and "Who has this case" even when the case is claimed by a named officer (the committee view says "you"). It hides the name correctly but "Unassigned" is wrong. `components/ui.tsx` (`CaseJourney` owner line). Fix: show only the role for the institution.
6. **Journey `due_at` is null for the open `visit_completed` milestone** (API) while the next-action card gives 14 Dec. The chip appears in the UI, so the data paths differ. `api/journey.py`. Fix: take the due date from the milestone for both.
7. **Delivery tab is local state, not a URL** (`NotificationsPage.tsx:34`), so a deep link to "Delivery" is impossible. Also the dev mailbox preview shows only subject and recipient, not the body the delivery row stores.
8. **Bell is off-screen at 375px for institutions** (the top nav scrolls; Notifications sits past Alerts with no visible badge). Fix: move the bell next to the sign-out link in the mobile bar.
9. **Time travel leaves traces.** After a simulated scan, the dev case shows "Overdue since 14 Dec" beside "Due in 5 days", and the institution later got an `alert_reopened` "The condition is back" for the visit. This is consistent with the design (simulated scans persist) but looks wrong in a demo; reset by `rehearse`. Consider a "reset simulated time" action.
10. **Carried over:** the upcoming-visit alert silently resolves when the visit day passes unrecorded (deliberate, still unaddressed).

## Next iteration must

1. Fix bug 1 with a test (completion earlier than the scheduled date), and make the seeded case demo-able.
2. Build Sprint 6: `/api/public/institutions`, `/institutions/{aicte_id}`, `/track`, `/stats` with an explicit allow-list model, Redis fixed-window limit (429, fails open), the `disclaimer`, pagination; the `/verify` pages outside `RequireAuth`; the login link. Tests: allow-list shape, pending and rejected never appear, track mismatch equals unknown, rate limit.
3. Build Sprint 7: CSV exports with BOM and injection prefixing, each audited with `record_event("report_exported")`; `/reports/summary`; the `/reports` page; admin audit log view; `users.region` migration and `?state=` filter.
4. Add the committee story to `rehearse` (derived route asserted, claim by committee, four milestones, advance, approval, notification delivered, public lookup finds the institution), under 15s extra, then run `rehearse --times 3` green. Update `docs/DEMO.md`, `README` (remove the resolved limitations; add "How to add a new process"), and `preflight`.
5. Clean up the minor items 3 to 8 (stamp violet on links, "Unassigned" for institutions, bell at 375, fast-fail dev switch, journey due date).

## Not yet due

Public portal (Sprint 6), reports, audit log view and region filter (Sprint 7), committee story in `rehearse`, "How to add a new process" docs.
