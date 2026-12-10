"""The approval order PDF for an approved case: a demonstration layout, not an AICTE record."""

import textwrap

import pymupdf
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.checklists import APPLICATION_TYPES
from app.models import Application, Institution, Undertaking
from app.public import case_reference
from app.synthetic import Page


def render(db: Session, application: Application) -> bytes:
    decision = application.decision or {}
    declared = application.declared or {}
    institution = db.get(Institution, application.institution_id)
    kind = APPLICATION_TYPES.get(application.application_type)
    conditions = db.scalars(
        select(Undertaking)
        .where(Undertaking.application_id == application.id)
        .order_by(Undertaking.position)
    ).all()

    doc = pymupdf.open()
    page = Page(doc)
    page.center("Approval order - demonstration, not an official AICTE record", 12, gap=20)
    page.text(f"Case reference: {case_reference(application)}", 11)
    if institution:
        page.text(f"Institution: {institution.name} (AICTE ID {institution.aicte_id})", 11)
    page.text(f"Application: {kind.label if kind else application.application_type}", 11)
    page.text(f"Programme: {declared.get('programme', '')}", 11)
    page.text(f"Academic year: {application.academic_year}", 11)
    if declared.get("sanctioned_intake") is not None:
        page.text(f"Sanctioned intake: {declared['sanctioned_intake']} per year", 11)
    page.text(f"Decision: approved on {decision.get('decided_at', '')[:10]}", 11, gap=14)
    # shortcut: one A4 page; about 15 short conditions fit. Paginate if longer lists are needed.
    if conditions:
        page.text(f"Conditions of approval ({len(conditions)}):", 11, bold=True)
        for n, u in enumerate(conditions, 1):
            lines = textwrap.wrap(u.text, 80) or [""]
            page.text(f"{n}. {lines[0]}", 10)
            for line in lines[1:]:
                page.text(f"   {line}", 10)
            page.text(f"   Due {u.due_at:%d %b %Y}", 10, gap=10)
    else:
        page.text("No conditions of approval.", 11)
    doc.set_metadata({})  # no clock in the metadata, so the same case renders the same bytes
    return doc.tobytes(no_new_id=True)
