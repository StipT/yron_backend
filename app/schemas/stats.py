import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import Field

from app.schemas.common import Schema, UserOut
from app.schemas.exercise import ExerciseFullOut
from app.schemas.program import ProgramOut
from app.schemas.workout import WorkoutOut

Bucket = Literal["day", "week", "month"]
TrendMetric = Literal["max_weight", "e1rm", "volume", "max_reps"]


class SummaryOut(Schema):
    date_from: date
    date_to: date
    unit: str
    workouts_completed: int
    workouts_planned: int | None
    total_volume: float
    total_sets: int
    total_reps: int
    total_duration_seconds: int
    average_session_rpe: float | None


class VolumePoint(Schema):
    period_start: date
    volume: float
    sets: int
    workouts: int


class VolumeSeriesOut(Schema):
    bucket: str
    unit: str
    exercise_id: uuid.UUID | None
    points: list[VolumePoint]


class TrendPoint(Schema):
    period_start: date
    value: float


class StrengthTrendOut(Schema):
    exercise_id: uuid.UUID
    exercise_name: str | None
    metric: str
    bucket: str
    unit: str
    points: list[TrendPoint]
    change: float | None
    change_percent: float | None


class RecordValue(Schema):
    value: float
    weight: float | None
    reps: int | None
    achieved_at: datetime
    workout_id: uuid.UUID


class PersonalBestOut(Schema):
    exercise_id: uuid.UUID
    exercise_name: str | None
    unit: str
    max_weight: RecordValue | None
    best_e1rm: RecordValue | None
    max_reps: RecordValue | None
    max_set_volume: RecordValue | None


class ContributionDay(Schema):
    date: date
    count: int
    volume: float
    level: int = Field(ge=0, le=4)


class ContributionsOut(Schema):
    date_from: date
    date_to: date
    timezone: str
    unit: str
    total_workouts: int
    active_days: int
    current_streak_days: int
    longest_streak_days: int
    current_streak_weeks: int
    longest_streak_weeks: int
    days: list[ContributionDay]


class DashboardOut(Schema):
    summary: SummaryOut
    volume: VolumeSeriesOut = Field(
        description="Zero-filled training volume series over the dashboard window"
    )
    trends: list[StrengthTrendOut]
    personal_bests: list[PersonalBestOut]


# ---------------------------------------------------------------- sync

SyncEntity = Literal["program", "workout", "exercise", "profile"]


class SyncChange(Schema):
    entity: SyncEntity
    op: Literal["upsert", "delete"]
    id: uuid.UUID | None = Field(default=None, description="Required except for profile")
    data: dict[str, Any] | None = None


class SyncPushRequest(Schema):
    changes: list[SyncChange] = Field(max_length=500)


class SyncPushResult(Schema):
    entity: str
    id: uuid.UUID | None
    status: Literal["applied", "error"]
    version: int | None = None
    error: dict[str, Any] | None = None


class SyncPushResponse(Schema):
    results: list[SyncPushResult]
    server_time: datetime


class SyncChanges(Schema):
    programs: list[ProgramOut] = Field(default_factory=list)
    workouts: list[WorkoutOut] = Field(default_factory=list)
    exercises: list[ExerciseFullOut] = Field(default_factory=list)
    profile: UserOut | None = None


class SyncPullResponse(Schema):
    cursor: str = Field(description="Opaque; send back as `cursor` on the next pull")
    has_more: bool
    server_time: datetime
    changes: SyncChanges
