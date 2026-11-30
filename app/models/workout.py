import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, ForeignKey, Index, Integer, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, SyncMixin


class Workout(SyncMixin, Base):
    """A completed (successful) workout session."""

    __tablename__ = "workouts"
    __table_args__ = (Index("ix_workouts_user_completed", "user_id", "completed_at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    program_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("programs.id", ondelete="SET NULL"), index=True
    )
    # Not a FK: program days are replaced when a program is edited, history must survive.
    program_day_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    program_week: Mapped[int | None] = mapped_column(SmallInteger)
    title: Mapped[str] = mapped_column(String(160))
    started_at: Mapped[datetime]
    completed_at: Mapped[datetime]
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    session_rpe: Mapped[Decimal | None] = mapped_column(Numeric(3, 1))
    notes: Mapped[str | None] = mapped_column(Text)

    exercises: Mapped[list["WorkoutExercise"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin", order_by="WorkoutExercise.position"
    )


class WorkoutExercise(Base):
    __tablename__ = "workout_exercises"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workout_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workouts.id", ondelete="CASCADE"), index=True
    )
    exercise_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("exercises.id", ondelete="RESTRICT"), index=True
    )
    position: Mapped[int] = mapped_column(SmallInteger, default=0)
    rest_seconds: Mapped[int | None] = mapped_column(SmallInteger)
    notes: Mapped[str | None] = mapped_column(Text)

    sets: Mapped[list["WorkoutSet"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin", order_by="WorkoutSet.position"
    )


class WorkoutSet(Base):
    __tablename__ = "workout_sets"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    workout_exercise_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("workout_exercises.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(SmallInteger, default=0)
    set_type: Mapped[str] = mapped_column(String(16), default="normal")
    weight: Mapped[Decimal | None] = mapped_column(Numeric(7, 2))
    weight_unit: Mapped[str] = mapped_column(String(2), default="kg")
    reps: Mapped[int | None] = mapped_column(SmallInteger)
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    rpe: Mapped[Decimal | None] = mapped_column(Numeric(3, 1))
    completed: Mapped[bool] = mapped_column(Boolean, default=True)
    completed_at: Mapped[datetime | None] = mapped_column(default=None)
