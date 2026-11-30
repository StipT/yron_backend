import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError, ConflictError, UnauthorizedError
from app.core.security import (
    create_access_token,
    generate_refresh_token,
    hash_password,
    hash_token,
    password_needs_rehash,
    utcnow,
    verify_password,
)
from app.models import AuthIdentity, RefreshToken, User
from app.schemas.common import OAuthSignInRequest, RegisterRequest
from app.services.common import touch
from app.services.oauth import IdTokenClaims

PASSWORD_PROVIDER = "password"
# Used to keep login timing constant when the email is unknown.
_DUMMY_HASH = hash_password("timing-equalizer-password")


@dataclass
class TokenPair:
    access_token: str
    refresh_token: str
    expires_in: int
    refresh_expires_in: int


@dataclass
class ClientInfo:
    user_agent: str | None = None
    ip_address: str | None = None


def normalize_email(email: str) -> str:
    return email.strip().lower()


async def issue_tokens(
    session: AsyncSession,
    user: User,
    client: ClientInfo,
    family_id: uuid.UUID | None = None,
) -> tuple[TokenPair, RefreshToken]:
    settings = get_settings()
    access, expires_in = create_access_token(user.id, is_admin=user.is_admin)
    raw = generate_refresh_token()
    ttl = timedelta(days=settings.refresh_token_ttl_days)
    row = RefreshToken(
        id=uuid.uuid4(),
        user_id=user.id,
        family_id=family_id or uuid.uuid4(),
        token_hash=hash_token(raw),
        created_at=utcnow(),
        expires_at=utcnow() + ttl,
        user_agent=(client.user_agent or "")[:512] or None,
        ip_address=client.ip_address,
    )
    session.add(row)
    return TokenPair(access, raw, expires_in, int(ttl.total_seconds())), row


async def register(
    session: AsyncSession, data: RegisterRequest, client: ClientInfo
) -> tuple[User, TokenPair]:
    email = normalize_email(data.email)
    exists = await session.scalar(select(User.id).where(User.email == email))
    if exists:
        raise ConflictError("An account with this email already exists", code="email_taken")
    user = User(
        id=uuid.uuid4(),
        email=email,
        display_name=data.display_name,
        locale=data.locale or get_settings().default_locale,
        weight_unit=data.weight_unit or "kg",
        timezone=data.timezone or "UTC",
        is_active=True,
        is_admin=False,
        created_at=utcnow(),
    )
    user.identities.append(
        AuthIdentity(
            id=uuid.uuid4(),
            provider=PASSWORD_PROVIDER,
            provider_subject=email,
            email=email,
            password_hash=hash_password(data.password),
            created_at=utcnow(),
            updated_at=utcnow(),
        )
    )
    await touch(session, user)
    session.add(user)
    await session.flush()
    tokens, _ = await issue_tokens(session, user, client)
    await session.flush()
    return user, tokens


async def authenticate(session: AsyncSession, email: str, password: str) -> User:
    identity = await session.scalar(
        select(AuthIdentity).where(
            AuthIdentity.provider == PASSWORD_PROVIDER,
            AuthIdentity.provider_subject == normalize_email(email),
        )
    )
    if identity is None or identity.password_hash is None:
        verify_password(password, _DUMMY_HASH)
        raise UnauthorizedError("Invalid email or password", code="invalid_credentials")
    if not verify_password(password, identity.password_hash):
        raise UnauthorizedError("Invalid email or password", code="invalid_credentials")
    user = await session.get(User, identity.user_id)
    if user is None or not user.is_active or user.deleted_at is not None:
        raise UnauthorizedError("Invalid email or password", code="invalid_credentials")
    if password_needs_rehash(identity.password_hash):
        identity.password_hash = hash_password(password)
    identity.last_used_at = utcnow()
    return user


async def login(
    session: AsyncSession, email: str, password: str, client: ClientInfo
) -> tuple[User, TokenPair]:
    user = await authenticate(session, email, password)
    tokens, _ = await issue_tokens(session, user, client)
    await session.flush()
    return user, tokens


async def _revoke_family(session: AsyncSession, family_id: uuid.UUID, reason: str) -> None:
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow(), revoked_reason=reason)
    )


