# Task A plan (ECC planner + architect): maker-checker rule changes with a simulator

## Overview
- **A proposal is a new row.** Each proposed change is a new `ComplianceRule` row with a higher version and status `proposed`.
- **Approval needs a second admin.** A different admin approves it. It then becomes `approved` or `draft`, using the existing verification states.
- **Rejection.** A rejected proposal becomes `rejected`. No row is ever edited.
- **Superseded is derived.** A live version is superseded when a higher live version of the same code exists. It is worked out, not stored, so the old row keeps its verification history.
- **Evaluators stay in Python.** Only params, severity, title, norm_note and citation can be changed.
- **The simulator is read-only.** It is a GET that runs the base and proposed versions on the same facts.

## Gaps the plan must fix
1. **Pinning.** `active_rules()` (`backend/app/rules/engine.py:57-71`) always returns the newest version that isn't retired, so a re-evaluation would move a case already in progress to a new version.
2. **Duplicate findings.** `evaluate(only=...)` only clears findings whose `rule_id` is in the new set (`engine.py:131-139`), so after a version bump the old finding stays current next to the new one. Pinning (fix 1) resolves this.
3. **`verify_rule` bypass.** `verify_rule` (`api/regulatory.py:190-217`) can set any row to APPROVED, so it must refuse `proposed` and `rejected` rows.
4. **Lease params.** `lease.py:124-131` reads the newest non-retired version, so it would pick up the `proposed` params.

## Step 1: data model and migration
- **`models/enums.py` (~68-72).**
  - Add `PROPOSED = "proposed"` and `REJECTED = "rejected"` to RuleStatus.
  - Add `LIVE_RULE_STATUSES = (DRAFT, REVIEWED, APPROVED)`.
  - The status is stored as VARCHAR via `str_enum`, so no ALTER TYPE is needed.
- **`models/regulatory.py` `ComplianceRule`.** Add nullable columns:
  - `based_on_id` (FK to `compliance_rules.id`)
  - `proposed_by` (FK to users) and `proposed_at` (timestamptz)
  - `change_reason` (Text)
  - `decided_by` (FK to users) and `decided_at`
  - `decision_reason` (Text)
  - `proposed_by IS NULL` means the row came from YAML.
- **Migration.** Autogenerate it as "rule change proposals" and read the result. All columns are nullable. Name the self-referencing FK.

## Step 2: engine (`backend/app/rules/engine.py`)
- **YAML sync (~33-44).** If an existing row was authored in the app (`proposed_by` is not None), raise `ValueError(f"{code} v{version} was authored in the app; give the YAML entry the next version")`.
  - Sync only writes rows that came from YAML and never changes app-authored rows.
  - A newer YAML version wins as the newest live version, because YAML goes through PR review.
  - A pending proposal whose base is no longer the newest live version gets 409 "stale" when someone tries to approve it.
- **`active_rules` (~57-71).**
  - Filter with `status.in_(LIVE_RULE_STATUSES)`.
  - Then pin each case to the versions behind its current findings: `for r in db.scalars(select(ComplianceRule).join(Finding, Finding.rule_id == ComplianceRule.id).where(Finding.application_id == application.id, Finding.is_current)): latest[r.rule_code] = r`. Add a comment saying why.
- **Split `evaluate`** into `build_context(db, application, today) -> EvalContext` and `run_rule(ctx, rule) -> Result`. `evaluate` uses both.
- **New `check_params(base, new) -> str | None`.**
  - The keys must be exactly the same.
  - Each value must have the same JSON type, checked recursively. `int` and `float` are interchangeable, but `bool` is not a number.
  - Lists must keep their length.
  - Numbers must be at least 0.
  - Values of `doc_type` and `field` must not change.
  - Add the comment `shortcut: shape inferred from the base version, not a per-evaluator schema; upgrade if evaluators gain optional params`.
- **`lease.py` (~128).** Use `status.in_(LIVE_RULE_STATUSES)`.

## Step 3: API (`backend/app/api/regulatory.py`)
- **`RuleOut`.** Add the new fields.
- **`POST /rules/{rule_code}/proposals` (Admin).** Body: `title?`, `severity?`, `norm_note?`, `params?`, `chunk_id?`, and `reason` (at least 10 characters).
  - **Base.** The newest live version of the code; 404 if there is none.
  - **Rejections.** 409 if a proposal for the code is already pending. 422 if nothing changed, or with the `check_params` message if that fails.
  - **New row.**
    - Copy `evaluator`, `internal`, `applicability`, `required_evidence` and `citation_query` from the base.
    - Version is the highest version of the code across all rows, plus one.
    - An IntegrityError race returns 409.
  - **Citation.**
    - With `chunk_id`: the rule must be regulatory (409 for internal rules), and the row takes that chunk's source, section and page.
    - Without `chunk_id` and with unchanged params: copy the base's citation and `verified_by`.
    - Otherwise: leave the citation empty.
  - **Audit.** `record_event(db, "rule_change_proposed", actor_id, rule_code, version, based_on_version, changes={field: [old, new]}, reason)`, then commit.
- **`POST /rules/{rule_id}/approve` (Admin).** Body: `reason?`.
  - Lock the row with `with_for_update`. It must be `proposed`, otherwise 409.
  - `user.id == proposed_by` returns 403 "A different administrator must approve this change".
  - If the base is no longer the newest live version, return 409 stale.
  - Status:
    - `APPROVED` if the rule is internal or has a citation. If the approver confirmed a new `chunk_id`, set `verified_by` to the approver.
    - Otherwise `DRAFT`, so findings stay provisional until someone verifies it through the existing flow.
  - Set `decided_by` and `decided_at`. Record `rule_change_approved` with from `proposed`, to the new status, and `supersedes_version`.
