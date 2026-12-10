# Task E plan (ECC planner): conditional approval and post-approval undertakings (builds on K)

## Decision
- **No new status.** The authority still sends `decision: "approve"`, now with an optional `conditions` list. Every existing `decision == "approve"` comparison keeps working (`graph.py` ~248/485, `journey.py` ~436/569, `producers.py` ~238, `api/workflow.py` ~390).
- **Undertakings get their own table,** created inside `finalize` (a side-effect node, not an interrupt).
- **Fulfilment happens after the graph has reached END.** `runner.advance` ignores events for finished cases (`runner.py` ~76-77), so evidence uploads never resume the workflow or change status.
- **"Overdue" is computed when read** (open and past `due_at`), never stored. Detectors must not write (`obligations.py` 1-6).
- **Undertakings never change `application.status`.** Revocation is a human decision and out of scope.

## Step 1: model, enum, config, migration
- **`models/enums.py`.** `UndertakingStatus(StrEnum)`: open, submitted, accepted, waived.
- **New `models/undertaking.py`.** `Undertaking(IdMixin, TimestampMixin, Base)`, table `undertakings`, in the style of `models/milestone.py`.
  - `application_id` (FK, indexed) and `position` (int)
  - `text` (String 2000) and `category` (String 32)
  - `severity` (`str_enum(Severity)`) and `evidence_doc_type` (`str_enum(DocumentType)`)
  - `due_at` (timestamptz, not null)
  - `status`: `str_enum(UndertakingStatus)`, server_default "open"
  - `evidence_document_id` (FK documents, nullable) and `submitted_at`
  - `reviewed_by` (FK users), `reviewed_at` and `review_note` (Text)
  - `created_by` (FK users)
  - Export it in `models/__init__.py`.
- **`config.py`.** `undertaking_notice_days: int = 14  # provisional reminder window, not an APH norm`.
- **Migration.** Autogenerate "undertakings". It should contain only `create_table` and the index. Read it, then upgrade.
- **New `app/undertakings.py`.**
  - `create(db, application, conditions, actor, decided_at) -> list[str]`.
    - `due_at` is `day_end(due_on)` (from `milestones.py`) or `decided_at + within_days`.
    - It adds the rows and records one `record_event("undertaking_created", undertaking_id, text, due_at)` per condition.
  - `state(u, now)` returns "overdue" when the undertaking is open and `now > due_at`, otherwise `u.status`.

## Step 2: decision path
- **`api/workflow.py` `DecisionIn`.** Add `conditions: list[ConditionIn] = Field(default=[], max_length=20)`. `ConditionIn` fields:
  - `text`: 5-2000 characters
  - `category`: faculty | infrastructure | land | documents | other
  - `due_on: date | None` or `within_days: int | None` (1-730); exactly one must be set
  - `evidence_doc_type`: a DocumentType, excluding evc_report and unclassified
  - `severity`: low | medium | high
- **Validation in `decide`.** Return 422 for conditions on a reject, for both or neither due field, or for `due_on <= today`. Add the conditions (`model_dump(mode="json")`) to the `send_event` payload.
- **`graph.py` `finalize`.** After building `application.decision`:
  - `if conds := event.get("conditions"): application.decision["conditions"] = undertakings.create(...)`
  - This is the same session and the same commit, so the undertakings are created atomically with the decision.
  - Add `conditions=len(conds)` to `application_decided`.
- **Prefill.** `_committee_recommendation` (`graph.py` ~384-390) adds `"value": row.data["value"]`, so `supports_with_conditions` reaches the authority. The UI prefills one condition from `advice.reason`, with a clear label that the text will be visible to the institution.
- **`producers.py` `decision_made`.** The approval body adds "with N conditions; see the case page".

