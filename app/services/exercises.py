import uuid
from collections.abc import Iterable

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.config import get_settings
from app.core.errors import ConflictError, ForbiddenError, NotFoundError, ValidationAppError
from app.core.i18n import TAXONOMY_LABELS, locale_fallback_chain
from app.core.security import utcnow
from app.models import Exercise, ExerciseMedia, ExerciseTranslation, User
from app.schemas.exercise import (
    AdminExerciseIn,
    CustomExerciseIn,
    ExerciseFullOut,
    ExerciseMediaOut,
    ExerciseOut,
    ExerciseTranslationIn,
    MediaCompleteRequest,
    MediaUploadRequest,
    TaxonomyOut,
)
from app.services.common import touch
from app.services.storage import Storage, build_key

# ---------------------------------------------------------------- presentation


def pick_translation(exercise: Exercise, locale: str) -> ExerciseTranslation | None:
    by_locale = {t.locale: t for t in exercise.translations}
    for code in locale_fallback_chain(locale):
        if code in by_locale:
            return by_locale[code]
    return exercise.translations[0] if exercise.translations else None


def media_out(media: ExerciseMedia, storage: Storage) -> ExerciseMediaOut:
    return ExerciseMediaOut(
        id=media.id,
        kind=media.kind,
        step_index=media.step_index,
        position=media.position,
        url=storage.url_for(media.object_key),
        content_type=media.content_type,
        width=media.width,
        height=media.height,
    )


def _ready_media(exercise: Exercise, storage: Storage) -> list[ExerciseMediaOut]:
    return [media_out(m, storage) for m in exercise.media if m.status == "ready"]


def exercise_out(exercise: Exercise, locale: str, storage: Storage) -> ExerciseOut:
    tr = pick_translation(exercise, locale)
    return ExerciseOut(
        id=exercise.id,
        slug=exercise.slug,
        is_custom=exercise.is_custom,
        locale=tr.locale if tr else locale,
        name=tr.name if tr else (exercise.slug or ""),
        description=tr.description if tr else None,
        instructions=tr.instructions if tr else None,
        steps=list(tr.steps or []) if tr else [],
        tips=list(tr.tips or []) if tr else [],
        primary_muscle=exercise.primary_muscle,
        secondary_muscles=list(exercise.secondary_muscles or []),
        equipment=exercise.equipment,
        difficulty=exercise.difficulty,
        mechanics=exercise.mechanics,
        tracking_type=exercise.tracking_type,
        media=_ready_media(exercise, storage),
        version=exercise.version,
        updated_at=exercise.updated_at,
        deleted_at=exercise.deleted_at,
    )


def exercise_full_out(exercise: Exercise, storage: Storage) -> ExerciseFullOut:
    return ExerciseFullOut(
        id=exercise.id,
        slug=exercise.slug,
        is_custom=exercise.is_custom,
        is_published=exercise.is_published,
        primary_muscle=exercise.primary_muscle,
        secondary_muscles=list(exercise.secondary_muscles or []),
        equipment=exercise.equipment,
        difficulty=exercise.difficulty,
        mechanics=exercise.mechanics,
        tracking_type=exercise.tracking_type,
        translations={
            t.locale: ExerciseTranslationIn(
                name=t.name,
                description=t.description,
                instructions=t.instructions,
                steps=list(t.steps or []),
                tips=list(t.tips or []),
            )
            for t in exercise.translations
        },
        media=_ready_media(exercise, storage),
        version=exercise.version,
        created_at=exercise.created_at,
        updated_at=exercise.updated_at,
        deleted_at=exercise.deleted_at,
    )


def taxonomy(locale: str) -> TaxonomyOut:
    chain = locale_fallback_chain(locale)

    def label(group: str) -> dict[str, str]:
        out = {}
        for key, labels in TAXONOMY_LABELS[group].items():
            out[key] = next((labels[c] for c in chain if c in labels), key)
        return out

    return TaxonomyOut(
        locale=locale,
        muscles=label("muscle"),
        equipment=label("equipment"),
        difficulties=label("difficulty"),
        mechanics=label("mechanics"),
    )


# ---------------------------------------------------------------- queries


def visible_to(user_id: uuid.UUID):
    return or_(
        and_(Exercise.owner_id.is_(None), Exercise.is_published.is_(True)),
        Exercise.owner_id == user_id,
    )


