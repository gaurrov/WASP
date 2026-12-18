import math
import uuid
from datetime import date
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    Application,
    ComplianceRule,
    Document,
    ExtractedFact,
    Finding,
    RegulatoryChunk,
)
from app.models.enums import (
    LIVE_RULE_STATUSES,
    DocumentType,
    FindingStatus,
    RuleStatus,
    Severity,
)
from app.rag.search import hybrid_search
from app.rules.context import EvalContext, Result, academic_year_start
from app.rules.evaluators import EVALUATORS

RULES_FILE = Path(__file__).with_name("rules.yaml")
CITATIONS_PER_FINDING = 2
IMMUTABLE_PARAMS = {"doc_type", "field"}  # which evidence a rule reads; changing them is a new rule


def sync_rules(db: Session) -> None:
    """Upsert rules.yaml. Definitions come from the file; verification state (status, citation)
    is owned by the database, so re-syncing never un-verifies a rule an admin approved."""
    existing = {(r.rule_code, r.version): r for r in db.scalars(select(ComplianceRule))}
    for spec in yaml.safe_load(RULES_FILE.read_text()):
        if spec["evaluator"] not in EVALUATORS:
            raise ValueError(f"{spec['code']}: unknown evaluator {spec['evaluator']}")
        rule = existing.get((spec["code"], spec["version"]))
        if rule is not None and rule.proposed_by is not None:
            raise ValueError(
                f"{spec['code']} v{spec['version']} was authored in the app; "
                "give the YAML entry the next version"
            )
        if rule is None:
            rule = ComplianceRule(
                rule_code=spec["code"],
                version=spec["version"],
                status=RuleStatus.APPROVED if spec.get("internal") else RuleStatus.DRAFT,
            )
            db.add(rule)
            existing[(spec["code"], spec["version"])] = rule
        rule.title = spec["title"]
        rule.evaluator = spec["evaluator"]
        rule.severity = Severity(spec.get("severity", "medium"))
        rule.internal = spec.get("internal", False)
        rule.applicability = spec.get("applicability", {})
        rule.params = spec.get("params", {})
        rule.required_evidence = spec.get("required_evidence", [])
        rule.citation_query = spec.get("citation_query")
        rule.norm_note = " ".join(spec["norm_note"].split()) if spec.get("norm_note") else None
    db.commit()


def active_rules(db: Session, application: Application) -> list[ComplianceRule]:
    """Latest live version of each rule that applies to this application."""
    latest: dict[str, ComplianceRule] = {
        rule.rule_code: rule
        for rule in db.scalars(
            select(ComplianceRule)
            .where(ComplianceRule.status.in_(LIVE_RULE_STATUSES))
            .distinct(ComplianceRule.rule_code)
            .order_by(ComplianceRule.rule_code, ComplianceRule.version.desc())
        )
    }
    # Pin: a case keeps the versions behind its current findings, so approving a change never
    # moves a case in progress. This also holds for a forced full re-run: cases keep the version
    # they were checked under, and a new version applies only to cases evaluated after approval.
    for rule in db.scalars(
        select(ComplianceRule)
        .join(Finding, Finding.rule_id == ComplianceRule.id)
        .where(Finding.application_id == application.id, Finding.is_current)
    ):
        latest[rule.rule_code] = rule
    return [
        r
        for r in latest.values()
        if application.application_type in r.applicability.get("application_type", [])
        or "application_type" not in r.applicability
    ]


def find_citations(db: Session, rule: ComplianceRule, on_date: date) -> list[uuid.UUID]:
    if rule.source_id:  # verified: cite exactly the clause the admin approved
        q = select(RegulatoryChunk.id).where(RegulatoryChunk.source_id == rule.source_id)
        if rule.source_section:
            q = q.where(RegulatoryChunk.section == rule.source_section)
        else:
            q = q.where(RegulatoryChunk.page == rule.source_page)
        return list(db.scalars(q.limit(CITATIONS_PER_FINDING)))
    if rule.citation_query:  # unverified: offer the best-matching passages as candidates
        hits = hybrid_search(db, rule.citation_query, k=CITATIONS_PER_FINDING, on_date=on_date)
        return [h.chunk.id for h in hits]
    return []


