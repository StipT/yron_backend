import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.core.security import utcnow
from app.models import Program, User, Workout, WorkoutExercise, WorkoutSet
from app.schemas.workout import (
    WorkoutExerciseOut,
    WorkoutIn,
    WorkoutOut,
    WorkoutPatch,
    WorkoutSetOut,
    WorkoutSummaryOut,
)
from app.services import exercises as exercise_service
from app.services.common import to_decimal, to_float, touch

KG_TO_LB = 2.20462262
LB_TO_KG = 0.45359237


def convert(weight: float, from_unit: str, to_unit: str) -> float:
    if from_unit == to_unit:
        return weight
    return weight * (KG_TO_LB if from_unit == "kg" else LB_TO_KG)


def counts_for_stats(s: WorkoutSet) -> bool:
    return s.completed and s.set_type != "warmup"


def workout_volume(workout: Workout, unit: str) -> float:
    total = 0.0
    for ex in workout.exercises:
        for s in ex.sets:
            if counts_for_stats(s) and s.weight is not None and s.reps:
                total += convert(float(s.weight), s.weight_unit, unit) * s.reps
    return round(total, 2)


def _summary_fields(workout: Workout, unit: str) -> dict:
    sets = [s for ex in workout.exercises for s in ex.sets]
    return dict(
        id=workout.id,
        program_id=workout.program_id,
        program_day_id=workout.program_day_id,
        program_week=workout.program_week,
        title=workout.title,
        started_at=workout.started_at,
        completed_at=workout.completed_at,
        duration_seconds=workout.duration_seconds,
        session_rpe=to_float(workout.session_rpe),
        notes=workout.notes,
        exercise_count=len(workout.exercises),
        completed_sets=sum(1 for s in sets if s.completed),
        total_sets=len(sets),
        volume=workout_volume(workout, unit),
        volume_unit=unit,
        version=workout.version,
        created_at=workout.created_at,
        updated_at=workout.updated_at,
        deleted_at=workout.deleted_at,
        client_updated_at=workout.client_updated_at,
    )


def summary_out(workout: Workout, unit: str) -> WorkoutSummaryOut:
    return WorkoutSummaryOut(**_summary_fields(workout, unit))


def workout_out(workout: Workout, unit: str) -> WorkoutOut:
    return WorkoutOut(
        **_summary_fields(workout, unit),
        exercises=[
            WorkoutExerciseOut(
                id=ex.id,
                exercise_id=ex.exercise_id,
                position=ex.position,
                rest_seconds=ex.rest_seconds,
                notes=ex.notes,
                sets=[
                    WorkoutSetOut(
                        id=s.id,
                        position=s.position,
                        set_type=s.set_type,
                        weight=to_float(s.weight),
                        weight_unit=s.weight_unit,
                        reps=s.reps,
                        duration_seconds=s.duration_seconds,
                        rpe=to_float(s.rpe),
                        completed=s.completed,
                        completed_at=s.completed_at,
                    )
                    for s in ex.sets
                ],
            )
            for ex in workout.exercises
        ],
    )


async def list_workouts(
    session: AsyncSession,
    user: User,
    *,
    from_: datetime | None = None,
    to: datetime | None = None,
    program_id: uuid.UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Workout], int]:
    conditions = [Workout.user_id == user.id, Workout.deleted_at.is_(None)]
    if from_:
        conditions.append(Workout.completed_at >= from_)
    if to:
        conditions.append(Workout.completed_at < to)
    if program_id:
        conditions.append(Workout.program_id == program_id)
    total = await session.scalar(select(func.count(Workout.id)).where(*conditions)) or 0
    items = await session.scalars(
        select(Workout)
        .where(*conditions)
        .order_by(Workout.completed_at.desc(), Workout.id)
        .limit(limit)
        .offset(offset)
    )
    return list(items), int(total)


async def get_owned(
    session: AsyncSession, user: User, workout_id: uuid.UUID, include_deleted: bool = False
) -> Workout:
    workout = await session.get(Workout, workout_id)
    if workout is None or workout.user_id != user.id:
        raise NotFoundError("Workout not found")
    if workout.deleted_at is not None and not include_deleted:
        raise NotFoundError("Workout not found")
    return workout


async def upsert(
    session: AsyncSession, user: User, workout_id: uuid.UUID, data: WorkoutIn
) -> Workout:
    """Idempotent full replace of a workout aggregate (create if missing)."""
    await exercise_service.validate_references(
        session, user, {e.exercise_id for e in data.exercises}
    )
    program_id = data.program_id
    if program_id is not None:
        owner = await session.scalar(select(Program.user_id).where(Program.id == program_id))
        if owner != user.id:
            # Program unknown (e.g. not synced yet or deleted) - keep the workout, drop the link.
            program_id = None

    workout = await session.get(Workout, workout_id)
    if workout is not None and workout.user_id != user.id:
        raise ConflictError("Workout id already in use", code="id_conflict")
    if workout is None:
        workout = Workout(id=workout_id, user_id=user.id, created_at=utcnow())
        session.add(workout)

    workout.program_id = program_id
    workout.program_day_id = data.program_day_id
    workout.program_week = data.program_week
    workout.title = data.title
    workout.started_at = data.started_at
    workout.completed_at = data.completed_at
    workout.duration_seconds = (
        data.duration_seconds
        if data.duration_seconds is not None
        else int((data.completed_at - data.started_at).total_seconds())
    )
    workout.session_rpe = to_decimal(data.session_rpe)
    workout.notes = data.notes
    workout.deleted_at = None
    workout.client_updated_at = data.client_updated_at

    ex_pool = {e.id: e for e in workout.exercises}
    set_pool = {s.id: s for e in workout.exercises for s in e.sets}
    new_exercises: list[WorkoutExercise] = []
    for pos, ex_in in enumerate(data.exercises):
        ex = ex_pool.pop(ex_in.id, None) if ex_in.id else None
        if ex is None:
            ex = WorkoutExercise(id=ex_in.id or uuid.uuid4())
        ex.exercise_id = ex_in.exercise_id
        ex.position = pos
        ex.rest_seconds = ex_in.rest_seconds
        ex.notes = ex_in.notes
        new_sets: list[WorkoutSet] = []
        for set_pos, s_in in enumerate(ex_in.sets):
            s = set_pool.pop(s_in.id, None) if s_in.id else None
            if s is None:
                s = WorkoutSet(id=s_in.id or uuid.uuid4())
            s.position = set_pos
            s.set_type = s_in.set_type
            s.weight = to_decimal(s_in.weight)
            s.weight_unit = s_in.weight_unit or user.weight_unit
            s.reps = s_in.reps
            s.duration_seconds = s_in.duration_seconds
            s.rpe = to_decimal(s_in.rpe)
            s.completed = s_in.completed
            s.completed_at = s_in.completed_at
            new_sets.append(s)
        ex.sets = new_sets
        new_exercises.append(ex)
    workout.exercises = new_exercises

    await touch(session, workout)
    await session.flush()
    return workout


async def patch(session: AsyncSession, workout: Workout, data: WorkoutPatch) -> Workout:
    fields = data.model_dump(exclude_unset=True)
    for key, value in fields.items():
        if key == "title" and value is None:
            continue
        if key == "session_rpe":
            value = to_decimal(value)
        setattr(workout, key, value)
    await touch(session, workout)
    await session.flush()
    return workout


async def soft_delete(session: AsyncSession, workout: Workout) -> Workout:
    if workout.deleted_at is None:
        workout.deleted_at = utcnow()
    await touch(session, workout)
    await session.flush()
    return workout