async def list_exercises(
    session: AsyncSession,
    user: User,
    locale: str,
    *,
    q: str | None = None,
    muscle: str | None = None,
    equipment: str | None = None,
    difficulty: str | None = None,
    scope: str = "all",
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[Exercise], int]:
    tr_loc = aliased(ExerciseTranslation)
    tr_en = aliased(ExerciseTranslation)
    any_name = (
        select(func.min(ExerciseTranslation.name))
        .where(ExerciseTranslation.exercise_id == Exercise.id)
        .correlate(Exercise)
        .scalar_subquery()
    )
    name_expr = func.coalesce(tr_loc.name, tr_en.name, any_name)

    conditions = [Exercise.deleted_at.is_(None)]
    if scope == "global":
        conditions += [Exercise.owner_id.is_(None), Exercise.is_published.is_(True)]
    elif scope == "custom":
        conditions.append(Exercise.owner_id == user.id)
    else:
        conditions.append(visible_to(user.id))
    if muscle:
        conditions.append(
            or_(Exercise.primary_muscle == muscle, Exercise.secondary_muscles.contains([muscle]))
        )
    if equipment:
        conditions.append(Exercise.equipment == equipment)
    if difficulty:
        conditions.append(Exercise.difficulty == difficulty)
    if q:
        pattern = f"%{q.strip()}%"
        conditions.append(
            or_(
                Exercise.slug.ilike(pattern),
                select(ExerciseTranslation.exercise_id)
                .where(
                    ExerciseTranslation.exercise_id == Exercise.id,
                    ExerciseTranslation.name.ilike(pattern),
                )
                .correlate(Exercise)
                .exists(),
            )
        )

    total = await session.scalar(select(func.count(Exercise.id)).where(*conditions)) or 0
    stmt = (
        select(Exercise)
        .outerjoin(tr_loc, and_(tr_loc.exercise_id == Exercise.id, tr_loc.locale == locale))
        .outerjoin(tr_en, and_(tr_en.exercise_id == Exercise.id, tr_en.locale == "en"))
        .where(*conditions)
        .order_by(name_expr.asc(), Exercise.id)
        .limit(limit)
        .offset(offset)
    )
    items = list((await session.scalars(stmt)).unique())
    return items, int(total)


async def get_visible(session: AsyncSession, user: User, id_or_slug: str) -> Exercise:
    try:
        ident = uuid.UUID(id_or_slug)
        cond = Exercise.id == ident
    except ValueError:
        cond = Exercise.slug == id_or_slug
    exercise = await session.scalar(select(Exercise).where(cond, visible_to(user.id)))
    if exercise is None or exercise.deleted_at is not None:
        raise NotFoundError("Exercise not found")
    return exercise


async def validate_references(
    session: AsyncSession, user: User, exercise_ids: Iterable[uuid.UUID]
) -> None:
    """Ensure every referenced exercise exists and is global or owned by the user."""
    ids = set(exercise_ids)
    if not ids:
        return
    found = set(
        await session.scalars(
            select(Exercise.id).where(
                Exercise.id.in_(ids),
                or_(Exercise.owner_id.is_(None), Exercise.owner_id == user.id),
            )
        )
    )
    missing = ids - found
    if missing:
        raise ValidationAppError(
            "Unknown exercise ids",
            code="unknown_exercise",
            details={"exercise_ids": sorted(str(m) for m in missing)},
        )


# ---------------------------------------------------------------- writes


def _apply_meta(exercise: Exercise, data: CustomExerciseIn | AdminExerciseIn) -> None:
    exercise.primary_muscle = data.primary_muscle
    exercise.secondary_muscles = [m for m in data.secondary_muscles if m != data.primary_muscle]
    exercise.equipment = data.equipment
    exercise.difficulty = data.difficulty
    exercise.mechanics = data.mechanics
    exercise.tracking_type = data.tracking_type


def _set_translation(exercise: Exercise, locale: str, data: ExerciseTranslationIn) -> None:
    tr = next((t for t in exercise.translations if t.locale == locale), None)
    if tr is None:
        tr = ExerciseTranslation(locale=locale)
        exercise.translations.append(tr)
    tr.name = data.name
    tr.description = data.description
    tr.instructions = data.instructions
    tr.steps = list(data.steps)
    tr.tips = list(data.tips)


async def upsert_custom(
    session: AsyncSession,
    user: User,
    exercise_id: uuid.UUID,
    data: CustomExerciseIn,
    locale: str,
) -> Exercise:
    exercise = await session.get(Exercise, exercise_id)
    if exercise is not None and exercise.owner_id != user.id:
        if exercise.owner_id is None:
            raise ForbiddenError("Global exercises can only be changed by admins")
        raise ConflictError("Exercise id already in use", code="id_conflict")
    if exercise is None:
        exercise = Exercise(
            id=exercise_id, owner_id=user.id, created_at=utcnow(), translations=[], media=[]
        )
        session.add(exercise)
    _apply_meta(exercise, data)
    exercise.is_published = True
    exercise.deleted_at = None
    exercise.client_updated_at = data.client_updated_at
    _set_translation(exercise, data.locale or locale, data)
    await touch(session, exercise)
    await session.flush()
    return exercise


