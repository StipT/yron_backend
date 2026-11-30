import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, model_validator

from app.core.i18n import DIFFICULTIES, EQUIPMENT, MECHANICS, MUSCLES
from app.schemas.common import ImageContentType, LocaleCode, Schema

Muscle = Literal[MUSCLES]  # type: ignore[valid-type]
Equipment = Literal[EQUIPMENT]  # type: ignore[valid-type]
Difficulty = Literal[DIFFICULTIES]  # type: ignore[valid-type]
Mechanics = Literal[MECHANICS]  # type: ignore[valid-type]
TrackingType = Literal["reps", "duration"]
MediaKind = Literal["image", "thumbnail", "animation"]

Step = Annotated[str, Field(min_length=1, max_length=1000)]


class ExerciseTranslationIn(Schema):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    instructions: str | None = Field(default=None, max_length=4000)
    steps: list[Step] = Field(default_factory=list, max_length=20)
    tips: list[Step] = Field(default_factory=list, max_length=20)


class ExerciseMediaOut(Schema):
    id: uuid.UUID
    kind: str
    step_index: int | None
    position: int
    url: str
    content_type: str
    width: int | None
    height: int | None


class _ExerciseMeta(Schema):
    primary_muscle: Muscle
    secondary_muscles: list[Muscle] = Field(default_factory=list, max_length=8)
    equipment: Equipment
    difficulty: Difficulty = "beginner"
    mechanics: Mechanics | None = None
    tracking_type: TrackingType = "reps"


class ExerciseOut(Schema):
    """Exercise localized to the negotiated locale (falls back to English)."""

    id: uuid.UUID
    slug: str | None
    is_custom: bool
    locale: str
    name: str
    description: str | None
    instructions: str | None
    steps: list[str]
    tips: list[str]
    primary_muscle: str
    secondary_muscles: list[str]
    equipment: str
    difficulty: str
    mechanics: str | None
    tracking_type: str
    media: list[ExerciseMediaOut]
    version: int
    updated_at: datetime
    deleted_at: datetime | None


class ExerciseFullOut(Schema):
    """Exercise with every translation (used by sync and admin)."""

    id: uuid.UUID
    slug: str | None
    is_custom: bool
    is_published: bool
    primary_muscle: str
    secondary_muscles: list[str]
    equipment: str
    difficulty: str
    mechanics: str | None
    tracking_type: str
    translations: dict[str, ExerciseTranslationIn]
    media: list[ExerciseMediaOut]
    version: int
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class CustomExerciseIn(_ExerciseMeta, ExerciseTranslationIn):
    """User-created exercise. Text is stored under `locale` (default: request locale)."""

    id: uuid.UUID | None = None
    locale: LocaleCode | None = None
    client_updated_at: datetime | None = None


class AdminExerciseIn(_ExerciseMeta):
    slug: str = Field(min_length=2, max_length=100, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    is_published: bool = True
    translations: dict[LocaleCode, ExerciseTranslationIn]

    @model_validator(mode="after")
    def _require_english(self) -> "AdminExerciseIn":
        if "en" not in self.translations:
            raise ValueError("An English ('en') translation is required")
        return self


class MediaUploadRequest(Schema):
    content_type: ImageContentType
    kind: MediaKind = "image"
    step_index: int | None = Field(default=None, ge=0, le=19)
    position: int = Field(default=0, ge=0, le=50)
    size_bytes: int | None = Field(default=None, gt=0)


class MediaUploadResponse(Schema):
    media_id: uuid.UUID
    object_key: str
    upload_url: str
    method: Literal["PUT"] = "PUT"
    headers: dict[str, str]
    expires_in: int


class MediaCompleteRequest(Schema):
    width: int | None = Field(default=None, gt=0, le=10000)
    height: int | None = Field(default=None, gt=0, le=10000)


class TaxonomyOut(Schema):
    locale: str
    muscles: dict[str, str]
    equipment: dict[str, str]
    difficulties: dict[str, str]
    mechanics: dict[str, str]
