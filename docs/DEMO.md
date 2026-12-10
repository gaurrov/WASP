# Demo script

One five-minute script, then optional extras. Run the script first. Use the extras only if there
is time or someone asks.

Every step in the main script is run by `python -m app.demo rehearse`, which fails loudly if one
of them misbehaves. Each extra says whether `rehearse` asserts it. Measured numbers for the pitch are
in [METRICS.md](METRICS.md).

---

## Before the day

```bash
git pull && docker compose up -d --build                    # images, migrations, seed
docker compose exec backend python -m app.demo prefetch     # demo PDFs and the embedding model
docker compose exec backend python -m app.demo preflight    # everything green?
docker compose exec backend python -m app.demo rehearse --times 3
```

- Prove it runs with no network, as it will at the venue:
  ```bash
  docker compose -f docker-compose.yml -f docker-compose.offline.yml up -d --force-recreate
  docker compose exec backend python -m app.demo rehearse --times 1
  ```
- Record a backup screen capture of the main script in case the laptop fails.
- Laptop: turn off sleep, updates and notifications; plug in; close Docker-heavy apps.
- If the official APH 2024-27 is loaded and verified, the citations show real clauses and the
  provisional badges go away. If not, keep the badges and say so. That is the honest state, and
  the Q&A below covers it.

## At the venue

```bash
docker compose -f docker-compose.yml -f docker-compose.offline.yml up -d
docker compose exec backend python -m app.demo preflight
docker compose exec backend python -m app.demo load --stage draft    # resets, then preloads
```

`load --stage draft` creates ABC Institute's application with 41 documents uploaded and extracted,
except the building certificate. Uploading 41 files on stage wastes a minute.

Open three windows. Each origin keeps its own login:

| Window | URL | Sign in as |
|---|---|---|
| Institution | http://localhost:5173 | institution@wasp.dev |
| Reviewer | http://127.0.0.1:5173 | reviewer@wasp.dev |
| Competent authority | a private window at http://localhost:5173 | authority@wasp.dev |

Keep `data/synthetic/abc_institute/` open in the file picker.

### Accounts

All use the password `wasp1234`.

| Email | Role | Notes |
|---|---|---|
| institution@wasp.dev | Institution | ABC Institute, the demo case |
| institution2@wasp.dev, institution3@wasp.dev, institution4@wasp.dev | Institution | Deccan, Hooghly and Gomti, for the regional heatmap |
| reviewer@wasp.dev | Reviewer | Tamil Nadu |
| reviewer2@wasp.dev | Reviewer | A second reviewer, to assign cases to |
| committee@wasp.dev | Committee officer | Tamil Nadu; sees committee stages only |
| authority@wasp.dev | Competent authority | Decides approvals and rejections |
| admin@wasp.dev | Administrator | Route override, rule changes, outbox |
| admin2@wasp.dev | Administrator | Approves rule changes proposed by admin@wasp.dev |

---

## Main script (5:00)

