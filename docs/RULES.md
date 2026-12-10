# Compliance rules and reference registers

This file is generated from the YAML registers in `backend/app`. Do not edit it by hand: change
the YAML, then regenerate it with:

```bash
docker compose exec -T backend python -m app.docs > docs/RULES.md
```

`tests/test_docs.py` fails when the two disagree.

Every rule, route, stage template, panel rule, fee and region table below is **provisional**
unless stated otherwise. The APH 2024-27 handbook is not loaded, and none of the numbers here have
been checked against it. The fee amounts are placeholders, not AICTE's fee schedule.

## How the registers work

- **Versions are immutable.** To change a rule's logic, a number, or a route, add a new version.
  Never edit a published one. Cases already checked stay on the version they were pinned to, and
  the latest active version applies to new cases.
- **Starting status.** A rule with `internal: true` checks data consistency and starts `approved`.
  Any other rule states a regulatory norm and starts `draft`. The **Provisional** column is `Yes`
  for every non-internal rule, and findings from it are labelled provisional until verified.
- **Verifying a rule.** An administrator finds the handbook clause on the Rules page (Find clause)
  and verifies it with `POST /api/rules/{id}/verify`. Verification is stored in the database, so
  this file shows the shipped state, not later verifications.
- **Changing a rule.** An administrator proposes a change with `POST /api/rules/{code}/proposals`
  and can simulate it against a case (`GET /api/rules/{id}/simulate`). A second administrator then
  approves or rejects it. The proposer gets 403 if they try to approve their own change.
- **Adding a rule.** Follow the checklist in `.claude/skills/add-rule/SKILL.md`.

## Compliance rules

| Code | Version | Current | Title | Evaluator | Severity | Applies to | Starting status | Provisional | Norm note |
|---|---|---|---|---|---|---|---|---|---|
| DOC-REQ-001 | 1 | no (superseded) | All required documents are submitted | required_documents | high | extension_of_approval | approved | No | Uses the checklist in app/checklists.py, which is a placeholder. Replace it with the APH 2024-27 document list for the application type. |
| DOC-REQ-001 | 2 | no (superseded) | All required documents are submitted | required_documents | high | extension_of_approval, increase_in_intake, new_programme | approved | No | Same check as version 1, extended to the illustrative increase-in-intake and new-programme types. Uses the checklists in app/checklists.py, which are placeholders. Replace them with the APH 2024-27 document lists. |
| DOC-REQ-001 | 3 | yes | All required documents are submitted | required_documents | high | all types | approved | No | Same check as version 2, now for every application type. Each type uses its own checklist in app/checklists.py, which is a placeholder. Replace the checklists with the APH 2024-27 document lists for each application type. |
| DOC-TYPE-001 | 1 | yes | Uploaded documents match their declared type | document_types | medium | all types | approved | No |  |
| FAC-DECL-001 | 1 | yes | Declared faculty count matches the faculty list | declared_faculty_count | high | all types | approved | No |  |
| FAC-QUAL-001 | 1 | yes | Every listed faculty member has a matching qualification certificate | faculty_certificates | high | all types | approved | No |  |
| FAC-RATIO-001 | 1 | yes | Faculty strength meets the student-faculty ratio | student_faculty_ratio | high | extension_of_approval | draft | Yes | 1:20 for UG engineering as stated in APH 2018-19 and quoted by institutions for later editions. Faculty required = sanctioned intake x programme years / 20 is an assumption about how APH computes it. Verify both against APH 2024-27 before approving. |
| FAC-CADRE-001 | 1 | yes | Faculty cadre ratio (Professor : Associate Professor : Assistant Professor) | cadre_ratio | medium | extension_of_approval | draft | Yes | 1:2:6 as quoted by institutions citing APH 2021-22. The check requires at least the proportional number of Professors and Associate Professors among listed faculty. Verify. |
| FIRE-NOC-001 | 1 | yes | Fire safety NOC is valid | certificate_validity | critical | all types | draft | Yes | Assumes APH requires a valid fire safety NOC for the premises. Verify the clause and whether validity is judged on the application date or the academic year. |
| LAND-LEASE-001 | 1 | yes | Land lease outlasts the longest course a new student will take | lease_covers_course_duration | high | all types | draft | Yes | Provisional. Course lengths are a working table, not taken from the APH. Whether APH requires the lease to cover the full course for a newly admitted student, and the relevant clause, are unverified; APH 2024-27 is not loaded. Verify before relying on it. |

## Approval routes

The route is derived from the application type and declared values. Only `active` entries are used; the latest active version of each code applies, then the highest priority that matches.

