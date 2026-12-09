# Generator State: Iteration 003

## What Was Built
Sprints 1 to 3 as before, plus:

### Sprint 4 (notifications): done
- Migration `20261209_e021521b97ea_notifications_and_deliveries.py`: `notifications` (unique `dedupe_key`
  that includes the recipient) and `notification_deliveries` (outbox: pending, sent, failed, dead; attempts,
  `next_attempt_at`, `last_error`, rendered email). Named FKs, server defaults, indexes; up/down/up and
  `alembic check` clean.
- `app/notifications/`: `notify()`, `resolve_recipients()`, dev mailbox (default) and SMTP (only with
  `WASP_SMTP_HOST`), `deliver_pending()` (SKIP LOCKED, exponential backoff, dead after
  `WASP_NOTIFY_MAX_ATTEMPTS`, audited), `retry_delivery()`, beat task plus enqueue after a commit that queued mail.
- Producers: alert raised/overdue/escalated/reopened (scan.py), acknowledgement, resubmission, clarification,
  stage entered or sent back, assignment, milestone recorded, decision. Empty recipient set records `notification_skipped`.
- API `/notifications*` (own messages only), admin outbox, retry, dev-mailbox outage switch (dev only).
- UI: bell with ink unread badge, `/notifications` page, admin Delivery tab (counts, failed/dead with retry,
  simulate outage, dev mailbox preview, nobody-to-tell list). `preflight` reports the outbox.

### Sprint 5 (journey, next action): done
- `journey.py`, `validity.py`, `api/journey.py`: next-action, journey, pending-tasks, document-validity.
  Unreadable, low-confidence or missing dates are `unreadable`, never valid.
- UI: `CaseJourney` (ui.tsx; vertical below 1024px), `NextActionCard` replaces the old "Next step" strings,
  `ValidityPanel` (links to `/documents/:id?fact=`), `TaskList` on the overview for staff and institutions.

### Fixes from feedback-002
- Institution next-step text now keyed on owner and stage (next-action card; regression test).
- Past visit dates rejected (422). Review SLA only for reviewer stages; committee officer gets
  `committee_stage_sla`, suppressed while a milestone alert covers the same pressure.
- `complete` flag true after leaving the stage. Committee panel reads "N findings flagged at scrutiny, all reviewed".
- Institutions get `overridden: true` only; no admin name or reason in routing or in the timeline.
- Sentence-case hints in `NEXT_STEP`.

## Known Issues / Not Done
- Sprints 6 (public portal) and 7 (reports, committee story in `rehearse`) not started.
- The upcoming-visit alert still resolves once the visit day passes unrecorded (deliberate).
- Pytest: 203 passed (about 6 minutes).

## Seeded state (dev stack)
One case at the EVC stage, claimed by committee@wasp.dev, visit scheduled in 4 days, certificate expiring in 30 days.
Logins (password `wasp1234`): institution@, reviewer@, reviewer2@, committee@, admin@wasp.dev.
To see retries: Notifications > Delivery > Simulate a mailbox outage, claim or assign a case; backoff is 60 s doubling,
so set `WASP_NOTIFY_BACKOFF_SECONDS=1` for a fast demo.

## Dev Server
- URL: http://127.0.0.1:5173 (API http://localhost:8000/api), running via docker compose.
