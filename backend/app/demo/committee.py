"""The second demo story: an application that needs an expert visit.

It runs after the main story (see `rehearse`) on the same data, and drives the real API as five
people: the institution, a reviewer, the committee officer, an admin, and a member of the public.
Each stage leaves the system where that part of the live demo starts, so `load --story committee
--stage visit_booked` sets up the state used to show the visit being recorded.

  intake       a 300-seat extension: the system derives the expert-visit route (not the applicant)
  scrutiny     the reviewer clears the findings and sends the case to the committee
  claimed      the committee officer claims it; they can't approve or reject
  visit_booked the visit is booked for today (so it can truthfully be recorded as done today)
  milestones   visit done, report uploaded, recommendation recorded
  advanced     the committee officer advances the case; the reviewer now holds it
  approved     the reviewer approves; the institution is told; nothing is stuck in the outbox
  undertaking  the institution evidences the approval's condition; the reviewer accepts it, and the
               case stays approved
  public       a logged-out visitor finds the institution and tracks the case
"""

import json
import tempfile
import time
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import pymupdf

from app import synthetic
from app.demo.client import API, Client, DemoError, wait_until
from app.demo.scenario import DECLARED

STAGES = [
    "intake",
    "scrutiny",
    "claimed",
    "visit_booked",
    "milestones",
    "advanced",
    "approved",
    "undertaking",
    "public",
]
YEAR = "2027-28"  # a different year from the main story, so the public page shows a new approval
INTAKE = 300  # the placeholder threshold in routing.yaml (ROUTE-EXT-002)
AWAY_EXPERT = "expert03@experts.example"  # seeded; blocked for today in the visit step


def visit_report() -> bytes:
    doc = pymupdf.open()
    doc.new_page(width=595, height=842).insert_text(
        (60, 90), "Demonstration visit report (synthetic). Not a real AICTE document.", fontsize=11
    )
    return doc.tobytes()


def library_list() -> bytes:
    doc = pymupdf.open()
    doc.new_page(width=595, height=842).insert_text(
        (60, 90), "Demonstration library list (synthetic). Not a real AICTE document.", fontsize=11
    )
    return doc.tobytes()


CONDITION = {
    "text": "Add the library titles noted by the committee",
    "category": "infrastructure",
    "within_days": 90,
    "evidence_doc_type": "other",
    "severity": "medium",
}


