"""Handbook Reasoning & Clarification Drafting Agent."""

from typing import Any

from app.agents.llm import generate_text


OPEN_STATUSES = {"fail", "warn", "needs_review", "unable_to_determine"}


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
            "You are an AICTE approval scrutiny analyst (SIH26262). Write a crisp 3-5 bullet "
            "reviewer brief summarizing the failed/warning checks and their handbook citations."
        ),
        user_prompt="Findings:\n" + "\n".join(lines),
        fallback=fallback,
    )


def draft_clarification_notice(institution_name: str, findings: list[dict[str, Any]]) -> str:
    """Draft an actionable clarification notice for the applicant institution."""
    failed = [f for f in findings if f.get("status") in OPEN_STATUSES]
    if not failed:
        return ""

    lines = [
        f"- {f.get('title', f.get('rule_id', 'Issue'))}: {f.get('detail', '')}"
        for f in failed[:15]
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
        ),
        user_prompt=f"Institution: {institution_name}\nDeficiencies:\n" + "\n".join(lines),
        fallback=fallback,
    )
