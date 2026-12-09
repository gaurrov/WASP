# Evaluation: iteration 004 (all 7 sprints claimed)

Evaluation mode: no Playwright MCP. Headless Chrome over CDP (`gan-harness/tmp/cdp.mjs`: stored token, 375 and 1280 widths, innerText and overflow dumps), plus curl against http://127.0.0.1:8000/api. Screenshots: `gan-harness/screenshots/iter-004-e-*.png`, `iter-004-pub375-*.png`, `iter-004-admin*.png`. I walked the committee case to approval through the API, ran the dead-letter flow and the outage switch, then restored the seeded state (see bug 1 for how).

## Scores

| Criterion | Score | Weight | Weighted |
|---|---|---|---|
| Functionality | 7.0 | 0.40 | 2.80 |
| Craft | 7.5 | 0.25 | 1.88 |
| Design | 8.0 | 0.20 | 1.60 |
| Originality | 8.0 | 0.15 | 1.20 |

**Weighted total: 7.5 / 10**

Verdict: PASS (threshold 7.0). No hard-constraint violation found. Functionality is capped at 7.0 because the documented demo reseed path is broken (bug 1), the test suite has unexplained non-determinism that the orchestrator saw (bug 2), and `rehearse --times 3` was not run (I ran 1, as instructed).

## Gates

| Gate | Result |
|---|---|
| pytest -q (once) | PASS, 234 passed in 479.7s (I ran it with `-x`; nothing failed) |
| ruff check, format --check | PASS, 109 files formatted |
| alembic check | PASS, no new upgrade operations |
| npm run build | PASS, 446 kB JS, built in 3.0s |
| preflight | PASS. Warning: handbook not loaded (pre-existing). It reported "Public portal: 0 approved institutions listed" because the previous rehearse had left the data reset. |
| rehearse --times 1 | PASS, story 1 in 13.3s, story 2 in 9.8s, 6/6 issues caught. It ends with `ops.reset()`, so it leaves an empty database. |
| Restore recipe from the orchestrator | **FAILS to restore both cases**, see bug 1. Fixed by hand with `scenario.run(until='approved')` then `committee.run(until='visit_booked')` in one Python process. |

### Flakiness finding (28 failed + 27 errors, passes alone)

I could not reproduce it: one clean full run (234 passed). What the code shows:

- **Shared mutable state outside the test database.** The tests isolate the database (`wasp_test`), the bucket and the rate limiter (`MemoryStore` per test, `conftest.py:65-72`). They do not isolate the **Redis simulated-outage flag** (`notifications/channels.py:36-47`, `OUTAGE_KEY`). That key lives in the same Redis the dev stack and the admin "Simulate outage" switch use. If the flag is on, or flips during a run (a dev session, a rehearse, or a test that sets it), every test that delivers mail fails. Only `test_notifications.py:297` clears it. Fix: an autouse fixture calling `set_outage(False)` before and after each test, or a per-test fake store like the rate limiter.
- **Two runs against one `wasp_test` database.** `clean_tables` TRUNCATEs every table after each test. Two pytest processes (or a pytest next to a long `rehearse` on a low-memory host) deadlock or wipe each other's rows, which gives exactly "many errors in fixtures, many failures in the heaviest file, passes alone". `tests/test_milestones.py` is the largest user of eager Celery plus workflow, so it fails first. A guard (advisory lock in the session fixture, or a per-process database name such as `wasp_test_<pid>`) would make this fail fast and clearly.
- **Wall-clock dependence.** `test_milestones.py` freezes `TODAY` at import (UTC noon) but also calls `date.today()` (lines 144, 158, 188, 588, 592, 604, 619), and the API uses `datetime.now(UTC).date()`. These agree only because the container runs in UTC. A run that crosses UTC midnight (05:30 IST) changes `date.today()` mid-suite. Use one clock.
- The suite takes about 8 minutes, so any concurrent activity on this 0.6 GB host overlaps it.

Classification: most likely environmental (concurrent runs, Redis flag), not a logic bug, but the test design allows it. Counted as a Craft deduction.

Static greps: `workflow/graph.py:195` is the only assignment of APPROVED or REJECTED. Three `interrupt(` calls, each at the top of its own node (86, 144, 185). `rules.yaml` diff against main is 13 insertions, 0 deletions. No raw Tailwind colours, no `uppercase`, no external URLs in `frontend/src`. `users.region` migration is nullable. Seeded RNGs unchanged.

## Verification of feedback-003 fixes

