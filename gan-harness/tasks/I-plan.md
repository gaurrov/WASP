# Task I plan (ECC planner): five provisional application types

## Corrections to the brief
- **Existing types.** The three types are `extension_of_approval`, `increase_in_intake` and `new_programme` (`backend/app/checklists.py:52-88`).
- **`stages.yaml`.** Templates are keyed by stage, not type, so it needs no change.
- **Boolean conditions.** `Condition.holds` rejects booleans (`routing.py:70`), so routing on `accredited` needs a small change.
- **Rules without `applicability`.** DOC-TYPE, FAC-DECL, FAC-QUAL, FIRE-NOC and LAND-LEASE already apply to every type, so the lease cliff already covers new institution and change of site.

## Types and routes
All five reuse `_core_checklist()`. There is no new DocumentType and no migration.

| code | label | route | case ref |
|---|---|---|---|
| new_institution | New institution | evc_sac_shc | NewInst |
| change_of_site | Change of site / location | scrutiny_evc | CoS |
| merger_of_institutions | Merger of institutions | evc_sac_shc | Merger |
| conversion_to_coed | Conversion to co-education | scrutiny_only | CoEd |
| reduction_in_intake | Reduction in intake | scrutiny_only | RiI |

- **New routing entry ROUTE-INT-002.** An increase in intake with `accredited == true` goes to scrutiny_only. Missing or false keeps ROUTE-INT-001, the EVC route.
- **Left out.** Closure and change of name, because they would only produce "unable to determine" findings.

**Decision: skip the optional FAC-RATIO/FAC-CADRE widening.** It would turn rules an admin has already verified back into provisional drafts. FAC-RATIO and FAC-CADRE stay as rules for extension of approval only.

## Step 1: types, checklists, declared fields (`backend/app/checklists.py`)
- `ApplicationType` gets `description: str` and `declares: tuple[str, ...] = ()`. Only `increase_in_intake` gets `("accredited",)`.
- Each type gets a one-sentence plain description, with no norms.
- Add the five types with `_core_checklist()`. Optionally replace the duplicated list with `_core_checklist()`.
- Docstring: the new types and their documents are illustrative, pending APH verification.

## Step 2: routing (`routing.py`, `routing.yaml`)
- **`routing.py` Condition.**
  - `value: float | bool`.
  - In `holds()`, check for a boolean first: `return self.op == "eq" and declared.get(self.field) is self.value`.
  - `_parse` rejects a boolean with any operator other than `eq`.
- **`routing.yaml`.** Each new entry is `version: 1, status: active`, with the norm_note "Illustrative mapping, not verified against the APH 2024-27":
  - ROUTE-INT-002: priority 20, `when: [{field: accredited, op: eq, value: true}]`, scrutiny_only. Its note adds that accreditation is declared, not checked.
  - ROUTE-NEWINST-001, ROUTE-SITE-001, ROUTE-MERGE-001, ROUTE-COED-001, ROUTE-RED-001: priority 10, routes as in the table.
  - Extend the header comment: the type-to-route mapping is illustrative.
- **`api/routing.py` (~117).** Display booleans as true/false, not with `:g`.

## Step 3: API
- **`api/applications.py`.**
  - `ApplicationTypeOut` gets `description` and `declares: list[str]`, and `list_application_types` passes them.
  - `DeclaredValues` gets `accredited: bool | None = None`.
  - `create_application` stores `body.declared.model_dump(exclude_none=True)`.
- **`api/routing.py`.** `PreviewDeclared` gets `accredited: bool | None = None`.
- Unknown types are already rejected, so keep that and test it.

## Step 4: rule applicability (`rules/rules.yaml`, follow the add-rule skill)
- **DOC-REQ-001 version 3.** Copy v2 without `applicability`, generalise `citation_query`, and update `norm_note`.
  - It is internal, so it is approved on creation.
  - DOC-REQ reads each type's own checklist, so it now applies to every type.
  - Cases already in progress stay on v2.
