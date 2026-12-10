# Task F plan (ECC planner + database-reviewer): illustrative fee and security-deposit ledger

**Hard rules.**
- **Illustrative amounts only.** Every amount is a placeholder, not AICTE's fee schedule: `status: provisional` plus a `norm_note`, shown on every screen and in the README.
- **Integer paise.** Money is stored as integer paise (BigInteger), never a float.

## 1. Fee schedule: `backend/app/fees.yaml` (new) and `backend/app/fees.py` (new)
- **Format.** Copy the layout of `routing.yaml`.
  - Each entry has `code`, `version`, `status` (active or draft), `application_type`, `fee_paise`, `deposit_paise` and `norm_note`.
  - One entry per type in `APPLICATION_TYPES`. Priced per type only.
  - Header comment: "ILLUSTRATIVE AMOUNTS, NOT AICTE'S FEE SCHEDULE."
- **`fees.py`.** Mirror `routing.py` (~131-188).
  - `_parse` rejects a missing `norm_note` and any amount that isn't a non-negative int. Floats, bools and strings raise ValueError.
  - `parse_schedule` rejects a duplicate (code, version).
  - `load_schedule()` uses `@lru_cache`.
  - `current_for(type)` returns the latest active version.
  - `by_version(code, version)` returns an exact version. Published versions are never edited.
- **No backend currency formatting.** The API and CSV carry integer `*_paise`.

## 2. Model: `backend/app/models/fees.py` (new)
- **Registration.** Register it in `models/__init__.py` and add a `FeeKind` StrEnum to `models/enums.py`.
- **Migration.** Autogenerate it on top of the current head.
- **Table `fee_entries`.** It uses IdMixin plus its own `created_at` (server_default now). No TimestampMixin and no `updated_at`.
  - `application_id` (FK, not null)
  - `seq` Integer (not null)
  - `kind`: `str_enum(FeeKind)`, one of fee_due, payment_received, refund, deposit_held, deposit_released, adjustment
  - `amount_paise` BigInteger (not null)
  - `reference` String(64) and `idempotency_key` String(64)
  - `schedule_code` String(32) and `schedule_version` Integer, nullable, set on fee_due and deposit_held
  - `reason` Text
  - `actor_id` (FK users, nullable)
- **Constraints.**
  - `UniqueConstraint(application_id, seq)`.
  - `UniqueConstraint(application_id, idempotency_key)`. NULLs are allowed more than once.
  - `CheckConstraint("amount_paise <> 0 AND (kind = 'adjustment' OR amount_paise > 0)")`. Only adjustments carry a sign; positive increases what's owed.
- **Append-only trigger.** Hand-written in the migration with `op.execute`: `fee_entries_immutable()` raises `BEFORE UPDATE OR DELETE ... FOR EACH ROW`. The downgrade drops it.
  - `alembic check` ignores triggers.
  - TRUNCATE, used by test cleanup, doesn't fire row triggers.
  - **Required:** `demo/ops.py` reset must add `"TRUNCATE fee_entries"` before `DELETE FROM applications`, or the reset will fail.
- **Integrity.** No second hash chain.
  - `append()` writes `record_event("fee_entry_recorded", entry_id, seq, kind, amount_paise, reference, schedule_version)` in the same transaction, so every amount lands in the hash-chained audit trail.
  - Reconciliation compares ledger rows with those events and flags `audit_mismatch`.

## 3. Ledger logic (`fees.py`)
- **`append(db, application, kind, amount, *, actor, reference=None, key=None, reason=None, schedule=None)`.**
  - Call `record_event` first. It takes the per-case advisory lock, which serialises writers.
  - Then `seq = max+1`, with the id assigned up front so the event can name it. Flush; the caller commits.
- **`summary(entries, application, now)`.**
  - `due` = fee_due + adjustments. `paid` = payments − refunds. `outstanding` = due − paid. `deposit` = held − released.
  - **Status:** `none` (no entries), `due` (outstanding > 0), `paid` (= 0), `overpaid` (< 0).
  - **Flags:**
    - `overdue`: due and `submitted_at + fee_due_days < now`.
    - `refund_pending`: overpaid, or a deposit still held on a rejected or closed case.
    - `audit_mismatch`.
- **`rows_with_running_balance(entries)`.** Used by the API and the CSV.
- **`config.py`.**
  - `fee_due_days: int = 30` and `fee_gates_approval: bool = False`, both provisional.
  - `payments_mode` / `payments_base_url` / `payments_api_key`, next to the other integration settings.

## 4. Flows
- **Submit.** In `submit_application` (`api/applications.py`), on first submission only, call `fees.raise_fee_due(db, application, user.id)` before the commit.
  - It records the schedule code and version.
  - It is skipped when there is no schedule entry or a fee_due already exists.
- **Deposit.** `fees.hold_deposit(db, app, actor)` uses the schedule version on the fee_due. Call it in two places, neither of which is an interrupt node:
  - `graph.py` `finalize`, when approved, before its `record_event`;
  - `decide_appeal` on overturn.
  
  Release is a manual admin entry.
- **Mock gateway.** New `backend/app/integrations/payments.py`.
  - `charge(application_id, key, amount_paise)` returns `{"mock": True, "reference": "MOCKPAY-"+sha256(f"{app}:{key}")[:12].upper(), "amount_paise"}`.
  - Add `"payments"` to `ADAPTERS` and `LABELS`.