@dataclass
class CommitteeStory:
    inst: Client = field(default_factory=lambda: Client("institution"))
    reviewer: Client = field(default_factory=lambda: Client("reviewer"))
    committee: Client = field(default_factory=lambda: Client("committee"))
    admin: Client = field(default_factory=lambda: Client("admin"))
    authority: Client = field(default_factory=lambda: Client("authority"))
    app_id: str = ""
    reference: str = ""
    timings: dict[str, float] = field(default_factory=dict)

    # --- helpers -------------------------------------------------------------------------

    def detail(self) -> dict:
        return self.inst.get(f"/applications/{self.app_id}")

    def wait_status(self, *statuses: str) -> dict:
        return wait_until(
            f"status in {statuses}",
            lambda: (d := self.detail())["status"] in statuses and d or None,
        )

    def check(self, label: str, ok: bool, detail: str = "") -> None:
        if not ok:
            raise DemoError(f"{label} {detail}".strip())

    def denied(self, client: Client, path: str, body: dict | None = None) -> int:
        res = client.http.post(path, json=body)
        return res.status_code

    def stage_action(self, client: Client, action: str, reason: str) -> None:
        client.post(f"/applications/{self.app_id}/stage", {"action": action, "reason": reason})

    def milestone(self, client: Client, kind: str, body: dict) -> None:
        client.post(f"/applications/{self.app_id}/milestones/{kind}", body, expect=201)

    # --- stages --------------------------------------------------------------------------

    def intake(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            synthetic.generate(folder, date.today())
            manifest = json.loads((folder / "manifest.json").read_text())
            # The campus is leased, and its last safe admission falls 150 days out (within_180).
            cliff = date.today() + timedelta(days=150)
            lease = synthetic.land_document(cliff.replace(year=cliff.year + 4))[0]
            files = [
                (
                    m["file"],
                    m["doc_type"],
                    lease
                    if m["doc_type"] == "land_document"
                    else (folder / m["file"]).read_bytes(),
                )
                for m in manifest["documents"]
                if not m.get("scanned")  # no OCR: this story is about the committee, not extraction
            ]
        # The applicant tries to pick the route. It is ignored: the route is derived.
        app = self.inst.post(
            "/applications",
            {
                "application_type": "extension_of_approval",
                "academic_year": YEAR,
                "declared": {**DECLARED, "sanctioned_intake": INTAKE},
                "workflow_route": "scrutiny_only",
            },
        )
        self.app_id = app["id"]
        self.reference = ""
        self.check("route is derived, not chosen", app["workflow_route"] == "scrutiny_evc")
        self.check("routing rule recorded", app["routing"]["rule_code"] == "ROUTE-EXT-002")
        self.check("routing is provisional", app["routing"]["provisional"] is True)
        for name, doc_type, data in files:
            self.inst.upload(self.app_id, name, data, doc_type)
        wait_until(
            "extraction",
            lambda: all(d["processing_status"] == "done" for d in self.detail()["documents"]),
        )
        self.inst.post(f"/applications/{self.app_id}/submit")
        self.wait_status("needs_review", "ready_for_decision")

    def scrutiny(self) -> None:
        for f in self.reviewer.get(f"/applications/{self.app_id}/findings"):
            if f["status"] in ("fail", "needs_review", "unable_to_determine"):
                self.reviewer.post(
                    f"/findings/{f['id']}/review",
                    {"outcome": "override", "comment": f"Verified offline ({f['rule']['code']})."},
                )
        self.stage_action(self.reviewer, "advance", "Scrutiny is done; the visit is needed.")
        self.wait_status("evc_review")
        queue = self.committee.get("/queues")
        unassigned = next(g for g in queue["groups"] if g["key"] == "unassigned")
        self.check(
            "case is in the committee queue",
            any(i["id"] == self.app_id for i in unassigned["items"]),
        )

    def claimed(self) -> None:
        self.committee.post(f"/applications/{self.app_id}/claim")
        owner = self.detail()
        self.check("owner role is the committee", owner["owner"]["role"] == "committee_officer")
        decision = {"decision": "approve", "reason": "Trying to approve from the committee."}
        self.check(
            "committee officer can't approve",
            self.denied(self.committee, f"/applications/{self.app_id}/decision", decision) == 403,
        )
        self.check(
            "reviewer can't decide at the committee stage",
            self.denied(self.reviewer, f"/applications/{self.app_id}/decision", decision) == 403,
        )

    def visit_booked(self) -> None:
        today_date = datetime.now(UTC).date()
        today = today_date.isoformat()
        # The admin sets one fixed seeded expert away for today, so the blocked-date rule shows.
        away = self.admin.get("/experts", q=AWAY_EXPERT)[0]
        res = self.admin.http.patch(
            f"/experts/{away['id']}",
            json={
                "blocked": [
                    {
                        "from": (today_date - timedelta(days=1)).isoformat(),
                        "to": (today_date + timedelta(days=1)).isoformat(),
                        "reason": "Demo: away",
                    }
                ]
            },
        )
        self.check("the away expert is set", res.status_code == 200, res.text)
        plan = f"/applications/{self.app_id}/panel/suggest"
        first = self.committee.post(plan, {"visit_date": today})
        self.check(
            "suggestion is deterministic", first == self.committee.post(plan, {"visit_date": today})
        )
        suggestion = first["suggestion"]
        self.check("a panel is suggested", suggestion is not None, str(first["infeasible"]))
        elim = suggestion["eliminated"]
        self.check("same-institution rule fired", elim.get("same_institution", 0) >= 1, str(elim))
        self.check("declared COI rule fired", elim.get("declared_coi", 0) >= 1, str(elim))
        self.check("blocked-date rule fired", elim.get("unavailable", 0) >= 1, str(elim))
        self.check("every member has reasons", all(m["reasons"] for m in suggestion["members"]))
        self.committee.post(
            f"/applications/{self.app_id}/panel/confirm",
            {
                "visit_date": today,
                "expert_ids": [m["id"] for m in suggestion["members"]],
                "notes": "Demo visit.",
            },
            expect=201,
        )
        action = self.inst.get(f"/applications/{self.app_id}/next-action")
        self.check("institution is told to get ready", "visit" in action["action"].lower())
        mailbox = self.admin.get("/notifications/outbox")["mailbox"]
        self.check(
            "experts were emailed without a login",
            any(d["recipient"].endswith("@experts.example") for d in mailbox),
        )

    def milestones(self) -> None:
        today = datetime.now(UTC).date().isoformat()
        self.milestone(self.committee, "visit_completed", {"visited_on": today})
        res = self.committee.http.post(
            f"/applications/{self.app_id}/milestones/report_uploaded",
            files={"file": ("visit_report.pdf", visit_report(), "application/pdf")},
        )
        self.check("report uploaded", res.status_code == 201, res.text)
        self.milestone(
            self.committee,
            "recommendation",
            {
                "value": "supports_with_conditions",
                "rationale": "Facilities match the declaration; the library needs more titles.",
            },
        )
        seen = self.inst.get(f"/applications/{self.app_id}/milestones")
        shown = json.dumps(seen)
        self.check("institution sees no recommendation", "library" not in shown)
        self.check("institution sees no advice", "supports_with_conditions" not in shown)

    def advanced(self) -> None:
        self.stage_action(self.committee, "advance", "Every milestone is recorded.")
        self.wait_status("ready_for_decision")
        self.check(
            "the competent authority holds the case",
            self.detail()["owner"]["role"] == "competent_authority",
        )

    def approved(self) -> None:
        self.authority.post(
            f"/applications/{self.app_id}/decision",
            {
                "decision": "approve",
                "reason": "Committee supports with conditions; approved.",
                "conditions": [CONDITION],
            },
        )
        self.wait_status("approved")
        conditions = self.inst.get(f"/applications/{self.app_id}/undertakings")
        self.check("the approval carries one condition", len(conditions) == 1, str(conditions))
        messages = wait_until(
            "approval notification",
            lambda: [
                n for n in self.inst.get("/notifications") if "approved" in n["title"].lower()
            ],
        )
        self.check("institution was told", bool(messages))
        leased = self.reviewer.get("/reports/lease-risk")
        row = next((r for r in leased if r["application_id"] == self.app_id), None)
        self.check("lease is in the within-180 tier", bool(row and row["tier"] == "within_180"))
        cliff = self.inst.get("/alerts", status="all")
        self.check("lease cliff alert raised", any(a["alert_type"] == "lease_cliff" for a in cliff))

        def outbox_clear() -> dict | None:
            box = self.admin.get("/notifications/outbox")
            return box if box["backlog"] == 0 else None

        box = wait_until("notifications delivered", outbox_clear, timeout=60)
        self.check("nothing gave up", box["counts"]["dead"] == 0)

    def undertaking(self) -> None:
        condition = self.inst.get(f"/applications/{self.app_id}/undertakings")[0]
        self.check("the condition is open", condition["state"] == "open", str(condition))
        self.inst.upload(
            self.app_id,
            "library_list.pdf",
            library_list(),
            "other",
            undertaking_id=condition["id"],
        )
        sent = self.inst.get(f"/applications/{self.app_id}/undertakings")[0]
        self.check("the evidence is submitted", sent["state"] == "submitted", str(sent))
        self.reviewer.post(
            f"/applications/{self.app_id}/undertakings/{condition['id']}/review",
            {"outcome": "accept", "note": "Matches the library list."},
        )
        accepted = self.inst.get(f"/applications/{self.app_id}/undertakings")[0]
        self.check("the reviewer accepts it", accepted["state"] == "accepted", str(accepted))
        self.check("the case stays approved", self.detail()["status"] == "approved")
        wait_until(
            "condition notice",
            lambda: any("condition" in n["title"].lower() for n in self.inst.get("/notifications")),
        )

    def public(self) -> None:
        with httpx.Client(base_url=API, timeout=30) as anon:  # no token: a member of the public
            found = anon.get("/public/institutions", params={"q": "ABC Institute"}).json()
            self.check("public lookup finds the institution", found["total"] == 1)
            years = {a["academic_year"] for a in found["items"][0]["approvals"]}
            self.check("the new approval is public", YEAR in years, str(years))
            public_year = next(
                a for a in found["items"][0]["approvals"] if a["academic_year"] == YEAR
            )
            self.check("public says it has conditions", public_year["with_conditions"] is True)
            self.check("disclaimer is shown", "not an official" in found["disclaimer"])
            text = json.dumps(found)
            leaked = [w for w in ("finding", "document", "contact_email", "declared") if w in text]
            self.check("nothing internal in the response", not leaked)
            reference = _reference(self.detail())
            tracked = anon.get(
                "/public/track", params={"reference": reference, "aicte_id": "1-DEMO-0001"}
            )
            self.check("tracking works", tracked.status_code == 200, tracked.text)
            self.check("tracking says decided", tracked.json()["stage"] == "Decided")
            wrong = anon.get("/public/track", params={"reference": reference, "aicte_id": "X"})
            self.check("a wrong AICTE ID looks like an unknown case", wrong.status_code == 404)


def _reference(detail: dict) -> str:
    codes = {
        "extension_of_approval": "EoA",
        "increase_in_intake": "IiI",
        "new_programme": "NewProg",
    }
    code = codes.get(detail["application_type"], detail["application_type"])
    return f"{code}/{detail['academic_year']}/{detail['id'][:6].upper()}"


def run(until: str = STAGES[-1]) -> CommitteeStory:
    if until not in STAGES:
        raise ValueError(f"unknown stage {until!r}; choose from {STAGES}")
    story = CommitteeStory()
    for stage in STAGES[: STAGES.index(until) + 1]:
        start = time.perf_counter()
        getattr(story, stage)()
        story.timings[stage] = time.perf_counter() - start
    return story
