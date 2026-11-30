from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError, ValidationAppError
from app.core.security import utcnow
from app.models import User
from app.schemas.common import UserOut, UserUpdate
from app.services import auth as auth_service
from app.services.common import to_decimal, to_float, touch
from app.services.storage import Storage, build_key


def user_out(user: User, storage: Storage | None) -> UserOut:
    avatar_url = storage.url_for(user.avatar_key) if (storage and user.avatar_key) else None
    return UserOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        avatar_url=avatar_url,
        locale=user.locale,
        weight_unit=user.weight_unit,
        timezone=user.timezone,
        height_cm=to_float(user.height_cm),
        body_weight=to_float(user.body_weight),
        date_of_birth=user.date_of_birth,
        weekly_workout_goal=user.weekly_workout_goal,
        is_admin=user.is_admin,
        email_verified=user.email_verified_at is not None,
        version=user.version,
        created_at=user.created_at,
        updated_at=user.updated_at,
    )


async def update_profile(session: AsyncSession, user: User, data: UserUpdate) -> User:
    fields = data.model_dump(exclude_unset=True)
    for key, value in fields.items():
        if key in {"height_cm", "body_weight"}:
            value = to_decimal(value)
        setattr(user, key, value)
    await touch(session, user)
    await session.flush()
    return user


def avatar_prefix(user: User) -> str:
    return f"avatars/{user.id}"


def avatar_upload(storage: Storage, user: User, content_type: str) -> tuple[str, str, dict, int]:
    key = build_key(avatar_prefix(user), content_type)
    url, headers, ttl = storage.presign_put(key, content_type)
    return key, url, headers, ttl


async def confirm_avatar(
    session: AsyncSession, storage: Storage, user: User, object_key: str, max_bytes: int
) -> User:
    if not object_key.startswith(avatar_prefix(user) + "/"):
        raise ValidationAppError("Object key does not belong to this user")
    head = await storage.head(object_key)
    if head is None:
        raise NotFoundError("Uploaded object not found", code="upload_missing")
    if int(head.get("ContentLength", 0)) > max_bytes:
        await storage.delete(object_key)
        raise ValidationAppError("Uploaded file is too large", code="payload_too_large")
    old = user.avatar_key
    user.avatar_key = object_key
    await touch(session, user)
    await session.flush()
    if old and old != object_key:
        await storage.delete(old)
    return user


async def remove_avatar(session: AsyncSession, storage: Storage, user: User) -> User:
    if user.avatar_key:
        await storage.delete(user.avatar_key)
        user.avatar_key = None
        await touch(session, user)
        await session.flush()
    return user


async def delete_account(session: AsyncSession, user: User) -> None:
    """Soft-delete the account, free the email and revoke every session."""
    user.deleted_at = utcnow()
    user.is_active = False
    user.email = f"deleted+{user.id}@deleted.invalid"
    for identity in list(user.identities):
        user.identities.remove(identity)
    await auth_service.revoke_all(session, user.id, "account_deleted")
    await touch(session, user)
    await session.flush()
