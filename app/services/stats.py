"""Aggregations powering charts, personal bests and the contributions calendar.

Rules: only completed, non-warmup sets of non-deleted workouts count. Weights are normalized
to the requested unit. Calendar dates are the user's local dates (profile timezone).
"""

import math
import uuid
from bisect import bisect_right
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import Date, Float, and_, case, cast, func, literal, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ValidationAppError
from app.models import Exercise, User, Workout, WorkoutExercise, WorkoutSet
from app.schemas.stats import (
    ContributionDay,
    ContributionsOut,
    PersonalBestOut,
    RecordValue,
    StrengthTrendOut,
    SummaryOut,
    TrendPoint,
    VolumePoint,
    VolumeSeriesOut,
)
from app.services import programs as program_service
from app.services.exercises import pick_translation
from app.services.workouts import KG_TO_LB, LB_TO_KG

MAX_RANGE_DAYS = 3 * 366


def local_today(user: User) -> date:
    return datetime.now(ZoneInfo(user.timezone)).date()


def _check_range(date_from: date, date_to: date) -> None:
    if date_to < date_from:
        raise ValidationAppError("'to' must not be before 'from'")
    if (date_to - date_from).days > MAX_RANGE_DAYS:
        raise ValidationAppError(f"Range is limited to {MAX_RANGE_DAYS} days")


def _local_ts(user: User):
    return func.timezone(user.timezone, Workout.completed_at)


def _local_date(user: User):
    return cast(_local_ts(user), Date)


def _weight(unit: str):
    other_factor = LB_TO_KG if unit == "kg" else KG_TO_LB
    w = cast(WorkoutSet.weight, Float)
    return case((WorkoutSet.weight_unit == unit, w), else_=w * other_factor)


def _set_volume(unit: str):
    return func.coalesce(_weight(unit) * func.coalesce(WorkoutSet.reps, 0), 0.0)


def _counted_set():
    return and_(WorkoutSet.completed.is_(True), WorkoutSet.set_type != "warmup")


def _workout_scope(user: User, date_from: date | None, date_to: date | None):
    conds = [Workout.user_id == user.id, Workout.deleted_at.is_(None)]
    if date_from is not None:
        conds.append(_local_date(user) >= date_from)
    if date_to is not None:
        conds.append(_local_date(user) <= date_to)
    return conds


def _sets_query(user: User, *columns, date_from=None, date_to=None, exercise_id=None):
    stmt = (
        select(*columns)
        .select_from(WorkoutSet)
        .join(WorkoutExercise, WorkoutSet.workout_exercise_id == WorkoutExercise.id)
        .join(Workout, WorkoutExercise.workout_id == Workout.id)
        .where(*_workout_scope(user, date_from, date_to), _counted_set())
    )
    if exercise_id is not None:
        stmt = stmt.where(WorkoutExercise.exercise_id == exercise_id)
    return stmt


async def _exercise_names(
    session: AsyncSession, ids: list[uuid.UUID], locale: str
) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    exercises = await session.scalars(select(Exercise).where(Exercise.id.in_(ids)))
    out = {}
    for ex in exercises:
        tr = pick_translation(ex, locale)
        out[ex.id] = tr.name if tr else (ex.slug or "")
    return out


# ---------------------------------------------------------------- summary


async def planned_workouts(
    session: AsyncSession, user: User, date_from: date, date_to: date
) -> int | None:
    program = await program_service.get_active(session, user)
    if program is None or program.started_on is None:
        return None
    training_weekdays = {d.weekday for d in program.days if not d.is_rest}
    start = max(date_from, program.started_on)
    end = min(date_to, program.started_on + timedelta(days=program.weeks * 7 - 1))
    count = 0
    day = start
    while day <= end:
        if day.weekday() in training_weekdays:
            count += 1
        day += timedelta(days=1)
    return count


async def summary(
    session: AsyncSession, user: User, date_from: date, date_to: date, unit: str
) -> SummaryOut:
    _check_range(date_from, date_to)
    w = (
        await session.execute(
            select(
                func.count(Workout.id),
                func.coalesce(func.sum(Workout.duration_seconds), 0),
                func.avg(Workout.session_rpe),
            ).where(*_workout_scope(user, date_from, date_to))
        )
    ).one()
    s = (
        await session.execute(
            _sets_query(
                user,
                func.coalesce(func.sum(_set_volume(unit)), 0.0),
                func.count(WorkoutSet.id),
                func.coalesce(func.sum(WorkoutSet.reps), 0),
                date_from=date_from,
                date_to=date_to,
            )
        )
    ).one()
    return SummaryOut(
        date_from=date_from,
        date_to=date_to,
        unit=unit,
        workouts_completed=w[0],
        workouts_planned=await planned_workouts(session, user, date_from, date_to),
        total_volume=round(float(s[0]), 2),
        total_sets=s[1],
        total_reps=int(s[2]),
        total_duration_seconds=int(w[1]),
        average_session_rpe=round(float(w[2]), 2) if w[2] is not None else None,
    )


# ---------------------------------------------------------------- volume