| Time | Window | Do | Say |
|---|---|---|---|
| 0:00 | Institution | Open the application. Point at the checklist and at the amber "Holder name" on `certificate_09.pdf`. Click it: the value is boxed on the page. | "An institution has uploaded 41 documents. WASP has read every one, using native text where there is some and OCR for scans. Every value links to where it was read, with a confidence. Below 80% it is never trusted: it goes to a person." |
| 0:40 | Institution | **Submit for review**. Accept the warning about the missing building certificate. | "They submit with a document missing. We don't block the submission. We record it as a finding." |
| 1:10 | Reviewer | Work queue, **Unassigned**, **Claim** the case. Walk the findings top-down. Open one evidence chip. | "Eight rules ran. A missing building certificate. Three faculty with no certificate. 'S. Priya' against 'S. Priyaa'. Too few faculty for the student numbers. A fire NOC expiring in 30 days. Each finding shows its evidence and the clause it relies on." |
| 1:50 | Reviewer | Point at a **provisional** badge and open where the norm comes from. | "Rules that encode an AICTE norm stay provisional until an officer checks them against the handbook clause. The system doesn't pretend a number is official." |
| 2:10 | Reviewer | **Request clarification**, type one line, send. | "The case now waits for the institution. The clock for their response has started." |
| 2:30 | Institution | Refresh. Replace `certificate_02.pdf` with `certificate_02_corrected.pdf`. Upload `building_certificate.pdf`. **Resubmit**. | "They fix exactly what was asked for." |
| 3:05 | Reviewer | Refresh. Point at **Round 2. Re-checked 3 of 8 rules**. | "Only the rules those two documents can affect ran again. The other five results carried over, unchanged. That is what makes continuous checking affordable." |
| 3:30 | Reviewer | Override any remaining findings with a one-line reason, then **Recommend approval**, with a note. | "Approval can't happen until every open finding has a human decision and a reason. The AI extracts and checks. People recommend and decide." |
| 3:55 | Authority | **Decide**: follow the recommendation (the reason is copied), then **Approve application**. | "The reviewer recommends. A competent authority decides. Going against the advice would need a written reason." |
| 4:15 | Institution | **Alerts** badge: "Fire safety NOC expires in 30 days". | "Approval is not the end. WASP keeps watching." |
| 4:35 | Administrator | **Alerts**, set **Check as of** to 40 days ahead, **Run monitoring now**. The NOC is now expired: the alert is critical and escalated. | "Forty days later the NOC has expired. The alert is now critical and has escalated." |
| 4:50 | Institution | Open the alert, **Upload renewal**, choose `fire_noc_renewed.pdf`. The alert moves to *Resolved*. | "A renewed certificate closes the alert on its own. Nobody ticks a box. The data shows the obligation is met." |

The audit trail is one scroll on the case page if there is time: every upload, extraction, rule run,
review, decision and alert, with who and when.

---

## Optional extras

Each extra is independent. Run them in any order after the main script. "Asserted by rehearse"
means the rehearsal checks it; the rest are shown live and are not checked.

### A. Regional heatmap and routing (about 2 min). Not asserted

Run `docker compose exec backend python -m app.demo spread` if the heatmap is empty.

| Window | Do | Say |
|---|---|---|
| Reviewer | Dashboard, **Pending by region**. Click **Southern**, open **Tamil Nadu**, then **Open queue**. | "The regional view starts from the state. The region mapping is provisional, and the panel says so." |
| Institution | **New application**. Change the type. For *Increase in intake*, tick *accredited* and watch the route change in **Where this will go**. | "The applicant doesn't choose the route. Rules decide it from the type and the intake. The panel says which rule applied, and that it is provisional." |
| Administrator | Open a case in scrutiny, **Change route** with a reason. | "An administrator can override the route while the case is in scrutiny. It goes in the audit trail." |
| Reviewer | Work queue, **Assign** a case to *AICTE reviewer, second*. | "Each stage belongs to one role. The assignment clears itself when the case moves to a stage someone else owns." |

### B. Expert visit and committee (about 4 min). Asserted by rehearse

```bash
docker compose exec backend python -m app.demo load --story committee --stage visit_booked
```

This loads a 300-seat extension, routed to an expert visit by rule, with the visit booked for today.

| Window | Do | Say |
|---|---|---|
| Committee officer | Open the case, **Claim**. Read the **Suggest panel** output and why each member is in or out, then **Confirm panel and book visit**. | "Hard rules are never relaxed. The numbers are provisional configuration. A person confirms the panel." |
| Committee officer | Record **Visit completed**, upload a PDF report, record the **Recommendation**, then **Advance**. | "The stage can't be passed with a milestone missing. Each milestone is in the audit trail, with who recorded it. The recommendation is advice only." |
| Institution | Open the case. | "The institution sees the visit date and the panel size. It doesn't see the report or the recommendation." |
| Competent authority | Read the **EVC recommendation (advisory)**. Use **Approve with conditions**, edit the text if needed. | "The conditions are the authority's words, and the institution sees them. The decision is still a person's." |
| Institution | Open **Conditions of approval**, upload the evidence against a condition. | "Evidence is attached to the condition. The approval stands while it is reviewed." |
| Reviewer | **Accept evidence**. | "The condition closes. The case stays approved. Nothing is reopened." |

