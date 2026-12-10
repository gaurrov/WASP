"""Required-document checklists per application type.

ILLUSTRATIVE ONLY: these are placeholders for the demo. Replace them with the checklist from the
applicable AICTE Approval Process Handbook (and cite the clause) when rules land in M3.

The "Increase in intake" and "New programme" types are equally illustrative: they reuse the same
document types so routing and queues can be shown for more than one kind of application. Which
documents each type really needs is not taken from the APH, which is not loaded yet.

The new types (new institution, change of site, merger, conversion to co-education, reduction in
intake) are illustrative too, pending APH verification. They reuse the core checklist.
"""

from dataclasses import dataclass

from app.models.enums import DocumentType


@dataclass(frozen=True)
class ChecklistItem:
    doc_type: DocumentType
    label: str
    required: bool = True
    multiple: bool = False  # e.g. one certificate per faculty member


@dataclass(frozen=True)
class ApplicationType:
    code: str
    label: str
    description: str
    checklist: tuple[ChecklistItem, ...]
    declares: tuple[str, ...] = ()  # declared values the applicant gives (see routing.yaml)


def _core_checklist() -> tuple[ChecklistItem, ...]:
    return (
        ChecklistItem(DocumentType.FACULTY_LIST, "Faculty list (declaration)"),
        ChecklistItem(
            DocumentType.QUALIFICATION_CERTIFICATE,
            "Faculty qualification certificates",
            multiple=True,
        ),
        ChecklistItem(
            DocumentType.APPOINTMENT_LETTER, "Faculty appointment letters", multiple=True
        ),
        ChecklistItem(DocumentType.FIRE_NOC, "Fire safety NOC"),
        ChecklistItem(DocumentType.BUILDING_CERTIFICATE, "Building completion certificate"),
        ChecklistItem(DocumentType.LAND_DOCUMENT, "Land ownership / lease document"),
        ChecklistItem(DocumentType.LAB_INVENTORY, "Laboratory equipment inventory"),
        ChecklistItem(
            DocumentType.OTHER, "Other supporting documents", required=False, multiple=True
        ),
    )


APPLICATION_TYPES: dict[str, ApplicationType] = {
    t.code: t
    for t in [
        ApplicationType(
            code="extension_of_approval",
            label="Extension of approval",
            description="Continue an approved programme beyond its current approval period.",
            checklist=_core_checklist(),
        ),
        ApplicationType(
            code="increase_in_intake",
            label="Increase in intake",
            description="Add seats to a programme that is already approved.",
            checklist=_core_checklist(),
            declares=("accredited",),
        ),
        ApplicationType(
            code="new_programme",
            label="New programme",
            description="Start a programme that the institution does not yet offer.",
            checklist=_core_checklist(),
        ),
        ApplicationType(
            code="new_institution",
            label="New institution",
            description="Set up a new institution to offer approved programmes.",
            checklist=_core_checklist(),
        ),
        ApplicationType(
            code="change_of_site",
            label="Change of site / location",
            description="Move an approved institution or programme to a different site.",
            checklist=_core_checklist(),
        ),
        ApplicationType(
            code="merger_of_institutions",
            label="Merger of institutions",
            description="Combine two or more approved institutions into one.",
            checklist=_core_checklist(),
        ),
        ApplicationType(
            code="conversion_to_coed",
            label="Conversion to co-education",
            description="Admit both men and women to a programme that admitted one gender only.",
            checklist=_core_checklist(),
        ),
        ApplicationType(
            code="reduction_in_intake",
            label="Reduction in intake",
            description="Reduce the approved seats of a programme.",
            checklist=_core_checklist(),
        ),
    ]
}
