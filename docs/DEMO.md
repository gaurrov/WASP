# WASP — demo playbook

A 7-minute live demo of the full story, with preparation, a run sheet, fallbacks and Q&A prep.
Every step below is also executed and asserted by `python -m app.demo rehearse`.
Measured numbers for the pitch are in [METRICS.md](METRICS.md).

---

## 1. The day before (with internet)

```bash
git pull && docker compose up -d --build          # images, migrations, seed
docker compose exec backend python -m app.demo prefetch    # demo PDFs + embedding model
docker compose exec backend python -m app.demo preflight   # everything green?
docker compose exec backend python -m app.demo rehearse --times 5
```

- If you have the official APH 2024-27 PDF: load it (README → *Loading the AICTE handbook*) and
  verify the three draft rules on the **Rules** page. Citations then show real clauses and the
  "provisional" badges disappear. If not, keep the badges and say so (it's a strength, see Q&A).
- Prove it works offline, exactly as it will at the venue:
  ```bash
  docker compose -f docker-compose.yml -f docker-compose.offline.yml up -d --force-recreate
  docker compose exec backend python -m app.demo rehearse --times 3
  ```
- Record a backup screen capture of the whole run sheet (section 3) in case the laptop fails.
- Laptop: disable sleep/updates/notifications, plug in, close Docker-heavy apps.

## 2. At the venue (10 minutes before)

```bash
docker compose -f docker-compose.yml -f docker-compose.offline.yml up -d
docker compose exec backend python -m app.demo preflight
docker compose exec backend python -m app.demo load --stage draft     # resets, then preloads
```

`load --stage draft` creates ABC Institute's application with all 41 documents uploaded and
extracted, **except** the building certificate. Uploading 41 files by hand on stage wastes a
minute; showing them already there doesn't.

Open three browser windows (each origin keeps its own login):

| Window | URL | Log in as |
|---|---|---|
| Institution | http://localhost:5173 | institution@wasp.dev |
| Reviewer | http://127.0.0.1:5173 | reviewer@wasp.dev |
| Admin | private/incognito window, http://localhost:5173 | admin@wasp.dev |

Password for all: `wasp1234`. Two more accounts exist for the queue demo below:
`reviewer2@wasp.dev` (a second reviewer to assign cases to), `authority@wasp.dev` (the competent authority, who decides), and `committee@wasp.dev` (a committee
officer, who only ever sees cases at an EVC or SAC/SHC stage). Have `data/synthetic/abc_institute/` open in the file picker.

## 3. Run sheet (~7 min)

| # | Time | Window | Do | Say |
|---|---|---|---|---|
| 1 | 0:00 | Institution | Open the application. Point at the checklist, field counts, "3 to verify" on `certificate_09.pdf`. | "An institution has uploaded 41 documents. WASP has already read every one: native text, and OCR for scans." |
| 2 | 0:40 | Institution | Click `certificate_09.pdf`. Click the amber *Holder name*. | "This is a bad photocopy. Every value is linked to where it was read on the page, with a confidence. Below 80% it's never trusted: it goes to a human." |
| 3 | 1:20 | Institution | Back → **Submit for review** (side panel) → accept the missing-document warning. | "They submit with a document missing. We don't block; we record it." |
| 4 | 1:40 | Reviewer | Work queue → *Unassigned* → **Claim** the application, then open it. Walk the findings top-down. Click one evidence chip. | "Seven rules ran in under a second. Missing building certificate. 3 of 20 faculty have no certificate. 'S. Priya' versus 'S. Priyaa'. 20 faculty for 480 students against 1:20. Fire NOC expiring in 30 days. Each finding shows its evidence, and the clause it enforces." |
| 5 | 2:50 | Reviewer | Point at a **provisional** badge and its *where this norm comes from*. | "Rules encoding AICTE norms stay provisional until an officer verifies them against the handbook clause. The system never pretends a number is official." |
| 6 | 3:10 | Reviewer | **Request clarification…** → type a short message → send. | "The case is now paused, waiting for the institution, and the clock starts on their response." |
| 7 | 3:30 | Institution | Refresh. Banner + alert badge. **Replace** `certificate_02.pdf` with `certificate_02_corrected.pdf`; **Upload** `building_certificate.pdf` → **Resubmit**. | "They fix exactly what was asked." |
| 8 | 4:15 | Reviewer | Refresh. Point at **"Round 2: re-checked 3 of 7 rules"**. | "Only the rules those two documents can affect re-ran. The other four results are carried over, untouched. That's what makes continuous checking cheap at scale." |
| 9 | 4:45 | Reviewer | Override the remaining findings with one-line reasons → **Recommend approval** → note. | "Approval is impossible until every open finding has a human decision with a reason. AI extracts and checks; people recommend and decide." |
| 9b | 5:00 | Authority | **Decide**: follow the recommendation (no reason needed; it is copied) → **Approve application**. | "The reviewer recommends; a competent authority decides. Departing from the advice needs a written reason." |
| 10 | 5:25 | Institution | **Alerts** badge → "Fire safety NOC expires in 30 days". | "Approval isn't the end. WASP keeps watching." |
| 11 | 5:45 | Admin | **Alerts** → *Check as of* a date 40 days ahead → **Run monitoring now**. | "Fast-forward 40 days: the NOC has expired, the alert is critical and escalated." |
| 12 | 6:10 | Institution | Alert → **Upload renewal** → `fire_noc_renewed.pdf`. Show it moved to *Resolved*. | "A renewed certificate closes the alert by itself. Nobody ticks a box; the data proves it." |
| 13 | 6:35 | Reviewer | Scroll to the **Audit trail**. | "Every upload, extraction, rule run, review, decision and alert, with who and when." |
| 14 | 6:55 | Reviewer | **Reports** → **Land lease risk**. Point at the case on leased land, its last safe admission date and the *within 180 days* tag. Then open the case's validity panel. | "The campus is leased, so the lease has to outlast the course. This is the last date a student can be admitted and still finish inside it. The rule is a draft: its course lengths are a working table, not yet checked against the handbook." |

### Optional: regional heatmap (~2 min, after step 3)

Run `docker compose exec backend python -m app.demo spread` if the heatmap is empty. Dashboard: **Pending by region**. Click **Southern**, open its state **Tamil Nadu**, then **Open queue** for the filtered work queue. The region mapping is provisional, and the panel says so.

### Optional: routing and queues (~2 min, after step 3)

| Window | Do | Say |
|---|---|---|
| Institution | **New application**. Switch the type (eight provisional types). For *Increase in intake*, tick *accredited* and watch the route drop from expert visit to scrutiny only in **Where this will go**. | "The applicant doesn't choose the route. Rules decide it from the type and the intake, and the panel says which rule and why. It's marked provisional: nobody has checked that mapping against the handbook yet." |
| Admin | Open a case in scrutiny → **Approval route** → **Change route** with a reason. | "An administrator can override it, with a reason, until the case leaves scrutiny. It's in the audit trail." |
| Reviewer | **Work queue**: Unassigned, then **Assign** a case to *AICTE reviewer, second*. | "Each stage belongs to a role. Scrutiny is the reviewer's, EVC is the committee's. A case is claimed or assigned, and the assignment clears itself when the case moves to a stage someone else owns." |
| Committee officer | Sign in as `committee@wasp.dev` (use a case on the *Scrutiny and EVC* route, advanced to EVC). | "Same data, different queue. The committee officer sees only committee stages, can read the findings but can't review, clarify or decide." |

Only an administrator changes a route, and the institution never sees who holds its case, only
the role.

### Optional: the committee story (~3 min)

Seed a case at the EVC stage: create an *Increase in intake* application (it routes to EVC by rule), submit, review every finding, advance.

| Window | Do | Say |
|---|---|---|
| Committee officer | **Suggest panel**, read each member's reasons and who was left out, then **Confirm panel and book visit**. | "Hard rules are never relaxed; the provisional numbers are config; a person confirms." |
| Committee officer | Open the case, **Claim**. Try **Advance** (disabled, with the reason). Record **Visit scheduled**, **Visit completed**, upload a PDF report, then the **Recommendation**. | "The stage can't be passed with nothing recorded. Milestones go in order, and each one is in the audit trail with who recorded it." |
| Institution | Open the case. | "The institution sees the visit date and the size of the panel. Not the report, not the recommendation." |
| Reviewer | Open the case: **EVC recommendation (advisory)**. Advance, then decide. | "The recommendation is advice. Even 'does not support' decides nothing; a reviewer still approves or rejects." |
| Admin | **Alerts**, run a scan with a date a fortnight ahead. | "A missed milestone raises an alert for the committee, which escalates if nothing happens." |

If a case is held by someone, only they or an administrator can act on it; anyone else is told who holds it.

### Optional: the public portal and reports (~3 min)

| Window | Do | Say |
|---|---|---|
| Logged out (a private window) | Open `/verify` (the login page links to it). Search *ABC*, open the institution. | "A student or parent can check an approval without an account. They see the name, AICTE ID, place, programme, year and the date. Nothing else: no findings, no documents, no names of reviewers. Only institutions with an approved application appear." |
| Logged out | **Track an application**: the reference from the case file (for example `EoA/2026-27/2944A6`) and `1-DEMO-0001`. Then try a wrong ID. | "An applicant sees only the step reached. A wrong pair gets the same answer as an unknown case, so references can't be guessed. The page says it is demonstration data." |
| Admin | **Reports**: filter by region or state, download **Applications (CSV)**, open it. Scroll to the **Audit log** and find the `report exported` event. | "Exports are spreadsheets that can't run formulas, and every export is itself in the audit trail with who took it and how many rows. The state filter is how another regional office would start." |

### Optional: notifications, the journey and the next action (~3 min)

Use the committee case above, with the visit scheduled for a few days ahead.

| Window | Do | Say |
|---|---|---|
| Institution | Open the case: **Where this case is** (the journey), **What happens next** ("Get ready for the visit on ..."), **Document validity**. The bell shows unread messages; open **Notifications**. | "Where is it, who holds it, what must happen next and by when, in one glance. The institution is told the date, never the panel's names or the recommendation." |
| Reviewer or committee officer | **Overview**: **Pending tasks** by urgency, with what you are waiting on others for. | "Fewer manual follow-ups: the system says what is overdue and who has it." |
| Admin | **Notifications > Delivery**: sent count and the dev mailbox preview. Press **Simulate a mailbox outage**, then assign or claim a case, and on the failed row press **Try now (dev)** until it reads *Gave up* (five attempts; the button exists only in dev). **Restore the mailbox**, press **Retry now**. | "A message is never lost: it retries with growing waits, gives up visibly, and an administrator can send it again. The same alert never notifies someone twice." |
| Admin | `python -m app.demo digest`, then open **Notifications** as the institution. | "One morning summary instead of a message per alert. Only urgent ones interrupt you." |
| Admin | **Alerts**, scan with a date a fortnight ahead. | "The overdue milestone alert reaches the committee officer, and the escalation reaches the administrator as a notification." |

`python -m app.demo preflight` reports the outbox backlog and any dead deliveries.

### Optional: mock government integrations (~2 min)

Mock only. Every output and label says so.

| Window | Do | Say |
|---|---|---|
| Institution | On **New application**, enter an optional **NSWS reference** (for example `NSW-100200`). | "The lookup is audited. It shows where NSWS would plug in; nothing is sent." |
| Institution | On a draft case, press **Fetch from DigiLocker (mock)** on the fire NOC. The file is checked like an upload and labelled with its source. | "A fetched certificate goes through the same checks as an upload." |
| Competent authority | After approval, open **Approval order (PDF)**, then **eSign (mock)**. | "The signature is labelled mock and does not change the status." |
| Admin | **Notifications > Integrations** shows each adapter's mode and last call. Set `WASP_SANDES_MODE=sandbox`, restart the backend and worker, and approve a case. Sandes fails and the email still arrives. | "Each channel fails on its own; the case is never blocked." |

### Optional: fees and deposits, illustrative (~2 min)

Every amount is an illustrative placeholder, not AICTE's fee schedule. Say so each time.

1. Institution: open the approved case, then press **Pay (mock)** in the fees panel. "The server computes the amount. Nothing moves."
2. Admin: record a **Deposit released** on the same case with a reason. It cannot exceed the deposit held.
3. Reports: open **Fee ledger reconciliation** and download **Fees (CSV)**. "Each line is audited, and a hand-edited line would appear here."

### Second run sheet: the expert-visit story (~4 min)

`python -m app.demo load --story committee --stage visit_booked` sets this up: a 300-seat
extension, routed to the expert visit by rule, claimed by the committee officer, with the visit
**booked for today** so it can truthfully be recorded as done today. (A visit can't be recorded
as done before the day it was booked for; if you book a later day, use **Reschedule** first.)

| Window | Do | Say |
|---|---|---|
| Institution | Open the case. | "Nobody chose the route: the intake of 300 triggered the expert visit rule, marked provisional. The institution is told the date." |
| Committee officer | **Visit completed**, upload a PDF report, **Recommendation**, then **Advance**. | "Four milestones, each in the audit trail. The recommendation is advice only." |
| Competent authority | Open the case, read the **EVC recommendation (advisory)**, approve. | "The decision is still a person's: the authority's, not the committee's or the reviewer's." |
| Institution | **Notifications**: "Your application was approved". | "Told, and the email is in the dev mailbox." |
| Competent authority | **Approve with conditions…**, prefilled from the committee's "supports with conditions" advice. Edit the text, due date and evidence type. | "The conditions are the authority's words, and the institution sees them. Approval is still a person's decision." |
| Institution | Open **Conditions of approval** and upload the library list against the condition. | "Evidence is attached to the condition. The approval stands while it is reviewed." |
| Reviewer | **Accept evidence**. | "The condition is closed and the case stays approved. Nothing was reopened." |
| Logged out | `/verify`, search *ABC*. | "And the public can see the approval." |

`python -m app.demo rehearse --times 3` runs both stories, asserting each step (the second adds
about 8 seconds). It resets before each run and leaves the last run's data in place.

### Optional: tamper-evident audit trail (~1 min)

| Window | Do | Say |
|---|---|---|
| Reviewer or admin | On a case, press **Verify integrity**: *Intact*. Press **Evidence pack** to download the zip (case, audit chain, findings, document hashes). | "Every event is chained to the one before it. The pack lets an outside auditor re-check the record without trusting us." |
| Terminal | `docker compose exec backend python -m app.demo tamper`, then **Verify integrity** again: *Broken at event N*. | "Editing one line in the database is caught at that exact event." |
| Terminal | `docker compose exec backend python -m app.demo tamper --undo`, then verify: *Intact* again. | |

### Optional: maker-checker rule change (~1 min)

| Window | Do | Say |
|---|---|---|
| Admin (`admin@wasp.dev`) | On **Compliance rules**, press **Propose a change** on FAC-RATIO-001, set max students per faculty to 25, give a reason, submit. Press **Simulate**: the demo case moves fail → pass. | "The change is a proposal. It runs against the same case before anyone approves it." |
| Admin (`admin@wasp.dev`) | The approve buttons are hidden for the proposer, and the API refuses a direct approval with 403. Press **Withdraw** only if the change is wrong. | "The person who proposed a change cannot approve it." |
| Second admin (`admin2@wasp.dev`) | Approve with a reason. Version 2 is live; version 1 shows as superseded in the history. | "Cases already checked keep version 1." |

## 4. If something goes wrong

| Problem | Recovery (in the backend container) |
|---|---|
| A step misbehaves | `python -m app.demo load --stage <next stage>` and continue from there. Stages: `draft`, `submitted`, `clarification`, `resubmitted`, `approved`, `renewed`. For the committee story: `load --story committee --stage <intake, scrutiny, claimed, visit_booked, milestones, advanced, approved, undertaking, public>`. |
| Not sure what's down | `python -m app.demo preflight` |
| Documents stuck "extracting…" | `docker compose restart worker` (tasks are redelivered safely) |
| Browser shows stale state | Refresh; the API is the source of truth |
| Laptop or Docker dies | Play the backup recording; screenshots are in the deck |

`load` prints the application URL; open it in the reviewer and institution windows.

## 5. Q&A prep (answer honestly)

**Is the AI approving applications?** No. Extraction and retrieval are automated; checks are
deterministic code; anything uncertain is routed to a reviewer; approval requires a human decision
with a written reason for every open finding.

**What if OCR misreads something?** Values below 80% confidence are flagged, never trusted. But
confidence isn't a guarantee: in our tests some degradation levels produced a confident misread
name. That's why cross-document checks exist: the faculty list and the certificate must agree, so
a misread name surfaces as a mismatch for review.

**Why are some rules "provisional"?** Their numbers (1:20, 1:2:6, fire NOC validity) are widely
cited, but we haven't yet verified them against the 2024-27 handbook text. The system shows that
openly; an officer verifies each rule against the exact clause, then it cites it.

**Does it work on real documents?** It's built and measured on a synthetic set that mirrors real
ones. The pattern-based extractors handle the layouts we wrote them for. Real documents vary, so
the next step is a pilot set and an LLM fallback for fields the patterns miss. All numbers in
METRICS.md are measured, not projected.

**Why LangGraph?** A case can wait days for a reviewer or institution. The graph is checkpointed
in Postgres, so it survives restarts, resumes in any worker, and knows exactly where it's waiting.

**How does it scale?** Heavy work runs in background workers by queue, so more documents means
more workers, not a slower portal. Incremental re-validation re-checks only what changed. We
haven't load-tested at national scale; the architecture separates the parts that need to scale.

**Where does data go?** Nowhere: everything runs on-premises, including OCR and the embedding
model. This demo runs with the internet blocked.

**What did you not build?** Email/SMS delivery of alerts, appeal notifications for the hearing date, integration
with the AICTE portal, and evaluation on real documents.

**Can the audit trail be trusted?** It is a hash chain per case: editing or deleting an event inside a
chain is caught at that event. Removing the newest events can't be detected without an external
anchor (for example, publishing the head hash), which we have not added.
