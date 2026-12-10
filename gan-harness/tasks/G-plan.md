# Task G plan (ECC planner): AICTE regions and a regional pendency heatmap

**Decision.** The region is worked out from the institution's state when it is read.
- There is no migration and no change to `users.region`, which is still a state and still the default filter.
- A new `region` filter (code, for example `southern`) sits next to `state`.
- `/queues?state=` already works on the backend (`queues.py:103,116`).

## Step 1: `backend/app/aicte_regions.yaml` (new)
- **Header.** A comment in the style of `routing.yaml:1-16`.
- **Top-level fields.**
  - `version: 1`
  - `status: provisional`
  - `note:` the state-to-office assignment is not verified against an AICTE source; an admin must verify it; changing it means bumping `version`.
- **`regions:`** 8 entries, each `{code, name, office, states}`. The assignment is provisional:
  - central / Central / Bhopal: Madhya Pradesh, Chhattisgarh, Gujarat
  - eastern / Eastern / Kolkata: West Bengal, Odisha, Jharkhand, Assam, Arunachal Pradesh, Manipur, Meghalaya, Mizoram, Nagaland, Sikkim, Tripura, Andaman and Nicobar Islands
  - north_western / North-Western / Chandigarh: Punjab, Haryana, Himachal Pradesh, Jammu and Kashmir, Ladakh, Chandigarh, Delhi, Rajasthan
  - northern / Northern / Kanpur: Uttar Pradesh, Uttarakhand, Bihar
  - south_central / South-Central / Hyderabad: Telangana, Andhra Pradesh
  - southern / Southern / Chennai: Tamil Nadu, Puducherry
  - south_western / South-Western / Bengaluru: Karnataka, Kerala, Lakshadweep
  - western / Western / Mumbai: Maharashtra, Goa, Dadra and Nagar Haveli and Daman and Diu

## Step 2: `backend/app/regions.py` (extend it, keep `in_state`)
- **Docstring.** A region is a group of states; `users.region` is still a state default.
- **`load_regions()`.** Cached with `@lru_cache`, following `routing.py:164-166`. It raises `ValueError` on:
  - a state listed in two regions (case-insensitive, stripped)
  - a missing note
  - the reserved code `unmapped`
- **`UNMAPPED`.** `{"code": "unmapped", "name": "Unmapped", "office": None}`.
- **`region_of(state) -> str`.** Returns a code; None, blank or an unknown state gives `"unmapped"`.
- **`in_region(code)`.**
  - `func.lower(func.trim(Institution.state)).in_(states)`.
  - For `unmapped`: `or_(state IS NULL, notin_(all_states))`.
- **`region_param`.** A FastAPI dependency: `Annotated[str|None, Query(max_length=32)]`. Unknown codes return 422 "Unknown region".

## Step 3: analytics (`backend/app/api/applications.py` ~458-545)
- **Schemas.**
  - Rename `RegionStatsOut` to `StateStatsOut{state,total,pending,approved,rejected,oldest_pending_days}`.
  - New `RegionStatsOut{code,name,office,total,pending,approved,rejected,oldest_pending_days:int|None,states:list[StateStatsOut]}`.
  - `AnalyticsOut.by_region: list[RegionStatsOut]`, plus `regions_version`, `regions_provisional`, `regions_note`.
- **Endpoint.**
  - Take a `region` parameter via `region_param` and apply `in_region` next to `in_state`.
  - Keep the state loop and add the oldest pending age per state from the existing `age_days`. Group by `region_of`.
  - Always return all 8 regions in YAML order, including zero rows. Add the `unmapped` row only when its total is above 0.
  - Committee scoping is unchanged.
- **`list_applications`.** Accept the same `region` parameter.

## Step 4: queues and reports
- **`api/queues.py`.** Add `region` and the filter `if region and role != institution: where(in_region)`.
- **`reports.py` `Filters`.**
  - Add `region`, and include it in `recorded()` so the export audit logs it.
  - Apply `in_region` in `case_query` and `alert_rows`. `lease_rows` reuses `case_query`.
- **`api/reports.py`.** `filters_from` validates `region`. `SummaryOut` and its return value gain `region`.
- **CSV.** No region column, so the fixed-columns test stays unchanged.

