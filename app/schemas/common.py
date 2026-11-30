import uuid
from datetime import date, datetime
from typing import Annotated, Literal
from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

LocaleCode = Literal["en", "de", "hr"]
WeightUnit = Literal["kg", "lb"]

_TIMEZONES: set[str] | None = None


def validate_timezone(value: str) -> str:
    global _TIMEZONES
    if _TIMEZONES is None:
        _TIMEZONES = available_timezones() | {"UTC"}
    if value not in _TIMEZONES:
        raise ValueError("Unknown IANA timezone")
    return value


class Schema(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class Page[T](Schema):
    items: list[T]
    total: int
    limit: int
    offset: int


Password = Annotated[str, Field(min_length=8, max_length=128)]


# ---------------------------------------------------------------- users / auth


class UserOut(Schema):
    id: uuid.UUID
    email: str
    display_name: str | None
    avatar_url: str | None = None
    locale: str
    weight_unit: str
    timezone: str
    height_cm: float | None
    body_weight: float | None
    date_of_birth: date | None
    weekly_workout_goal: int | None
    is_admin: bool
    email_verified: bool
    version: int
    created_at: datetime
    updated_at: datetime


class UserUpdate(Schema):
    display_name: str | None = Field(default=None, max_length=100)
    locale: LocaleCode | None = None
    weight_unit: WeightUnit | None = None
    timezone: str | None = None
    height_cm: float | None = Field(default=None, ge=50, le=300)
    body_weight: float | None = Field(default=None, ge=20, le=700)
    date_of_birth: date | None = None
    weekly_workout_goal: int | None = Field(default=None, ge=1, le=14)
    client_updated_at: datetime | None = None

    @field_validator("timezone")
    @classmethod
    def _tz(cls, value: str | None) -> str | None:
        return validate_timezone(value) if value is not None else value


class RegisterRequest(Schema):
    email: EmailStr
    password: Password
    display_name: str | None = Field(default=None, max_length=100)
    locale: LocaleCode | None = None
    weight_unit: WeightUnit | None = None
    timezone: str | None = None

    @field_validator("timezone")
    @classmethod
    def _tz(cls, value: str | None) -> str | None:
        return validate_timezone(value) if value is not None else value


class LoginRequest(Schema):
    email: EmailStr
    password: str = Field(max_length=128)


class RefreshRequest(Schema):
    refresh_token: str = Field(min_length=10, max_length=256)


class ChangePasswordRequest(Schema):
    current_password: str = Field(max_length=128)
    new_password: Password


class TokenResponse(Schema):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int
    refresh_expires_in: int
    user: UserOut
    is_new_user: bool = Field(
        default=False, description="True when this call created the account (register/OAuth)"
    )


class EmailRequest(Schema):
    email: EmailStr


class PasswordResetConfirmRequest(Schema):
    token: str = Field(min_length=10, max_length=256)
    new_password: Password


class TokenConfirmRequest(Schema):
    token: str = Field(min_length=10, max_length=256)


class MessageResponse(Schema):
    message: str


OAuthProvider = Literal["google", "apple"]


class OAuthSignInRequest(Schema):
    id_token: str = Field(min_length=20, max_length=8192)
    nonce: str | None = Field(
        default=None,
        max_length=256,
        description="Raw nonce used when requesting the ID token; the token's nonce claim must "
        "equal it or its SHA-256 hex digest (Apple).",
    )
    # Apple only shares the user's name with the app on the first sign-in.
    display_name: str | None = Field(default=None, max_length=100)
    locale: LocaleCode | None = None
    weight_unit: WeightUnit | None = None
    timezone: str | None = None

    @field_validator("timezone")
    @classmethod
    def _tz(cls, value: str | None) -> str | None:
        return validate_timezone(value) if value is not None else value


# ---------------------------------------------------------------- media

ImageContentType = Literal["image/jpeg", "image/png", "image/webp", "image/gif"]


class UploadUrlRequest(Schema):
    content_type: ImageContentType
    size_bytes: int | None = Field(default=None, gt=0)


class UploadUrlResponse(Schema):
    object_key: str
    upload_url: str
    method: Literal["PUT"] = "PUT"
    headers: dict[str, str]
    expires_in: int


class AvatarConfirmRequest(Schema):
    object_key: str = Field(max_length=512)
