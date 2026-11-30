import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from app.schemas.common import Schema, WeightUnit

SetType = Literal["normal", "warmup", "drop", "failure"]


class WorkoutSetIn(Schema):
    id: uuid.UUID | None = None
    set_type: SetType = "normal"
    weight: float | None = Field(default=None, ge=0, le=2000)
    weight_unit: WeightUnit | None = Field(
        default=None, description="Defaults to the user's preferred unit"
    )
    reps: int | None = Field(default=None, ge=0, le=999)
    duration_seconds: int | None = Field(default=None, ge=0, le=86400)
    rpe: float | None = Field(default=None, ge=1, le=10)
    completed: bool = True
    completed_at: datetime | None = None


class WorkoutExerciseIn(Schema):
    id: uuid.UUID | None = None
    exercise_id: uuid.UUID
    rest_seconds: int | None = Field(default=None, ge=0, le=900)
    notes: str | None = Field(default=None, max_length=1000)
    sets: list[WorkoutSetIn] = Field(default_factory=list, max_length=50)


class WorkoutIn(Schema):
    id: uuid.UUID | None = None
    program_id: uuid.UUID | None = None
    program_day_id: uuid.UUID | None = None
    program_week: int | None = Field(default=None, ge=1, le=52)
    title: str = Field(min_length=1, max_length=160)
    started_at: datetime
    completed_at: datetime
    duration_seconds: int | None = Field(default=None, ge=0, le=86400)
    session_rpe: float | None = Field(default=None, ge=1, le=10)
    notes: str | None = Field(default=None, max_length=4000)
    exercises: list[WorkoutExerciseIn] = Field(default_factory=list, max_length=40)
    client_updated_at: datetime | None = None

    @model_validator(mode="after")
    def _check(self) -> "WorkoutIn":
        if self.completed_at < self.started_at:
            raise ValueError("completed_at must not be before started_at")
        ex_ids = [e.id for e in self.exercises if e.id]
        set_ids = [s.id for e in self.exercises for s in e.sets if s.id]
        if len(ex_ids) != len(set(ex_ids)) or len(set_ids) != len(set(set_ids)):
            raise ValueError("Duplicate child ids in workout")
        return self


class WorkoutPatch(Schema):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    notes: str | None = Field(default=None, max_length=4000)
    session_rpe: float | None = Field(default=None, ge=1, le=10)
    client_updated_at: datetime | None = None


class WorkoutSetOut(Schema):
    id: uuid.UUID
    position: int
    set_type: str
    weight: float | None
    weight_unit: str
    reps: int | None
    duration_seconds: int | None
    rpe: float | None
    completed: bool
    completed_at: datetime | None


class WorkoutExerciseOut(Schema):
    id: uuid.UUID
    exercise_id: uuid.UUID
    position: int
    rest_seconds: int | None
    notes: str | None
    sets: list[WorkoutSetOut]


class WorkoutSummaryOut(Schema):
    id: uuid.UUID
    program_id: uuid.UUID | None
    program_day_id: uuid.UUID | None
    program_week: int | None
    title: str
    started_at: datetime
    completed_at: datetime
    duration_seconds: int | None
    session_rpe: float | None
    notes: str | None
    exercise_count: int
    completed_sets: int
    total_sets: int
    volume: float
    volume_unit: str
    version: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    client_updated_at: datetime | None


class WorkoutOut(WorkoutSummaryOut):
    exercises: list[WorkoutExerciseOut]