## Step 5: frontend
- **`applications.ts`.**
  - New `Analytics` type.
  - `fetchQueues(params?: {state?, region?})` builds a query string. Move the `query()` helper from `reports.ts` into `api.ts` and export it.
- **New `components/RegionHeatmap.tsx`.**
  - **Grid.** 8 buttons (`grid-cols-2 sm:grid-cols-4`), plus an "Unmapped" cell when it is returned.
  - **Cell text.** Region name, office, "N pending", and "oldest N days" or "none pending". Colour is never the only signal.
  - **Intensity.** Pending count relative to the largest region, in 4 steps: `bg-paper`, `bg-review/15`, `bg-review/35`, `bg-review/60`. Existing tokens only, no stamp.
  - **Selection.** The selected cell gets `aria-pressed` and `ring-2 ring-ink`.
  - **Legend and note.** A text legend, and a "Provisional mapping" note showing `regions_note`.
  - **Drill-down.** Clicking a cell opens a panel with a table of the region's states (state, pending, oldest, approved, rejected).
    - Each state links to `/applications?state=…`.
    - The region gets two links: "Open queue" (`/applications?region=code`) and "Report" (`/reports?region=code`).
  - **Table equivalent.** A `<details><summary>Show as a table</summary>` with one row per region.
- **`Dashboard.tsx`.** Replace the "By state" panel with `<Panel title="Pending by region">` wrapping `RegionHeatmap`.
- **`ApplicationsList.tsx`.**
  - Read `state` and `region` with `useSearchParams`; the query key is `["queues", state, region]`.
  - Show a "Filtered to {name} · Show all" line.
- **`ReportsPage.tsx`.**
  - Initial filters come from the URL `?region`/`?state`, otherwise from `user.region`.
  - Add a Region select fed by `analytics.by_region`.
  - The state list comes from `by_region.flatMap(r => r.states)`.
  - `reports.ts`: `ReportFilters` and `Summary` gain `region`.

## Step 6: demo data (deterministic, doesn't touch the stories)
- **`seed.py`.** `DEMO_SPREAD` adds three fixed institutions, each with an institution user:
  - `1-DEMO-0002` "Deccan College of Engineering", Maharashtra/Pune, `institution2@wasp.dev`
  - `1-DEMO-0003` "Hooghly Institute of Technology", West Bengal/Kolkata, `institution3@wasp.dev`
  - `1-DEMO-0004` "Gomti Polytechnic", Uttar Pradesh/Lucknow, `institution4@wasp.dev`
  - None of the names contains "ABC Institute", so the public lookup check in `committee.py` still holds.
- **`demo/client.py`.** Add the accounts to `ACCOUNTS`.
- **`demo/ops.py`.** Add `spread()`: log in as each extra institution, POST `/applications`, then `/submit` with no documents, as the tests do. These cases stay pending. Check that submitting without documents triggers no slow or failing LLM call.
- **`demo/__main__.py`.**
  - Add a `spread` subcommand.
  - `rehearse()` calls `ops.spread()` once, after the loop.

## Step 7: tests
- **New `tests/test_regions.py`.**
  - Every state the app knows maps to exactly one region, case- and space-insensitively.
  - Unknown, None or blank gives unmapped.
  - A duplicate state raises.
  - `status == "provisional"`.
- **`test_reports.py`.**
  - `queued(region="western")`.
  - Analytics with `region=southern`.
  - A bad region returns 422.
  - An "Atlantis" state lands in unmapped, in analytics and in the summary.
  - The export audit records the region.
- **`test_queues.py` (~570).** All 8 regions appear with total 0. Committee scoping still applies with a region set.
- **`test_demo.py`.** Stub `ops.spread` in the rehearse test and assert it is called once.

## Step 8: docs
- README regions row and "Regions" section: the 8 offices, the provisional YAML, the Unmapped fallback, `?region=`.
- `docs/DEMO.md`: a heatmap step (click Southern, drill into Tamil Nadu, open the filtered queue); `spread`; an empty heatmap means run `spread`.

## Risks
- The state-to-office assignment is provisional and must be verified.
- New demo cases show "oldest" as 0 days, so the heatmap's intensity comes from the pending count.
