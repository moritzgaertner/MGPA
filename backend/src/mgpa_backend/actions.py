"""Human-in-the-loop write actions.

The assistant never writes data directly. Its write tools only *propose* an action (a row in
`actions` with status `proposed`); the UI shows it as a card with confirm/discard, and on confirm
the backend executes it here — deterministically, without another LLM call.

Adding a new kind of action = one payload model + one executor in REGISTRY.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from mgpa_backend.models import (
    Action,
    ActionStatus,
    Exercise,
    Habit,
    Note,
    TrainingEntry,
    TrainingSession,
)
from mgpa_backend.textutil import normalize
from mgpa_backend.tracking import service as tracking


class ActionConflictError(Exception):
    """The action was already confirmed or rejected."""


# --- Payloads (validated again on confirm, so a stored proposal can't bypass the rules) --------


class NoteProposal(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=10_000)
    is_pinned: bool = False


class TrainingEntryProposal(BaseModel):
    # None = an exercise outside the plan that doesn't exist yet (e.g. a substitute because the
    # usual machine was taken). It is created on confirm, off-plan, under the name `exercise`.
    exercise_id: int | None
    exercise: str = Field(min_length=1, max_length=100)  # name at proposal time, for the card
    unit: str = "kg"
    weight: float = Field(ge=0, le=1_000)
    sets: int = Field(ge=1, le=20)


class TrainingLogProposal(BaseModel):
    date: date
    focus: str
    entries: list[TrainingEntryProposal] = Field(min_length=1, max_length=30)
    notes: str | None = Field(default=None, max_length=2_000)


class MachineSettingsProposal(BaseModel):
    """The complete settings of one machine after the change (old ones kept for the card)."""

    exercise_id: int
    exercise: str
    old_settings: dict[str, str]
    new_settings: dict[str, str] = Field(max_length=20)


class WeightProposal(BaseModel):
    date: date
    weight: float = Field(ge=20, le=400)  # kg; bounds catch typos like 824 instead of 82,4
    previous: float | None = None  # value already stored for that day (replaced on confirm)


class HabitRef(BaseModel):
    habit_id: int
    name: str


class HabitCheckinProposal(BaseModel):
    date: date
    habits: list[HabitRef] = Field(min_length=1, max_length=30)


# --- Executors: (db, payload) -> (id of the created row, human-readable result) ----------------


def _create_note(db: Session, payload: NoteProposal) -> tuple[int, str]:
    note = Note(title=payload.title, content=payload.content, is_pinned=payload.is_pinned)
    db.add(note)
    db.flush()  # assigns note.id inside the current transaction
    pinned = " and pinned" if payload.is_pinned else ""
    return note.id, f"Note “{payload.title}” saved{pinned}"


def _log_training(db: Session, payload: TrainingLogProposal) -> tuple[int, str]:
    """Add the entries to the session of that day and focus (created if needed), so a later
    "and Skull 35" for the same workout extends it instead of creating a second session."""
    session = db.scalars(
        select(TrainingSession).where(
            TrainingSession.date == payload.date, TrainingSession.focus == payload.focus
        )
    ).first()
    if session is None:
        session = TrainingSession(date=payload.date, focus=payload.focus, notes=payload.notes)
        db.add(session)
    elif payload.notes:
        session.notes = f"{session.notes}\n{payload.notes}" if session.notes else payload.notes
    start = len(session.entries)
    created: list[str] = []
    for offset, entry in enumerate(payload.entries):
        if entry.exercise_id is None:
            exercise = _off_plan_exercise(db, entry, payload.focus)
            if exercise.id is None:  # not flushed yet = created just now
                created.append(exercise.name)
        else:
            exercise = db.get_one(Exercise, entry.exercise_id)  # still exists?
        session.entries.append(
            TrainingEntry(
                exercise=exercise,
                position=start + offset,
                weight=entry.weight,
                sets=entry.sets,
            )
        )
    db.flush()
    new_note = f"; new off-plan exercise: {', '.join(created)}" if created else ""
    return session.id, (
        f"Training {payload.focus} on {payload.date:%d.%m.%Y} saved "
        f"({len(payload.entries)} exercises{new_note})"
    )


def _off_plan_exercise(db: Session, entry: TrainingEntryProposal, focus: str) -> Exercise:
    """The exercise for a name that wasn't known at proposal time: reuse one with that name
    (maybe created since), otherwise add it as inactive = not in the plan. The briefing never
    suggests it, but its weights are stored and can be looked up like any other exercise."""
    key = normalize(entry.exercise)
    for exercise in db.scalars(select(Exercise)):
        if key in {normalize(name) for name in [exercise.name, *exercise.aliases]}:
            return exercise
    exercise = Exercise(
        name=entry.exercise.strip(),
        focus=focus,
        unit=entry.unit,
        default_sets=entry.sets,
        is_active=False,
        settings={},
        aliases=[],
    )
    db.add(exercise)
    return exercise


def format_settings(settings: dict[str, str]) -> str:
    """{"Sitz": "4", "Knie": "3"} -> "Sitz: 4, Knie: 3"; a lone "Einstellung" is shown bare."""
    if list(settings) == ["Einstellung"]:
        return settings["Einstellung"]
    return ", ".join(f"{name}: {value}" for name, value in settings.items())


def _update_machine_settings(db: Session, payload: MachineSettingsProposal) -> tuple[int, str]:
    exercise = db.get_one(Exercise, payload.exercise_id)
    exercise.settings = payload.new_settings
    db.flush()
    summary = format_settings(payload.new_settings) or "none"
    return exercise.id, f"Settings for {exercise.name}: {summary}"


def _log_weight(db: Session, payload: WeightProposal) -> tuple[int, str]:
    entry = tracking.set_weight(db, payload.date, payload.weight)
    return entry.id, f"Weight {payload.weight:g} kg on {payload.date:%d.%m.%Y} saved"


def _check_habits(db: Session, payload: HabitCheckinProposal) -> tuple[int, str]:
    for ref in payload.habits:
        tracking.set_check(db, db.get_one(Habit, ref.habit_id), payload.date, done=True)
    names = ", ".join(ref.name for ref in payload.habits)
    return payload.habits[0].habit_id, f"Done on {payload.date:%d.%m.%Y}: {names}"


@dataclass(frozen=True)
class ActionType:
    payload_model: type[BaseModel]
    label: Callable[[Any], str]
    execute: Callable[[Session, Any], tuple[int, str]]


REGISTRY: dict[str, ActionType] = {
    "create_note": ActionType(
        payload_model=NoteProposal,
        label=lambda p: f"Save note “{p.title}”" + (" (pinned)" if p.is_pinned else ""),
        execute=_create_note,
    ),
    "log_training": ActionType(
        payload_model=TrainingLogProposal,
        label=lambda p: (
            f"Log training {p.focus} · {p.date:%d.%m.%Y} ({len(p.entries)} exercises)"
            + (" incl. new exercise" if any(e.exercise_id is None for e in p.entries) else "")
        ),
        execute=_log_training,
    ),
    "update_machine_settings": ActionType(
        payload_model=MachineSettingsProposal,
        label=lambda p: f"Change settings for {p.exercise}",
        execute=_update_machine_settings,
    ),
    "log_weight": ActionType(
        payload_model=WeightProposal,
        label=lambda p: f"Log weight {p.weight:g} kg · {p.date:%d.%m.%Y}",
        execute=_log_weight,
    ),
    "check_habits": ActionType(
        payload_model=HabitCheckinProposal,
        label=lambda p: (
            f"Tick off {len(p.habits)} habit{'s' if len(p.habits) > 1 else ''} · {p.date:%d.%m.%Y}"
        ),
        execute=_check_habits,
    ),
}


def propose(db: Session, conversation_id: int, kind: str, payload: BaseModel) -> Action:
    """Store a proposal. Called by the agent's write tools."""
    action_type = REGISTRY[kind]
    action = Action(
        conversation_id=conversation_id,
        kind=kind,
        payload=payload.model_dump(mode="json"),
        label=action_type.label(payload)[:300],
    )
    db.add(action)
    db.commit()
    return action


def confirm(db: Session, action: Action) -> Action:
    """Execute a proposed action and record the result — all in one transaction."""
    if action.status != ActionStatus.PROPOSED:
        raise ActionConflictError(f"Action is already {action.status.value}")
    action_type = REGISTRY[action.kind]
    payload = action_type.payload_model.model_validate(action.payload)
    result_id, summary = action_type.execute(db, payload)
    action.status = ActionStatus.CONFIRMED
    action.result_id = result_id
    action.result_summary = summary
    action.decided_at = datetime.now(UTC)
    db.commit()
    return action


def reject(db: Session, action: Action) -> Action:
    if action.status != ActionStatus.PROPOSED:
        raise ActionConflictError(f"Action is already {action.status.value}")
    action.status = ActionStatus.REJECTED
    action.decided_at = datetime.now(UTC)
    db.commit()
    return action
