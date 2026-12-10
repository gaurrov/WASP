# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

WASP: AICTE approval scrutiny (SIH26262). FastAPI + Celery + LangGraph backend, React frontend,
all run with Docker Compose. README.md has the module reference; docs/DEMO.md the demo script.

## Running things

- Run all backend commands **inside the container**: `docker compose exec backend <cmd>`
  (pytest, ruff, alembic, `python -m app...`). Host-side Python tooling isn't set up and native
  wheels can be blocked on Windows hosts.
- The worker and beat don't auto-reload: `docker compose restart worker beat` after backend
  changes, or tasks run old code.
- New backend dependency: `cd backend && uv add <pkg>`, then `docker compose build backend` (the
  worker and beat share the `wasp-backend:dev` image; rebuilding only one causes import errors).
- Lint: `docker compose exec backend sh -c "ruff check . && ruff format --check ."` (line length 100).
  Frontend: `cd frontend && npm run build` (typecheck + build); there is no ESLint/Prettier.
- End-to-end check against the running stack: `docker compose exec backend python -m app.demo rehearse --times 3`
  (resets first, ends seeded). `python -m app.demo preflight` diagnoses a broken stack.

## Database and tests

- After changing a model: `alembic revision --autogenerate -m "..."`, then **read the generated
  migration** (pgvector columns, `server_default`s for non-null columns on existing tables), then
  `alembic upgrade head`. CI runs `alembic check`, so model/migration drift fails the build.
- LangGraph's `checkpoint*` tables are excluded from Alembic via `include_object` in `alembic/env.py`.
- Tests use a separate `wasp_test` database and `wasp-test` bucket and run Celery tasks eagerly
  (set up in `tests/conftest.py`), so upload → extraction → workflow runs synchronously in tests.
  Tables (including checkpoints) are truncated after each test; rules are re-synced before each.
- `tests/fixtures.py` regulation PDF is invented test data. Never load it, or anything like it,
  as a real regulatory source.

## Domain rules (don't break these)

- AI extracts, deterministic rules decide, humans approve. No code path may set an application
  to approved, rejected or closed except a competent authority's decision (final or on appeal)
  through the workflow. Reviewers and committees only recommend.
- Missing or unreadable evidence is `unable_to_determine` or `needs_review`, never `pass`.
- Rules are versioned in `backend/app/rules/rules.yaml`: change logic or numbers by adding a new
  version, not by editing an existing one. AICTE-norm rules start as `draft` and are verified
  against a handbook clause by an admin. Never invent APH clause numbers or norms; the official
  APH 2024-27 is not yet loaded and current numbers are marked unverified in `norm_note`.
- Every finding must keep its provenance (`evidence_fact_ids`, `source_chunk_ids`); every state
  change goes through `record_event()` in the caller's transaction.
- Workflow nodes that call `interrupt()` must do nothing else: LangGraph re-runs the paused node
  on resume, so side effects belong in separate nodes (see `app/workflow/graph.py`).
- Synthetic data must stay deterministic (seeded RNGs, including image noise). Unseeded noise
  once made OCR results, and the demo, flaky.

## Frontend

- Must work offline: no CDN assets. Fonts and icons are npm packages (`@fontsource-variable/...`,
  `lucide-react`) bundled by Vite.
- Use the tokens in `src/index.css` and primitives in `src/components/ui.tsx` rather than raw
  Tailwind colours. Stamp violet (`stamp`) is reserved for decisions, focus and selected evidence.
- UI copy: plain sentence case, no ALL-CAPS labels.

## Git

- Work on a `feat/...` or `fix/...` branch, open a PR with `gh`, wait for CI, merge with a merge
  commit (not squash).