async def get_owned(session: AsyncSession, user: User, exercise_id: uuid.UUID) -> Exercise:
    exercise = await session.get(Exercise, exercise_id)
    if exercise is None or exercise.owner_id != user.id:
        raise NotFoundError("Custom exercise not found")
    return exercise


async def soft_delete(session: AsyncSession, exercise: Exercise) -> Exercise:
    if exercise.deleted_at is None:
        exercise.deleted_at = utcnow()
    await touch(session, exercise)
    await session.flush()
    return exercise


async def admin_upsert(
    session: AsyncSession, data: AdminExerciseIn, exercise_id: uuid.UUID | None = None
) -> Exercise:
    exercise = None
    if exercise_id is not None:
        exercise = await session.get(Exercise, exercise_id)
        if exercise is not None and exercise.owner_id is not None:
            raise ConflictError("Cannot convert a custom exercise", code="id_conflict")
    by_slug = await session.scalar(select(Exercise).where(Exercise.slug == data.slug))
    if exercise is None:
        exercise = by_slug
    elif by_slug is not None and by_slug.id != exercise.id:
        raise ConflictError("Slug already in use", code="slug_taken")
    if exercise is None:
        exercise = Exercise(
            id=exercise_id or uuid.uuid4(),
            owner_id=None,
            created_at=utcnow(),
            translations=[],
            media=[],
        )
        session.add(exercise)
    exercise.slug = data.slug
    exercise.is_published = data.is_published
    exercise.deleted_at = None
    _apply_meta(exercise, data)
    for locale, tr in data.translations.items():
        _set_translation(exercise, locale, tr)
    for stale in [t for t in exercise.translations if t.locale not in data.translations]:
        exercise.translations.remove(stale)
    await touch(session, exercise)
    await session.flush()
    return exercise


async def get_global(session: AsyncSession, exercise_id: uuid.UUID) -> Exercise:
    exercise = await session.get(Exercise, exercise_id)
    if exercise is None or exercise.owner_id is not None:
        raise NotFoundError("Exercise not found")
    return exercise


# ---------------------------------------------------------------- media


async def get_manageable(session: AsyncSession, user: User, exercise_id: uuid.UUID) -> Exercise:
    exercise = await session.get(Exercise, exercise_id)
    if exercise is None or (exercise.owner_id is not None and exercise.owner_id != user.id):
        raise NotFoundError("Exercise not found")
    if exercise.owner_id is None and not user.is_admin:
        raise ForbiddenError("Admin privileges required to manage global exercise media")
    return exercise


async def create_media_upload(
    session: AsyncSession, storage: Storage, exercise: Exercise, req: MediaUploadRequest
) -> tuple[ExerciseMedia, str, dict[str, str], int]:
    if req.size_bytes and req.size_bytes > get_settings().media_max_upload_bytes:
        raise ValidationAppError("File too large", code="payload_too_large")
    key = build_key(f"exercises/{exercise.id}", req.content_type)
    media = ExerciseMedia(
        id=uuid.uuid4(),
        exercise_id=exercise.id,
        kind=req.kind,
        step_index=req.step_index,
        position=req.position,
        object_key=key,
        content_type=req.content_type,
        status="pending",
        created_at=utcnow(),
        updated_at=utcnow(),
    )
    exercise.media.append(media)
    await session.flush()
    url, headers, ttl = storage.presign_put(key, req.content_type)
    return media, url, headers, ttl


def _find_media(exercise: Exercise, media_id: uuid.UUID) -> ExerciseMedia:
    media = next((m for m in exercise.media if m.id == media_id), None)
    if media is None:
        raise NotFoundError("Media not found")
    return media


async def complete_media(
    session: AsyncSession,
    storage: Storage,
    exercise: Exercise,
    media_id: uuid.UUID,
    req: MediaCompleteRequest,
) -> ExerciseMedia:
    media = _find_media(exercise, media_id)
    head = await storage.head(media.object_key)
    if head is None:
        raise NotFoundError("Uploaded object not found", code="upload_missing")
    size = int(head.get("ContentLength", 0))
    if size > get_settings().media_max_upload_bytes:
        raise ValidationAppError("File too large", code="payload_too_large")
    media.size_bytes = size or None
    media.width = req.width
    media.height = req.height
    media.status = "ready"
    media.updated_at = utcnow()
    await touch(session, exercise)
    await session.flush()
    return media


async def delete_media(
    session: AsyncSession, storage: Storage, exercise: Exercise, media_id: uuid.UUID
) -> None:
    media = _find_media(exercise, media_id)
    await storage.delete(media.object_key)
    exercise.media.remove(media)
    await touch(session, exercise)
    await session.flush()