| Claim | Result |
|---|---|
| Visit or hearing cannot be recorded before its booked day | Verified live. `visited_on` 2026-12-08 gives 422 naming the booked date and telling the user to reschedule. A future date gives 422. Same-day gives 201. Duplicate gives 409. Out-of-order recommendation gives 409. |
| Seeded visit is today so it can be completed truthfully | Verified (visit 9 Dec). The recording worked on the seeded case. |
| Dead letters demonstrable live ("Try now (dev)") | Verified. Outage on, then reassign: 1 failed delivery. Five `attempt` calls: failed 2, 3, 4, then dead 5; a sixth gives 409. Outage off plus retry gives pending then sent. Reviewer gets 403 on both the outage switch and `attempt`. Row text "n of 5 attempts used" and "Try now (dev)" are in `NotificationsPage.tsx:226-236`. |
| Stamp violet off ordinary links, `link` token | Verified: `--color-link` in `index.css:22`; the only `text-stamp` left are the logo mark in three places (`Layout.tsx:90`, `PublicShell.tsx:14`, `Login.tsx:80`). Brand mark, arguable, minor. |
| Institution no longer sees "Unassigned" | Journey text for the institution shows only the stage (not re-opened in the UI this round; the API journey carries no officer name). |
| Bell in the 375px bar, Delivery tab is `?tab=delivery`, shared due date | `?tab=delivery` verified (Delivery view opens from the URL). The mobile bar shows "Notifications 3" next to the user name on the committee view. Overview "Due tomorrow" and the milestone panel "Due tomorrow" agree. |
| Dashboard overflow at 375 | Verified: `scrollWidth` equals 375 on /, /reports, /alerts, /notifications, case file, and all public pages. |

## Verification of Sprint 6 (public portal)

| Claim | Result |
|---|---|
| No sign-in, allow-listed models | Verified. `/public/institutions` returns only name, aicte_id, city, state, approvals (type, programme, year, approved_on) and the disclaimer. No ids, users, findings, documents, declared figures. Responses are built from explicit models in `app/public.py`. |
| Approved only | Verified. While the committee case (2027-28) was in EVC, the institution page showed one approval. After the reviewer approved it, two approvals appeared. Status is checked with `Application.status == APPROVED` (`public.py:68`). |
| Track: wrong pair, unknown reference, draft give the same 404 | Verified: wrong AICTE id, unknown reference and a `%` wildcard reference all return the identical 404 body. Case-insensitive match works. Returns a coarse stage and a date only. |
| Limit clamp, `limit=0` and negative offset | `limit=9999` is clamped to 50; `limit=0` and `offset=-1` give 422. `%` as `q` is treated literally (zero hits). |
| Rate limit 60/min | Verified: 80 rapid requests gave 73 x 200 and 7 x 429 (some counted earlier in the window). `X-Forwarded-For` rotation did not bypass it. Next window recovers. The staff API is not limited by it. |
| `/verify` pages, offline, login link | Verified at 1280 and 375: search, state filter with counts, "Track an application", disclaimer footer, "Staff sign in", unknown id shows a plain 404 message. No overflow. Clean and readable for a non-expert. |

## Verification of Sprint 7 (reports, region, demo)

| Claim | Result |
|---|---|
| CSV with BOM, fixed columns, CRLF | Verified (`EF BB BF` header, `\r\n`). |
| Injection guarding | Verified by `safe_cell`: `=`, `+`, `-`, `@`, tab, CR are prefixed with `'`. Note: a leading space then `=` and the full-width `＝` are not prefixed; Excel ignores both, so acceptable. JSON audit detail starts with `{`, safe. |
| Each export audited | Verified. `report_exported` events appear in the admin audit log with report, filters and row count (`api/reports.py:70-80`). |
| Permissions | Institution gets 403 on all five endpoints. Reviewer and committee get 200 on applications, alerts and summary, 403 on the whole-log audit export and `audit-log`. Admin gets all. |
| Committee scope | Committee applications.csv held one row (its own EVC case) against two for the reviewer; alerts.csv was 399 bytes against 1811; `audit.csv?application_id=<approved case>` gives 404, not 403. |
| `?state=` filter | `applications?state=Kerala` gives `[]`, `Tamil Nadu` gives cases (case-insensitive). Queues and summary accept it. Per spec it is a default that the user can widen, not a restriction, so a reviewer can pass `state=Kerala` (and see nothing here) or omit it. No leak. Invalid enum values and reversed dates give 422. |
| Admin audit log, `/reports` page | Verified. Filters for who, what, case id, from and to; paged (278 events, 25 per page). Matches the rest of the design system. |
| Second rehearse story | Passes (9.8s). Asserts derived route, claim, four milestones, advance, approval, notification, public lookup. |
| Preflight extended | Verified (committee stage templates, public portal rows). |
| README and DEMO | Not re-read in full. Both mention the second story, but the `load --story committee` instructions are wrong (bug 1). |

## What works

