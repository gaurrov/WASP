"""Create the storage bucket, demo users and institution, and sync rules.yaml. Idempotent.

Usage: python -m app.seed
"""

from sqlalchemy import select

from app.auth import hash_password
from app.db import SessionLocal
from app.experts_seed import synthetic_experts
from app.models import Expert, Institution, User
from app.models.enums import UserRole
from app.rules.engine import sync_rules
from app.storage import ensure_bucket
from app.workflow.runner import setup_checkpointer

DEMO_PASSWORD = "wasp1234"
DEMO_REGIONS = {"reviewer@wasp.dev": "Tamil Nadu", "committee@wasp.dev": "Tamil Nadu"}
# Three more institutions in other regions, so the regional heatmap has more than one region.
DEMO_SPREAD = [
    (
        "1-DEMO-0002",
        "Deccan College of Engineering",
        "Maharashtra",
        "Pune",
        "institution2@wasp.dev",
    ),
    (
        "1-DEMO-0003",
        "Hooghly Institute of Technology",
        "West Bengal",
        "Kolkata",
        "institution3@wasp.dev",
    ),
    ("1-DEMO-0004", "Gomti Polytechnic", "Uttar Pradesh", "Lucknow", "institution4@wasp.dev"),
]


def seed_experts(db) -> None:
    """Upsert the synthetic experts by email, so a second run changes nothing."""
    demo = db.scalar(select(Institution).where(Institution.aicte_id == "1-DEMO-0001"))
    for spec in synthetic_experts():
        expert = db.scalar(select(Expert).where(Expert.email == spec["email"]))
        if expert is None:
            expert = Expert(email=spec["email"], blocked=[], coi_institution_ids=[])
            db.add(expert)
        expert.name = spec["name"]
        expert.home_state = spec["state"]
        expert.disciplines = spec["disciplines"]
        expert.coi_names = spec["coi_names"]
        expert.affiliation_institution_id = (
            demo.id if spec["affiliation"] == "1-DEMO-0001" and demo else None
        )


def seed() -> None:
    ensure_bucket()
    with SessionLocal() as db:
        institution = db.scalar(select(Institution).where(Institution.aicte_id == "1-DEMO-0001"))
        if institution is None:
            institution = Institution(
                name="ABC Institute of Technology",
                aicte_id="1-DEMO-0001",
                state="Tamil Nadu",
                city="Chennai",
                contact_email="principal@abc-institute.example",
            )
            db.add(institution)
            db.flush()

        spread_users = []
        for aicte_id, name, state, city, email in DEMO_SPREAD:
            spread = db.scalar(select(Institution).where(Institution.aicte_id == aicte_id))
            if spread is None:
                spread = Institution(name=name, aicte_id=aicte_id, state=state, city=city)
                db.add(spread)
                db.flush()
            spread_users.append((email, f"{name} admin", UserRole.INSTITUTION, spread.id))

        users = [
            ("institution@wasp.dev", "ABC Institute Admin", UserRole.INSTITUTION, institution.id),
            ("reviewer@wasp.dev", "AICTE Reviewer", UserRole.REVIEWER, None),
            ("reviewer2@wasp.dev", "AICTE reviewer, second", UserRole.REVIEWER, None),
            ("committee@wasp.dev", "EVC officer", UserRole.COMMITTEE_OFFICER, None),
            ("admin@wasp.dev", "WASP Admin", UserRole.ADMIN, None),
            ("authority@wasp.dev", "Competent authority", UserRole.COMPETENT_AUTHORITY, None),
            ("admin2@wasp.dev", "WASP Admin (second)", UserRole.ADMIN, None),
        ] + spread_users
        for email, name, role, institution_id in users:
            user = db.scalar(select(User).where(User.email == email))
            if user is None:
                user = User(
                    email=email,
                    full_name=name,
                    password_hash=hash_password(DEMO_PASSWORD),
                    role=role,
                    institution_id=institution_id,
                )
                db.add(user)
            # The regional office the demo staff sit in: a default filter, never a restriction.
            if user.region is None and email in DEMO_REGIONS:
                user.region = DEMO_REGIONS[email]
        seed_experts(db)
        db.commit()
        sync_rules(db)
    setup_checkpointer()
    print(f"Seeded demo users (password: {DEMO_PASSWORD})")


if __name__ == "__main__":
    seed()