- **`POST /rules/{rule_id}/reject` (Admin).** Body: `reason` (at least 3 characters).
  - The row must be `proposed`. Set it to `rejected` and fill in the decision fields.
  - Record `rule_change_rejected` with `withdrawn` set to whether the user is the proposer. The proposer may withdraw their own proposal.
- **`verify_rule`.** If the status is not in `LIVE_RULE_STATUSES`, return 409.
- **`GET /rules/{rule_id}/simulate?application_id=` (Admin).** It is read-only and never commits.
  - The base is `based_on_id`, or the newest live version.
  - Cases: the one given (via `load_application`), or every non-draft application, capped at 500. Add the comment `shortcut: synchronous loop, cap 500; move to a Celery task if case volume grows`.
  - For each case whose type matches the rule's applicability, run `run_rule` with the base and with the draft. Return rows of `{application_id, ref, base_status, draft_status, base_reason, draft_reason}`, plus `transitions` counts such as `{"pass->fail": n}`.
  - Record no event.

## Step 4: frontend
- **`frontend/src/applications.ts` (~392-442).**
  - Widen `RuleStatus` with `proposed` and `rejected`, and add the new fields to `Rule`.
  - Add `proposeRule`, `approveRule`, `rejectRule` and `simulateRule`.
- **`frontend/src/pages/RulesPage.tsx`.**
  - **Grouping.** Group by `rule_code` and show the newest live version as the row. The "not yet verified" count includes only those rows.
  - **Version history.** A disclosure lists every version with a status pill (superseded, rejected with reason, proposed), who proposed or decided it, when, and the reason.
  - **Pending approval.** A panel at the top lists `proposed` rows. Each shows a field diff (old → new), Simulate, and Approve / Reject, both of which need a reason.
    - Hide the buttons when `user.id === proposed_by`, with the note "Another administrator must approve this". The server enforces this too.
  - **Colours.** Approve is the only `variant="primary"` (stamp violet) control. Reject is secondary.
  - **Propose change form.** Admin only, in each rule row, using `Field`, `inputClass` and `textareaClass`.
    - Title, a severity select, and norm note.
    - Params as one typed input per leaf, with JSON in a textarea for nested values.
    - An optional "Cite clause" using the existing `Candidates`.
    - A required reason.
    - Show 422 messages with `ErrorText`.
  - **Simulate panel.**
    - An optional case picker.
    - A table of case, current status → proposed status, and reason, plus the transition counts.
    - The note: "Cases already evaluated keep the version they were checked under; this shows what the change does to cases like them."
  - **Footer.** Replace the YAML footer with one sentence on both paths.
  - Keep all copy in sentence case.

## Step 5: seed, demo and docs
- **`seed.py`.** Add `("admin2@wasp.dev", "WASP Admin (second)", UserRole.ADMIN, None)`, and make sure seeding stays idempotent.
- **`demo/ops.py` `reset()`.** Add `DELETE FROM compliance_rules WHERE proposed_by IS NOT NULL` after the findings delete, and update the docstring.
- **README.** Add the admin2 row to the accounts table, and update the `regulatory.py`, `engine.py` and `compliance_rules` descriptions.
- **`docs/DEMO.md`.** Add "### Optional: maker-checker rule change (~1 min)":
  1. As admin, propose FAC-RATIO-001 with `max_students_per_faculty` 20 → 15, then Simulate and show the pass→fail counts.
  2. Approve as the same admin. It is refused.
  3. Approve as admin2. Version 2 is active and version 1 is superseded.
  4. Say: "Cases already checked keep version 1."
- **Add-rule skill.** Add one line: app-authored versions own their version numbers, so YAML must use the next free version.

## Step 6: tests (new `backend/tests/test_rule_changes.py`)
Reuse `make_user`, `auth_headers` and `evaluated` from `test_rules.py`.
1. **Approval.**
   - The same admin approving gets 403.
   - A second admin approving gets 200, with status `draft` for a regulatory rule or `approved` for an internal one.
   - A new application then uses the new version.
2. **Bad proposals.** A missing key, a wrong type, a changed `doc_type`, or no change at all each return 422.
3. **One pending proposal.**
   - A second proposal while one is pending returns 409.
   - Reject with a reason: the row stays, as `rejected`.
   - Approving after rejection returns 409.
4. **Pinning.** Evaluate a case, approve a change, then call `POST /evaluate`. The rule version on the finding is unchanged, and there is exactly one current finding per code.
5. **Simulate.** The transitions show `pass->fail`. The counts of Finding, WorkflowEvent and ComplianceRule rows are unchanged afterwards.
6. **Sync.**
   - Running `sync_rules` after an approval leaves the app row unchanged.
   - A YAML version that clashes with an app-authored row raises `ValueError`.
7. **Guards.** Verifying a proposed row returns 409. `lease.rule_params` ignores proposed rows.
8. **Audit.** The events `rule_change_proposed`, `rule_change_approved` and `rule_change_rejected` exist, with `application_id` null.

Run `pytest -q tests/test_rules.py tests/test_workflow.py tests/test_rag.py tests/test_rule_changes.py`, then `alembic check`, ruff, `npm run build`, restart the worker and beat, and rehearse.

## Out of scope
- Routing thresholds (`routing.yaml`).
- Editing evaluators, applicability, required evidence or the citation query.
- A new `rule_approver` role.
- Auditing the simulator.

## Risks
- **Pinning changes re-evaluation behaviour.** Run the full workflow tests.
- **Sync now fails fast.** A deploy whose YAML clashes with an app-authored version will refuse to start. This is deliberate, and the error message gives the fix.