### C. Public portal and reports (about 3 min). Lookup asserted by rehearse; reports not asserted

| Window | Do | Say |
|---|---|---|
| Logged out, a private window | Open `/verify`, search *ABC*, open the institution. | "Anyone can check an approval without an account. They see the name, AICTE ID, place, programme, year and date. Nothing else: no findings, no documents, no reviewers." |
| Logged out | **Track an application** with the case reference and `1-DEMO-0001`. Try a wrong ID. | "An applicant sees only the step reached. A wrong pair gets the same answer as an unknown case, so references can't be guessed." |
| Administrator | **Reports**: filter by state, download **Applications (CSV)**. Find the `report exported` event in the audit log. | "Exports can't run formulas, and every export is itself in the audit trail: who took it and how many rows." |

### D. Notifications, the journey and the digest (about 3 min). Partly asserted by rehearse

| Window | Do | Say |
|---|---|---|
| Institution | Open the case: **Where this case is**, **What happens next**, **Document validity**. Open **Notifications**. | "Where the case is, who holds it, what happens next and by when, in one place. The institution is told the date, never the panel's names." |
| Reviewer | **Overview**, **Pending tasks**. | "The system says what is overdue and who the case is waiting on." |
| Administrator | **Notifications > Delivery**. Press **Simulate a mailbox outage**, assign or claim a case, then on the failed row press **Try now (dev)** until it reads *Gave up*. **Restore the mailbox**, then **Retry now**. | "A message is never lost. It retries with growing waits, gives up visibly, and an administrator can send it again." |
| Administrator | `docker compose exec backend python -m app.demo digest`, then open **Notifications** as the institution. | "One morning summary instead of a message per alert. Only urgent items interrupt." |

`python -m app.demo preflight` reports the outbox backlog and any dead deliveries.

### E. Mock government integrations (about 2 min). Not asserted

Every output and label says it is a mock.

| Window | Do | Say |
|---|---|---|
| Institution | On **New application**, enter an NSWS reference, for example `NSW-100200`. | "The lookup is audited. It shows where NSWS would connect. Nothing is sent." |
| Institution | On a draft, press **Fetch from DigiLocker (mock)** for the fire NOC. | "A fetched certificate goes through the same checks as an upload." |
| Competent authority | After approval, open **Approval order (PDF)**, then **eSign (mock)**. | "The signature is a mock and does not change the status." |
| Administrator | **Notifications > Integrations** shows each adapter's mode and last call. | "Each channel fails on its own. A failing channel never blocks a case." |

### F. Fees and deposits (about 2 min). Not asserted

Every amount is an illustrative placeholder, not AICTE's fee schedule. Say so each time.

1. Institution: open the approved case, press **Pay (mock)** in the fees panel. "The server works out the amount. Nothing moves."
2. Administrator: record a **Deposit released** with a reason. It cannot exceed the deposit held.
3. Reports: open **Fee ledger reconciliation** and download **Fees (CSV)**. "Each line is audited. A hand-edited line would show up here."

### G. Tamper-evident audit trail (about 1 min). Asserted by rehearse (the round trip)

| Window | Do | Say |
|---|---|---|
| Reviewer or administrator | On a case, press **Verify integrity**: *Intact*. Press **Evidence pack** to download the zip. | "Every event is chained to the one before it. The pack lets an outside auditor check the record without trusting us." |
| Terminal | `docker compose exec backend python -m app.demo tamper`, then **Verify integrity** again: *Broken at event N*. | "Editing one line in the database is caught at that exact event." |
| Terminal | `docker compose exec backend python -m app.demo tamper --undo`, then verify again: *Intact*. | |

