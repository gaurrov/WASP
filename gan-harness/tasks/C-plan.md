# Task C plan (ECC planner): tamper-evident audit trail

Each case gets its own hash chain of `workflow_events`. Events with no case (`application_id IS NULL`) share one extra chain, called "global". All hashing goes through `record_event()` (`backend/app/audit.py:9-29`). No code builds a `WorkflowEvent(` anywhere else.

## Design
- **Concurrency.** Writers to the same chain are serialised with `pg_advisory_xact_lock(hashtext(:key))`, where key = `str(application_id)` or `"global"`. The lock is released at commit or rollback.
- **Order.** A new `seq` column fixes the order. `created_at = now()` is the transaction start time, so it can't order events within one transaction.
- **Canonical form.**
  - `json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)` over `{id, application_id, seq, event_type, from_status, to_status, actor_id, payload, created_at}`.
  - UUIDs are written as `str`, and `created_at` as `astimezone(UTC).isoformat(timespec="microseconds")`.
  - `hash = sha256((prev_hash + canonical).encode()).hexdigest()`, and the first event's prev hash is `"0"*64`.
- **Values set in Python.** `id` and `created_at` are set in Python (`uuid4()`, `datetime.now(UTC)`) so the hash can be computed before the flush.

## Step 1: model, writer, migration
1. **Model.** Add to `WorkflowEvent` (`backend/app/models/compliance.py:77-90`):
   - `seq: Mapped[int] = mapped_column(BigInteger)`
   - `prev_hash: Mapped[str] = mapped_column(String(64))`
   - `hash: Mapped[str] = mapped_column(String(64))`
   - All three are NOT NULL, with no server default.
2. **Writer (`backend/app/audit.py`).**
   - Add `canonical(event) -> str` and `event_hash(prev, event) -> str`. They take any object with these attributes, so the migration can use them too.
   - In `record_event`:
     - Take the lock.
     - Read the tail with `select(seq, hash) ... order_by(seq.desc()).limit(1)`. Autoflush makes earlier events from the same transaction visible here.
     - Build the event with explicit id, created_at, `seq = tail+1`, prev_hash and hash.
   - Add `verify_chain(db, application_id) -> {"intact", "checked", "head_hash", "broken": None | {"event_id", "seq", "expected", "stored"}}`. It reports the first event where `prev_hash != previous.hash` or `hash != recomputed`.
3. **Migration.** Autogenerate, with down_revision = current head (check it).
   - Hand-edit to add the columns as nullable.
   - Backfill in order `application_id NULLS FIRST, created_at, id` per chain, using `app.audit.event_hash`.
   - Then set all three columns to NOT NULL. Downgrade drops them.
   - Run `alembic upgrade head` and `alembic check`.

## Step 2: verify endpoint
In `backend/app/api/reports.py`, after `audit_csv`, add `GET /reports/audit/verify?application_id=`.
- **Access.** Copy it from `audit_csv`. Any Staff who can open the case may check it (`load_application`, 404 otherwise). With no id, only admins may call it (403 for others).
- **Per case.** Run `verify_chain`. Also re-hash each Document of the case: `get_s3().get_object(...)`, then `hashlib.sha256` compared with `Document.sha256`. Return `documents: {checked, mismatched: [{id, filename}]}`.
- **Admin, whole log.** Run `verify_chain` on each distinct application_id plus the null chain. Return the first break and the chain and event counts. This mode does not re-hash documents.
- Add the comment `# shortcut: loads every event; paginate per chain if the log passes ~1e5 rows.`
- The endpoint only reads, so it is not audited.

## Step 3: frontend
1. **`frontend/src/reports.ts`.**
   - Add an `IntegrityResult` type and `verifyAudit(applicationId?)`.
   - Rename `downloadCsv` to `downloadReport` (2 call sites in ReportsPage) and use it for the zip too.
2. **`frontend/src/components/WorkflowPanel.tsx`.** Add an exported `IntegrityCheck({ applicationId? })`.
   - It is a `Button size="sm"` labelled "Verify integrity" that runs a `useMutation`.
   - Intact: `<Pill tone="pass">Intact: N events, M documents match</Pill>`.
   - Broken: `<Pill tone="fail">Broken at event N</Pill>` with a Notice showing the event id and the expected and stored hashes (first 12 characters each).
   - No stamp colour, sentence case.