- **The deck flow chains end to end.** Committee records the visit, uploads the report (the PDF is checked: an `.exe` gets 415), records `does_not_support`, advances (202). The reviewer is refused while the committee holds the case (409 naming the holder). The committee officer and institution get 403 on `decision`. The reviewer approves, the status becomes `approved`, and the public listing and track both reflect it. The advisory recommendation did not change the status. The institution milestone view returns only `{date, panel_size}` for the scheduled visit and `{}` for the rest, and the institution's case, journey and workflow payloads contain no recommendation, panel names or officer name.
- **Public data minimisation** is real: models, tests and live checks agree (the raw-text leak test exists in `tests/test_public.py`, 18 tests).
- **Delivery and retry** work as designed, are audited, and are now demonstrable in seconds.
- **UI consistency.** `/reports` and `/verify` look native to WASP: same tokens, cards, sentence case, readable empty and error states, no overflow at 375.
- **Test breadth.** 234 tests including public leak, rate limit fail-open, CSV injection, region filter, export audit, dead-letter attempts.

## Bugs

### Major

1. **The documented seeded state cannot be loaded.** `load --story committee --stage visit_booked` ignores `--keep`: `backend/app/demo/__main__.py:62` calls `ops.reset()` unconditionally inside the committee branch, after the generic `if not args.keep: ops.reset()` at line 56. Repro: `load --stage approved && load --story committee --stage visit_booked` leaves only the EVC case. The public list is then empty (`/verify` shows nothing; I saw `approved_institutions: 0`). The reverse order leaves only the approved case. `generator-state.md` ("approved plus committee story at visit_booked") and the orchestrator's restore recipe are both wrong. The demo relies on "ABC Institute is publicly listed" and "committee case is today's visit" together. Fix: honour `--keep` in the committee branch (remove the second reset), and add a `load --story both` or document the pair; add a test in `tests/test_demo.py`. `rehearse` also ends with `ops.reset()` (line 108), so a rehearsal always leaves the dev stack empty and `preflight` then reports "0 approved institutions listed".
2. **Test suite is not isolated from the dev stack.** See the flakiness finding: Redis outage flag, one shared `wasp_test` database, and a mixed UTC/local clock (`tests/conftest.py:65-72`, `notifications/channels.py:36-47`, `tests/test_milestones.py:33,144-158,588-619`). Repro of the Redis half: switch the outage on in the UI, run `pytest tests/test_notifications.py tests/test_milestones.py`.

### Minor

3. **The `Cache-Control: no-store` on `/public/track` is lost on the 404** (`api/public.py`: header is set on the injected `Response`, which FastAPI drops when it raises `HTTPException`). A failed lookup could be cached by an intermediary. Fix: put the header in the exception's `headers=`.
4. **Per-IP limit uses the socket address**, so behind any reverse proxy or the Docker bridge all visitors share one bucket of 60 requests a minute; one scraper blocks the whole public site. It is documented, but there is no configuration for a trusted proxy header. Fix: setting `WASP_TRUSTED_PROXY_HEADER`.
5. **Reports "Average days in each stage" reads 0 for every row on demo data**, and "Reading documents: 3 cases, Scrutiny: 3 cases" for two applications (counts transitions, not cases). On a stage with seconds-long dwell, show "less than a day" or hours. `app/reports.py:293`.
6. **CSV builders materialise everything before the cap**: `application_rows` does `list(db.execute(...))[:MAX_ROWS]` (`reports.py:170`), so the cap does not bound memory. Use `.limit()`.
7. **Audit CSV for a single case is available to a committee officer** with full event detail JSON (milestone notes, reviewer actions) for their case. Probably intended, but state it in the spec; consider trimming reviewer-only events.
8. **`rehearse` and `load` do not clear the simulated-outage flag**, so a dev left in outage fails the next demo's mail delivery silently.
9. **Brand mark in stamp violet** on three screens (`Layout.tsx:90`, `PublicShell.tsx:14`, `Login.tsx:80`). CLAUDE.md reserves stamp for decisions, focus and selected evidence. It is a logo; still a literal reading of the rule.
10. **Carried over:** the upcoming-visit alert resolves silently when the visit day passes unrecorded (deliberate, documented). Time-travel scans leave "Overdue since" traces until a reset.

## Next iteration must

1. Fix bug 1: make `load --story committee` honour `--keep` (or add `--story both`), stop `rehearse` leaving an empty database (or make it restore the demo seed), add a test, and correct the README, DEMO and state file.
2. Fix bug 2: autouse fixture clearing the Redis outage flag, one clock source in tests, and a guard against two pytest runs on `wasp_test`. Then run `pytest -q` twice in a row and `rehearse --times 3` and record both.
3. Put `Cache-Control: no-store` on the track 404 and add a configurable trusted-proxy header for the rate limiter.
4. Make the stage-times report meaningful on demo data (fractional days or hours, count distinct cases) and bound the export queries with `.limit()`.
5. Re-check the remaining visual drift: stamp violet on the logo mark, and run a keyboard-focus pass over `/verify` and `/reports` (not covered this round).

## Not exercised this round

`rehearse --times 3` (only 1 run, by instruction), keyboard focus and screen-reader names on the new pages, 768px layout, and the UI click-through of the "Try now" button (I exercised the same endpoints through the API and confirmed the button and copy exist in the source).
