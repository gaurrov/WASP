# Evaluation rubric: WASP case-management delta

Score each criterion 1 to 10 (half points allowed), write one or two sentences of evidence per score, then compute
the weighted total. **Pass threshold: 7.0 weighted.** Any hard-constraint violation (section below) caps the
affected criterion at 4 and the overall result at "fail" regardless of the weighted score.

Spec: `gan-harness/spec.md`. Score only what the current sprint (and earlier sprints) promised; list unfinished later
sprint items as "not yet due", do not penalise them. Regressions in earlier sprints always count.

| Criterion | Weight |
|---|---|
| Functionality | 0.40 |
| Craft | 0.25 |
| Design | 0.20 |
| Originality | 0.15 |

Weighted = 0.40 F + 0.25 C + 0.20 D + 0.15 O.

## Hard constraints (fail the iteration if any is violated)

1. Anything sets an application to approved or rejected other than a reviewer `decide` through the workflow
   (grep for `ApplicationStatus.APPROVED` and `REJECTED` assignments; EVC recommendation, committee advance, routing,
   notification and public code must not touch them).
2. Missing or unreadable evidence rendered as pass, valid or current (for example an unreadable `valid_until` shown
   as valid).
3. An existing rules.yaml rule version edited instead of a new version added; an invented APH clause number; a norm
   marked verified without the admin flow; routing entries not marked provisional with a `norm_note`.
4. A state change without `record_event()` in the same transaction; findings losing `evidence_fact_ids` or
   `source_chunk_ids`.
5. A LangGraph node that calls `interrupt()` and does anything else.
6. Unseeded randomness in synthetic data.
7. Frontend uses a CDN asset, raw Tailwind colours instead of tokens, ALL-CAPS labels, or stamp violet outside
   decisions, focus and selected evidence.
8. Model change without a migration, or `alembic check` failing.
9. Data leak: a role sees another institution's case, the institution sees EVC reports or recommendations, the committee
   officer sees out-of-stage cases, the public API returns any non-allow-listed field. Invisible resources must be 404,
   not 403.

## Anchors

### Functionality (0.40): features work end to end in the running app, matching the deck flow

- **3**: Sprint features are mostly API stubs or the UI errors on the main path; a role cannot complete its flow; existing
  demo story or test suite is broken.
- **5**: Main path works for one role, but important branches fail (permissions only hidden in the UI, gates bypassable via
  API, notifications created but never delivered, queue contents wrong for a role). Some regressions.
- **7**: Every acceptance criterion for the current sprint works through the UI and the API for the roles involved;
  server enforces permissions and gates; edge cases listed in the spec mostly handled; existing suite and `rehearse` pass.
- **9**: Everything in 7 plus the deck flow chains across sprints without manual database fixes (for example overdue
  milestone -> alert -> notification -> retry after failure -> resolved when completed); concurrency and idempotency hold
  (double claim, double delivery, repeated scan); the audit trail reads as a coherent story; the committee story in
  `rehearse` passes 3 times in a row.

### Craft (0.25): code quality, tests, lint, migrations, rule compliance

- **3**: Lint or build fails, migration missing or hand-wrong, tests absent for new logic, copy-pasted logic, TODOs in
  critical paths.
- **5**: Builds and lints, but tests only cover happy paths, migrations not reviewed (missing server defaults), authorisation
  repeated ad hoc per endpoint, magic numbers instead of settings.
- **7**: New tests cover the acceptance criteria including negative permission cases; migration is clean and reversible;
  settings documented; single sources of truth (`owner_of`, `notify`, `ensure_stage_milestones`); no hard-constraint
  violations; docs updated for what was built.
- **9**: Everything in 7 plus tests for concurrency and failure paths, allow-list tests that fail on accidental exposure,
  deterministic tests (no sleeps, no wall-clock flakiness), small focused functions, README, DEMO and CLAUDE-compatible
  conventions all consistent, `preflight` extended.

### Design (0.20): UI quality and consistency with the existing system

- **3**: Visibly foreign look (new colours, card grids, inconsistent spacing), no empty, loading or error states,
  unusable below 1024px.
- **5**: Uses tokens mostly but ad hoc components duplicate `ui.tsx` primitives; some states missing; copy inconsistent
  (title case, all-caps); focus states poor.
- **7**: New screens look like they were always part of WASP; primitives reused or added to `ui.tsx`; empty, loading and
  error states present; sentence-case plain copy; keyboard focus visible; responsive at 375, 768 and 1280 px widths;
  stamp violet used correctly.
- **9**: Everything in 7 plus considered details: journey and queue are scannable at a glance, due chips use tone
  consistently, forms validate inline with helpful messages, long lists remain legible, reduced-motion respected,
  accessible names on icon buttons and badges, the public portal reads clearly to a non-expert.

### Originality (0.15): fit to the problem, not generic

- **3**: Generic ticketing UI (kanban board, assignee avatars) with AICTE words pasted on; the repo's ethos ignored.
- **5**: Correct features but generic treatment; EVC is just "another status"; notifications are a plain toast list.
- **7**: Features reflect the regulator's reality: EVC visit milestones with advisory recommendations, queue ownership by
  stage, provisional routing with notes, public data minimisation, evidence links from validity rows.
