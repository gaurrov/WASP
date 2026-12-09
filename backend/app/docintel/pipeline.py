import logging
from dataclasses import dataclass

from app.docintel.classify import classify
from app.docintel.fields import ExtractedField, extract_fields
from app.docintel.text import DocumentText, extract_text
from app.models.enums import DocumentType

EXTRACTOR_NAME = "rules-v1"

logger = logging.getLogger(__name__)


@dataclass
class ProcessingResult:
    text: DocumentText
    detected_type: DocumentType
    detection_confidence: float
    fields: list[ExtractedField]

    @property
    def pages(self) -> list[dict]:
        return [
            {"number": p.number, "width": p.width, "height": p.height, "ocr": p.ocr}
            for p in self.text.pages
        ]


def process(data: bytes, mime_type: str, declared_type: DocumentType) -> ProcessingResult:
    """Extract text, classify, and pull fields.

    Fields are extracted for the type the institution declared at upload; the classifier's
    opinion is stored alongside so a mismatch can be flagged rather than silently "corrected".
    """
    text = extract_text(data, mime_type)
    detected, confidence = classify(text)
    fields = extract_fields(declared_type, text)
    authenticity = authenticity_field(data, mime_type)
    if authenticity is not None:
        fields.append(authenticity)
    return ProcessingResult(text, detected, confidence, fields)


def authenticity_field(data: bytes, mime_type: str) -> ExtractedField | None:
    """Scan page 1 with the optional authenticity model; None when no trained weights exist.

    The result is advisory: no rule reads it, it only feeds the reviewer brief.
    """
    from app.agents.doc_agent import authenticity_weights, check_document_authenticity

    if not authenticity_weights().exists():
        return None
    try:
        scan_bytes = data
        if mime_type == "application/pdf":
            import fitz

            with fitz.open(stream=data, filetype="pdf") as doc:
                if len(doc) == 0:
                    return None
                scan_bytes = doc[0].get_pixmap(dpi=100).tobytes("png")
        auth = check_document_authenticity(scan_bytes)
    except Exception:
        logger.exception("Document authenticity scan failed; skipping it")
        return None
    if auth["label"] == "unknown":
        return None
    return ExtractedField(
        name="document_authenticity",
        value=auth["label"],
        raw=f"{auth['label']} ({auth['confidence']:.2%})",
        confidence=auth["confidence"],
        page=1,
        bbox=None,
    )