def _bucket_start(d: date, bucket: str) -> date:
    if bucket == "week":
        return d - timedelta(days=d.weekday())
    if bucket == "month":
        return d.replace(day=1)
    return d


def _next_bucket(d: date, bucket: str) -> date:
    if bucket == "week":
        return d + timedelta(days=7)
    if bucket == "month":
        return (d.replace(day=28) + timedelta(days=4)).replace(day=1)
    return d + timedelta(days=1)


def _bucket_expr(user: User, bucket: str):
    return cast(func.date_trunc(bucket, _local_ts(user)), Date)


async def volume_series(
    session: AsyncSession,
    user: User,
    date_from: date,
    date_to: date,
    unit: str,
    bucket: str = "week",
    exercise_id: uuid.UUID | None = None,
) -> VolumeSeriesOut:
    _check_range(date_from, date_to)
    period = _bucket_expr(user, bucket).label("period")
    set_conds = [WorkoutSet.workout_exercise_id == WorkoutExercise.id, _counted_set()]
    ex_join = [WorkoutExercise.workout_id == Workout.id]
    if exercise_id is not None:
        ex_join.append(WorkoutExercise.exercise_id == exercise_id)
        workouts_col = func.count(func.distinct(WorkoutExercise.workout_id))
    else:
        workouts_col = func.count(func.distinct(Workout.id))
    stmt = (
        select(
            period,
            func.coalesce(func.sum(_set_volume(unit)), 0.0),
            func.count(WorkoutSet.id),
            workouts_col,
        )
        .select_from(Workout)
        .outerjoin(WorkoutExercise, and_(*ex_join))
        .outerjoin(WorkoutSet, and_(*set_conds))
        .where(*_workout_scope(user, date_from, date_to))
        .group_by(period)
    )
    rows = {r[0]: r for r in (await session.execute(stmt)).all()}
    points = []
    cursor = _bucket_start(date_from, bucket)
    while cursor <= date_to:
        r = rows.get(cursor)
        points.append(
            VolumePoint(
                period_start=cursor,
                volume=round(float(r[1]), 2) if r else 0.0,
                sets=r[2] if r else 0,
                workouts=r[3] if r else 0,
            )
        )
        cursor = _next_bucket(cursor, bucket)
    return VolumeSeriesOut(bucket=bucket, unit=unit, exercise_id=exercise_id, points=points)


# ---------------------------------------------------------------- strength trend


def _e1rm(unit: str):
    reps = cast(WorkoutSet.reps, Float)
    return case(
        (WorkoutSet.reps == 1, _weight(unit)),
        else_=_weight(unit) * (literal(1.0) + reps / 30.0),
    )


def _metric_expr(metric: str, unit: str):
    if metric == "max_weight":
        return func.max(_weight(unit))
    if metric == "e1rm":
        return func.max(_e1rm(unit))
    if metric == "volume":
        return func.sum(_set_volume(unit))
    return func.max(WorkoutSet.reps)


async def strength_trend(
    session: AsyncSession,
    user: User,
    exercise_id: uuid.UUID,
    date_from: date,
    date_to: date,
    unit: str,
    locale: str,
    metric: str = "e1rm",
    bucket: str = "week",
) -> StrengthTrendOut:
    _check_range(date_from, date_to)
    period = _bucket_expr(user, bucket).label("period")
    value = _metric_expr(metric, unit)
    stmt = _sets_query(
        user, period, value, date_from=date_from, date_to=date_to, exercise_id=exercise_id
    ).where(WorkoutSet.reps > 0)
    if metric != "max_reps":
        stmt = stmt.where(WorkoutSet.weight.is_not(None))
    rows = (await session.execute(stmt.group_by(period).order_by(period))).all()
    points = [TrendPoint(period_start=r[0], value=round(float(r[1]), 2)) for r in rows if r[1]]
    change = change_pct = None
    if len(points) >= 2:
        change = round(points[-1].value - points[0].value, 2)
        if points[0].value:
            change_pct = round(change / points[0].value * 100, 1)
    names = await _exercise_names(session, [exercise_id], locale)
    return StrengthTrendOut(
        exercise_id=exercise_id,
        exercise_name=names.get(exercise_id),
        metric=metric,
        bucket=bucket,
        unit=unit,
        points=points,
        change=change,
        change_percent=change_pct,
    )


async def top_exercises(
    session: AsyncSession, user: User, limit: int, since: date | None = None
) -> list[uuid.UUID]:
    """Most frequently trained exercises (by counted sets) - used for dashboard defaults."""
    stmt = _sets_query(
        user, WorkoutExercise.exercise_id, func.count(WorkoutSet.id).label("n"), date_from=since
    ).where(WorkoutSet.weight.is_not(None))
    stmt = stmt.group_by(WorkoutExercise.exercise_id).order_by(
        func.count(WorkoutSet.id).desc(), WorkoutExercise.exercise_id
    )
    return list((await session.scalars(stmt.limit(limit))).all())


# ---------------------------------------------------------------- personal bests


