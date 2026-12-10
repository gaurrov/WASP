# Task B plan (ECC planner): lease-cliff engine

A single pure module, `backend/app/lease.py`, computes the cliff. The rule evaluator, the monitoring detector, the validity panel and the risk register all call it.
- **No migration.** Lease values are ordinary `ExtractedFact` rows, and `Alert.alert_type` is already a String(64).
- **Configuration.** The course-length table and the warning windows live in the rule's `params`, so they are versioned like any other rule.
- **Assumptions.**
  - The admission date is `academic_year_start()` (1 July). That is the code's own assumption, not an APH norm.
  - The programme comes from `application.declared["programme"]` (free text, one per application).

## Phase 1: extraction and synthetic data
1. **New fields.** In `backend/app/docintel/fields.py` (the LAND_DOCUMENT specs, ~110-122), add four FieldSpecs. Confidence and bbox come from `_from_match`.
   - `tenure`: `r"\b(?P<v>sale|lease)\s+deed\b"`, parsed to lowercase.
   - `lessor`: `r"Lessor\s*[:-]\s*(?P<v>.+)$"`.
   - `lease_start`: `rf"Lease\s*(?:Commencement|Start)(?:\s*Date)?\s*[:-]?\s*(?P<v>{D})"`, parsed with `_date`.
   - `lease_expiry`: `rf"Lease\s*(?:Expiry|End)(?:\s*Date)?\s*[:-]?\s*(?P<v>{D})"`, parsed with `_date`.
   - Do NOT name the expiry field `valid_until`. That name would pull land documents into `VALIDITY_TYPES` and the certificate_expiry alert.
2. **Generator.** Change `backend/app/synthetic.py` `land_document()` (~268) to `land_document(lease_expiry: date | None = None)`.
   - With no argument, the output is the same sale deed as today, plus `"tenure": "sale"` in `expected`.
   - With a date, it renders a "LEASE DEED" with these lines: Lessor (fictional), Lessee {TRUST}, survey number, area, "Lease Commencement: dd/mm/yyyy" (30 years before expiry), "Lease Expiry: dd/mm/yyyy". No RNG, so it stays deterministic.
   - `generate()` is unchanged. Existing callers and tests keep working.

## Phase 2: `backend/app/lease.py` (~70 lines)
- `LEASE_RULE = "LAND-LEASE-001"`.
- `course_years(programme, table)`: take the first word, drop the dots, lowercase it ("B.E. Computer…" becomes "be"). Return None if it isn't in the table.
- `minus_years(d, n)`: 29 February falls back to 28 February.
- `tier(t_cliff, today, windows)`: returns `breached` if the cliff has passed, else `within_90`, `within_180` or `within_365` for the smallest window that applies, else `ok`.
- `@dataclass LeaseStatus`: `expiry_fact`, `tenure_fact`, `lease_expiry`, `course_years`, `t_cliff`, `days_remaining`, `tier`, `note`. The tier can also be `unreadable` or `unknown_course`.
- `assess(programme, facts, params, today, threshold) -> LeaseStatus | None`.
  - Returns None (owned land) only when tenure == "sale" and there is no lease_expiry fact.
  - A missing, unparseable or low-confidence expiry gives `unreadable`, never `ok`.
- `lease_facts(db, app_ids)`: the current land_document facts by name. The most confident one wins, as in `validity.py` ~114-120.
- `rule_params(db)`: the params of the latest non-retired LAND-LEASE-001 version, or `{}`.
- Move `academic_year_start` from `rules/engine.py` (~57) into `rules/context.py` and re-import it in engine, to avoid a circular import. `tests/test_rag.py` keeps working.

## Phase 3: the rule (follow the repo's add-rule skill)
3. **Evaluator.** Add `@evaluator lease_covers_course_duration` after `certificate_validity` in `rules/evaluators.py`.
   - Outcomes:

     | Situation | Status |
     |---|---|
     | No land document | UNKNOWN |
     | Owned land | NOT_APPLICABLE, with the tenure fact as evidence |
     | Tenure unclear and no expiry | UNKNOWN |
     | Expiry unreadable | REVIEW |
     | Low-confidence expiry or tenure | pass/fail, then `guard_low_confidence` turns it into needs_review |
     | Programme not in the table | REVIEW ("course length not configured for …") |
     | Cliff on or after the admission date | PASS |
     | Cliff before the admission date | FAIL |

   - Evidence: `[expiry_fact, tenure_fact]`.
   - Details: `lease_expiry`, `course_years`, `programme`, `t_cliff`, `admission_date`, `tier`, `days_to_cliff`.
4. **rules.yaml.** Append:
   ```yaml
   - code: LAND-LEASE-001
     version: 1
     title: Land lease outlasts the longest course a new student will take
     evaluator: lease_covers_course_duration
     severity: high
     internal: false
     params:
       course_years: {be: 4, btech: 4, barch: 5, me: 2, mtech: 2, mba: 2, mca: 2, diploma: 3}
       warning_days: [365, 180, 90]
     required_evidence: [land_document.lease_expiry, land_document.tenure]
     citation_query: land lease period minimum years institution leased land
     norm_note: >
       Provisional. Course lengths are a working table, not taken from the APH. Whether APH
       requires the lease to cover the full course for a newly admitted student, and the
       relevant clause, are unverified; APH 2024-27 is not loaded. Verify before relying on it.
   ```
   - It syncs as `draft`. No clause number appears anywhere.

