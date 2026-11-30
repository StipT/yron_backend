"""Google / Apple ID-token verification against each provider's JWKS."""

import asyncio
import hashlib
import hmac
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import httpx
import jwt

from app.core.config import Settings, get_settings
from app.core.errors import AppError, UnauthorizedError

JwksFetcher = Callable[[str], Awaitable[dict[str, Any]]]


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    jwks_url: str
    issuers: tuple[str, ...]
    audiences: tuple[str, ...]


@dataclass
class IdTokenClaims:
    provider: str
    subject: str
    email: str | None
    email_verified: bool
    name: str | None


async def http_fetch_jwks(url: str) -> dict[str, Any]:
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.get(url)
        response.raise_for_status()
        return response.json()


class JwksCache:
    def __init__(self, fetcher: JwksFetcher, ttl_seconds: int) -> None:
        self.fetcher = fetcher
        self.ttl = ttl_seconds
        self._sets: dict[str, tuple[float, jwt.PyJWKSet]] = {}
        self._lock = asyncio.Lock()

    async def _load(self, url: str) -> tuple[float, jwt.PyJWKSet]:
        entry = (time.monotonic(), jwt.PyJWKSet.from_dict(await self.fetcher(url)))
        self._sets[url] = entry
        return entry

    async def get_key(self, url: str, kid: str) -> jwt.PyJWK:
        async with self._lock:
            entry = self._sets.get(url)
            if entry is None or time.monotonic() - entry[0] >= self.ttl:
                entry = await self._load(url)
            key = next((k for k in entry[1].keys if k.key_id == kid), None)
            if key is None and time.monotonic() - entry[0] >= 60:
                # Providers rotate keys: refetch on an unknown kid, at most once a minute.
                entry = await self._load(url)
                key = next((k for k in entry[1].keys if k.key_id == kid), None)
        if key is None:
            raise _invalid("unknown signing key")
        return key


def _invalid(reason: str) -> UnauthorizedError:
    return UnauthorizedError(f"Invalid identity token: {reason}", code="invalid_id_token")


def _as_bool(value: Any) -> bool:
    return value is True or (isinstance(value, str) and value.lower() == "true")


class IdTokenVerifier:
    def __init__(
        self,
        providers: dict[str, ProviderConfig],
        fetcher: JwksFetcher = http_fetch_jwks,
        cache_seconds: int = 3600,
    ) -> None:
        self.providers = providers
        self.cache = JwksCache(fetcher, cache_seconds)

    @classmethod
    def from_settings(cls, settings: Settings, fetcher: JwksFetcher = http_fetch_jwks):
        providers = {
            "google": ProviderConfig(
                "google",
                settings.google_jwks_url,
                ("https://accounts.google.com", "accounts.google.com"),
                tuple(settings.google_client_ids),
            ),
            "apple": ProviderConfig(
                "apple",
                settings.apple_jwks_url,
                ("https://appleid.apple.com",),
                tuple(settings.apple_client_ids),
            ),
        }
        return cls(providers, fetcher, settings.jwks_cache_seconds)

    async def verify(self, provider: str, token: str, nonce: str | None = None) -> IdTokenClaims:
        config = self.providers.get(provider)
        if config is None or not config.audiences:
            raise AppError(
                f"Sign-in with '{provider}' is not configured",
                code="provider_not_configured",
                status_code=503,
            )
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise _invalid("malformed") from exc
        if header.get("alg") != "RS256" or not header.get("kid"):
            raise _invalid("unsupported algorithm")
        key = await self.cache.get_key(config.jwks_url, header["kid"])
        try:
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["RS256"],
                audience=list(config.audiences),
                issuer=list(config.issuers),
                leeway=60,
                options={"require": ["iss", "aud", "sub", "exp", "iat"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise UnauthorizedError("Identity token expired", code="id_token_expired") from exc
        except jwt.PyJWTError as exc:
            raise _invalid(str(exc)) from exc

        if nonce is not None:
            token_nonce = str(claims.get("nonce") or "")
            hashed = hashlib.sha256(nonce.encode()).hexdigest()
            if not (
                hmac.compare_digest(token_nonce, nonce) or hmac.compare_digest(token_nonce, hashed)
            ):
                raise _invalid("nonce mismatch")

        email = claims.get("email")
        return IdTokenClaims(
            provider=provider,
            subject=str(claims["sub"]),
            email=email.strip().lower() if isinstance(email, str) and email else None,
            email_verified=_as_bool(claims.get("email_verified")),
            name=claims.get("name") if isinstance(claims.get("name"), str) else None,
        )


@lru_cache
def get_id_token_verifier() -> IdTokenVerifier:
    return IdTokenVerifier.from_settings(get_settings())
