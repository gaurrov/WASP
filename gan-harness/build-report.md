# GAN harness build report

> Historical: a snapshot from the build run. Current behaviour is in [README.md](../README.md) and [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md).

**Brief:** make WASP (SIH26262, team TECH FNATIC) deliver the idea in the team's SIH 2026 deck:
route each case by type, give each role a work queue, track EVC milestones, monitor deadlines and
document validity, notify the responsible party with retries and de-duplication, keep an audit
trail, and close cases under the approval rules. Students and the public get a read-only view.
**Result:** PASS
**Iterations:** 4 / 15
**Final score:** 7.5 / 10 (threshold 7.0)
**Branch:** `feat/gan-harness-build`: 15 commits on top of `main` @ 37588dd, 113 files, +13,740 / −442
**Time:** 2026-12-09 13:20 → 20:37 IST (about 7 h 15 min)
**Cost:** about 2.0M subagent tokens over 9 agent runs: 1 planner, 4 generator, 4 evaluator.
The iteration 4 generator was resumed once after a stall.

## Score progression

`iteration 1: 5.6 → iteration 2: 6.1 → iteration 3: 6.7 → iteration 4: 7.5`

| Iter | Design | Originality | Craft | Functionality | Total |
|------|--------|-------------|-------|---------------|-------|
| 1 | 6.5 | 6.0 | 7.0 | 4.0 | 5.6 |
| 2 | 7.0 | 6.5 | 7.5 | 4.5 | 6.1 |
| 3 | 7.5 | 7.5 | 7.5 | 5.5 | 6.7 |
| 4 | 8.0 | 8.0 | 7.5 | 7.0 | 7.5 |

Weights: functionality 0.40, craft 0.25, design 0.20, originality 0.15. No evaluator found a
hard-constraint (CLAUDE.md) violation in any iteration.

## What each iteration built

| Iter | Built |
|------|-------|
| 1 | Sprint 1: the route is derived from versioned routing rules (`routing.yaml`), with a live preview and an audited admin override. Sprint 2: role queues, the `committee_officer` role, claim/assign/unassign, and `owner_of()`. |
| 2 | Fixes: assignment now means ownership, responsive queue, not-found states, sentence-case copy. Sprint 3: EVC and SAC/SHC milestones from `stages.yaml`, an advance gate, the `evc_report` document, an advisory recommendation, and committee alerts. |
| 3 | Fixes: owner-aware next step, SLA by stage, route override privacy. Sprint 4: notification outbox with backoff, dead state, de-duplication, dev mailbox or SMTP, bell, and Delivery tab. Sprint 5: journey, next action, pending tasks, and document validity. |
| 4 | Fixes: booked-day rule, dev dead-letter "Try now", `link` colour token, 375px layout. Sprint 6: public `/verify` portal and `/api/public` (allow-listed, approved institutions only, rate limited). Sprint 7: CSV exports (guarded against spreadsheet formulas, audited), `/reports`, region filter, a second `rehearse` story, preflight checks, README/DEMO updates, and "how to add a process". |

## Deck flow coverage

| Deck step | Where it lives now |
|---|---|
| Application / case received | Draft, upload, OCR extraction, submit (existing) |
| Identify type and approval route | `app/routing.py` + `routing.yaml` (versioned, provisional) |
| Role-specific queue | `app/queues.py`, `/queues`, claim/assign |
| Track stage and EVC milestone | `app/milestones.py` + `stages.yaml`, journey |
| Monitor deadlines and document validity | `monitoring/obligations.py` (stage SLAs, milestone and visit alerts), `validity.py` |
| Alert and notify | `app/notifications/` outbox, bell, Delivery tab |
| Review and complete action | Findings review, milestones, clarification loop |
| Update status and audit trail | `record_event()` everywhere, audit log and CSV export |
| All stages complete → close | Advance gate, then a reviewer decision through the workflow |
| Students and public | `/verify` portal |

## Final gates (iteration 4)

- pytest: 234 passed. One earlier run in the same state gave 28 failed and 27 errors. The evaluator
  traced this to test isolation, not product code (see remaining issue 2).
- ruff check and ruff format: clean. `alembic check`: no drift. `npm run build`: passes.
- preflight: passes. The only warning is that no handbook is loaded, which was already known.
- `rehearse --times 2`: both stories pass, and 6/6 planted issues are caught.

## Remaining issues (from feedback-004)

1. **Demo seed:** `load --story committee` ignores `--keep` because of an unconditional
   `ops.reset()` in `backend/app/demo/__main__.py`. `rehearse` ends on an empty database. The
   documented restore recipe therefore leaves `/verify` with no institutions.
2. **Test isolation:** the Redis outage flag is shared with the dev stack and not cleared by the
   test setup. Nothing stops two pytest runs from using `wasp_test` at once. The milestone tests mix
   a frozen UTC "today" with `date.today()`. These likely explain the one-off 28 failures.
3. **Public tracking:** `/public/track` 404 responses lose `Cache-Control: no-store`.
4. **Rate limiter:** it keys on the socket IP, with no trusted-proxy setting, so all visitors
   behind a proxy share one bucket.
5. **Reports:** on demo data every "average days" figure is 0 and stage case counts double-count.
   Exports slice after loading every row instead of using `.limit()`.
6. **Minor:** stamp violet on the logo mark.
7. **Not yet evaluated:** keyboard focus and screen-reader names on `/verify` and `/reports`, and
   the 768px layout.

## Files

- `gan-harness/config.md`, `spec.md`, `eval-rubric.md`, `generator-state.md`
- `gan-harness/feedback/feedback-001.md` … `feedback-004.md`
- `gan-harness/build-report.md` (this file)
- Screenshots are in `gan-harness/screenshots/` (gitignored)