## Step 3: fulfilment and review
- **`api/applications.py` `upload_document`.** Add a form field `undertaking_id: uuid | None`. When it is set:
  - Load the undertaking. Return 404 if it belongs to another application.
  - Require APPROVED, `replaces_id is None` and status open (409 otherwise).
  - Default `doc_type` to `evidence_doc_type`.
  - Treat the upload like `compliance_update`, so it skips `require_editable`.
  - After `db.add(document)`: flush, then set status submitted, `evidence_document_id` and `submitted_at`, and record `undertaking_evidence_submitted`, all in the same commit.
  - The `documents_changed` event is ignored because the case has finished.
- **New `api/undertakings.py`** (register it in `main.py`).
  - **`GET /applications/{id}/undertakings`.**
    - `load_application` scopes it to the institution.
    - It returns the rows plus the computed `state`.
  - **`POST /applications/{id}/undertakings/{uid}/review`.** Body: `{outcome: accept|reject|waive, note}`.
    - **Roles:** reviewer, admin and competent_authority. Waive is authority-only (403 otherwise).
    - **Preconditions:** accept and reject require submitted (409 otherwise). Reject and waive need a note of at least 5 characters (422).
    - **Reject:** back to open, keeping the note. The old document id stays in the event.
    - **Every outcome:**
      - set `reviewed_*`;
      - `record_event("undertaking_reviewed", undertaking_id, outcome, note)`;
      - `producers.undertaking_reviewed(...)` to the institution, with dedupe key `undertaking:{id}:{outcome}:{at}`;
      - `request_scan`.
    - It never touches `application.status`.

## Step 4: monitoring and public
- **`obligations.py`.** Add an `undertaking_due` detector and register it in DETECTORS. APPROVED is already monitored. It returns nothing unless the status is APPROVED.
  - **Open and `now >= due_at - notice`:** an institution obligation.
    - Dedupe key `undertaking:{id}`, type `undertaking_due`.
    - Severity is the undertaking's own, or HIGH once overdue.
  - **Open and `now > due_at`:** an extra authority obligation.
    - Dedupe key `undertaking-overdue:{id}`, type `undertaking_overdue`, HIGH.
    - The existing `_advance` escalates it after `escalate_after_days`.
  - **Submitted:** a reviewer obligation with dedupe key `undertaking-review:{id}:{submitted_at}`, due at `submitted_at + review_sla_days`.
  - Accepted or waived undertakings drop out, so their alerts auto-resolve. A rejection reopens the institution's alert.
- **Public `/verify`.**
  - `public.py`: `self.with_conditions = bool((application.decision or {}).get("conditions"))`.
  - Add the field to the schema in `api/public.py`. No text, categories or dates are exposed.

## Step 5: tasks and reports
- **Institution next action (`journey.py`, APPROVED).** Before the certificate branch, the soonest open undertaking gives "Meet a condition of approval by {due:%d %b %Y}", with the text and due date, kind "act". If it was sent back, add the note "Rejected: {note}".
- **Staff.** When an approved case has submitted undertakings: "Review evidence for N condition(s) of approval", kind "act" in `next_action`.
- **`pending_tasks`.** Prefetch the application ids with submitted undertakings once, and skip only DECIDED cases that are not in that set.
- **Reports.**
  - `reports.py`: `UNDERTAKING_COLUMNS` (reference, institution, AICTE ID, text, category, severity, state, due, submitted, reviewed, note) and `undertaking_rows(db, user, filters)`, joined on `case_query`.
  - `api/reports.py`: `GET /reports/undertakings.csv` through `download()`, which audits the export and uses the guarded CSV writer. Staff and the authority can call it.

## Step 6: frontend
- **`applications.ts`.**
  - `decideApplication` gets `conditions?`, and `Workflow.recommendation` gets `value?`.
  - Add an `Undertaking` type, `fetchUndertakings` and `reviewUndertaking`.
  - `uploadDocument` gets an optional `undertakingId`.
