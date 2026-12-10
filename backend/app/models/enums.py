from enum import StrEnum


class UserRole(StrEnum):
    INSTITUTION = "institution"
    REVIEWER = "reviewer"
    COMMITTEE_OFFICER = "committee_officer"
    ADMIN = "admin"
    COMPETENT_AUTHORITY = "competent_authority"


class WorkflowRoute(StrEnum):
    SCRUTINY_ONLY = "scrutiny_only"
    SCRUTINY_EVC = "scrutiny_evc"
    EVC_SAC_SHC = "evc_sac_shc"


class ApplicationStatus(StrEnum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    PROCESSING = "processing"
    NEEDS_REVIEW = "needs_review"
    EVC_REVIEW = "evc_review"
    SAC_SHC_REVIEW = "sac_shc_review"
    CLARIFICATION_REQUESTED = "clarification_requested"
    READY_FOR_DECISION = "ready_for_decision"
    APPROVED = "approved"
    REJECTED = "rejected"
    APPEAL_FILED = "appeal_filed"
    CLOSED = "closed"  # a rejection upheld on appeal


class DocumentType(StrEnum):
    FACULTY_LIST = "faculty_list"
    QUALIFICATION_CERTIFICATE = "qualification_certificate"
    APPOINTMENT_LETTER = "appointment_letter"
    FIRE_NOC = "fire_noc"
    BUILDING_CERTIFICATE = "building_certificate"
    LAND_DOCUMENT = "land_document"
    LAB_INVENTORY = "lab_inventory"
    # Written by the expert visit committee. Internal: never on a checklist, never shown to the
    # institution.
    EVC_REPORT = "evc_report"
    OTHER = "other"
    UNCLASSIFIED = "unclassified"


class ProcessingStatus(StrEnum):
    PENDING = "pending"
    PROCESSING = "processing"
    DONE = "done"
    FAILED = "failed"


class FindingStatus(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    NEEDS_REVIEW = "needs_review"
    NOT_APPLICABLE = "not_applicable"
    UNABLE_TO_DETERMINE = "unable_to_determine"


class Severity(StrEnum):
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class RuleStatus(StrEnum):
    DRAFT = "draft"
    REVIEWED = "reviewed"
    APPROVED = "approved"
    RETIRED = "retired"
    PROPOSED = "proposed"  # an app-authored change waiting for a second administrator
    REJECTED = "rejected"


# Versions that apply to new evaluations. Proposed and rejected rows never do.
LIVE_RULE_STATUSES = (RuleStatus.DRAFT, RuleStatus.REVIEWED, RuleStatus.APPROVED)


class ReviewOutcome(StrEnum):
    CONFIRM = "confirm"
    OVERRIDE = "override"
    REQUEST_CLARIFICATION = "request_clarification"
    ESCALATE = "escalate"


class AlertStatus(StrEnum):
    SCHEDULED = "scheduled"
    ACTIVE = "active"
    ACKNOWLEDGED = "acknowledged"
    ACTION_PENDING = "action_pending"
    OVERDUE = "overdue"
    ESCALATED = "escalated"
    RESOLVED = "resolved"
    REOPENED = "reopened"


class MilestoneStatus(StrEnum):
    PENDING = "pending"
    DONE = "done"
    VOIDED = "voided"


class UndertakingStatus(StrEnum):
    OPEN = "open"
    SUBMITTED = "submitted"
    ACCEPTED = "accepted"
    WAIVED = "waived"


class Recommendation(StrEnum):
    """An EVC or committee recommendation. Advisory: it never changes an application's status."""

    SUPPORTS = "supports"
    SUPPORTS_WITH_CONDITIONS = "supports_with_conditions"
    DOES_NOT_SUPPORT = "does_not_support"


class DeliveryStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"  # will be retried at next_attempt_at
    DEAD = "dead"  # out of attempts; only an administrator can retry it


class FeeKind(StrEnum):
    FEE_DUE = "fee_due"
    PAYMENT_RECEIVED = "payment_received"
    REFUND = "refund"
    DEPOSIT_HELD = "deposit_held"
    DEPOSIT_RELEASED = "deposit_released"
    ADJUSTMENT = "adjustment"  # the only kind that may be negative
