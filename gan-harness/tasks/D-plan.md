# Task D plan (ECC planner + architect): EVC panel planning

## Decisions
- **Solver: pure-Python exact branch-and-bound, not OR-Tools.**
  - Member scores add up. The only rules across the whole panel are enough discipline matches and no two members from the same affiliation.
  - Panel size is 5 or fewer, from a few hundred experts. A depth-first search over candidates sorted by score, pruned with "current + best remaining ≤ best", takes milliseconds.
  - Skip CP-SAT: no demo gain, it needs a 30 MB wheel and an image rebuild on a memory-starved host, and its parallel search is not deterministic.
- **Determinism.**
  - Scores are integers.
  - Candidates sort by `(-score, load, name, email)`, and the first best panel wins.
  - Ties between panels go to the sorted email list that comes first.
- **Alternates** are the next 2 eligible experts outside the panel (reserves), not whole alternative panels.
- **COI by trust name.** Institutions have no trust field. Declared names are normalised and matched against `institution.name` and `application.declared.get("trust_name")`. The registry UI says so.
- **Experts are not users.**
  - Make `Notification.recipient_user_id` nullable.
  - Add `notify_email()`.
  - Don't create login users for experts.
- **Booking only through a confirmed panel.** The plain milestone POST of `visit_scheduled` returns 409 ("Book the visit by confirming a panel"), so the hard constraints can't be skipped. The hearing booking is unchanged.

## 1. Expert registry (model, migration, seed)
- **New `backend/app/models/panel.py`.**
  - **`Expert`** (`experts`, IdMixin/TimestampMixin):
    - name, `email` (unique), `home_state`, `disciplines` (JSONB list of codes)
    - `affiliation_institution_id` (FK to institutions, nullable)
    - `coi_institution_ids` (JSONB list), `coi_names` (JSONB list)
    - `blocked` (JSONB list of `{from, to, reason}`)
    - `is_active` (server default true)
  - **`EvcPanel`** (`evc_panels`):
    - `application_id` (FK, indexed), `round`, `visit_date` (Date)
    - `status` (confirmed | superseded), `rules_version`
    - `suggestion` (JSONB snapshot including the reasons)
    - `confirmed_by`, `confirmed_at`
  - **`EvcPanelMember`** (`evc_panel_members`):
    - `panel_id` FK, `expert_id` FK
    - `status` (active | dropped), `dropped_reason`
    - Unique (panel_id, expert_id)
  - **Load is derived:** active members on confirmed panels with a visit in the same month.
- **`models/__init__.py`:** export the three classes.
- **Migration** (`down_revision` = current head).
  - The three tables.
  - `notifications.recipient_user_id` nullable.
  - `server_default`s on non-null JSONB and boolean columns.
  - Autogenerate it, then read it.
- **New `backend/app/experts_seed.py`:** `synthetic_experts(seed=26262)` uses `random.Random(seed)` over fixed name, state and discipline pools to make 30 experts.
  - At least 4 per region.
  - The region covering Tamil Nadu gets 6.
  - One expert is affiliated to 1-DEMO-0001.
  - One declares a COI with "ABC Institute of Technology".
  - Emails look like `expert01@experts.example`.
- **`seed.py`:** upsert experts by email (idempotent), before the commit.

## 2. Panel rules (`backend/app/panel_rules.yaml`, parsed in `backend/app/panels.py`)
- **Format.** A versioned list in the style of `stages.yaml`: `version`, `status` (active | draft), and a required `norm_note` ("Provisional. Panel size, matching and load limits are illustrative, not from the APH 2024-27").
- **Fields:**
  - `panel_size: 3`
  - `min_discipline_match: 2`
  - `max_visits_per_month: 2`
  - `distinct_affiliations: true`
  - `weights: {same_region: 3, discipline_exact: 2, discipline_allied: 1, spare_load: 1}`
- **`disciplines:` map.** Each code has `label`, `keywords` (matched against `declared.programme`) and `allied` codes.
- **Parser.** Copy the checks in `milestones.py` (~74-117):
  - `norm_note` is required.
  - Versions are unique.
  - Discipline codes are known.
  - `panel_size` is from 1 to `MAX_PANEL` (`api/milestones.py` ~63).
  - `active_rules()` returns the latest active version, `lru_cache`d.
