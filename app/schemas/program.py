import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import Field, model_validator

from app.schemas.common import Schema

ProgramFocus = Literal["hypertrophy", "strength", "powerlifting", "bodybuilding"]


class ProgramExerciseIn(Schema):
    id: uuid.UUID | None = None
    exercise_id: uuid.UUID
    sets: int = Field(default=3, ge=1, le=20)
    reps: int = Field(default=10, ge=1, le=999, description="Reps, or seconds for timed holds")
    rest_seconds: int = Field(default=90, ge=0, le=900)
    target_weight: float | None = Field(default=None, ge=0, le=2000)
    notes: str | None = Field(default=None, max_length=1000)


class ProgramDayIn(Schema):
    id: uuid.UUID | None = None
    weekday: int = Field(ge=0, le=6, description="0 = Monday ... 6 = Sunday")
    title_key: str | None = Field(
        default=None, max_length=32, description="App title id, e.g. chestTriceps"
    )
    custom_title: str | None = Field(default=None, max_length=120)
    is_rest: bool = False
    exercises: list[ProgramExerciseIn] = Field(default_factory=list, max_length=30)


class ProgramIn(Schema):
    id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=120)
    philosophy: str | None = Field(default=None, max_length=2000)
    focus: ProgramFocus = "hypertrophy"
    weeks: int = Field(default=8, ge=1, le=52)
    is_active: bool = False
    started_on: date | None = None
    days: list[ProgramDayIn] = Field(default_factory=list, max_length=14)
    client_updated_at: datetime | None = None

    @model_validator(mode="after")
    def _unique_ids(self) -> "ProgramIn":
        day_ids = [d.id for d in self.days if d.id]
        ex_ids = [e.id for d in self.days for e in d.exercises if e.id]
        if len(day_ids) != len(set(day_ids)) or len(ex_ids) != len(set(ex_ids)):
            raise ValueError("Duplicate child ids in program")
        return self


class ProgramPatch(Schema):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    philosophy: str | None = Field(default=None, max_length=2000)
    focus: ProgramFocus | None = None
    weeks: int | None = Field(default=None, ge=1, le=52)
    is_active: bool | None = None
    started_on: date | None = None
    client_updated_at: datetime | None = None


class ActivateProgramRequest(Schema):
    started_on: date | None = None


class ProgramExerciseOut(Schema):
    id: uuid.UUID
    exercise_id: uuid.UUID
    position: int
    sets: int
    reps: int
    rest_seconds: int
    target_weight: float | None
    notes: str | None


class ProgramDayOut(Schema):
    id: uuid.UUID
    weekday: int
    position: int
    title_key: str | None
    custom_title: str | None
    is_rest: bool
    exercises: list[ProgramExerciseOut]


class ProgramOut(Schema):
    id: uuid.UUID
    name: str
    philosophy: str | None
    focus: str
    weeks: int
    is_active: bool
    started_on: date | None
    current_week: int | None = None
    workout_count: int
    total_sets: int
    days: list[ProgramDayOut]
    version: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None
    client_updated_at: datetime | None
