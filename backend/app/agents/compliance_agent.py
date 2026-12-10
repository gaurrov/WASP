"""Reviewer brief and clarification drafting from the deterministic findings.

Advisory text only: nothing here changes a finding or an application's status.
"""

from typing import Any

from app.agents.llm import generate_text

OPEN_STATUSES = {"fail", "needs_review", "unable_to_determine"}

# Rule norms are unverified until the official APH is loaded, so the model must not add any.
NO_INVENTED_CITATIONS = (
    " Use only the facts in the findings. Do not cite handbook clauses, norms or numbers that "
    "are not in them."
)


def summarize_case_findings(findings: list[dict[str, Any]]) -> str:
    """Synthesize a concise reviewer brief from deterministic rule findings."""
    if not findings:
        return "No compliance findings recorded for this application."

    failed = [f for f in findings if f.get("status") in OPEN_STATUSES]
    if not failed:
        return f"All {len(findings)} deterministic compliance checks passed."

    lines = [
        f"- [{f.get('rule_id', 'RULE')}] {f.get('title', '')}: {f.get('detail', '')}"
        for f in failed[:15]
    ]
    fallback = f"{len(failed)} of {len(findings)} checks require attention:\n" + "\n".join(lines)

    return generate_text(
        system_prompt=(
            "You are an AICTE approval scrutiny analyst. Write a crisp 3-5 bullet reviewer brief "
            "summarizing the failed and unresolved checks." + NO_INVENTED_CITATIONS
        ),
        user_prompt="Findings:\n" + "\n".join(lines),
        fallback=fallback,
        task="reviewer_brief",
    )


def draft_clarification_notice(institution_name: str, findings: list[dict[str, Any]]) -> str:
    """Draft an actionable clarification notice for the applicant institution."""
    failed = [f for f in findings if f.get("status") in OPEN_STATUSES]
    if not failed:
        return ""

    lines = [
        f"- {f.get('title', f.get('rule_id', 'Issue'))}: {f.get('detail', '')}" for f in failed[:15]
    ]
    fallback = (
        f"Dear {institution_name},\n\n"
        "Please address the following deficiencies and resubmit the supporting documents:\n"
        + "\n".join(lines)
    )

    return generate_text(
        system_prompt=(
            "You are an AICTE regional office coordinator. Draft a polite, formal, actionable "
            "clarification notice listing each deficiency and what document/correction is needed."
            + NO_INVENTED_CITATIONS
        ),
        user_prompt=f"Institution: {institution_name}\nDeficiencies:\n" + "\n".join(lines),
        fallback=fallback,
        task="clarification_notice",
    )
