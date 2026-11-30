import uuid
from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import DB, CurrentUser, Locale
from app.schemas.common import WeightUnit
from app.schemas.stats import (
    Bucket,
    ContributionsOut,
    DashboardOut,
    PersonalBestOut,
    StrengthTrendOut,
    SummaryOut,
    TrendMetric,
    VolumeSeriesOut,
)
from app.services import stats as stats_service

router = APIRouter(prefix="/stats", tags=["stats"])

From = Annotated[date | None, Query(alias="from", description="Local date (inclusive)")]
To = Annotated[date | None, Query(description="Local date (inclusive), defaults to today")]
Unit = Annotated[WeightUnit | None, Query(description="Defaults to the profile unit")]


def _range(user, date_from: date | None, date_to: date | None, default_days: int):
    date_to = date_to or stats_service.local_today(user)
    return date_from or date_to - timedelta(days=default_days - 1), date_to


@router.get("/summary", response_model=SummaryOut)
async def summary(user: CurrentUser, db: DB, from_: From = None, to: To = None, unit: Unit = None):
    """Totals for a period (default: current month), incl. planned workouts of the active
    program - e.g. "18 / 20 workouts this month"."""
    if from_ is None and to is None:
        to = stats_service.local_today(user)
        from_ = to.replace(day=1)
    date_from, date_to = _range(user, from_, to, 30)
    return await stats_service.summary(db, user, date_from, date_to, unit or user.weight_unit)


@router.get("/volume", response_model=VolumeSeriesOut)
async def volume(
    user: CurrentUser,
    db: DB,
    from_: From = None,
    to: To = None,
    unit: Unit = None,
    bucket: Bucket = "week",
    exercise_id: uuid.UUID | None = None,
):
    """Zero-filled training volume (weight x reps) series, optionally for one exercise."""
    date_from, date_to = _range(user, from_, to, 12 * 7)
    return await stats_service.volume_series(
        db, user, date_from, date_to, unit or user.weight_unit, bucket, exercise_id
    )


@router.get("/exercises/{exercise_id}/trend", response_model=StrengthTrendOut)
async def strength_trend(
    exercise_id: uuid.UUID,
    user: CurrentUser,
    db: DB,
    locale: Locale,
    from_: From = None,
    to: To = None,
    unit: Unit = None,
    metric: TrendMetric = "e1rm",
    bucket: Bucket = "week",
):
    """Strength trend for an exercise (estimated 1RM by default, Epley formula)."""
    date_from, date_to = _range(user, from_, to, 12 * 7)
    return await stats_service.strength_trend(
        db, user, exercise_id, date_from, date_to, unit or user.weight_unit, locale, metric, bucket
    )


@router.get("/personal-bests", response_model=list[PersonalBestOut])
async def personal_bests(
    user: CurrentUser,
    db: DB,
    locale: Locale,
    unit: Unit = None,
    exercise_id: Annotated[list[uuid.UUID] | None, Query()] = None,
):
    """All-time records per exercise: heaviest weight, best e1RM, most reps, best set volume."""
    return await stats_service.personal_bests(
        db, user, unit or user.weight_unit, locale, exercise_id
    )


@router.get("/contributions", response_model=ContributionsOut)
async def contributions(
    user: CurrentUser, db: DB, from_: From = None, to: To = None, unit: Unit = None
):
    """GitHub-style calendar: one entry per local day with workout count and level 0-4."""
    return await stats_service.contributions(db, user, from_, to, unit or user.weight_unit)


@router.get("/dashboard", response_model=DashboardOut)
async def dashboard(
    user: CurrentUser,
    db: DB,
    locale: Locale,
    unit: Unit = None,
    trend_exercise_id: Annotated[list[uuid.UUID] | None, Query()] = None,
    pb_exercise_id: Annotated[list[uuid.UUID] | None, Query()] = None,
    weeks: Annotated[int, Query(ge=1, le=52)] = 5,
    volume_bucket: Bucket = "week",
):
    """Everything the progress dashboard shows in one call: monthly summary, a volume series
    and strength trends over the last `weeks` weeks (current week included), and personal
    bests. Without explicit exercise ids, the most-trained exercises are used (2 trend charts,
    4 personal bests)."""
    unit = unit or user.weight_unit
    today = stats_service.local_today(user)
    summary_out = await stats_service.summary(db, user, today.replace(day=1), today, unit)
    trend_ids = trend_exercise_id or await stats_service.top_exercises(
        db, user, 2, since=today - timedelta(days=90)
    )
    trend_from = today - timedelta(days=today.weekday()) - timedelta(weeks=weeks - 1)
    trends = [
        await stats_service.strength_trend(
            db, user, ex_id, trend_from, today, unit, locale, "e1rm", "week"
        )
        for ex_id in trend_ids
    ]
    volume_out = await stats_service.volume_series(db, user, trend_from, today, unit, volume_bucket)
    pb_ids = pb_exercise_id or await stats_service.top_exercises(db, user, 4)
    pbs = await stats_service.personal_bests(db, user, unit, locale, pb_ids) if pb_ids else []
    return DashboardOut(summary=summary_out, volume=volume_out, trends=trends, personal_bests=pbs)
