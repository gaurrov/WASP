"""Milestones of a committee stage: templates from stages.yaml, and the rows a case gets.

`ensure_stage_milestones()` is the single place milestones are created or voided. The workflow
nodes call it right after they change a case's status, in the same transaction, so a case can
never sit in a committee stage with nothing to complete. `missing_milestones()` is what the
advance gate asks. Nothing here decides an application: a recommendation is advisory input.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit import record_event
from app.config import Settings, get_settings
from app.models import Application, CaseMilestone
from app.models.enums import ApplicationStatus, MilestoneStatus

STAGES_FILE = Path(__file__).with_name("stages.yaml")
INPUTS = frozenset({"schedule", "occurred", "report", "recommendation"})
STATUSES = frozenset({"active", "draft"})
STAGE_ENTERED = "stage_entered"


@dataclass(frozen=True)
class Due:
    days_setting: str | None = None  # a Settings field holding a number of days
    from_event: str | None = None  # "stage_entered" or the kind of an earlier milestone
    on_date_of: str | None = None  # the kind of an earlier schedule milestone


@dataclass(frozen=True)
class MilestoneDef:
    kind: str
    label: str
    input: str
    date_field: str | None = None
    due: Due | None = None


@dataclass(frozen=True)
class StageTemplate:
    stage: str
    version: int
    status: str
    norm_note: str
    milestones: tuple[MilestoneDef, ...]

    def get(self, kind: str) -> MilestoneDef | None:
        return next((m for m in self.milestones if m.kind == kind), None)


def _parse_due(where: str, raw: dict[str, Any] | None, earlier: list[str]) -> Due | None:
    if not raw:
        return None
    due = Due(raw.get("days_setting"), raw.get("from"), raw.get("on_date_of"))
    if due.on_date_of is not None:
        if due.on_date_of not in earlier:
            raise ValueError(f"{where}: on_date_of must name an earlier milestone")
        return due
    if due.days_setting not in Settings.model_fields:
        raise ValueError(f"{where}: unknown setting {due.days_setting}")
    if due.from_event != STAGE_ENTERED and due.from_event not in earlier:
        raise ValueError(f"{where}: from must be stage_entered or an earlier milestone")
    return due


def _parse(spec: dict[str, Any]) -> StageTemplate:
    where = f"stage template {spec.get('stage')} v{spec.get('version')}"
    if spec["stage"] not in {s.value for s in ApplicationStatus}:
        raise ValueError(f"{where}: unknown stage")
    if spec["status"] not in STATUSES:
        raise ValueError(f"{where}: status must be one of {sorted(STATUSES)}")
    if not spec.get("norm_note"):
        raise ValueError(f"{where}: every stage template needs a norm_note (provisional)")
    kinds: list[str] = []
    defs: list[MilestoneDef] = []
    for m in spec["milestones"]:
        if m["input"] not in INPUTS:
            raise ValueError(f"{where}: unknown input {m['input']}")
        if m["kind"] in kinds:
            raise ValueError(f"{where}: duplicate milestone {m['kind']}")
        if m["input"] in ("schedule", "occurred") and not m.get("date_field"):
            raise ValueError(f"{where}: {m['kind']} needs a date_field")
        defs.append(
            MilestoneDef(
                m["kind"],
                m["label"],
                m["input"],
                m.get("date_field"),
                _parse_due(f"{where}, {m['kind']}", m.get("due"), kinds),
            )
        )
        kinds.append(m["kind"])
    if not defs:
        raise ValueError(f"{where}: needs at least one milestone")
    return StageTemplate(
        spec["stage"],
        int(spec["version"]),
        spec["status"],
        " ".join(spec["norm_note"].split()),
        tuple(defs),
    )


def parse_templates(specs: list[dict[str, Any]]) -> list[StageTemplate]:
    templates = [_parse(s) for s in specs]
    seen = [(t.stage, t.version) for t in templates]
    if len(seen) != len(set(seen)):
        raise ValueError("stages.yaml has a duplicate (stage, version)")
    return templates


@lru_cache
def load_templates() -> tuple[StageTemplate, ...]:
    return tuple(parse_templates(yaml.safe_load(STAGES_FILE.read_text())))


def template_for(
    stage: str, templates: tuple[StageTemplate, ...] | list[StageTemplate] | None = None
) -> StageTemplate | None:
    """The latest active version of the stage's template, or None if the stage has no milestones."""
    active = [t for t in (load_templates() if templates is None else templates) if t.stage == stage]
    active = [t for t in active if t.status == "active"]
    return max(active, key=lambda t: t.version, default=None)


