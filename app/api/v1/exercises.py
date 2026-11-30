import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Query, status

from app.api.deps import DB, CurrentUser, Locale, StorageDep
from app.schemas.common import Page
from app.schemas.exercise import (
    CustomExerciseIn,
    ExerciseOut,
    MediaCompleteRequest,
    MediaUploadRequest,
    MediaUploadResponse,
    TaxonomyOut,
)
from app.services import exercises as exercise_service

router = APIRouter(prefix="/exercises", tags=["exercises"])


@router.get("", response_model=Page[ExerciseOut])
async def list_exercises(
    user: CurrentUser,
    db: DB,
    storage: StorageDep,
    locale: Locale,
    q: Annotated[str | None, Query(max_length=100, description="Search name/slug")] = None,
    muscle: str | None = None,
    equipment: str | None = None,
    difficulty: str | None = None,
    scope: Literal["all", "global", "custom"] = "all",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    items, total = await exercise_service.list_exercises(
        db,
        user,
        locale,
        q=q,
        muscle=muscle,
        equipment=equipment,
        difficulty=difficulty,
        scope=scope,
        limit=limit,
        offset=offset,
    )
    return Page[ExerciseOut](
        items=[exercise_service.exercise_out(e, locale, storage) for e in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/taxonomy", response_model=TaxonomyOut)
async def get_taxonomy(locale: Locale):
    """Localized labels for muscles, equipment, difficulty and mechanics keys."""
    return exercise_service.taxonomy(locale)


@router.get("/{id_or_slug}", response_model=ExerciseOut)
async def get_exercise(
    id_or_slug: str, user: CurrentUser, db: DB, storage: StorageDep, locale: Locale
):
    exercise = await exercise_service.get_visible(db, user, id_or_slug)
    return exercise_service.exercise_out(exercise, locale, storage)


@router.post("", response_model=ExerciseOut, status_code=status.HTTP_201_CREATED)
async def create_custom_exercise(
    body: CustomExerciseIn, user: CurrentUser, db: DB, storage: StorageDep, locale: Locale
):
    """Create a user-owned custom exercise. Supply `id` (client UUID) for idempotency."""
    exercise = await exercise_service.upsert_custom(db, user, body.id or uuid.uuid4(), body, locale)
    await db.commit()
    return exercise_service.exercise_out(exercise, body.locale or locale, storage)


@router.put("/{exercise_id}", response_model=ExerciseOut)
async def upsert_custom_exercise(
    exercise_id: uuid.UUID,
    body: CustomExerciseIn,
    user: CurrentUser,
    db: DB,
    storage: StorageDep,
    locale: Locale,
):
    exercise = await exercise_service.upsert_custom(db, user, exercise_id, body, locale)
    await db.commit()
    return exercise_service.exercise_out(exercise, body.locale or locale, storage)


@router.delete("/{exercise_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_custom_exercise(exercise_id: uuid.UUID, user: CurrentUser, db: DB):
    exercise = await exercise_service.get_owned(db, user, exercise_id)
    await exercise_service.soft_delete(db, exercise)
    await db.commit()


# ---------------------------------------------------------------- media


@router.post(
    "/{exercise_id}/media/upload-url",
    response_model=MediaUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_media_upload(
    exercise_id: uuid.UUID,
    body: MediaUploadRequest,
    user: CurrentUser,
    db: DB,
    storage: StorageDep,
):
    """Register a pending image (optionally for a specific step) and get a presigned PUT URL.

    Allowed for admins on global exercises and for owners on custom exercises.
    """
    exercise = await exercise_service.get_manageable(db, user, exercise_id)
    media, url, headers, ttl = await exercise_service.create_media_upload(
        db, storage, exercise, body
    )
    await db.commit()
    return MediaUploadResponse(
        media_id=media.id,
        object_key=media.object_key,
        upload_url=url,
        headers=headers,
        expires_in=ttl,
    )


@router.post("/{exercise_id}/media/{media_id}/complete", response_model=ExerciseOut)
async def complete_media_upload(
    exercise_id: uuid.UUID,
    media_id: uuid.UUID,
    body: MediaCompleteRequest,
    user: CurrentUser,
    db: DB,
    storage: StorageDep,
    locale: Locale,
):
    exercise = await exercise_service.get_manageable(db, user, exercise_id)
    await exercise_service.complete_media(db, storage, exercise, media_id, body)
    await db.commit()
    return exercise_service.exercise_out(exercise, locale, storage)


@router.delete("/{exercise_id}/media/{media_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_media(
    exercise_id: uuid.UUID, media_id: uuid.UUID, user: CurrentUser, db: DB, storage: StorageDep
):
    exercise = await exercise_service.get_manageable(db, user, exercise_id)
    await exercise_service.delete_media(db, storage, exercise, media_id)
    await db.commit()
