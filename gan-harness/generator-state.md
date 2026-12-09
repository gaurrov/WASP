# Generator State: Iteration 004

## What Was Built
Sprints 1 to 5 as before, plus Sprints 6 and 7.

### Sprint 6 (public portal): done
- `app/api/public.py` (no sign-in, mounted at `/api/public`): `institutions` (q, state, academic_year,
  limit clamped to 50, offset), `institutions/{aicte_id}`, `track`, `stats`. Explicit allow-list response
  models; `app/public.py` builds them. Only institutions with an approved application. Tracking returns a
  coarse step and a date only; a wrong pair, an unknown reference and a draft all give the same 404.
- `app/ratelimit.py`: per-IP fixed window (Redis, injectable store, fails open), `WASP_PUBLIC_RATE_LIMIT_PER_MINUTE`
  (60), 429 with `Retry-After`. Uses the socket address, not `X-Forwarded-For`.
- Frontend: `/verify` and `/verify/:aicteId` outside `RequireAuth` and the staff rail (`PublicShell`), search,
  state filter, paging, "Track an application", disclaimer in the footer, login-page link. Offline.
- Tests (`tests/test_public.py`): allow-list shape, raw-text leak check, pending/rejected/clarification/draft never
  appear, wildcard and unicode search, limit clamp, tracking mismatch equals unknown, rate limit, fail open.

### Sprint 7 (reports, demo, hardening): done
- `app/api/reports.py`, `app/reports.py`: `applications.csv`, `alerts.csv`, `audit.csv`, `summary`, admin `audit-log`.
  UTF-8 with BOM, fixed columns, formula prefixes quoted, each export audited as `report_exported`. Committee
  officers see only cases they can see; institutions get 403.
- Region: migration `users.region`; `?state=` on queues, analytics, applications and reports; the Reports page
  starts on the user's region and can be widened. Seed puts reviewer@ and committee@ in Tamil Nadu.
- Frontend `/reports` (filters, downloads, summary tables, admin audit log paged and filtered), nav link.
- `app/demo/committee.py`: second story run by `rehearse` after the first (derived route, claim, four milestones,
  advance, approval, notification delivered, public lookup). `load --story committee --stage S`.
- Preflight: committee stage templates and officer, public portal.
- README (module and API reference, config, regions, "How to add a new process", limitations updated) and
  docs/DEMO.md (public and reports run sheet, second run sheet).

## Fixes from feedback-003
- Visit or hearing can't be recorded as done before its booked day (422 naming the date); tests updated.
  The seeded case books the visit for today so the demo can complete it truthfully.
- Dead letters demonstrable live: admin "Try now (dev)" on a retrying delivery makes one counted attempt
  (`POST /notifications/deliveries/{id}/attempt`, dev only, 403 otherwise). Rows show "n of 5 attempts used".
- Stamp violet removed from ordinary links (new `link` token); institutions no longer see "Unassigned";
  the bell sits in the 375px bar; the Delivery tab is `?tab=delivery`; journey and next-action share one
  due date (`milestone_due`). Also fixed: dashboard overflowed at 375px (grid without `grid-cols-1`).

## Known Issues
- The upcoming-visit alert still resolves silently when the visit day passes unrecorded (deliberate).
- Simulated-date scans persist; `rehearse` or `load` resets them. `rehearse` resets before each run and ends seeded (no reset after the last run); `load --keep` skips the reset.
- Average days per stage reads 0 on fresh demo data (everything happened minutes ago).

## Migrations
- `20261209_1309eba4d535_users_region.py`: nullable `users.region`, up/down clean, `alembic check` clean.

## Seeded state (dev stack)
Main story at `approved` (ABC Institute listed publicly) plus the committee story at `visit_booked`: a 300-seat
extension (2027-28) on the expert-visit route, claimed by committee@wasp.dev, visit booked for today.
Logins (password `wasp1234`): institution@, reviewer@, reviewer2@, committee@, admin@wasp.dev.

## Dev Server
- URL: http://127.0.0.1:5173 (API http://localhost:8000/api), running via docker compose.
