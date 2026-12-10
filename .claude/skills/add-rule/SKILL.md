---
name: add-rule
description: Checklist for adding or changing a WASP compliance rule (evaluator, rules.yaml entry, versioning, verification status, tests). Use whenever a task touches backend/app/rules/ or asks for a new compliance check.
---

Compliance rules live in `backend/app/rules/`: definitions in `rules.yaml`, logic in
`evaluators.py`, orchestration in `engine.py`. Follow these steps.

## Changing an existing rule

Never edit the logic, params or meaning of an existing `code` + `version`. Findings already
stored reference that version and must stay reproducible. Add a new entry with the same `code`
and `version: N+1`; `active_rules()` picks the latest live version. Only wording that
doesn't change behaviour (title, `norm_note`) may be edited in place. Versions proposed in the app
own their numbers (`proposed_by` set), so a YAML entry must use the next free version or sync fails.

## Adding a rule

1. **Evaluator** in `evaluators.py`: a pure function `(ctx: EvalContext, params: dict) -> Result`
   decorated with `@evaluator`. Read data only through `ctx` (`ctx.fact`, `ctx.facts_named`,
   `ctx.documents_of`, `ctx.application.declared`). No database access, no clock other than
   `ctx.today`.
   - Missing or unreadable evidence → `UNKNOWN` (unable_to_determine) or `REVIEW`, never `PASS`.
   - Put every fact the result relies on in `evidence`. If only some of them make the conclusion
     certain, pass `decisive=[...]` so a shaky but irrelevant reading doesn't downgrade a definite
     failure (see `faculty_certificates`).
   - Write `reason` as one plain sentence a reviewer can act on; put numbers in `details`.
2. **Entry** in `rules.yaml`: `code`, `version`, `title`, `evaluator`, `severity`, `internal`,
   `params`, and `required_evidence` as `doc_type.field` strings. `required_evidence` drives
   incremental re-validation (`app/workflow/affected.py`): a rule whose evidence types don't
   intersect the changed documents is not re-run. Leave it empty only for rules about the
   document set as a whole.
3. **Internal vs regulatory.**
   - `internal: true`: compares the application with itself; starts approved; no citation.
   - `internal: false`: encodes an AICTE norm. Set `citation_query` (used to find the clause) and
     a `norm_note` saying where the numbers came from and that they need verification. It starts
     as `draft`; findings show as provisional until an admin verifies it on the Rules page.
     Never state or invent an APH clause number; the official APH 2024-27 isn't loaded yet.
4. **Synthetic data.** If the rule needs a field that isn't extracted yet, add a `FieldSpec` in
   `app/docintel/fields.py`, the value to the generator and its expected values in
   `app/synthetic.py`. Keep generation deterministic.
5. **Tests**: unit-test the evaluator's pass, fail and missing-evidence paths, and extend
   `tests/test_rules.py` if the demo application's findings change. If the new rule should be
   re-checked after the demo's resubmission, update the expected `rechecked` set in
   `tests/test_workflow.py` and `app/demo/scenario.py`.
6. **Verify**: `docker compose exec backend pytest -q tests/test_rules.py tests/test_workflow.py`,
   then `docker compose restart worker` and run the demo rehearsal, since the scenario asserts the
   exact findings.
