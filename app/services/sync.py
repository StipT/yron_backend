"""Offline-first delta sync.

Push: a batch of per-aggregate upserts/deletes, each applied in its own savepoint so one bad
change does not fail the batch. Conflict policy is last-write-wins: the most recently received
write for a record wins and receives a new server version.

Pull: every aggregate (program, workout, exercise, profile) changed after the client's cursor.
Tombstones (deleted_at set) are included so clients can remove local copies.

The cursor is keyed on the writing transaction id (`txid`, a Postgres xid8), not on `version`:
versions come from a sequence and are allocated *before* commit, so a transaction holding a
lower version can commit after a higher one has already been pulled. A pull therefore only
returns rows whose transaction is older than the snapshot's xmin (every transaction below xmin
has finished), ordered by (txid, entity, id). No later commit can ever sort at or before a
returned row, so nothing is skipped; rows from still-running transactions simply arrive on a
later pull.
"""

import uuid
from typing import Any

from pydantic import ValidationError
from sqlalchemy import ColumnElement, or_, select, text, tuple_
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


_PULL_RANK = {"program": 0, "workout": 1, "exercise": 2, "profile": 3}
_NIL = uuid.UUID(int=0)
CursorKey = tuple[int, int, uuid.UUID]
_START: CursorKey = (-1, 0, _NIL)


def encode_cursor(key: CursorKey) -> str:
    txid, rank, row_id = key
    return "0" if key == _START else f"v2.{txid}.{rank}.{row_id.hex}"


def decode_cursor(cursor: str | None) -> CursorKey:
    """Parse an opaque cursor. Empty/"0" or a legacy numeric cursor restarts from scratch."""
    if not cursor or cursor.isdigit():
        return _START
    try:
        prefix, txid, rank, row_id = cursor.split(".")
        if prefix != "v2":
            raise ValueError(prefix)
        return int(txid), int(rank), uuid.UUID(hex=row_id)
    except ValueError as exc:
        raise AppError("Invalid sync cursor", code="invalid_cursor") from exc


def _after(model: Any, rank: int, key: CursorKey) -> ColumnElement[bool]:
    """(model.txid, rank, model.id) > key, lexicographically."""
    txid, key_rank, row_id = key
    if rank > key_rank:
        return model.txid >= txid
    if rank < key_rank:
        return model.txid > txid
    return tuple_(model.txid, model.id) > tuple_(txid, row_id)


async def pull(
    session: AsyncSession, user: User, storage: Storage, cursor: str | None, limit: int
) -> SyncPullResponse:
    limit = max(1, min(limit, get_settings().sync_pull_max_limit))
    fetch = limit + 1
    key = decode_cursor(cursor)
    # Every transaction with an id below xmin has committed or aborted.
    xmin = int(
        await session.scalar(text("SELECT pg_snapshot_xmin(pg_current_snapshot())::text::bigint"))
    )

    async def fetch_rows(model: Any, kind: str, *conds: Any) -> list[Any]:
        return list(
            await session.scalars(
                select(model)
                .where(*conds, model.txid < xmin, _after(model, _PULL_RANK[kind], key))
                .order_by(model.txid, model.id)
                .limit(fetch)
            )
        )

    programs = await fetch_rows(Program, "program", Program.user_id == user.id)
    workouts = await fetch_rows(Workout, "workout", Workout.user_id == user.id)
    exercises = await fetch_rows(
        Exercise, "exercise", or_(Exercise.owner_id.is_(None), Exercise.owner_id == user.id)
    )
    items: list[tuple[CursorKey, str, Any]] = [
        ((obj.txid, _PULL_RANK[kind], obj.id), kind, obj)
        for kind, rows in (("program", programs), ("workout", workouts), ("exercise", exercises))
        for obj in rows
    ]
    profile_key = (user.txid, _PULL_RANK["profile"], user.id)
    if user.txid < xmin and profile_key > key:
        items.append((profile_key, "profile", user))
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
        cursor=encode_cursor(items[-1][0] if items else key),
        has_more=has_more,
        server_time=utcnow(),
        changes=out,
    )