3. **`Timeline`.**
   - Add an `actions` prop on `<Panel title="Audit trail">`.
   - In `pages/ApplicationDetail.tsx` (~351), pass `actions={!isInstitution && <><IntegrityCheck applicationId={app.id}/><Button>Evidence pack</Button></>}`.
4. **`pages/ReportsPage.tsx`.** Put `<IntegrityCheck />` next to the audit "Export (CSV)" button. That panel is admin only.
5. Run `npm run build`.

## Step 4: evidence pack
Add `GET /reports/applications/{application_id}/evidence-pack.zip?files=false` in `backend/app/api/reports.py`. Access is Staff + `load_application`.
- **Audit first.** Call `record_event(db, "evidence_pack_exported", application_id=..., actor_id=user.id, files=files)` and commit, the same order as the existing `download()`.
- **Zip contents.** Build it in memory with `zipfile`:
  - `case.json`: `build_detail(db, app, user).model_dump(mode="json")`
  - `events.json`: every column, including seq, prev_hash and hash, ordered by seq
  - `findings.json`: rule_code, version, status, severity, reason, evidence_fact_ids, source_chunk_ids, is_current, details
  - `documents.json`: id, filename, doc_type, sha256, is_current
  - `verification.json`: the `verify_chain` result
  - `files/{doc.id}-{PurePath(doc.filename).name}`, only when `files=true`
- **Response.** A `StreamingResponse` with `Cache-Control: no-store` and the filename `wasp-evidence-{reference}-{date}.zip`.
- Add the comment `# shortcut: in-memory zip; stream to a temp file if packs with files exceed ~100 MB.`

## Step 5: demo
1. **`backend/app/demo/ops.py`.**
   - Add `tamper(application_id=None, undo=False)`:
     - Call `require_dev()`. The default case is the newest application.
     - Tamper: `UPDATE workflow_events SET payload = payload || '{"tampered": true}'` on the case's `application_decided` event, or its middle event.
     - Undo: `payload - 'tampered'`.
     - Print the `verify_chain` result.
   - Add `tamper_check(app_id)`: assert intact, tamper, assert the break is at that event, undo, assert intact.
2. **`backend/app/demo/__main__.py`.**
   - Add a `tamper` subparser (`--application`, `--undo`) and its dispatch, and update the docstring.
   - Have `rehearse` call `ops.tamper_check(<demo app id>)`.
3. **`docs/DEMO.md`.**
   - Add an "Optional: tamper-evident audit trail (~1 min)" section:
     - Verify integrity shows intact.
     - Run `docker compose exec backend python -m app.demo tamper` and verify again: broken at event N.
     - Download the evidence pack.
     - Run `tamper --undo`.
   - Add a Q&A line: "This detects edits and deletions inside a chain. Removing the last events can't be detected without an external anchor."

## Tests (`backend/tests/test_audit_chain.py`, reusing the helpers in `tests/test_reports.py`)
- **Chain basics.**
  - A submitted case is intact, seq runs 1..n, and prev_hash links each event.
  - Several `record_event` calls in one session before commit still chain correctly.
  - Null-application events form their own valid chain.
  - A float or nested payload round-trips through JSONB with the hash unchanged.
- **Tampering.**
  - Editing a payload with raw SQL reports that event id and the expected and stored hashes.
  - Deleting a middle row breaks the next link.
- **Endpoint access.**
  - Institution gets 403. A committee officer on a case they can't see gets 404.
  - Whole log: reviewer gets 403, admin gets 200.
  - A changed `Document.sha256` shows up in `mismatched`.
- **Evidence pack.**
  - The zip has the 5 JSON files and documents.json shas match.
  - `files=true` includes the file bytes.
  - An `evidence_pack_exported` event is recorded and is the last event in `events.json`.
- **Demo.** `tests/test_demo.py`: `tamper` refuses to run outside dev.

## Risks
- **JSONB round-trips.** Payload numbers that don't round-trip through JSONB would show as false tampering, so test them.
- **Autoflush.** It now runs earlier in `record_event`, which flushes the caller's other pending objects sooner. Run the full suite.
- **Deadlocks.** Locks taken across chains in different orders can deadlock. Acceptable.
- **Removing the last events** can't be detected without an external anchor.
