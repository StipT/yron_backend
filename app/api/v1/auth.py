from fastapi import APIRouter, Request, status

from app.api.deps import DB, CurrentUser, StorageDep
from app.core.errors import AppError
from app.schemas.common import (
    ChangePasswordRequest,
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
    TokenResponse,
)
from app.services import auth as auth_service
from app.services.users import user_out

router = APIRouter(prefix="/auth", tags=["auth"])


def _client(request: Request) -> auth_service.ClientInfo:
    return auth_service.ClientInfo(
        user_agent=request.headers.get("user-agent"),
        ip_address=request.client.host if request.client else None,
    )


def _token_response(user, tokens: auth_service.TokenPair, storage) -> TokenResponse:
    return TokenResponse(
        access_token=tokens.access_token,
        refresh_token=tokens.refresh_token,
        expires_in=tokens.expires_in,
        refresh_expires_in=tokens.refresh_expires_in,
        user=user_out(user, storage),
    )


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterRequest, request: Request, db: DB, storage: StorageDep):
    user, tokens = await auth_service.register(db, body, _client(request))
    await db.commit()
    return _token_response(user, tokens, storage)


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, request: Request, db: DB, storage: StorageDep):
    user, tokens = await auth_service.login(db, body.email, body.password, _client(request))
    await db.commit()
    return _token_response(user, tokens, storage)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(body: RefreshRequest, request: Request, db: DB, storage: StorageDep):
    """Rotate the refresh token. Each refresh token can be used exactly once."""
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


@router.post("/oauth/{provider}", status_code=status.HTTP_501_NOT_IMPLEMENTED)
async def oauth_sign_in(provider: str):
    """Placeholder for Google / Apple sign-in (identity-token exchange)."""
    raise AppError(
        f"Sign-in with '{provider}' is not available yet",
        code="not_implemented",
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
    )
