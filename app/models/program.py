import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import Boolean, Date, ForeignKey, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, SyncMixin


class Program(SyncMixin, Base):
    """A training program: a weekly split repeated for `weeks` weeks."""

    __tablename__ = "programs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    philosophy: Mapped[str | None] = mapped_column(Text)
    focus: Mapped[str] = mapped_column(String(32), default="hypertrophy")
    weeks: Mapped[int] = mapped_column(SmallInteger, default=8)
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    started_on: Mapped[date | None] = mapped_column(Date)

    days: Mapped[list["ProgramDay"]] = relationship(
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="(ProgramDay.weekday, ProgramDay.position)",
    )


class ProgramDay(Base):
    __tablename__ = "program_days"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    program_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("programs.id", ondelete="CASCADE"), index=True
    )
    weekday: Mapped[int] = mapped_column(SmallInteger)  # 0 = Monday ... 6 = Sunday
    position: Mapped[int] = mapped_column(SmallInteger, default=0)
    title_key: Mapped[str | None] = mapped_column(String(32))
    custom_title: Mapped[str | None] = mapped_column(String(120))
    is_rest: Mapped[bool] = mapped_column(Boolean, default=False)

    exercises: Mapped[list["ProgramExercise"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin", order_by="ProgramExercise.position"
    )


class ProgramExercise(Base):
    __tablename__ = "program_exercises"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    day_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("program_days.id", ondelete="CASCADE"), index=True
    )
    exercise_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("exercises.id", ondelete="RESTRICT"), index=True
    )
    position: Mapped[int] = mapped_column(SmallInteger, default=0)
    sets: Mapped[int] = mapped_column(SmallInteger, default=3)
    reps: Mapped[int] = mapped_column(SmallInteger, default=10)
    rest_seconds: Mapped[int] = mapped_column(SmallInteger, default=90)
    target_weight: Mapped[Decimal | None] = mapped_column(Numeric(7, 2))
    notes: Mapped[str | None] = mapped_column(Text)