# --- Reading ------------------------------------------------------------------------------


def latest_round(db: Session, application_id: uuid.UUID, stage: str) -> int:
    return (
        db.scalar(
            select(func.max(CaseMilestone.round)).where(
                CaseMilestone.application_id == application_id, CaseMilestone.stage == stage
            )
        )
        or 0
    )


def stage_milestones(
    db: Session, application_id: uuid.UUID, stage: str, round_no: int | None = None
) -> list[CaseMilestone]:
    """The milestones of one round of a stage (the latest by default), in order."""
    if round_no is None:
        round_no = latest_round(db, application_id, stage)
    return list(
        db.scalars(
            select(CaseMilestone)
            .where(
                CaseMilestone.application_id == application_id,
                CaseMilestone.stage == stage,
                CaseMilestone.round == round_no,
            )
            .order_by(CaseMilestone.position)
        )
    )


def current_milestones(db: Session, application: Application) -> list[CaseMilestone]:
    return stage_milestones(db, application.id, application.status.value)


def missing_milestones(db: Session, application: Application) -> list[str]:
    """Labels of what must still be recorded before the case can leave its stage.

    A case in a templated stage with no rows at all (it entered before milestones existed) is
    missing everything: the gate never passes just because nothing was ever created.
    """
    template = template_for(application.status.value)
    if template is None:
        return []
    rows = {m.kind: m for m in current_milestones(db, application)}
    if not rows:
        return [d.label for d in template.milestones]
    return [
        d.label
        for d in template.milestones
        if d.kind not in rows or rows[d.kind].status != MilestoneStatus.DONE
    ]


# --- Creating and voiding -----------------------------------------------------------------


def day_end(day: Any) -> datetime:
    """The moment a calendar date is over: due dates are met any time on the day itself."""
    return datetime.combine(day + timedelta(days=1), time.min, tzinfo=UTC)


def due_after(days_setting: str, since: datetime) -> datetime:
    return since + timedelta(days=int(getattr(get_settings(), days_setting)))


def _initial_due(d: MilestoneDef, entered: datetime) -> datetime | None:
    if d.due and d.due.days_setting and d.due.from_event == STAGE_ENTERED:
        return due_after(d.due.days_setting, entered)
    return None


def void_open_milestones(
    db: Session, application: Application, stage: str, actor_id: uuid.UUID | None, why: str
) -> int:
    voided = [
        m
        for m in stage_milestones(db, application.id, stage)
        if m.status == MilestoneStatus.PENDING
    ]
    for m in voided:
        m.status = MilestoneStatus.VOIDED
        record_event(
            db,
            "milestone_voided",
            application_id=application.id,
            actor_id=actor_id,
            stage=stage,
            kind=m.kind,
            round=m.round,
            reason=why,
        )
    return len(voided)


def ensure_stage_milestones(
    db: Session,
    application: Application,
    previous: ApplicationStatus | None = None,
    actor_id: uuid.UUID | None = None,
) -> list[CaseMilestone]:
    """Keep the milestones in step with the case's status. Call right after changing it.

    Leaving a stage voids what was still open there. Entering a stage with a template opens a new
    round. Called without a status change (`previous` is None or equal), it only creates the
    first round when a case in a templated stage has none, so cases that were already in the
    stage when milestones were introduced are repaired the first time anyone touches them.
    """
    if previous is not None and previous != application.status:
        void_open_milestones(db, application, previous.value, actor_id, "The case left the stage")
    stage = application.status.value
    template = template_for(stage)
    if template is None:
        return []
    round_no = latest_round(db, application.id, stage)
    entering = previous is not None and previous != application.status
    if round_no and not entering:
        return stage_milestones(db, application.id, stage, round_no)

    round_no += 1
    entered = datetime.now(UTC)
    rows = [
        CaseMilestone(
            application_id=application.id,
            stage=stage,
            kind=d.kind,
            position=i,
            round=round_no,
            status=MilestoneStatus.PENDING,
            due_at=_initial_due(d, entered),
            data={},
        )
        for i, d in enumerate(template.milestones)
    ]
    db.add_all(rows)
    db.flush()
    record_event(
        db,
        "milestones_opened",
        application_id=application.id,
        actor_id=actor_id,
        stage=stage,
        round=round_no,
        kinds=[d.kind for d in template.milestones],
        template_version=template.version,
    )
    return rows
