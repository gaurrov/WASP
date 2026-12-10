"""The approval order PDF for an approved case: a demonstration layout, not an AICTE record."""

import pymupdf

from app.models import Application
from app.public import case_reference
from app.synthetic import Page


def render(application: Application) -> bytes:
    decision = application.decision or {}
    doc = pymupdf.open()
    page = Page(doc)
    page.center("Approval order - demonstration, not an official AICTE record", 12, gap=20)
    page.text(f"Case reference: {case_reference(application)}", 11)
    page.text(f"Decision: approved on {decision.get('decided_at', '')[:10]}", 11)
    page.text(f"Conditions of approval: {len(decision.get('conditions') or [])}", 11)
    doc.set_metadata({})  # no clock in the metadata, so the same case renders the same bytes
    return doc.tobytes(no_new_id=True)