def guard_low_confidence(result: Result, threshold: float) -> Result:
    """A conclusion is only as reliable as its weakest input."""
    decisive = result.evidence if result.decisive is None else result.decisive
    low = [f for f in decisive if f.confidence < threshold]
    if low and result.status in (FindingStatus.PASS, FindingStatus.FAIL):
        result.details["original_status"] = result.status.value
        result.details["low_confidence_fact_ids"] = [str(f.id) for f in low]
        result.status = FindingStatus.NEEDS_REVIEW
        result.reason += (
            f" Depends on {len(low)} low-confidence value(s); verify them before relying on this."
        )
    return result


def check_params(base: dict, new: dict) -> str | None:
    """Why `new` can't replace `base`, or None. Evaluators stay in code, so a change may only tune
    values of the same shape.
    shortcut: shape inferred from the base version, not a per-evaluator schema, upgrade if
    evaluators gain optional params
    """
    return _shape_error("params", base, new)


def _shape_error(path: str, base: Any, new: Any, key: str = "") -> str | None:
    if isinstance(base, dict):
        if not isinstance(new, dict) or base.keys() != new.keys():
            return f"{path} must keep the keys {sorted(base)}"
        return next(
            (e for k in base if (e := _shape_error(f"{path}.{k}", base[k], new[k], k))), None
        )
    if isinstance(base, list):
        if not isinstance(new, list) or len(new) != len(base):
            return f"{path} must keep {len(base)} item(s)"
        return next(
            (
                e
                for i, (b, n) in enumerate(zip(base, new, strict=True))
                if (e := _shape_error(f"{path}[{i}]", b, n))
            ),
            None,
        )
    if key in IMMUTABLE_PARAMS and new != base:
        return f"{path} can't change"
    if isinstance(base, bool):
        return None if isinstance(new, bool) else f"{path} must be true or false"
    if isinstance(base, int | float):
        if isinstance(new, bool) or not isinstance(new, int | float):
            return f"{path} must be a number"
        if not math.isfinite(new):
            return f"{path} must be a finite number"
        return f"{path} must not be negative" if new < 0 <= base else None
    return None if type(new) is type(base) else f"{path} must be {type(base).__name__}"


def build_context(db: Session, application: Application, today: date | None = None) -> EvalContext:
    """Everything the evaluators may read for this application: its current documents and facts."""
    settings = get_settings()
    documents = list(
        db.scalars(
            select(Document).where(
                Document.application_id == application.id,
                Document.is_current,
                Document.doc_type != DocumentType.EVC_REPORT,  # the committee's, not evidence
            )
        )
    )
    facts = list(
        db.scalars(
            select(ExtractedFact).where(ExtractedFact.document_id.in_([d.id for d in documents]))
        )
    )
    return EvalContext(
        application, documents, facts, today or date.today(), settings.low_confidence_threshold
    )


def run_rule(ctx: EvalContext, rule: ComplianceRule) -> Result:
    """One rule version against a built context, with the low-confidence guard applied."""
    return guard_low_confidence(
        EVALUATORS[rule.evaluator](ctx, rule.params), ctx.low_confidence_threshold
    )


def evaluate(
    db: Session,
    application: Application,
    today: date | None = None,
    only: set[str] | None = None,
) -> list[Finding]:
    """Evaluate rules and store findings. With `only` (rule codes), re-check just those rules
    and leave every other current finding untouched (incremental re-validation)."""
    ctx = build_context(db, application, today)
    on_date = academic_year_start(application.academic_year)

    rules = [r for r in active_rules(db, application) if only is None or r.rule_code in only]
    db.execute(
        update(Finding)
        .where(
            Finding.application_id == application.id,
            Finding.is_current,
            Finding.rule_id.in_([r.id for r in rules]),
        )
        .values(is_current=False)
    )
    findings = []
    for rule in rules:
        result = run_rule(ctx, rule)
        finding = Finding(
            application_id=application.id,
            rule_id=rule.id,
            status=result.status,
            severity=rule.severity,
            reason=result.reason,
            evidence_fact_ids=list(dict.fromkeys(f.id for f in result.evidence)),
            source_chunk_ids=find_citations(db, rule, on_date),
            details=result.details | {"provisional": rule.status != RuleStatus.APPROVED},
        )
        db.add(finding)
        findings.append(finding)
    return findings