- **9**: Everything in 7 plus ideas that make the deck's promise tangible without breaking constraints: for example a
  journey that doubles as audit view, next-action text written in the institution's language, a dev mailbox that proves
  delivery offline, a routing preview that explains itself.

## Checklist to run each iteration

Environment: Docker stack up (`docker compose ps` all healthy), web http://localhost:5173, API
http://localhost:8000/api (docs at http://localhost:8000/docs). Demo logins (password `wasp1234`): institution@wasp.dev,
reviewer@wasp.dev, admin@wasp.dev, and from Sprint 2 committee@wasp.dev and reviewer2@wasp.dev. Restart `worker` and `beat`
after backend changes (`docker compose restart worker beat`).

### A. Automated gates (all must pass)

```
docker compose exec backend pytest -q
docker compose exec backend sh -c "ruff check . && ruff format --check ."
docker compose exec backend alembic check
docker compose exec backend alembic upgrade head
cd frontend && npm run build
docker compose exec backend python -m app.demo preflight
docker compose exec backend python -m app.demo rehearse --times 1
```

From Sprint 7 onward also run `rehearse --times 3` once. Record pass or fail and any failing test names. A failing gate caps
Craft at 4.

### B. Static review (5 minutes)

- `git diff main --stat` and skim new migrations: nullable or server_default on non-null columns, index on FKs, downgrade works.
- grep constraints: `ApplicationStatus.APPROVED|REJECTED` assignments, `interrupt(` nodes, `record_event` next to every status or
  assignment change, raw colour classes (`bg-red-`, `text-blue-`, `#` hex in tsx), `cdn`, uppercase class on labels.
- New endpoints use `require_roles` or `load_application` visibility; response models are explicit (especially public).

### C. Role walk-through in the browser (Playwright, or API with curl if no browser)

Run only the parts that exist for the current sprint.

1. **Institution** (institution@wasp.dev): create an application. Confirm there is no route selector, the "Where this will go"
   panel shows the derived route with a provisional badge (S1). Upload a minimal document set (or `python -m app.demo load
   --stage draft`), submit. Confirm next-action card, journey, document validity, "visit" notice and notifications bell as sprints
   land. Try opening an id belonging to nothing visible: expect a 404 page, not data.
2. **Reviewer** (reviewer@wasp.dev): Work queue tabs show the new case under Unassigned (S2); claim it; as admin or reviewer assign to
   reviewer2; review findings; request a clarification and confirm the institution is notified (S4); after resubmission, advance to
   EVC (needs reviewed findings). Confirm the reviewer cannot be bypassed: call `POST /applications/{id}/decision` while in EVC and
   expect 409.
3. **Committee officer** (committee@wasp.dev, S2+): sees only committee-stage cases; findings read-only; no approve, reject, review or
   clarify controls; API calls to those endpoints return 403 or 404. Complete milestones in order (S3), try out of order (expect 409),
   try to advance early (409 listing missing milestones), advance when complete. Confirm the recommendation `does_not_support` does not
   change the status.
4. **Institution again**: sees visit date and done/pending only; `GET /documents/{id}/content` of the EVC report returns 404; recommendation
   never appears.
5. **Reviewer**: sees "EVC recommendation (advisory)", approves with a reason. Audit trail shows route, assignment, milestones, stage
   advance, decision.
6. **Admin** (admin@wasp.dev): override route with reason (S1); Alerts page scan with a simulated date to push an EVC milestone overdue and a
   certificate expiry (existing feature); Notifications > Delivery shows queue health; break the channel (set the failing channel via the
   documented env or test hook), see retries then dead, fix and retry (S4); Reports CSV download and open it, check injection escaping and that
   the export appears in the audit trail (S7).
7. **Logged out** (S6): `/verify` finds the approved demo institution; the JSON from `/api/public/institutions` has only the allow-listed
   fields; a pending or rejected case never appears; `/api/public/track` with a wrong AICTE id returns the same 404 as an unknown reference;
   a burst of 80 requests hits 429.
8. Resize to 375, 768 and 1280 px on the queue, case file and notification pages; tab through forms for focus visibility.

### D. Regression spot checks

- Existing demo story: `python -m app.demo load --stage approved` then open the application as reviewer; the evidence viewer click-through,
  clarification loop, "Round 2: re-checked 3 of 7 rules" and the alert renewal flow still behave as in `docs/DEMO.md`.
- Offline: no network requests to external hosts in the browser network log.

## Output format for the evaluator

```
Sprint under test: N
Gates: pytest [pass/fail + count], ruff [..], alembic check [..], build [..], rehearse [..]
Hard constraints: [none violated | list]
Functionality: x/10 - evidence
Craft: x/10 - evidence
Design: x/10 - evidence
Originality: x/10 - evidence
Weighted: x.xx  -> PASS (>= 7.0) / FAIL
Blocking issues (must fix next iteration), numbered, each with how to reproduce
Non-blocking improvements
Not yet due (later sprints)
```
