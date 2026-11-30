from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Request, status

from app.api.deps import DB, CurrentUser, StorageDep
from app.core.config import get_settings
from app.core.rate_limit import RateLimiter, get_rate_limiter, hashed
from app.schemas.common import (
    ChangePasswordRequest,
    EmailRequest,
    LoginRequest,
    MessageResponse,
    OAuthProvider,
    OAuthSignInRequest,
    PasswordResetConfirmRequest,
    RefreshRequest,
    RegisterRequest,
    TokenConfirmRequest,
    TokenResponse,
    UserOut,
)
from app.services import account as account_service
from app.services import auth as auth_service
from app.services.email import EmailSender, deliver, get_email_sender
from app.services.oauth import IdTokenVerifier, get_id_token_verifier
from app.services.users import user_out

router = APIRouter(prefix="/auth", tags=["auth"])

Limiter = Annotated[RateLimiter, Depends(get_rate_limiter)]
Mailer = Annotated[EmailSender, Depends(get_email_sender)]
Verifier = Annotated[IdTokenVerifier, Depends(get_id_token_verifier)]

_RESET_SENT = "If an account exists for this email, we've sent a link to reset the password."
_VERIFY_SENT = "If an unverified account exists for this email, we've sent a new confirmation link."


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _client(request: Request) -> auth_service.ClientInfo:
    return auth_service.ClientInfo(
        user_agent=request.headers.get("user-agent"), ip_address=_ip(request)
    )


def _token_response(
    user, tokens: auth_service.TokenPair, storage, is_new_user: bool = False
) -> TokenResponse:
    return TokenResponse(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        expires_in=tokens.expires_in,
        refresh_expires_in=tokens.refresh_expires_in,
        user=user_out(user, storage),
        is_new_user=is_new_user,
    )


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(
    body: RegisterRequest,
    request: Request,
    background: BackgroundTasks,
    db: DB,
    storage: StorageDep,
    limiter: Limiter,
    mailer: Mailer,
):
    """Create an account and send an email-verification link (the account is usable
    immediately; `user.email_verified` is false until the link is opened)."""
    await limiter.hit("register", get_settings().rate_limit_register, _ip(request))
    user, tokens = await auth_service.register(db, body, _client(request))
    message = await account_service.verification_email(db, user)
    await db.commit()
    background.add_task(deliver, mailer, message)
    return _token_response(user, tokens, storage, is_new_user=True)


@router.post("/login", response_model=TokenResponse)
async def login(
    body: LoginRequest, request: Request, db: DB, storage: StorageDep, limiter: Limiter
):
    settings = get_settings()
    await limiter.hit("login-ip", settings.rate_limit_login_ip, _ip(request))
    await limiter.hit("login", settings.rate_limit_login, _ip(request), hashed(body.email))
    user, tokens = await auth_service.login(db, body.email, body.password, _client(request))
    await db.commit()
    return _token_response(user, tokens, storage)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    body: RefreshRequest, request: Request, db: DB, storage: StorageDep, limiter: Limiter
):
    """Rotate the refresh token. Each refresh token can be used exactly once."""
    await limiter.hit("refresh", get_settings().rate_limit_refresh, _ip(request))
    user, tokens = await auth_service.refresh(db, body.refresh_token, _client(request))
    await db.commit()
    return _token_response(user, tokens, storage)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(body: RefreshRequest, db: DB):
    """Revoke the given refresh token (and its rotation family)."""
    await auth_service.logout(db, body.refresh_token)
    await db.commit()


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
async def logout_all(user: CurrentUser, db: DB):
    await auth_service.revoke_all(db, user.id)
    await db.commit()


@router.post("/change-password", response_model=TokenResponse)
async def change_password(
    body: ChangePasswordRequest, request: Request, user: CurrentUser, db: DB, storage: StorageDep
):
    """Change the password, revoke all other sessions and return fresh tokens."""
    tokens = await auth_service.change_password(
        db, user, body.current_password, body.new_password, _client(request)
    )
    await db.commit()
    return _token_response(user, tokens, storage)


@router.post(
    "/password-reset/request",
    response_model=MessageResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def request_password_reset(
    body: EmailRequest,
    request: Request,
    background: BackgroundTasks,
    db: DB,
    limiter: Limiter,
    mailer: Mailer,
):
    """Email a single-use reset link. Always answers 202 with the same message, whether or not
    the account exists."""
    settings = get_settings()
    await limiter.hit("email-ip", settings.rate_limit_email_ip, _ip(request))
    await limiter.hit("reset", settings.rate_limit_email, hashed(body.email))
    message = await account_service.request_password_reset(db, body.email)
    await db.commit()
    if message is not None:
        background.add_task(deliver, mailer, message)
    return MessageResponse(message=_RESET_SENT)


@router.post("/password-reset/confirm", status_code=status.HTTP_204_NO_CONTENT)
async def confirm_password_reset(
    body: PasswordResetConfirmRequest, request: Request, db: DB, limiter: Limiter
):
    """Set a new password with the emailed token. Signs out all sessions and marks the email
    as verified. Invalid, used or expired tokens -> 400 `invalid_or_expired_token`."""
    await limiter.hit("token-ip", get_settings().rate_limit_login_ip, _ip(request))
    await account_service.confirm_password_reset(db, body.token, body.new_password)
    await db.commit()


@router.post(
    "/verify-email/request",
    response_model=MessageResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def request_email_verification(
    body: EmailRequest,
    request: Request,
    background: BackgroundTasks,
    db: DB,
    limiter: Limiter,
    mailer: Mailer,
):
    """(Re)send the email-confirmation link. Generic 202 response for any email."""
    settings = get_settings()
    await limiter.hit("email-ip", settings.rate_limit_email_ip, _ip(request))
    await limiter.hit("verify", settings.rate_limit_email, hashed(body.email))
    message = await account_service.request_email_verification(db, body.email)
    await db.commit()
    if message is not None:
        background.add_task(deliver, mailer, message)
    return MessageResponse(message=_VERIFY_SENT)


@router.post("/verify-email/confirm", response_model=UserOut)
async def confirm_email_verification(
    body: TokenConfirmRequest, request: Request, db: DB, storage: StorageDep, limiter: Limiter
):
    """Confirm the email with the emailed token; returns the updated profile."""
    await limiter.hit("token-ip", get_settings().rate_limit_login_ip, _ip(request))
    user = await account_service.confirm_email_verification(db, body.token)
    await db.commit()
    return user_out(user, storage)


@router.post("/oauth/{provider}", response_model=TokenResponse)
async def oauth_sign_in(
    provider: OAuthProvider,
    body: OAuthSignInRequest,
    request: Request,
    db: DB,
    storage: StorageDep,
    limiter: Limiter,
    verifier: Verifier,
):
    """Exchange a Google or Apple ID token (from the native SDK) for Yron tokens.

    The token's signature is checked against the provider's JWKS and its audience against the
    configured client IDs. `is_new_user` tells the app whether to show onboarding."""
    await limiter.hit("oauth", get_settings().rate_limit_oauth, _ip(request))
    claims = await verifier.verify(provider, body.id_token, body.nonce)
    user, tokens, is_new = await auth_service.oauth_sign_in(db, claims, body, _client(request))
    await db.commit()
    return _token_response(user, tokens, storage, is_new_user=is_new)
