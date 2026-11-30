"""Offline-first delta sync.

Push: a batch of per-aggregate upserts/deletes, each applied in its own savepoint so one bad
change does not fail the batch. Conflict policy is last-write-wins: the most recently received
write for a record wins and receives a new server version.

Pull: every aggregate (program, workout, exercise, profile) whose server version is greater than
the client's cursor, ordered by version. Tombstones (deleted_at set) are included so clients can
remove local copies.
"""

import uuid
from typing import Any

from pydantic import ValidationError
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError, ValidationAppError
from app.core.security import utcnow
from app.models import Exercise, Program, User, Workout
from app.schemas.common import UserUpdate
from app.schemas.exercise import CustomExerciseIn
from app.schemas.program import ProgramIn
from app.schemas.stats import (
    SyncChange,
    SyncChanges,
    SyncPullResponse,
    SyncPushResponse,
    SyncPushResult,
)
from app.schemas.workout import WorkoutIn
from app.services import exercises as exercise_service
from app.services import programs as program_service
from app.services import users as user_service
from app.services import workouts as workout_service
from app.services.storage import Storage

# Referenced entities first so that programs/workouts in the same batch can use new exercises.
_ORDER = {"exercise": 0, "program": 1, "workout": 2, "profile": 3}


async def _apply(session: AsyncSession, user: User, change: SyncChange, locale: str) -> int | None:
    data: dict[str, Any] = change.data or {}
    if change.entity == "profile":
        if change.op == "delete":
            raise ValidationAppError("Profiles cannot be deleted via sync; use DELETE /me")
        await user_service.update_profile(session, user, UserUpdate.model_validate(data))
        return user.version

    if change.id is None:
        raise ValidationAppError("'id' is required")

    if change.entity == "program":
        if change.op == "delete":
            program = await session.get(Program, change.id)
            if program is None or program.user_id != user.id:
                return None  # idempotent: nothing to delete
            return (await program_service.soft_delete(session, program)).version
        payload = ProgramIn.model_validate(data)
        return (await program_service.upsert(session, user, change.id, payload)).version

    if change.entity == "workout":
        if change.op == "delete":
            workout = await session.get(Workout, change.id)
            if workout is None or workout.user_id != user.id:
                return None
            return (await workout_service.soft_delete(session, workout)).version
        payload = WorkoutIn.model_validate(data)
        return (await workout_service.upsert(session, user, change.id, payload)).version

    # custom exercise
    if change.op == "delete":
        exercise = await session.get(Exercise, change.id)
        if exercise is None or exercise.owner_id != user.id:
            return None
        return (await exercise_service.soft_delete(session, exercise)).version
    payload = CustomExerciseIn.model_validate(data)
    return (await exercise_service.upsert_custom(session, user, change.id, payload, locale)).version


def _error(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, AppError):
        return {"code": exc.code, "message": exc.message, "details": exc.details}
    if isinstance(exc, ValidationError):
        return {
            "code": "validation_error",
            "message": "Invalid data",
            "details": exc.errors(include_url=False, include_context=False, include_input=False),
        }
    if isinstance(exc, IntegrityError):
        return {"code": "conflict", "message": "Conflicts with existing data", "details": None}
    raise exc


async def push(
    session: AsyncSession, user: User, changes: list[SyncChange], locale: str
) -> SyncPushResponse:
    indexed = sorted(enumerate(changes), key=lambda ic: (_ORDER[ic[1].entity], ic[0]))
    results: dict[int, SyncPushResult] = {}
    for index, change in indexed:
        try:
            async with session.begin_nested():
                version = await _apply(session, user, change, locale)
            results[index] = SyncPushResult(
                entity=change.entity, id=change.id, status="applied", version=version
            )
        except (AppError, ValidationError, IntegrityError) as exc:
            # The rolled-back savepoint expires loaded state; reload the user for later changes.
            await session.refresh(user)
            results[index] = SyncPushResult(
                entity=change.entity, id=change.id, status="error", error=_error(exc)
            )
    await session.commit()
    return SyncPushResponse(results=[results[i] for i in range(len(changes))], server_time=utcnow())


async def pull(
    session: AsyncSession, user: User, storage: Storage, cursor: int, limit: int
) -> SyncPullResponse:
    limit = max(1, min(limit, get_settings().sync_pull_max_limit))
    fetch = limit + 1

    programs = list(
        await session.scalars(
            select(Program)
            .where(Program.user_id == user.id, Program.version > cursor)
            .order_by(Program.version)
            .limit(fetch)
        )
    )
    workouts = list(
        await session.scalars(
            select(Workout)
            .where(Workout.user_id == user.id, Workout.version > cursor)
            .order_by(Workout.version)
            .limit(fetch)
        )
    )
    exercises = list(
        await session.scalars(
            select(Exercise)
            .where(
                or_(Exercise.owner_id.is_(None), Exercise.owner_id == user.id),
                Exercise.version > cursor,
            )
            .order_by(Exercise.version)
            .limit(fetch)
        )
    )
    items: list[tuple[int, str, Any]] = (
        [(p.version, "program", p) for p in programs]
        + [(w.version, "workout", w) for w in workouts]
        + [(e.version, "exercise", e) for e in exercises]
    )
    if user.version > cursor:
        items.append((user.version, "profile", user))
    items.sort(key=lambda item: item[0])
    has_more = len(items) > limit
    items = items[:limit]

    out = SyncChanges()
    program_ids: list[uuid.UUID] = [obj.id for _, kind, obj in items if kind == "program"]
    counts = await program_service.workout_counts(session, program_ids)
    for _, kind, obj in items:
        if kind == "program":
            out.programs.append(program_service.program_out(obj, counts.get(obj.id, 0)))
        elif kind == "workout":
            out.workouts.append(workout_service.workout_out(obj, user.weight_unit))
        elif kind == "exercise":
            ex = exercise_service.exercise_full_out(obj, storage)
            if not obj.is_published and ex.deleted_at is None:
                ex.deleted_at = obj.updated_at  # unpublished globals are hidden from clients
            out.exercises.append(ex)
        else:
            out.profile = user_service.user_out(obj, storage)

    return SyncPullResponse(
        cursor=items[-1][0] if items else cursor,
        has_more=has_more,
        server_time=utcnow(),
        changes=out,
    )