- **Router.** New `backend/app/api/fees.py`, registered in `main.py`.
  - **`GET /applications/{id}/fees`.** Access goes through `load_application`, so an institution sees only its own cases.
    - Returns the entries with running balance, the summary, `norm_note` and `disclaimer`.
    - `can_pay` is true for an institution when the mode is mock and something is outstanding.
  - **`POST /applications/{id}/fees/pay`.** Institution only.
    - The `Idempotency-Key` header is required (8-64 chars; 422 otherwise).
    - Under the lock, look up (app, key) first. If the entry exists, return it with 200.
    - The amount is computed by the server as the outstanding balance; the client never sends it. Nothing outstanding gives 409.
    - Charge through `integrations.call(...)`, handling RateLimited (429) and None (502) as the DigiLocker endpoint does.
    - Then `append(payment_received)`. An IntegrityError race leads to a rollback and a re-read.
  - **`POST /applications/{id}/fees/entries`.** Admin only, with no new finance role.
    - Body: `kind` (payment_received, refund, deposit_released, adjustment), `amount_paise` (StrictInt, 1 to 10^12; non-zero for adjustment), `reference` (≤64), `reason` (5-500).
    - A release larger than the held deposit returns 422.
- **Approval gate.** In `api/workflow.py`, inside the approve branch:
  - If `get_settings().fee_gates_approval` and the summary status is `due`, return 409.
  - It defaults to off. Blocking a statutory decision on unverified placeholder amounts would let provisional config decide an outcome, and only the authority decides.
  - Say this in a comment and in the README.

## 5. Reconciliation and export
- **`reports.py`.**
  - `fee_rows(db, user, filters)` reuses `case_query` and loads the entries in one query, with no N+1.
  - `FEE_COLUMNS`: reference, institution, aicte_id, created_at, seq, kind, amount_paise, running_outstanding_paise, deposit_held_paise, schedule_version, payment_reference, actor, reason.
  - Integer paise only, because `safe_cell` would prefix a string like "-1250.00".
- **`api/reports.py`.**
  - `GET /reports/fees` (Staff, `?mismatches=true`): per-case status and flags.
  - `GET /reports/fees.csv` through `download()`: guarded, and recorded as `report_exported` with `report="fees"`.

## 6. Frontend
- **`frontend/src/fees.ts` (new).** Types, `fetchFees`, `payFee(id, key)` and `recordFeeEntry`.
- **`ui.tsx`.** `formatINR(paise)`: `Intl.NumberFormat("en-IN", {style: "currency", currency: "INR", maximumFractionDigits: 2, minimumFractionDigits: 0}).format(paise/100)`, which gives ₹1,25,000.
- **`components/FeesPanel.tsx` (new).**
  - A disclaimer Notice, an entries table with running balance, and a status Pill (paid → pass, due or overdue → review, overpaid or refund pending → fail).
  - **Pay (mock):** the idempotency key comes from `useState(() => crypto.randomUUID())`, so a double click reuses it.
  - **Admin form:** kind, amount in rupees (validated to at most 2 decimals, then `Math.round(x*100)`), reference, and a required reason.
  - Mount it in `ApplicationDetail.tsx` when the case is not a draft.
- **`ReportsPage.tsx`.** Add a "Fees (CSV)" download and a `FeeReconciliationPanel` like `LeaseRiskPanel`: a mismatch list with the disclaimer.
- Tokens and sentence case. No stamp violet.

## 7. Tests (`backend/tests/test_fees.py`, reusing the helpers in `test_integrations.py`)
- **Schedule.** Floats, bools, negatives and a missing `norm_note` are rejected. Every active entry is provisional and has a `norm_note`.
- **Submit.** One fee_due with the code and version. Resubmission adds none.
- **Versioning.** Monkeypatch `load_schedule` to add v2. The old entry keeps v1 and a new case gets v2. The deposit uses the fee_due's version.
- **Append-only.**
  - A raw UPDATE or DELETE raises (trigger).
  - No PUT, PATCH or DELETE route exists on `/fees` (scan `app.routes`).
- **Balances and states.** due → paid → overpaid → refund (paid); adjustment ±; a deposit held on approval becomes `refund_pending` after rejection or closure; overdue via `submitted_at` in the past.
- **Money.** `12.5` or `"100"` returns 422. Values above 2^31 round-trip.
- **Idempotency.** The same key twice gives one entry with the same reference. A new key after paying gives 409.
- **Access.**
  - Another institution gets 404 on GET and pay.
  - Reviewer and institution get 403 on `/fees/entries`; admin is OK.
  - Institution gets 403 on `/reports/fees*`.
- **Export.** A formula-looking reason gets the quote prefix. There is one `report_exported`, and the CSV running balance matches the summary.
- **Audit.** Each entry has a `fee_entry_recorded` event, `verify_chain` is intact, and a hand-edited row (trigger disabled in the test) is flagged `audit_mismatch`.
- **Gate.** With the flag off, an unpaid case is approved. With it on, 409.
- **Demo.** The reset still works with ledger rows present.

## 8. Docs
- **README.** A **"Fees and deposits (illustrative)"** section after the integrations section, with the disclaimer in bold, covering:
  - integer paise;
  - append-only (trigger plus audit cross-check);
  - the gate flag defaults to off, and why;
  - the endpoints.
  
  Add `fees.py`, `fees.yaml` and `api/fees.py` to the module reference and the settings to Configuration.
- **`docs/DEMO.md`.** An optional step:
  1. The institution pays (mock).
  2. The admin records a refund with a reason.
  3. Reports shows the mismatch list and Fees (CSV).
  
  Say: "illustrative amounts, not AICTE's fee schedule".

**Order.** yaml and `fees.py` → model, enum, migration, trigger and the ops.py truncate → `append`/`summary` with unit tests → submit, finalize and appeal hooks → payments adapter, router and gate → reports and CSV → frontend → docs.

**Not checked.** Whether rehearse asserts on exact audit-event counts, which the new `fee_entry_recorded` events would change.
