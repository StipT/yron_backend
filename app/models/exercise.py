import uuid

from sqlalchemy import BigInteger, Boolean, ForeignKey, SmallInteger, String, Text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, SyncMixin, TimestampMixin


class Exercise(SyncMixin, Base):
    """Global curated exercise (owner_id is NULL) or a user's custom exercise."""

    __tablename__ = "exercises"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    slug: Mapped[str | None] = mapped_column(String(100), unique=True)
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    primary_muscle: Mapped[str] = mapped_column(String(32), index=True)
    secondary_muscles: Mapped[list[str]] = mapped_column(ARRAY(String(32)), default=list)
    equipment: Mapped[str] = mapped_column(String(32), index=True)
    difficulty: Mapped[str] = mapped_column(String(16), default="beginner")
    mechanics: Mapped[str | None] = mapped_column(String(16))
    tracking_type: Mapped[str] = mapped_column(String(16), default="reps")
    is_published: Mapped[bool] = mapped_column(Boolean, default=True)

    translations: Mapped[list["ExerciseTranslation"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin", order_by="ExerciseTranslation.locale"
    )
    media: Mapped[list["ExerciseMedia"]] = relationship(
        cascade="all, delete-orphan",
        lazy="selectin",
        order_by="(ExerciseMedia.step_index.nulls_first(), ExerciseMedia.position)",
    )

    @property
    def is_custom(self) -> bool:
        return self.owner_id is not None


class ExerciseTranslation(Base):
    __tablename__ = "exercise_translations"

    exercise_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("exercises.id", ondelete="CASCADE"), primary_key=True
    )
    locale: Mapped[str] = mapped_column(String(8), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text)
    instructions: Mapped[str | None] = mapped_column(Text)
    steps: Mapped[list[str]] = mapped_column(JSONB, default=list)
    tips: Mapped[list[str]] = mapped_column(JSONB, default=list)


class ExerciseMedia(TimestampMixin, Base):
    """Image/animation stored in S3-compatible storage. step_index ties it to a step."""

    __tablename__ = "exercise_media"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    exercise_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("exercises.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(16), default="image")
    step_index: Mapped[int | None] = mapped_column(SmallInteger)
    position: Mapped[int] = mapped_column(SmallInteger, default=0)
    object_key: Mapped[str] = mapped_column(String(512), unique=True)
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    width: Mapped[int | None] = mapped_column(SmallInteger)
    height: Mapped[int | None] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(String(16), default="pending")