- **Resulting mapping** (for the README):
  - All types: DOC-REQ v3, DOC-TYPE, FAC-DECL, FAC-QUAL, FIRE-NOC, LAND-LEASE.
  - Extension of approval only: FAC-RATIO, FAC-CADRE.
- **Version-number tests.** Check whether any tests hard-code the DOC-REQ-001 version, and adjust them.

## Step 5: case references
- Add the five codes to `backend/app/public.py` TYPE_CODES (~38-42) and `frontend/src/components/ui.tsx` (~33-37).
- `demo/committee.py` (~343-348): use `from app.public import TYPE_CODES` instead of its local dict.

## Step 6: reports filter
- **`reports.py` `Filters`.**
  - Add `application_type: str | None`, including in `recorded()`.
  - Filter on it in `case_query` and `alert_rows`, next to the region filter.
- **`api/reports.py` `filters_from`.** Add an `application_type` parameter; return 422 if it isn't in `APPLICATION_TYPES`.
- **Frontend.**
  - `frontend/src/reports.ts`: add `application_type?`.
  - `ReportsPage.tsx`: a "Type" select ("Any type" plus the options from `fetchApplicationTypes`) next to the Route select.

## Step 7: frontend
- **`applications.ts`.**
  - `ApplicationType` gets `description` and `declares`.
  - `DeclaredValues` gets `accredited?`, and so does the `previewRoute` declared object.
- **`NewApplication.tsx`.**
  - Add `accredited` state.
  - The Type hint is `selected?.description`.
  - When the type declares "accredited", show a checkbox "Programme is accredited (for example by NBA)", with the hint "Declared by you; checked by reviewers".
  - Send it only for that type, and pass it to `RoutePreviewPanel`.
- **`RoutePanel.tsx`.** An optional `accredited` prop, included in the debounce key and in `declared`.
- **`ApplicationDetail.tsx`.** Show an "Accredited" row when `declared.accredited` is set.

## Step 8: demo spread (`demo/ops.py`)
Use a fixed type per institution:

| Institution | Type | Route |
|---|---|---|
| institution2 | extension_of_approval | |
| institution3 | change_of_site | |
| institution4 | increase_in_intake, not accredited | EVC |

It stays deterministic, and the heatmap and reports show all three routes. The rehearse stories are unaffected.

## Step 9: tests
- **`test_routing.py`.**
  - Parametrise over the five new types.
  - Accredited true → ROUTE-INT-002 and scrutiny_only. False or missing → ROUTE-INT-001 and scrutiny_evc.
  - A boolean doesn't match the integer 1.
  - A boolean with `gte` raises in `rules_from`.
  - Preview through the API with accredited.
  - Create through the API stores accredited and no None keys.
- **`test_applications.py`.**
  - Every checklist is non-empty and uses only checklist doc types (never evc_report or unclassified).
  - `/application-types` returns description and declares.
  - An unknown type returns 422.
- **Applicability.** For each new type, `active_rules()` on an unsaved `Application`:
  - DOC-REQ-001 is version 3.
  - LAND-LEASE and FIRE-NOC apply.
  - FAC-RATIO does not.
- **Case references.** Every APPLICATION_TYPES key has a `public.TYPE_CODES` entry.
- **`test_reports.py`.**
  - The type filter narrows the CSV and summary.
  - A bad type returns 422.
  - The filter is recorded in the export audit.
- **`test_demo.py`.** `spread` posts three distinct types.

## Step 10: docs
- **README.**
  - A routing table for the eight types (type, route, condition), headed "illustrative, unverified against the APH 2024-27".
  - Note that a new type now needs only a checklist, a routing entry and a TYPE_CODES entry.
  - List the new reports filter.
- **`docs/DEMO.md`.** "Switch the type (eight provisional types). For Increase in intake, tick accredited and watch the route drop from expert visit to scrutiny only."

**Order.** 1 → 2 → 3 → 4 → 5 (backend tests green) → 6 → 7 → 8 → 9 → 10.
