from fastapi import APIRouter, status

from app.api.deps import DB, CurrentUser, StorageDep
from app.core.config import get_settings
from app.core.errors import ValidationAppError
from app.schemas.common import (
    AvatarConfirmRequest,
    UploadUrlRequest,
    UploadUrlResponse,
    UserOut,
    UserUpdate,
)
from app.services import users as user_service

router = APIRouter(prefix="/me", tags=["profile"])


@router.get("", response_model=UserOut)
async def get_me(user: CurrentUser, storage: StorageDep):
    return user_service.user_out(user, storage)


@router.patch("", response_model=UserOut)
async def update_me(body: UserUpdate, user: CurrentUser, db: DB, storage: StorageDep):
    await user_service.update_profile(db, user, body)
    await db.commit()
    return user_service.user_out(user, storage)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT)
async def delete_me(user: CurrentUser, db: DB):
    """Deactivate the account and revoke all sessions."""
    await user_service.delete_account(db, user)
    await db.commit()


@router.post("/avatar/upload-url", response_model=UploadUrlResponse)
async def avatar_upload_url(body: UploadUrlRequest, user: CurrentUser, storage: StorageDep):
    """Step 1: get a presigned PUT URL, then upload the image bytes directly to storage."""
    if body.size_bytes and body.size_bytes > get_settings().media_max_upload_bytes:
        raise ValidationAppError("File too large", code="payload_too_large")
    key, url, headers, ttl = user_service.avatar_upload(storage, user, body.content_type)
    return UploadUrlResponse(object_key=key, upload_url=url, headers=headers, expires_in=ttl)


@router.post("/avatar", response_model=UserOut)
async def confirm_avatar(
    body: AvatarConfirmRequest, user: CurrentUser, db: DB, storage: StorageDep
):
    """Step 2: confirm the uploaded object and set it as the avatar."""
    await user_service.confirm_avatar(
        db, storage, user, body.object_key, get_settings().media_max_upload_bytes
    )
    await db.commit()
    return user_service.user_out(user, storage)


@router.delete("/avatar", response_model=UserOut)
async def delete_avatar(user: CurrentUser, db: DB, storage: StorageDep):
    await user_service.remove_avatar(db, storage, user)
    await db.commit()
    return user_service.user_out(user, storage)