| Code | Version | Status | Priority | Applies to | Route | Norm note |
|---|---|---|---|---|---|---|
| ROUTE-EXT-001 | 1 | active | 10 | extension_of_approval | scrutiny_only | Illustrative mapping. Not yet verified against the APH 2024-27 clause on which applications need an expert visit. |
| ROUTE-EXT-002 | 1 | active | 20 | extension_of_approval; sanctioned_intake gte 300 | scrutiny_evc | The threshold of 300 is a placeholder chosen for the demo, not an AICTE figure. Verify or replace it with a new version once the handbook is loaded. |
| ROUTE-INT-001 | 1 | active | 10 | increase_in_intake | scrutiny_evc | Illustrative mapping. Not yet verified against the APH 2024-27. |
| ROUTE-INT-002 | 1 | active | 20 | increase_in_intake; accredited eq True | scrutiny_only | Illustrative mapping. Not yet verified against the APH 2024-27. Accreditation is declared by the applicant, not checked by the system. |
| ROUTE-NEW-001 | 1 | active | 10 | new_programme | evc_sac_shc | Illustrative mapping. Not yet verified against the APH 2024-27. |
| ROUTE-NEWINST-001 | 1 | active | 10 | new_institution | evc_sac_shc | Illustrative mapping. Not yet verified against the APH 2024-27. |
| ROUTE-SITE-001 | 1 | active | 10 | change_of_site | scrutiny_evc | Illustrative mapping. Not yet verified against the APH 2024-27. |
| ROUTE-MERGE-001 | 1 | active | 10 | merger_of_institutions | evc_sac_shc | Illustrative mapping. Not yet verified against the APH 2024-27. |
| ROUTE-COED-001 | 1 | active | 10 | conversion_to_coed | scrutiny_only | Illustrative mapping. Not yet verified against the APH 2024-27. |
| ROUTE-RED-001 | 1 | active | 10 | reduction_in_intake | scrutiny_only | Illustrative mapping. Not yet verified against the APH 2024-27. |
| ROUTE-NEW-002 | 1 | draft | 30 | new_programme; state: Tamil Nadu | evc_sac_shc | Example only, kept as a draft to show the shape of a regional entry. No AICTE rule is implied. |

## Committee stage templates

| Stage | Version | Status | Milestones, in order | Norm note |
|---|---|---|---|---|
| evc_review | 1 | active | visit_scheduled → visit_completed → report_uploaded → recommendation | Illustrative sequence for an expert visit. Not verified against the APH 2024-27. |
| sac_shc_review | 1 | active | hearing_scheduled → hearing_held → recommendation | Illustrative sequence for a committee hearing. Not verified against the APH 2024-27. |

## Expert panel rules

| Version | Status | Panel size | Norm note |
|---|---|---|---|
| 1 | active | 3 | Provisional. Panel size, matching and load limits are illustrative, not from the APH 2024-27. |

## Fees and deposits (illustrative)

**Illustrative amounts, not AICTE's fee schedule.** Every amount is a placeholder.

| Code | Version | Status | Application type | Fee | Deposit | Norm note |
|---|---|---|---|---|---|---|
| FEE-EXTENSION_OF_APPROVAL | 1 | active | extension_of_approval | INR 10,000.00 | INR 5,000.00 | Illustrative amounts, not AICTE's fee schedule. Not verified against APH 2024-27. |
| FEE-INCREASE_IN_INTAKE | 1 | active | increase_in_intake | INR 25,000.00 | INR 5,000.00 | Illustrative amounts, not AICTE's fee schedule. Not verified against APH 2024-27. |
| FEE-NEW_PROGRAMME | 1 | active | new_programme | INR 50,000.00 | INR 10,000.00 | Illustrative amounts, not AICTE's fee schedule. Not verified against APH 2024-27. |
| FEE-NEW_INSTITUTION | 1 | active | new_institution | INR 100,000.00 | INR 25,000.00 | Illustrative amounts, not AICTE's fee schedule. Not verified against APH 2024-27. |
| FEE-CHANGE_OF_SITE | 1 | active | change_of_site | INR 30,000.00 | INR 5,000.00 | Illustrative amounts, not AICTE's fee schedule. Not verified against APH 2024-27. |
| FEE-MERGER_OF_INSTITUTIONS | 1 | active | merger_of_institutions | INR 20,000.00 | INR 5,000.00 | Illustrative amounts, not AICTE's fee schedule. Not verified against APH 2024-27. |
| FEE-CONVERSION_TO_COED | 1 | active | conversion_to_coed | INR 15,000.00 | INR 0.00 | Illustrative amounts, not AICTE's fee schedule. Not verified against APH 2024-27. |
| FEE-REDUCTION_IN_INTAKE | 1 | active | reduction_in_intake | INR 2,500.00 | INR 0.00 | Illustrative amounts, not AICTE's fee schedule. Not verified against APH 2024-27. |

## Regional offices (version 1, provisional)

The state-to-office assignment is not verified against an AICTE source. Verify it before relying on regional totals.

| Code | Region | Office | States |
|---|---|---|---|
| central | Central | Bhopal | Madhya Pradesh, Chhattisgarh, Gujarat |
| eastern | Eastern | Kolkata | West Bengal, Odisha, Jharkhand, Assam, Arunachal Pradesh, Manipur, Meghalaya, Mizoram, Nagaland, Sikkim, Tripura, Andaman and Nicobar Islands |
| north_western | North-Western | Chandigarh | Punjab, Haryana, Himachal Pradesh, Jammu and Kashmir, Ladakh, Chandigarh, Delhi, Rajasthan |
| northern | Northern | Kanpur | Uttar Pradesh, Uttarakhand, Bihar |
| south_central | South-Central | Hyderabad | Telangana, Andhra Pradesh |
| southern | Southern | Chennai | Tamil Nadu, Puducherry |
| south_western | South-Western | Bengaluru | Karnataka, Kerala, Lakshadweep |
| western | Western | Mumbai | Maharashtra, Goa, Dadra and Nagar Haveli and Daman and Diu |
