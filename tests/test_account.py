from datetime import timedelta

from sqlalchemy import update

from app.core.security import utcnow
from app.db.session import SessionLocal
from app.models import UserToken
from tests.conftest import bearer, register

LOGIN = "/api/v1/auth/login"
RESET_REQUEST = "/api/v1/auth/password-reset/request"
RESET_CONFIRM = "/api/v1/auth/password-reset/confirm"
VERIFY_REQUEST = "/api/v1/auth/verify-email/request"
VERIFY_CONFIRM = "/api/v1/auth/verify-email/confirm"


async def test_register_sends_localized_verification_email(client, outbox):
    tokens = await register(client, locale="de", display_name="Ana")
    assert tokens["is_new_user"] is True
    assert tokens["user"]["email_verified"] is False
    assert len(outbox) == 1
    assert outbox[0].to == "lifter@example.com"
    assert "Bestätige" in outbox[0].subject
    assert "yron-dev://auth/verify-email?token=" in outbox[0].text

    resp = await client.post(VERIFY_CONFIRM, json={"token": outbox.token()})
    assert resp.status_code == 200, resp.text
    assert resp.json()["email_verified"] is True

    # Single use.
    again = await client.post(VERIFY_CONFIRM, json={"token": outbox.token()})
    assert again.status_code == 400
    assert again.json()["error"]["code"] == "invalid_or_expired_token"


async def test_verify_resend_is_generic_and_supersedes_old_links(client, outbox):
    await register(client)
    first = outbox.token()
    unknown = await client.post(VERIFY_REQUEST, json={"email": "nobody@example.com"})
    known = await client.post(VERIFY_REQUEST, json={"email": "Lifter@Example.com"})
    assert unknown.status_code == known.status_code == 202
    assert unknown.json() == known.json()
    assert len(outbox) == 2
    old = await client.post(VERIFY_CONFIRM, json={"token": first})
    assert old.status_code == 400
    assert (await client.post(VERIFY_CONFIRM, json={"token": outbox.token()})).status_code == 200
    # Already verified: no further mails.
    await client.post(VERIFY_REQUEST, json={"email": "lifter@example.com"})
    assert len(outbox) == 2


async def test_password_reset_flow(client, outbox):
    tokens = await register(client)
    outbox.clear()
    unknown = await client.post(RESET_REQUEST, json={"email": "nobody@example.com"})
    known = await client.post(RESET_REQUEST, json={"email": "lifter@example.com"})
    assert unknown.status_code == known.status_code == 202
    assert unknown.json() == known.json()
    assert len(outbox) == 1 and "reset-password?token=" in outbox[0].text

    resp = await client.post(
        RESET_CONFIRM, json={"token": outbox.token(), "new_password": "Br4ndNewPass"}
    )
    assert resp.status_code == 204, resp.text

    # Old password and old sessions are gone; email counts as verified.
    old = await client.post(LOGIN, json={"email": "lifter@example.com", "password": "Sup3rSecret!"})
    assert old.status_code == 401
    refresh = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert refresh.status_code == 401
    new = await client.post(LOGIN, json={"email": "lifter@example.com", "password": "Br4ndNewPass"})
    assert new.status_code == 200
    assert new.json()["user"]["email_verified"] is True

    reuse = await client.post(
        RESET_CONFIRM, json={"token": outbox.token(), "new_password": "Another1Pass"}
    )
    assert reuse.status_code == 400


async def test_expired_reset_token(client, outbox):
    await register(client)
    await client.post(RESET_REQUEST, json={"email": "lifter@example.com"})
    async with SessionLocal() as session:
        await session.execute(update(UserToken).values(expires_at=utcnow() - timedelta(seconds=1)))
        await session.commit()
    resp = await client.post(
        RESET_CONFIRM, json={"token": outbox.token(), "new_password": "Br4ndNewPass"}
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_or_expired_token"


async def test_reset_token_cannot_verify_email(client, outbox):
    await register(client)
    await client.post(RESET_REQUEST, json={"email": "lifter@example.com"})
    resp = await client.post(VERIFY_CONFIRM, json={"token": outbox.token()})
    assert resp.status_code == 400


async def test_login_rate_limit(client):
    await register(client)
    body = {"email": "lifter@example.com", "password": "wrong-password"}
    statuses = [(await client.post(LOGIN, json=body)).status_code for _ in range(11)]
    assert statuses[:10] == [401] * 10
    assert statuses[10] == 429
    blocked = await client.post(LOGIN, json={**body, "password": "Sup3rSecret!"})
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "rate_limited"
    assert int(blocked.headers["Retry-After"]) > 0
    # Other accounts from the same client are limited separately (until the per-IP cap).
    other = await client.post(LOGIN, json={"email": "other@example.com", "password": "x"})
    assert other.status_code == 401


async def test_reset_request_rate_limit_per_email(client, outbox):
    await register(client)
    statuses = [
        (await client.post(RESET_REQUEST, json={"email": "lifter@example.com"})).status_code
        for _ in range(6)
    ]
    assert statuses == [202] * 5 + [429]


async def test_database_rate_limit_backend(client):
    from app.core.errors import RateLimitedError
    from app.core.rate_limit import DatabaseBackend, RateLimiter

    limiter = RateLimiter(DatabaseBackend())
    await limiter.hit("test", "2/minute", "1.2.3.4")
    await limiter.hit("test", "2/minute", "1.2.3.4")
    try:
        await limiter.hit("test", "2/minute", "1.2.3.4")
    except RateLimitedError as exc:
        assert exc.status_code == 429
    else:
        raise AssertionError("expected rate limit")
    await limiter.hit("test", "2/minute", "5.6.7.8")


async def test_profile_reports_verification(client, outbox):
    tokens = await register(client)
    await client.post(VERIFY_CONFIRM, json={"token": outbox.token()})
    me = (await client.get("/api/v1/me", headers=bearer(tokens))).json()
    assert me["email_verified"] is True