- **Unknown programme.** If it matches no discipline, the result is infeasible with "programme discipline not configured". The code never guesses.

## 3. Solver (`backend/app/panels.py`)
- **Pure function.** `suggest(cands, case, rules, keep=(), exclude=(), size=None) -> Suggestion | Infeasible` takes frozen dataclasses and no DB.
  - `Candidate`: id, name, email, region, disciplines, affiliation, coi, blocked, load.
- **Per-expert elimination.** Each expert is counted once, under the first reason that fails, in this order: `inactive`, `same_institution`, `declared_coi`, `unavailable` (visit date in a blocked range), `at_load_limit`, `excluded`.
- **Panel-level failures:** "need N, M eligible", "need K discipline matches, J eligible match", "affiliations clash".
- **Output.**
  - `Infeasible`: `{eliminated: {reason: count}, eligible, failures: [text]}`.
  - `Suggestion`: `members[{id, name, score, reasons: {region, same_region, discipline, strength, load, max_load}}]`, `alternates[≤2]`, `score`, `rules_version`.
- **DB wrapper.** `build_candidates(db, application, visit_date)`:
  - `region_of()` for the institution and for each expert.
  - Load from one grouped query (confirmed panels, same month, other applications).
- **Validation.** `validate(cands, case, rules, ids) -> list[str]` checks the same hard constraints on a fixed panel.

## 4. API (`backend/app/api/panels.py`, registered in `main.py`)
- **Experts (admin).**
  - `GET /experts` (filters `q`, `region`, `active`), `POST /experts`, `PATCH /experts/{id}`. No delete: deactivate instead.
  - `record_event("expert_created" | "expert_updated", actor_id, expert_id, changes)` on each write.
  - Committee officers can read `GET /experts`.
- **`POST /applications/{id}/panel/suggest {visit_date, keep?, exclude?}`.**
  - StageActor (as in `api/milestones.py`) plus `load_application`.
  - Allowed only while the case is in `evc_review`.
  - It has no side effects, so no event.
- **`POST /applications/{id}/panel/confirm {visit_date, expert_ids, notes?}`**, run in the threadpool like the milestone POST:
  1. Lock the case and run the same checks as the milestone recorder.
  2. `validate()`. Violations return 422 `{violations}`.
  3. Supersede the previous confirmed panel.
  4. Insert the panel and members, storing the snapshot plus the swaps against the suggestion.
  5. Book the milestone with `record_step(... {"visit_date", "panel": [names], "notes"}, via_panel=True)`.
  6. `record_event("evc_panel_confirmed", application_id, panel_id, expert_ids, visit_date, rules_version, swapped)`.
  7. Send each expert `producers.panel_invited`.
  8. Commit, then `request_scan`.
- **Change in `api/milestones.py`.**
  - Rename `_recorded` to `record_step`, update its caller, and add `via_panel: bool = False`.
  - In the schedule branch, raise 409 when `kind == "visit_scheduled"` and `via_panel` is false.
- **`POST /applications/{id}/panel/members/{expert_id}/drop {reason}`.**
  - 409 once `visit_completed` is done.
  - Set the member to dropped and record `evc_panel_member_dropped`.
  - Return `suggest(keep=remaining, exclude=[dropped], size=1)`. The officer then re-confirms through `/confirm`, which reschedules.
- **`GET /applications/{id}/panel`.** The current panel, staff only. Institutions still see only the panel size.

## 5. Notifications
- **`notifications/core.py`.** Add `notify_email(db, kind, to, title, body, dedupe_key, application)`.
  - It inserts a Notification with `recipient_user_id=None` and one delivery per enabled channel.
  - It sets `QUEUED_FLAG` and records `notification_created`.
  - It reuses `render_email`.
- **`notifications/producers.py`.** Add `panel_invited(db, application, expert, visit_date, panel_id)` with dedupe key `evc-panel:{panel_id}:{expert_id}`. The wording gives the visit date and institution name, and no internal notes.
- **`api/notifications.py`.**
  - Change the outbox `join(User)` to an `outerjoin`.
  - In `_delivery_out`, use the recipient's email if there is one, otherwise `rendered["to"]`.
  - Check every other query that assumes `recipient_user_id` is not null.