async def refresh(
    session: AsyncSession, raw_token: str, client: ClientInfo
) -> tuple[User, TokenPair]:
    """Rotate a refresh token. Re-use of a rotated token revokes the whole family."""
    row = await session.scalar(
        select(RefreshToken)
        .where(RefreshToken.token_hash == hash_token(raw_token))
        .with_for_update()
    )
    if row is None:
        raise UnauthorizedError("Invalid refresh token", code="invalid_refresh_token")
    if row.revoked_at is not None:
        if row.revoked_reason == "rotated":
            await _revoke_family(session, row.family_id, "reuse_detected")
            await session.commit()
            raise UnauthorizedError(
                "Refresh token reuse detected; please sign in again", code="refresh_token_reused"
            )
        raise UnauthorizedError("Refresh token revoked", code="invalid_refresh_token")
    if row.expires_at <= utcnow():
        raise UnauthorizedError("Refresh token expired", code="refresh_token_expired")
    user = await session.get(User, row.user_id)
    if user is None or not user.is_active or user.deleted_at is not None:
        raise UnauthorizedError("User is not active", code="inactive_user")
    tokens, new_row = await issue_tokens(session, user, client, family_id=row.family_id)
    row.revoked_at = utcnow()
    row.revoked_reason = "rotated"
    row.replaced_by_id = new_row.id
    await session.flush()
    return user, tokens


async def logout(session: AsyncSession, raw_token: str) -> None:
    row = await session.scalar(
        select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw_token))
    )
    if row is not None:
        await _revoke_family(session, row.family_id, "logout")


async def revoke_all(session: AsyncSession, user_id: uuid.UUID, reason: str = "logout_all") -> None:
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=utcnow(), revoked_reason=reason)
    )


async def change_password(
    session: AsyncSession, user: User, current: str, new: str, client: ClientInfo
) -> TokenPair:
    identity = next((i for i in user.identities if i.provider == PASSWORD_PROVIDER), None)
    if identity is None or identity.password_hash is None:
        raise ConflictError("Account has no password sign-in", code="no_password_identity")
    if not verify_password(current, identity.password_hash):
        raise UnauthorizedError("Current password is incorrect", code="invalid_credentials")
    identity.password_hash = hash_password(new)
    identity.updated_at = utcnow()
    await revoke_all(session, user.id, "password_changed")
    tokens, _ = await issue_tokens(session, user, client)
    await session.flush()
    return tokens


def _ensure_active(user: User | None) -> User:
    if user is None or not user.is_active or user.deleted_at is not None:
        raise UnauthorizedError("User is not active", code="inactive_user")
    return user


async def oauth_sign_in(
    session: AsyncSession, claims: IdTokenClaims, data: OAuthSignInRequest, client: ClientInfo
) -> tuple[User, TokenPair, bool]:
    """Sign in with a verified Google/Apple identity; link or create the user.

    1. Known (provider, subject) -> that user.
    2. Otherwise, a provider-verified email matching an existing account links the identity to
       it. If that account's email was never verified, its password is dropped and sessions are
       revoked (protects against someone pre-registering a victim's email).
    3. Otherwise a new user is created.
    """
    identity = await session.scalar(
        select(AuthIdentity).where(
            AuthIdentity.provider == claims.provider,
            AuthIdentity.provider_subject == claims.subject,
        )
    )
    is_new = False
    if identity is not None:
        user = _ensure_active(await session.get(User, identity.user_id))
        if claims.email:
            identity.email = claims.email
    else:
        user = None
        if claims.email:
            existing = await session.scalar(select(User).where(User.email == claims.email))
            if existing is not None:
                _ensure_active(existing)
                if not claims.email_verified:
                    raise ConflictError(
                        "An account with this email already exists; sign in with your password",
                        code="email_taken",
                    )
                user = existing
                if user.email_verified_at is None:
                    for stale in [i for i in user.identities if i.provider == PASSWORD_PROVIDER]:
                        user.identities.remove(stale)
                    await revoke_all(session, user.id, "account_linked")
                    user.email_verified_at = utcnow()
                    await touch(session, user)
        if user is None:
            if not claims.email:
                raise AppError(
                    "The identity provider did not share an email address",
                    code="email_required",
                )
            user = User(
                id=uuid.uuid4(),
                email=claims.email,
                display_name=data.display_name or claims.name,
                locale=data.locale or get_settings().default_locale,
                weight_unit=data.weight_unit or "kg",
                timezone=data.timezone or "UTC",
                is_active=True,
                is_admin=False,
                email_verified_at=utcnow() if claims.email_verified else None,
                created_at=utcnow(),
            )
            await touch(session, user)
            session.add(user)
            is_new = True
        identity = AuthIdentity(
            id=uuid.uuid4(),
            provider=claims.provider,
            provider_subject=claims.subject,
            email=claims.email,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        user.identities.append(identity)
    identity.last_used_at = utcnow()
    await session.flush()
    tokens, _ = await issue_tokens(session, user, client)
    await session.flush()
    return user, tokens, is_new
