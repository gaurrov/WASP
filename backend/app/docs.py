"""Render docs/RULES.md from the YAML registers. Run inside the backend container:

  docker compose exec -T backend python -m app.docs > docs/RULES.md

The output is deterministic (no dates), so tests/test_docs.py can compare it with the file.
"""

from pathlib import Path

import yaml

APP = Path(__file__).resolve().parent

INTRO = """# Compliance rules and reference registers

This file is generated from the YAML registers in `backend/app`. Do not edit it by hand: change
the YAML, then regenerate it with:

```bash
docker compose exec -T backend python -m app.docs > docs/RULES.md
```

`tests/test_docs.py` fails when the two disagree.

Every rule, route, stage template, panel rule, fee and region table below is **provisional**
unless stated otherwise. The APH 2024-27 handbook is not loaded, and none of the numbers here have
been checked against it. The fee amounts are placeholders, not AICTE's fee schedule.
"""

HOW_IT_WORKS = """## How the registers work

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
"""


def _load(name: str) -> dict | list:
    return yaml.safe_load((APP / name).read_text(encoding="utf-8"))


def _cell(value: object) -> str:
    text = "" if value is None else str(value)
    return " ".join(text.split()).replace("|", "\\|")


def _table(headers: list[str], rows: list[list[object]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(_cell(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def _rupees(paise: int) -> str:
    return f"INR {paise / 100:,.2f}"


def _applies(applies_to: dict) -> str:
    parts = [applies_to.get("application_type", "any type")]
    parts += [f"{c['field']} {c['op']} {c['value']}" for c in applies_to.get("when", [])]
    if applies_to.get("states"):
        parts.append("state: " + ", ".join(applies_to["states"]))
    return "; ".join(parts)


def _latest(entries: list[dict]) -> dict[str, int]:
    latest: dict[str, int] = {}
    for entry in entries:
        latest[entry["code"]] = max(latest.get(entry["code"], 0), entry["version"])
    return latest


def rules_section() -> str:
    entries = _load("rules/rules.yaml")
    latest = _latest(entries)
    rows = [
        [
            e["code"],
            e["version"],
            "yes" if e["version"] == latest[e["code"]] else "no (superseded)",
            e["title"],
            e["evaluator"],
            e.get("severity", "medium"),
            ", ".join(e.get("applicability", {}).get("application_type", [])) or "all types",
            "approved" if e.get("internal") else "draft",
            "No" if e.get("internal") else "Yes",
            e.get("norm_note"),
        ]
        for e in entries
    ]
    return "## Compliance rules\n\n" + _table(
        [
            "Code",
            "Version",
            "Current",
            "Title",
            "Evaluator",
            "Severity",
            "Applies to",
            "Starting status",
            "Provisional",
            "Norm note",
        ],
        rows,
    )


def routing_section() -> str:
    entries = _load("routing.yaml")
    rows = [
        [
            e["code"],
            e["version"],
            e["status"],
            e["priority"],
            _applies(e["applies_to"]),
            e["route"],
            e.get("norm_note"),
        ]
        for e in entries
    ]
    return (
        "## Approval routes\n\n"
        "The route is derived from the application type and declared values. Only `active` entries "
        "are used; the latest active version of each code applies, then the highest priority that "
        "matches.\n\n"
        + _table(
            ["Code", "Version", "Status", "Priority", "Applies to", "Route", "Norm note"], rows
        )
    )


def stages_section() -> str:
    templates = _load("stages.yaml")
    rows = [
        [
            t["stage"],
            t["version"],
            t["status"],
            " → ".join(m["kind"] for m in t["milestones"]),
            t.get("norm_note"),
        ]
        for t in templates
    ]
    return "## Committee stage templates\n\n" + _table(
        ["Stage", "Version", "Status", "Milestones, in order", "Norm note"], rows
    )


def panel_section() -> str:
    rules = _load("panel_rules.yaml")
    rows = [[r["version"], r["status"], r["panel_size"], r.get("norm_note")] for r in rules]
    return "## Expert panel rules\n\n" + _table(
        ["Version", "Status", "Panel size", "Norm note"], rows
    )


def fees_section() -> str:
    fees = _load("fees.yaml")
    rows = [
        [
            f["code"],
            f["version"],
            f["status"],
            f["application_type"],
            _rupees(f["fee_paise"]),
            _rupees(f["deposit_paise"]),
            f.get("norm_note"),
        ]
        for f in fees
    ]
    return (
        "## Fees and deposits (illustrative)\n\n"
        "**Illustrative amounts, not AICTE's fee schedule.** Every amount is a placeholder.\n\n"
        + _table(
            ["Code", "Version", "Status", "Application type", "Fee", "Deposit", "Norm note"], rows
        )
    )


def regions_section() -> str:
    data = _load("aicte_regions.yaml")
    rows = [[r["code"], r["name"], r["office"], ", ".join(r["states"])] for r in data["regions"]]
    return (
        f"## Regional offices (version {data['version']}, {data['status']})\n\n"
        f"{data['note']}\n\n" + _table(["Code", "Region", "Office", "States"], rows)
    )


def render() -> str:
    sections = [
        INTRO,
        HOW_IT_WORKS,
        rules_section(),
        routing_section(),
        stages_section(),
        panel_section(),
        fees_section(),
        regions_section(),
    ]
    return "\n\n".join(section.strip() for section in sections) + "\n"


if __name__ == "__main__":
    print(render(), end="")