async def personal_bests(
    session: AsyncSession,
    user: User,
    unit: str,
    locale: str,
    exercise_ids: list[uuid.UUID] | None = None,
) -> list[PersonalBestOut]:
    metrics = {
        "max_weight": (_weight(unit), True),
        "best_e1rm": (_e1rm(unit), True),
        "max_reps": (cast(WorkoutSet.reps, Float), False),
        "max_set_volume": (_set_volume(unit), True),
    }
    records: dict[uuid.UUID, dict[str, RecordValue]] = {}
    for name, (expr, needs_weight) in metrics.items():
        value = expr.label("value")
        stmt = _sets_query(
            user,
            WorkoutExercise.exercise_id,
            value,
            _weight(unit).label("weight"),
            WorkoutSet.reps,
            Workout.completed_at,
            Workout.id,
        ).where(WorkoutSet.reps > 0)
        if needs_weight:
            stmt = stmt.where(WorkoutSet.weight > 0)
        if exercise_ids:
            stmt = stmt.where(WorkoutExercise.exercise_id.in_(exercise_ids))
        stmt = stmt.ext(distinct_on(WorkoutExercise.exercise_id)).order_by(
            WorkoutExercise.exercise_id, value.desc(), Workout.completed_at.asc()
        )
        for ex_id, val, weight, reps, achieved_at, workout_id in (
            await session.execute(stmt)
        ).all():
            records.setdefault(ex_id, {})[name] = RecordValue(
                value=round(float(val), 2),
                weight=round(float(weight), 2) if weight is not None else None,
                reps=reps,
                achieved_at=achieved_at,
                workout_id=workout_id,
            )

    def best_e1rm(ex_id: uuid.UUID) -> float:
        record = records[ex_id].get("best_e1rm")
        return record.value if record else 0.0

    order = exercise_ids or sorted(records, key=best_e1rm, reverse=True)
    names = await _exercise_names(session, list(records), locale)
    return [
        PersonalBestOut(
            exercise_id=ex_id,
            exercise_name=names.get(ex_id),
            unit=unit,
            **{k: records[ex_id].get(k) for k in metrics},
        )
        for ex_id in order
        if ex_id in records
    ]


# ---------------------------------------------------------------- contributions


def _level(value: float, count: int, active: list[float]) -> int:
    """GitHub-style intensity 0-4: percentile rank of the day's volume among active days."""
    if count == 0:
        return 0
    if not active or value <= 0:
        return 1
    return max(1, math.ceil(bisect_right(active, value) * 4 / len(active)))


def _streaks(active: list[bool]) -> tuple[int, int]:
    """(current, longest) streak; the current one may end today or yesterday."""
    longest = run = 0
    for flag in active:
        run = run + 1 if flag else 0
        longest = max(longest, run)
    current = 0
    tail = list(reversed(active))
    if tail and not tail[0]:
        tail = tail[1:]  # grace: the current period isn't over yet
    for flag in tail:
        if not flag:
            break
        current += 1
    return current, longest


async def contributions(
    session: AsyncSession, user: User, date_from: date | None, date_to: date | None, unit: str
) -> ContributionsOut:
    date_to = date_to or local_today(user)
    date_from = date_from or (date_to - timedelta(days=364))
    _check_range(date_from, date_to)
    day = _local_date(user).label("day")
    stmt = (
        select(
            day,
            func.count(func.distinct(Workout.id)),
            func.coalesce(func.sum(case((_counted_set(), _set_volume(unit)), else_=0.0)), 0.0),
        )
        .select_from(Workout)
        .outerjoin(WorkoutExercise, WorkoutExercise.workout_id == Workout.id)
        .outerjoin(WorkoutSet, WorkoutSet.workout_exercise_id == WorkoutExercise.id)
        .where(*_workout_scope(user, date_from, date_to))
        .group_by(day)
    )
    rows = {r[0]: (r[1], float(r[2])) for r in (await session.execute(stmt)).all()}
    active = sorted(v for _, v in rows.values() if v > 0)
    days: list[ContributionDay] = []
    cursor = date_from
    while cursor <= date_to:
        count, volume = rows.get(cursor, (0, 0.0))
        days.append(
            ContributionDay(
                date=cursor,
                count=count,
                volume=round(volume, 2),
                level=_level(volume, count, active),
            )
        )
        cursor += timedelta(days=1)

    cur_days, long_days = _streaks([d.count > 0 for d in days])
    weeks: dict[date, bool] = {}
    for d in days:
        wk = _bucket_start(d.date, "week")
        weeks[wk] = weeks.get(wk, False) or d.count > 0
    cur_weeks, long_weeks = _streaks([weeks[k] for k in sorted(weeks)])
    return ContributionsOut(
        date_from=date_from,
        date_to=date_to,
        timezone=user.timezone,
        unit=unit,
        total_workouts=sum(d.count for d in days),
        active_days=sum(1 for d in days if d.count > 0),
        current_streak_days=cur_days,
        longest_streak_days=long_days,
        current_streak_weeks=cur_weeks,
        longest_streak_weeks=long_weeks,
        days=days,
    )
