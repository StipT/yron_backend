import uuid
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.core.security import utcnow
from app.models import Program, ProgramDay, ProgramExercise, User, Workout
from app.schemas.program import (
    ProgramDayOut,
    ProgramExerciseOut,
    ProgramIn,
    ProgramOut,
    ProgramPatch,
)
from app.services import exercises as exercise_service
from app.services.common import to_decimal, to_float, touch


def current_week(program: Program, today: date | None = None) -> int | None:
    if not program.is_active or program.started_on is None:
        return None
    today = today or utcnow().date()
    if today < program.started_on:
        return 1
    return min((today - program.started_on).days // 7 + 1, program.weeks)


def program_out(program: Program, workout_count: int = 0) -> ProgramOut:
    days = [
        ProgramDayOut(
            id=d.id,
            weekday=d.weekday,
            position=d.position,
            title_key=d.title_key,
            custom_title=d.custom_title,
            is_rest=d.is_rest,
            exercises=[
                ProgramExerciseOut(
                    id=e.id,
                    exercise_id=e.exercise_id,
                    position=e.position,
                    sets=e.sets,
                    reps=e.reps,
                    rest_seconds=e.rest_seconds,
                    target_weight=to_float(e.target_weight),
                    notes=e.notes,
                )
                for e in d.exercises
            ],
        )
        for d in program.days
    ]
    return ProgramOut(
        id=program.id,
        name=program.name,
        philosophy=program.philosophy,
        focus=program.focus,
        weeks=program.weeks,
        is_active=program.is_active,
        started_on=program.started_on,
        current_week=current_week(program),
        workout_count=workout_count,
        total_sets=sum(e.sets for d in program.days for e in d.exercises),
        days=days,
        version=program.version,
        created_at=program.created_at,
        updated_at=program.updated_at,
        deleted_at=program.deleted_at,
        client_updated_at=program.client_updated_at,
    )


async def workout_counts(
    session: AsyncSession, program_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int]:
    if not program_ids:
        return {}
    rows = await session.execute(
        select(Workout.program_id, func.count(Workout.id))
        .where(Workout.program_id.in_(program_ids), Workout.deleted_at.is_(None))
        .group_by(Workout.program_id)
    )
    return {pid: count for pid, count in rows.all()}


async def to_out(session: AsyncSession, program: Program) -> ProgramOut:
    counts = await workout_counts(session, [program.id])
    return program_out(program, counts.get(program.id, 0))


async def list_programs(
    session: AsyncSession, user: User, include_deleted: bool = False
) -> list[ProgramOut]:
    stmt = select(Program).where(Program.user_id == user.id)
    if not include_deleted:
        stmt = stmt.where(Program.deleted_at.is_(None))
    programs = list(
        await session.scalars(stmt.order_by(Program.is_active.desc(), Program.updated_at.desc()))
    )
    counts = await workout_counts(session, [p.id for p in programs])
    return [program_out(p, counts.get(p.id, 0)) for p in programs]


async def get_owned(
    session: AsyncSession, user: User, program_id: uuid.UUID, include_deleted: bool = False
) -> Program:
    program = await session.get(Program, program_id)
    if program is None or program.user_id != user.id:
        raise NotFoundError("Program not found")
    if program.deleted_at is not None and not include_deleted:
        raise NotFoundError("Program not found")
    return program


async def get_active(session: AsyncSession, user: User) -> Program | None:
    return await session.scalar(
        select(Program).where(
            Program.user_id == user.id, Program.is_active.is_(True), Program.deleted_at.is_(None)
        )
    )


async def _deactivate_others(session: AsyncSession, user: User, keep_id: uuid.UUID) -> None:
    others = list(
        await session.scalars(
            select(Program).where(
                Program.user_id == user.id, Program.is_active.is_(True), Program.id != keep_id
            )
        )
    )
    for other in others:
        other.is_active = False
        await touch(session, other)


async def upsert(
    session: AsyncSession, user: User, program_id: uuid.UUID, data: ProgramIn
) -> Program:
    """Idempotent full replace of a program aggregate (create if missing)."""
    await exercise_service.validate_references(
        session, user, {e.exercise_id for d in data.days for e in d.exercises}
    )
    program = await session.get(Program, program_id)
    if program is not None and program.user_id != user.id:
        raise ConflictError("Program id already in use", code="id_conflict")
    if program is None:
        program = Program(id=program_id, user_id=user.id, created_at=utcnow())
        session.add(program)

    program.name = data.name
    program.philosophy = data.philosophy
    program.focus = data.focus
    program.weeks = data.weeks
    program.is_active = data.is_active
    program.started_on = data.started_on or (
        utcnow().date() if data.is_active and program.started_on is None else program.started_on
    )
    program.deleted_at = None
    program.client_updated_at = data.client_updated_at

    # Pool existing children so they can be reused (and moved between days) by id.
    day_pool = {d.id: d for d in program.days}
    ex_pool = {e.id: e for d in program.days for e in d.exercises}
    new_days: list[ProgramDay] = []
    weekday_positions: dict[int, int] = {}
    for day_in in data.days:
        day = day_pool.pop(day_in.id, None) if day_in.id else None
        if day is None:
            day = ProgramDay(id=day_in.id or uuid.uuid4())
        day.weekday = day_in.weekday
        day.position = weekday_positions.get(day_in.weekday, 0)
        weekday_positions[day_in.weekday] = day.position + 1
        day.title_key = day_in.title_key
        day.custom_title = day_in.custom_title
        day.is_rest = day_in.is_rest
        new_exercises: list[ProgramExercise] = []
        for pos, ex_in in enumerate([] if day_in.is_rest else day_in.exercises):
            ex = ex_pool.pop(ex_in.id, None) if ex_in.id else None
            if ex is None:
                ex = ProgramExercise(id=ex_in.id or uuid.uuid4())
            ex.exercise_id = ex_in.exercise_id
            ex.position = pos
            ex.sets = ex_in.sets
            ex.reps = ex_in.reps
            ex.rest_seconds = ex_in.rest_seconds
            ex.target_weight = to_decimal(ex_in.target_weight)
            ex.notes = ex_in.notes
            new_exercises.append(ex)
        day.exercises = new_exercises
        new_days.append(day)
    program.days = new_days

    if program.is_active:
        await _deactivate_others(session, user, program.id)
    await touch(session, program)
    await session.flush()
    return program


async def patch(session: AsyncSession, user: User, program: Program, data: ProgramPatch) -> Program:
    fields = data.model_dump(exclude_unset=True)
    for key, value in fields.items():
        if key in {"name", "focus", "weeks", "is_active"} and value is None:
            continue
        setattr(program, key, value)
    if program.is_active:
        if program.started_on is None:
            program.started_on = utcnow().date()
        await _deactivate_others(session, user, program.id)
    await touch(session, program)
    await session.flush()
    return program


async def activate(
    session: AsyncSession, user: User, program: Program, started_on: date | None
) -> Program:
    program.is_active = True
    program.started_on = started_on or utcnow().date()
    await _deactivate_others(session, user, program.id)
    await touch(session, program)
    await session.flush()
    return program


async def deactivate(session: AsyncSession, program: Program) -> Program:
    program.is_active = False
    await touch(session, program)
    await session.flush()
    return program


async def soft_delete(session: AsyncSession, program: Program) -> Program:
    if program.deleted_at is None:
        program.deleted_at = utcnow()
    program.is_active = False
    await touch(session, program)
    await session.flush()
    return program
