import uuid
from typing import Annotated

from fastapi import APIRouter, Query, status
from sqlalchemy import func, select

from app.api.deps import DB, AdminUser, StorageDep
from app.models import Exercise
from app.schemas.common import Page
from app.schemas.exercise import AdminExerciseIn, ExerciseFullOut
from app.services import exercises as exercise_service

router = APIRouter(prefix="/admin/exercises", tags=["admin"])


@router.get("", response_model=Page[ExerciseFullOut])
async def list_global_exercises(
    _: AdminUser,
    db: DB,
    storage: StorageDep,
    include_deleted: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    conds = [Exercise.owner_id.is_(None)]
    if not include_deleted:
        conds.append(Exercise.deleted_at.is_(None))
    total = await db.scalar(select(func.count(Exercise.id)).where(*conds)) or 0
    items = await db.scalars(
        select(Exercise).where(*conds).order_by(Exercise.slug).limit(limit).offset(offset)
    )
    return Page[ExerciseFullOut](
        items=[exercise_service.exercise_full_out(e, storage) for e in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/{exercise_id}", response_model=ExerciseFullOut)
async def get_global_exercise(exercise_id: uuid.UUID, _: AdminUser, db: DB, storage: StorageDep):
    exercise = await exercise_service.get_global(db, exercise_id)
    return exercise_service.exercise_full_out(exercise, storage)


@router.post("", response_model=ExerciseFullOut, status_code=status.HTTP_201_CREATED)
async def create_global_exercise(body: AdminExerciseIn, _: AdminUser, db: DB, storage: StorageDep):
    """Create (or update by slug) a curated library exercise with all translations."""
    exercise = await exercise_service.admin_upsert(db, body)
    await db.commit()
    return exercise_service.exercise_full_out(exercise, storage)


@router.put("/{exercise_id}", response_model=ExerciseFullOut)
async def update_global_exercise(
    exercise_id: uuid.UUID, body: AdminExerciseIn, _: AdminUser, db: DB, storage: StorageDep
):
    exercise = await exercise_service.admin_upsert(db, body, exercise_id)
    await db.commit()
    return exercise_service.exercise_full_out(exercise, storage)


@router.delete("/{exercise_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_global_exercise(exercise_id: uuid.UUID, _: AdminUser, db: DB):
    exercise = await exercise_service.get_global(db, exercise_id)
    await exercise_service.soft_delete(db, exercise)
    await db.commit()
