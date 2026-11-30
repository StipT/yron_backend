import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import DB, CurrentUser
from app.schemas.common import Page
from app.schemas.workout import WorkoutIn, WorkoutOut, WorkoutPatch, WorkoutSummaryOut
from app.services import workouts as workout_service

router = APIRouter(prefix="/workouts", tags=["workouts"])


@router.get("", response_model=Page[WorkoutSummaryOut])
async def list_workouts(
    user: CurrentUser,
    db: DB,
    from_: Annotated[datetime | None, Query(alias="from")] = None,
    to: datetime | None = None,
    program_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """Completed workouts (history), newest first."""
    items, total = await workout_service.list_workouts(
        db, user, from_=from_, to=to, program_id=program_id, limit=limit, offset=offset
    )
    return Page[WorkoutSummaryOut](
        items=[workout_service.summary_out(w, user.weight_unit) for w in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=WorkoutOut, status_code=status.HTTP_201_CREATED)
async def create_workout(body: WorkoutIn, user: CurrentUser, db: DB):
    """Log a completed workout. Supply `id` (client UUID) to make retries idempotent."""
    workout = await workout_service.upsert(db, user, body.id or uuid.uuid4(), body)
    await db.commit()
    return workout_service.workout_out(workout, user.weight_unit)


@router.get("/{workout_id}", response_model=WorkoutOut)
async def get_workout(workout_id: uuid.UUID, user: CurrentUser, db: DB):
    workout = await workout_service.get_owned(db, user, workout_id)
    return workout_service.workout_out(workout, user.weight_unit)


@router.put("/{workout_id}", response_model=WorkoutOut)
async def put_workout(workout_id: uuid.UUID, body: WorkoutIn, user: CurrentUser, db: DB):
    """Create or fully replace a workout including exercises and sets."""
    workout = await workout_service.upsert(db, user, workout_id, body)
    await db.commit()
    return workout_service.workout_out(workout, user.weight_unit)


@router.patch("/{workout_id}", response_model=WorkoutOut)
async def patch_workout(workout_id: uuid.UUID, body: WorkoutPatch, user: CurrentUser, db: DB):
    workout = await workout_service.get_owned(db, user, workout_id)
    await workout_service.patch(db, workout, body)
    await db.commit()
    return workout_service.workout_out(workout, user.weight_unit)


@router.delete("/{workout_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_workout(workout_id: uuid.UUID, user: CurrentUser, db: DB):
    workout = await workout_service.get_owned(db, user, workout_id, include_deleted=True)
    await workout_service.soft_delete(db, workout)
    await db.commit()