Known limit, if asked: removing the newest events isn't detectable until a head hash is published.

### H. Maker-checker rule change (about 1 min). Not asserted

| Window | Do | Say |
|---|---|---|
| Administrator (`admin@wasp.dev`) | **Compliance rules**, **Propose a change** on FAC-RATIO-001, with a reason. Press **Simulate**: the demo case moves. | "A change is a proposal. It runs against the same case before anyone approves it." |
| Administrator (`admin@wasp.dev`) | Approve is hidden for the proposer, and the API refuses it with 403. | "The person who proposed a change can't approve it." |
| Administrator (`admin2@wasp.dev`) | Approve with a reason. The new version goes live and the old one shows as superseded. | "Cases already checked keep the version they were pinned to." |

### I. Land lease risk (about 1 min). Lease cliff asserted by rehearse

| Window | Do | Say |
|---|---|---|
| Reviewer | **Reports**, **Land lease risk**. Find the case on leased land, its last safe admission date, and its "days to the cliff" tag. The warning windows are 365, 180 and 90 days (provisional). | "The campus is leased, so the lease must outlast the course. This is the last date a student can be admitted and still finish inside the lease. The course lengths are a working table, not yet checked against the handbook." |

---

## If something goes wrong

| Problem | Recovery, run in the backend container |
|---|---|
| A step misbehaves | `python -m app.demo load --stage <stage>` and continue from there. Main stages: `draft`, `submitted`, `clarification`, `resubmitted`, `approved`, `renewed`. Committee stages: `intake`, `scrutiny`, `claimed`, `visit_booked`, `milestones`, `advanced`, `approved`, `undertaking`, `public`, with `load --story committee --stage <stage>` |
| Not sure what is down | `python -m app.demo preflight` |
| Documents stuck "extracting" | `docker compose restart worker`. Tasks are redelivered safely |
| The browser shows stale state | Refresh. The API is the source of truth |
| The laptop or Docker dies | Play the backup recording |

`load` prints the application URL. Open it in the reviewer and institution windows.

---

## Questions

**Is the AI approving applications?** No. Extraction and retrieval are automated. Checks are
deterministic code. Anything uncertain goes to a reviewer. A reviewer recommends, and the competent
authority decides, with a written reason for any decision that departs from the advice.

**What if OCR misreads something?** Values below 80% confidence are flagged, not trusted. But
confidence is not a guarantee: in our tests some degraded scans gave a confident misread. That is why
cross-document checks exist. The faculty list and the certificate must agree, so a misread name shows
up as a mismatch.

**Why are some rules provisional?** Their numbers (the faculty ratio, the cadre ratio, the NOC
validity) are widely cited, but they have not been checked against the 2024-27 handbook text. The
system says so. An officer verifies each rule against the exact clause, and then it cites that clause.

**Does it work on real documents?** It is built and measured on a synthetic set that imitates real
ones. The extractors handle the layouts they were written for. Real documents vary, so the next step
is a pilot set, and then a fallback for fields the patterns miss. The numbers in METRICS.md are
measured on the synthetic set, not projected.

**Why LangGraph?** A case can wait days for a person. The workflow is checkpointed in Postgres. It
survives restarts, resumes in any worker, and knows where it is waiting.

**How does it scale?** Heavy work runs in background workers by queue, so more documents means more
workers. Re-validation after a resubmission reruns only what changed. We have not load-tested at
national scale.

**Where does data go?** Nowhere outside the machine. OCR and the embedding model run locally, and the
demo runs with the internet blocked.

**What did you not build?** SMS and push notifications, notices of the appeal hearing date, a live
connection to the AICTE portal or to any real government service, and evaluation on real documents.
Email goes to the dev mailbox unless an SMTP server is configured, and SMTP is untested against a real
provider.

**Can the audit trail be trusted?** Each case's events form a hash chain, so editing or deleting an
event inside it is detected at that event. Removing the newest events can't be detected unless the
head hash is published somewhere outside the system. We have not added that.
