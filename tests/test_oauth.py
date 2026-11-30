import hashlib
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.main import app
from app.services.oauth import IdTokenVerifier, ProviderConfig, get_id_token_verifier
from tests.conftest import bearer, register

GOOGLE_AUD = "test-google-client.apps.googleusercontent.com"
APPLE_AUD = "com.invoketech.yron.yron.dev"
KID = "test-key-1"

_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwks() -> dict:
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(_key.public_key()))
    return {"keys": [{**jwk, "kid": KID, "alg": "RS256", "use": "sig"}]}


def id_token(
    provider: str = "google",
    sub: str = "g-123",
    email: str | None = "lifter@example.com",
    email_verified=True,
    key=None,
    **claims,
) -> str:
    now = int(time.time())
    payload = {
        "iss": "https://accounts.google.com"
        if provider == "google"
        else "https://appleid.apple.com",
        "aud": GOOGLE_AUD if provider == "google" else APPLE_AUD,
        "sub": sub,
        "iat": now,
        "exp": now + 600,
        "email_verified": email_verified,
        **claims,
    }
    if email is not None:
        payload["email"] = email
    return jwt.encode(payload, key or _key, algorithm="RS256", headers={"kid": KID})


@pytest.fixture(autouse=True)
def verifier():
    fetches: list[str] = []

    async def fetch(url: str) -> dict:
        fetches.append(url)
        return _jwks()

    instance = IdTokenVerifier(
        {
            "google": ProviderConfig(
                "google",
                "https://google.test/certs",
                ("https://accounts.google.com", "accounts.google.com"),
                (GOOGLE_AUD,),
            ),
            "apple": ProviderConfig(
                "apple", "https://apple.test/keys", ("https://appleid.apple.com",), (APPLE_AUD,)
            ),
        },
        fetch,
    )
    instance.fetches = fetches  # type: ignore[attr-defined]
    app.dependency_overrides[get_id_token_verifier] = lambda: instance
    yield instance
    app.dependency_overrides.pop(get_id_token_verifier, None)


async def sign_in(client, provider="google", **body):
    return await client.post(f"/api/v1/auth/oauth/{provider}", json=body)


async def test_google_sign_up_then_sign_in(client, verifier):
    resp = await sign_in(client, id_token=id_token(name="Ana Lift"), timezone="Europe/Zagreb")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["is_new_user"] is True
    assert body["user"]["email"] == "lifter@example.com"
    assert body["user"]["email_verified"] is True
    assert body["user"]["display_name"] == "Ana Lift"
    assert body["user"]["timezone"] == "Europe/Zagreb"

    again = await sign_in(client, id_token=id_token(email=None))
    assert again.status_code == 200
    assert again.json()["is_new_user"] is False
    assert again.json()["user"]["id"] == body["user"]["id"]
    me = await client.get("/api/v1/me", headers=bearer(again.json()))
    assert me.status_code == 200
    assert len(verifier.fetches) == 1  # JWKS cached


async def test_apple_with_hashed_nonce_and_first_time_name(client):
    nonce = "raw-nonce-123"
    token = id_token(
        "apple",
        sub="001234.abcd",
        email="relay@privaterelay.appleid.com",
        email_verified="true",
        nonce=hashlib.sha256(nonce.encode()).hexdigest(),
    )
    resp = await sign_in(client, "apple", id_token=token, nonce=nonce, display_name="Ivo")
    assert resp.status_code == 200, resp.text
    assert resp.json()["user"]["display_name"] == "Ivo"

    wrong = await sign_in(client, "apple", id_token=token, nonce="other")
    assert wrong.status_code == 401
    assert wrong.json()["error"]["code"] == "invalid_id_token"


@pytest.mark.parametrize(
    "token_kwargs",
    [
        {"aud": "someone-else"},
        {"iss": "https://evil.example.com"},
        {"key": _other_key},
    ],
)
async def test_rejects_invalid_tokens(client, token_kwargs):
    resp = await sign_in(client, id_token=id_token(**token_kwargs))
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_id_token"


async def test_rejects_expired_token(client):
    past = int(time.time()) - 3600
    resp = await sign_in(client, id_token=id_token(iat=past - 600, exp=past))
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "id_token_expired"


async def test_links_to_verified_password_account(client, outbox):
    tokens = await register(client)
    await client.post("/api/v1/auth/verify-email/confirm", json={"token": outbox.token()})
    resp = await sign_in(client, id_token=id_token())
    assert resp.status_code == 200
    assert resp.json()["is_new_user"] is False
    assert resp.json()["user"]["id"] == tokens["user"]["id"]
    # Password sign-in still works for a verified account.
    login = await client.post(
        "/api/v1/auth/login", json={"email": "lifter@example.com", "password": "Sup3rSecret!"}
    )
    assert login.status_code == 200


async def test_linking_unverified_account_drops_squatter_password(client):
    squatter = await register(client)
    resp = await sign_in(client, id_token=id_token())
    assert resp.status_code == 200
    assert resp.json()["user"]["id"] == squatter["user"]["id"]
    assert resp.json()["user"]["email_verified"] is True
    login = await client.post(
        "/api/v1/auth/login", json={"email": "lifter@example.com", "password": "Sup3rSecret!"}
    )
    assert login.status_code == 401
    refresh = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": squatter["refresh_token"]}
    )
    assert refresh.status_code == 401


async def test_unverified_provider_email_does_not_link(client):
    await register(client)
    resp = await sign_in(client, id_token=id_token(email_verified=False))
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "email_taken"


async def test_missing_email_for_new_account(client):
    resp = await sign_in(client, "apple", id_token=id_token("apple", email=None))
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "email_required"


async def test_unknown_or_unconfigured_provider(client, verifier):
    assert (await sign_in(client, "facebook", id_token="x" * 30)).status_code == 422
    verifier.providers["google"] = ProviderConfig("google", "u", ("i",), ())
    resp = await sign_in(client, id_token=id_token())
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "provider_not_configured"
