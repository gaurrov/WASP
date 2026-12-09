"""Required-document checklists per application type.

ILLUSTRATIVE ONLY: these are placeholders for the demo. Replace them with the checklist from the
applicable AICTE Approval Process Handbook (and cite the clause) when rules land in M3.

The "Increase in intake" and "New programme" types are equally illustrative: they reuse the same
document types so routing and queues can be shown for more than one kind of application. Which
documents each type really needs is not taken from the APH, which is not loaded yet.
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
    checklist: tuple[ChecklistItem, ...]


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
            checklist=(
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
            ),
        ),
        ApplicationType(
            code="increase_in_intake",
            label="Increase in intake",
            checklist=_core_checklist(),
        ),
        ApplicationType(
            code="new_programme",
            label="New programme",
            checklist=_core_checklist(),
        ),
    ]
}