## Phase 4: monitoring
5. **Detector.** Add `lease_cliff(db, app, now)` to `monitoring/obligations.py`, modelled on `certificate_expiry` (~183), and register it in DETECTORS.
   - Skip None, `ok` and `unreadable`.
   - `dedup_key=f"lease-cliff:{app.id}:{tier}"`, so each window crossing raises a new alert and the previous tier's alert resolves.
   - Severity by tier: 365 is LOW, 180 is MEDIUM, 90 is HIGH, breached is CRITICAL.
   - `due_at=_start_of_day(t_cliff)`. The audience is the institution.
   - Details: `document_id`, `fact_id`, `lease_expiry`, `t_cliff`, `course_years`, `days_remaining`, `tier`.
   - Approved cases are already monitored.
6. **Renewal upload.** In `api/applications.py` (~229), change `Alert.alert_type == "certificate_expiry"` to `.in_(("certificate_expiry", "lease_cliff"))`.
   - In `frontend/src/components/AlertCard.tsx` (~53), give lease_cliff alerts the same "Upload renewal" link.

## Phase 5: register, validity panel and frontend
7. **Validity panel.** `validity.py` `document_validity` appends one ValidityItem per application with a lease.
   - Label: "Land lease (latest admission covered)".
   - `valid_until` is the cliff date. `fact_id` is the expiry fact.
   - Status: breached → EXPIRED, within a window → EXPIRING, ok → VALID, unreadable or unknown course → UNREADABLE.
   - Note, for example: "Lease ends 10 May 2031. A 4-year course must start by 10 May 2027 to finish within it."
8. **Backend register.** In `reports.py`, add `LEASE_COLUMNS` and `lease_rows(db, user, filters)`.
   - It uses `case_query`, so the existing scoping and filters apply.
   - It makes one `lease_facts` call and one `rule_params` call, and keeps only applications with a lease.
   - Columns: reference, institution, AICTE ID, programme, lease expiry, course years, last safe admission, days remaining, tier.
   - Sort: unreadable first, then by days remaining.
   - API: `GET /reports/lease-risk` returns JSON (Staff only). `GET /reports/lease-risk.csv` goes through `download()`, which audits the export and uses the guarded CSV writer.
9. **Frontend.**
   - `reports.ts`: a `LeaseRisk` type and `fetchLeaseRisk(filters)`.
   - `ReportsPage.tsx`:
     - add a "Land lease risk (CSV)" download;
     - add a LeaseRisk panel, styled like "Overdue milestones": a Panel with a divide-y list and a Pill per tier (breached → fail, within a window → review, ok → pass);
     - empty state "No case on leased land.";
     - each row links to `/applications/:id`.
   - Use tokens only and sentence case.

## Phase 6: demo and docs
10. **Committee story.** In `demo/committee.py` intake (~91-99), use `land_document(<today + 4 years + 150 days>)`, which puts the case in the within_180 tier every day.
    - Don't assert the rule's pass/fail, because it depends on the run date and scrutiny overrides it anyway.
    - In `approved`, assert that `/reports/lease-risk` has the case at `within_180` and that a `lease_cliff` alert exists.
    - Leave `scenario.py` unchanged: the sale deed gives not_applicable.
11. **DEMO.md.** Add a run-sheet row: Reviewer → Reports → Land lease risk. Explain that the rule is a draft and the course lengths are a working table. Mention the validity panel line.

## Tests
- **`tests/test_lease.py` (new).**
  - `course_years` parsing.
  - `minus_years` on 29 February.
  - Tier boundaries at 365, 180, 90, 0 and -1 days.
  - Evaluator outcomes: owned → N/A, missing expiry → unknown/review, low confidence → needs_review, unknown programme → review, pass, fail.
- **`tests/test_docintel.py`.** Extraction on `land_document(date(2031,5,10))` matches `expected`, and tenure is read on the sale deed.
- **`tests/test_rules.py`.** The demo application's LAND-LEASE-001 is not_applicable and provisional.
- **`tests/test_monitoring.py`.**
  - A lease 4 years + 150 days out raises a medium alert.
  - Scanning at +60 days raises within_90 (high) and resolves within_180.
  - Scanning past the cliff gives critical, then escalation.
  - A renewal upload is allowed while the alert is open.
- **`tests/test_reports.py`.** JSON and CSV for staff, 403 for an institution, the export is audited, and committee scoping holds.

## Risks
- **Committee story timing.** The `outbox_clear` wait in `committee.py` (~207) must still drain with the new alerts.
- **Programme matching.** Programme is free text, so anything not in the table becomes needs_review. That is safe.
- **Tenure detection.** It depends on the words "sale deed" or "lease deed". An expiry date alone still marks the land as leased.
