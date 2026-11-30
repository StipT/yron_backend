from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import DB, CurrentUser, Locale, StorageDep
from app.schemas.stats import SyncPullResponse, SyncPushRequest, SyncPushResponse
from app.services import sync as sync_service

router = APIRouter(prefix="/sync", tags=["sync"])


@router.get("/pull", response_model=SyncPullResponse)
async def pull(
    user: CurrentUser,
    db: DB,
    storage: StorageDep,
    cursor: Annotated[
        str | None,
        Query(
            max_length=128,
            description="Opaque `cursor` from the previous pull; omit or '0' for a full sync",
        ),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
):
    """Changes (incl. tombstones) since `cursor`. Repeat while `has_more` is true, then store
    the returned cursor. Changes from transactions still in flight are delivered on a later
    pull, never skipped."""
    return await sync_service.pull(db, user, storage, cursor, limit)


@router.post("/push", response_model=SyncPushResponse)
async def push(body: SyncPushRequest, user: CurrentUser, db: DB, locale: Locale):
    """Apply a batch of offline changes. Each change succeeds or fails independently."""
    return await sync_service.push(db, user, body.changes, locale)