## 6. Frontend
- **`frontend/src/panels.ts`:** types plus `suggestPanel`, `confirmPanel`, `dropMember`, `fetchPanel`, `fetchExperts`, `saveExpert`.
- **`components/PanelPlanner.tsx`**, rendered by MilestonePanel's MilestoneForm in place of the names textarea when `m.kind === "visit_scheduled"`.
  - Date field and a "Suggest panel" button (secondary).
  - Member rows show, for example, "Same region (South-Central)", "Discipline: computer science, exact match", "Load 1 of 2 this month", plus a Pill saying the rules are provisional.
  - Alternates, each with "Swap in for…".
  - The infeasibility report is a Notice (tone review) with a count per reason and the panel-level failures.
  - 422 violations show inline.
  - "Confirm panel and book visit" is the ONLY stamp button.
  - A confirmed panel has "Mark unavailable" per member, which leads to the replacement suggestion and a re-confirm.
- **`pages/ExpertsPage.tsx`.**
  - Admin table with name, region, disciplines, active, load this month.
  - An edit drawer for disciplines, COI ids and names, blocked ranges and active.
  - Add the route `/experts` and an admin-only nav item (lucide `Users`).
  - Sentence case and tokens only.

## 7. Demo
- **`demo/committee.py` `visit_booked`.**
  1. The admin PATCHes one fixed seeded expert, setting `blocked` to an absolute list that covers today (idempotent).
  2. The committee officer calls suggest twice and asserts identical results (`check("suggestion is deterministic", a == b)`).
  3. Assert `eliminated` has `same_institution` ≥1, `declared_coi` ≥1 and `unavailable` ≥1, and that each member has reasons.
  4. Confirm with `expert_ids` and today's date.
  5. Assert the `visit_scheduled` milestone has the names, and the outbox has a delivery to an expert email.
- **`demo/ops.py` reset.** Delete `evc_panel_members` and `evc_panels` before `applications`. Experts are reference data and survive a reset.
- **`docs/DEMO.md`.** Add a row before "Visit completed": Committee officer → Suggest panel → reasons and exclusions → Confirm. Say: "Hard rules are never relaxed; the provisional numbers are config; a person confirms."

## 8. Tests (`backend/tests/test_panels.py`)
- **Solver (pure).**
  - Determinism.
  - Tie-break by email.
  - Each elimination reason, with counts adding up to the total.
  - Infeasible when too few eligible, when discipline coverage falls short, and when affiliations clash.
  - Unknown programme.
  - `keep`/`exclude`.
  - 300 experts with a panel of 5 in under 1s.
- **Rules parser.** Rejects a missing `norm_note`, a duplicate version and an unknown discipline. Drafts are ignored.
- **API.**
  - Suggest is allowed only in `evc_review`. Institutions get 404. Reviewers and committee officers get 200.
  - Confirm books the milestone, writes the events, and creates expert deliveries with a null user.
  - A COI swap returns 422.
  - Drop, replace and re-confirm records `milestone_rescheduled` and supersedes the old panel.
  - Load goes up for a second case in the same month.
  - A plain `visit_scheduled` POST returns 409.
  - Admin CRUD is audited. Non-admins get 403.
- **`tests/conftest.py` `record_milestone`.** For `visit_scheduled`, seed 3 matching experts and POST `/panel/confirm`, so existing `complete_milestones` callers keep working.
- **`test_notifications.py`.** The outbox lists a delivery with no user.

## 9. Docs
README rows for `panels.py`, `panel_rules.yaml` and `api/panels.py`, the API reference, the data model, and a provisional note.

## Order
1. Models and migration.
2. Rules and parser.
3. Solver and its unit tests.
4. `notify_email` and the outbox outer join.
5. API, the `record_step` guard and the conftest helper.
6. Seed.
7. Frontend.
8. Demo and docs.
9. Lint, `alembic check` and rehearse.

## Risks
- The `visit_scheduled` guard changes the shared test helper.
- A nullable `recipient_user_id` touches the outbox queries.
- Out of scope: CSV import, expert self-service, alternate whole panels.
