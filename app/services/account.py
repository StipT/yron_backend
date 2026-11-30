"""Password reset and email verification with single-use, expiring, hashed tokens."""

import secrets
import uuid
from datetime import timedelta
from urllib.parse import urlencode

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.security import hash_password, hash_token, utcnow
from app.models import AuthIdentity, User, UserToken
from app.services import email as email_service
from app.services.auth import PASSWORD_PROVIDER, normalize_email, revoke_all
from app.services.common import touch

PASSWORD_RESET = "password_reset"
EMAIL_VERIFY = "email_verify"


class InvalidTokenError(AppError):
    code = "invalid_or_expired_token"

    def __init__(self) -> None:
        super().__init__("This link is invalid or has expired")


async def _issue(session: AsyncSession, user: User, purpose: str, ttl: timedelta) -> str:
    # Only the newest token of a purpose is valid.
    await session.execute(
        update(UserToken)
        .where(
            UserToken.user_id == user.id,
            UserToken.purpose == purpose,
            UserToken.used_at.is_(None),
        )
        .values(used_at=utcnow())
    )
    raw = secrets.token_urlsafe(32)
    session.add(
        UserToken(
            id=uuid.uuid4(),
            user_id=user.id,
            purpose=purpose,
            token_hash=hash_token(raw),
            email=user.email,
            created_at=utcnow(),
            expires_at=utcnow() + ttl,
        )
    )
    await session.flush()
    return raw


async def _consume(session: AsyncSession, raw: str, purpose: str) -> tuple[UserToken, User]:
    token = await session.scalar(
        select(UserToken)
        .where(UserToken.token_hash == hash_token(raw), UserToken.purpose == purpose)
        .with_for_update()
    )
    if token is None or token.used_at is not None or token.expires_at <= utcnow():
        raise InvalidTokenError()
    user = await session.get(User, token.user_id)
    if (
        user is None
        or not user.is_active
        or user.deleted_at is not None
        or user.email != token.email
    ):
        raise InvalidTokenError()
    token.used_at = utcnow()
    return token, user


def _link(path: str, token: str) -> str:
    base = get_settings().email_link_base_url.rstrip("/")
    return f"{base}/{path}?{urlencode({'token': token})}"


async def _find_user(session: AsyncSession, email: str) -> User | None:
    user = await session.scalar(select(User).where(User.email == normalize_email(email)))
    if user is None or not user.is_active or user.deleted_at is not None:
        return None
    return user


async def request_password_reset(
    session: AsyncSession, email: str
) -> email_service.EmailMessage | None:
    """Returns the email to send, or None when no such account exists (caller stays silent)."""
    user = await _find_user(session, email)
    if user is None:
        return None
    ttl = get_settings().password_reset_ttl_minutes
    raw = await _issue(session, user, PASSWORD_RESET, timedelta(minutes=ttl))
    return email_service.render(
        PASSWORD_RESET,
        user.locale,
        user.email,
        link=_link("reset-password", raw),
        ttl=ttl,
        name=user.display_name,
    )


async def confirm_password_reset(session: AsyncSession, raw: str, new_password: str) -> User:
    _, user = await _consume(session, raw, PASSWORD_RESET)
    identity = next((i for i in user.identities if i.provider == PASSWORD_PROVIDER), None)
    if identity is None:
        # Social-only accounts can add a password by proving ownership of the email.
        identity = AuthIdentity(
            id=uuid.uuid4(),
            provider=PASSWORD_PROVIDER,
            provider_subject=user.email,
            email=user.email,
            created_at=utcnow(),
        )
        user.identities.append(identity)
    identity.password_hash = hash_password(new_password)
    identity.updated_at = utcnow()
    if user.email_verified_at is None:
        user.email_verified_at = utcnow()
        await touch(session, user)
    await revoke_all(session, user.id, "password_reset")
    await session.flush()
    return user


async def verification_email(session: AsyncSession, user: User) -> email_service.EmailMessage:
    ttl = get_settings().email_verification_ttl_hours
    raw = await _issue(session, user, EMAIL_VERIFY, timedelta(hours=ttl))
    return email_service.render(
        EMAIL_VERIFY,
        user.locale,
        user.email,
        link=_link("verify-email", raw),
        ttl=ttl,
        name=user.display_name,
    )


async def request_email_verification(
    session: AsyncSession, email: str
) -> email_service.EmailMessage | None:
    user = await _find_user(session, email)
    if user is None or user.email_verified_at is not None:
        return None
    return await verification_email(session, user)


async def confirm_email_verification(session: AsyncSession, raw: str) -> User:
    _, user = await _consume(session, raw, EMAIL_VERIFY)
    if user.email_verified_at is None:
        user.email_verified_at = utcnow()
        await touch(session, user)
    await session.flush()
    return user
