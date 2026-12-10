---
name: rehearse
description: Run the WASP demo preflight and scripted end-to-end rehearsal against the running Docker stack, then report pass/fail per stage with timings. Resets demo data.
disable-model-invocation: true
---

Rehearse the live demo against the running stack. `$ARGUMENTS` is the number of runs (default 3).

1. Make sure the stack is up: `docker compose ps`. If the backend, worker or beat aren't running,
   start them with `docker compose up -d` and wait for `curl -sf localhost:8000/api/health`.
2. If backend code changed since the worker last started, run `docker compose restart worker beat`
   first: the worker doesn't auto-reload, and a stale worker is the most common false failure.
3. Run the preflight: `docker compose exec backend python -m app.demo preflight`.
   - A `FAIL` line stops the rehearsal. Report which check failed and the suggested fix
     (e.g. "run `python -m app.demo prefetch`" for missing demo documents).
   - The `Handbook` warning is expected until the APH is loaded; don't treat it as a failure.
4. Run `docker compose exec backend python -m app.demo rehearse --times <N>`.
   It resets demo data (applications, documents, findings, alerts) before each run; users,
   rules and handbook sources are kept. Warn the user about this before running if they may
   have demo data they care about.
5. Report, briefly:
   - runs passed out of N, and planted issues caught (expected 6/6);
   - per-stage timings, flagging any stage above 15 s;
   - for a failure: the stage, the assertion message, and the likely cause. Check
     `docker compose logs worker --since 5m` for "Slow case event" warnings and tracebacks
     before guessing.
6. Leave a usable state: offer `python -m app.demo load --stage draft` so the presenter starts
   from a preloaded application (docs/DEMO.md, section 2).

To prove offline readiness instead, the user can ask to rehearse with
`docker compose -f docker-compose.yml -f docker-compose.offline.yml up -d --force-recreate` first.
After that, recreate with the default compose file to restore internet access.