- **`WorkflowPanel.tsx` `AuthorityActions`.**
  - Add a mode "conditions" with a stamp button, "Approve with conditions…".
  - Add an inline conditions editor. Each row has text, category, a due date or N days, evidence type and severity, with add and remove.
  - Prefill when `advice.value === "supports_with_conditions"`.
  - Submit with a stamp button, "Approve with conditions".
- **New `components/UndertakingsPanel.tsx`**, shown in `ApplicationDetail.tsx` when the case is approved and the list is not empty.
  - **Pills:** open neutral, overdue fail, submitted review, accepted pass, waived neutral. Add a due chip.
  - **Institution:** evidence upload with FileButton.
  - **Staff:** Accept, Reject (with a note) and Waive (authority only).
- **Elsewhere.**
  - `ReportsPage.tsx`: an Undertakings CSV button.
  - `public.ts` and `VerifyInstitution.tsx`: show "Approved with conditions".
  - Sentence case and tokens throughout.

## Step 7: demo and docs
- **`demo/client.py`.** `upload` gets an optional `undertaking_id`.
- **`demo/committee.py`.**
  - **`approved`.** Post one condition:
    - text "Add the library titles noted by the committee"
    - category infrastructure, `within_days` 90
    - evidence other, severity medium
    - Check that `decision.conditions` has length 1.
  - **New stage "undertaking"** after "approved", added to STAGES and the docstring.
    - The institution uploads a deterministic `library_list()` PDF, built like `visit_report()`.
    - Wait for submitted. The reviewer accepts.
    - Check: the undertaking is accepted, the case is still approved, and the institution was notified.
  - **`public`.** Check `with_conditions`.
- **`docs/DEMO.md`.** Add the rows "Authority: Approve with conditions (prefilled from the committee)" and "Institution uploads evidence; reviewer accepts". Add the stage to the `load --stage` list.
- **README.** Describe undertakings in the module reference.
- **CLAUDE.md.** It is untracked and local: edit it, but do not stage it. Add: "Undertakings never change an application's status; revocation is a human decision and out of scope."

## Step 8: tests (`tests/test_undertakings.py`, reusing `recommend_and_decide`, `case` and the `world` fixtures)
1. **Creation.** Approve with 2 conditions:
   - 2 rows are created;
   - `decision.conditions` holds their ids;
   - there are 2 `undertaking_created` events, and `application_decided` has `conditions=2`.
2. **Atomic.** Monkeypatch `undertakings.create` to raise after adding rows. The case is still ready_for_decision and there are 0 undertakings. Wrap this in `pytest.raises` if eager Celery propagates the error.
3. **Validation (422).** Conditions on a reject, both or neither due field, a past `due_on`.
4. **Scoping.**
   - Another institution gets 404 on GET.
   - An undertaking from another application gets 404 on upload.
   - An upload when the undertaking is not open gets 409.
5. **Lifecycle.**
   - Upload: submitted.
   - Accept: accepted.
   - Reject without a note: 422. With a note: back to open.
   - Waive by a reviewer: 403. By the authority: allowed.
   - Every step is audited, and the institution is notified.
6. **Monitoring.**
   - At due + 1 day: `undertaking_due` (institution) and `undertaking_overdue` (authority).
   - After `escalate_after_days`: escalation.
   - The case is still approved, and there is no `to_status=rejected` event.
7. **Tasks.** The institution's next action shows the condition. The reviewer's pending tasks list the review.
8. **Public.** `with_conditions` is true, and the undertaking text is absent from the response.
9. **CSV.** The rows are correct, `report_exported` is recorded, and "=1+1" is exported as "'=1+1".
10. **Prefill.** A committee `supports_with_conditions` gives `recommendation.value`.

**Order.** 1 → 2 and 3 → 4 and 5 → 8 (backend green, `alembic check`) → 6 (`npm run build`) → 7 (rehearse).

## Risks
- Committee text prefilled into a condition becomes visible to the institution once the authority saves it. The editor must say so.
- Overturned appeals approve without conditions (out of scope).
- Evidence of the same type as an existing certificate adds a second current document.
