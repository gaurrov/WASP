# Task L plan (ECC planner): fix the remaining demo reliability issues

The paths in this plan are relative to the repo root.

## 1. Demo seed: `--keep` is ignored and `rehearse` ends on an empty database
- **Root cause.**
  - `backend/app/demo/__main__.py:61` has an unconditional `ops.reset()` in the committee branch. Lines 55-56 already handle `--keep`.
  - `__main__.py:109` resets after the last rehearsal, which empties `/verify`.
  - `ops.reset()` (`app/demo/ops.py:37`) leaves the Redis outage flag set.
- **Change.**
  - Delete `__main__.py:61` and `:109`. Each run still resets at the start (line 86).
  - Add `set_outage(False)` (from `app.notifications.channels`) to `ops.reset()`.
  - Docs: update README (~:328), docs/DEMO.md, CLAUDE.md ("(it resets demo data)" becomes "(resets first, ends seeded)") and `gan-harness/generator-state.md`.
- **Tests** (`backend/tests/test_demo.py`):
  - `test_load_committee_keep_does_not_reset`: monkeypatch `sys.argv`, make `ops.reset` a counter, and stub `committee.run` to return `SimpleNamespace(app_id=1)`. Expect `main() == 0` and 0 resets.
  - `test_rehearse_resets_only_before_each_run`: stub `scenario.run` and `committee.run` to return `timings={}` and `detected={}`. Expect `rehearse(2) == 0` and exactly 2 resets.
  - `test_reset_clears_the_outage`: `set_outage(True)`, then `ops.reset()`, then assert `not outage_active()`.

## 2. Test isolation
- **Redis outage flag.** The autouse fixtures already swap in in-memory stores. No change needed.
- **Two pytest runs on `wasp_test`.**
  - Turn the session fixture `test_database` (`conftest.py:42`) into a yield fixture.
  - Keep the admin connection open. If `SELECT pg_try_advisory_lock(26262)` is false, call `pytest.exit("Another pytest run is using wasp_test; wait for it to finish.", returncode=3)`.
  - Otherwise `yield`, then close the connection and dispose the engine.
  - Verify by hand with two runs at once.
- **Mixed clocks.**
  - The app uses `datetime.now(UTC).date()` (`app/api/milestones.py:219,240`). The tests use `date.today()`: `conftest.py:135`, `test_milestones.py:144,158,188,189,588,592,604,619` and `test_demo.py:53`.
  - Add `utc_today()` to `conftest.py` and use it in all of those places.
  - Switch `app/demo/committee.py:156,166` to `datetime.now(UTC).date()`.

## 3. `/public/track` 404 loses `Cache-Control: no-store`
- **Root cause.** `app/api/public.py:129` sets the header on the injected Response, but the `HTTPException` at :132 drops it.
- **Change.** Add `headers={"Cache-Control": "no-store"}` to that `HTTPException`.
- **Test.** In `tests/test_public.py::test_a_tracking_mismatch_is_the_same_as_unknown`, assert that every answer has `cache-control == "no-store"`.

## 4. Rate limiter: trusted proxies
- **Change.**
  - Add `trusted_proxies: list[str] = []` to `app/config.py`, next to `public_rate_limit_per_minute`.
  - Rewrite `client_ip` (`app/ratelimit.py:66`). Use `peer = request.client.host`. Only when `peer` is in `trusted_proxies`, walk `X-Forwarded-For` from the right and return the first hop that isn't a trusted proxy. Otherwise return `peer`.
  - Add the comment: `# shortcut: exact IP match, no CIDR ranges; switch to ipaddress networks if a proxy pool needs them.`
- **Tests** (`tests/test_public.py`):
  - With the default setting, two requests with different X-Forwarded-For values share one bucket.
  - With `monkeypatch.setattr(get_settings(), "trusted_proxies", ["testclient"])`, they get two buckets keyed by the forwarded IPs.

## 5. Reports (`app/reports.py`)
- **Export.** At :170, replace the after-the-fact slice with `.order_by(Application.created_at).limit(MAX_ROWS)` in the query.
- **`average_days_per_stage` (:293).**
  - Key rows by `status_label(status)`, so `submitted` and `processing` merge into one row. Sum the days per case: `{label: {app_id: days}}`.
  - Set `cases = len(per_case)` and `average_days = sum / len`.
  - Set `stage` to the lowest-`STATUS_ORDER` status in the row and sort by it.
  - Return `round(avg, 4)`.
- **Frontend** (`frontend/src/pages/ReportsPage.tsx`).
  - At ~:166, format the value: `d >= 1 ? \`${d.toFixed(1)} days\` : d*24 >= 1 ? \`${Math.round(d*24)} h\` : "Under an hour"`.
  - Rename the header and title to "Average time" and "Average time in each stage".
- **Test** (`tests/test_reports.py:146`): stage labels are unique, and `stages["submitted"]["cases"] == 1`.

## 6. Stamp violet on the logo mark
- **Change.** Replace `text-stamp` with `text-ink` on `<Mark>` in `frontend/src/components/Layout.tsx:90`, `PublicShell.tsx:14` and `pages/Login.tsx:80`.
- **Check.** Afterwards, `grep -rn "text-stamp" frontend/src` should show only the decision badge in `ui.tsx`.

## Final check
- `ruff check . && ruff format --check .`
- `pytest -q`, run twice in a row.
- `npm run build`.
- `python -m app.demo rehearse --times 3`, after which `/verify` should list ABC Institute.
