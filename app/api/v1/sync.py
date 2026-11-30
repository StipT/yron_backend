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
    cursor: Annotated[int, Query(ge=0, description="`cursor` from the previous pull")] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
):
    """Changes (incl. tombstones) since `cursor`. Repeat while `has_more` is true."""
    return await sync_service.pull(db, user, storage, cursor, limit)


@router.post("/push", response_model=SyncPushResponse)
async def push(body: SyncPushRequest, user: CurrentUser, db: DB, locale: Locale):
    """Apply a batch of offline changes. Each change succeeds or fails independently."""
    return await sync_service.push(db, user, body.changes, locale)
