from tests.conftest import bearer, register


async def test_register_login_and_me(client):
    tokens = await register(client, display_name="Stipe", weight_unit="lb")
    assert tokens["token_type"] == "bearer"
    assert tokens["user"]["email"] == "lifter@example.com"
    assert tokens["user"]["weight_unit"] == "lb"

    resp = await client.post(
        "/api/v1/auth/login", json={"email": "LIFTER@example.com", "password": "Sup3rSecret!"}
    )
    assert resp.status_code == 200
    me = await client.get("/api/v1/me", headers=bearer(resp.json()))
    assert me.status_code == 200
    assert me.json()["display_name"] == "Stipe"


async def test_register_duplicate_email(client):
    await register(client)
    resp = await client.post(
        "/api/v1/auth/register", json={"email": "Lifter@Example.com", "password": "another-pass"}
    )
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "email_taken"


async def test_register_validation_error_format(client):
    resp = await client.post("/api/v1/auth/register", json={"email": "nope", "password": "x"})
    assert resp.status_code == 422
    body = resp.json()["error"]
    assert body["code"] == "validation_error"
    assert {tuple(d["loc"])[-1] for d in body["details"]} >= {"email", "password"}


async def test_login_wrong_password(client):
    await register(client)
    resp = await client.post(
        "/api/v1/auth/login", json={"email": "lifter@example.com", "password": "wrong-password"}
    )
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_credentials"
    assert resp.headers["www-authenticate"] == "Bearer"


async def test_requires_auth(client):
    assert (await client.get("/api/v1/me")).status_code == 401
    resp = await client.get("/api/v1/me", headers={"Authorization": "Bearer garbage"})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "invalid_token"


async def test_refresh_rotation_and_reuse_detection(client):
    tokens = await register(client)
    first = tokens["refresh_token"]

    resp = await client.post("/api/v1/auth/refresh", json={"refresh_token": first})
    assert resp.status_code == 200
    second = resp.json()["refresh_token"]
    assert second != first

    # Replaying the rotated token revokes the whole family...
    resp = await client.post("/api/v1/auth/refresh", json={"refresh_token": first})
    assert resp.status_code == 401
    assert resp.json()["error"]["code"] == "refresh_token_reused"
    # ...including the legitimately rotated one.
    resp = await client.post("/api/v1/auth/refresh", json={"refresh_token": second})
    assert resp.status_code == 401


async def test_logout_revokes_refresh_token(client):
    tokens = await register(client)
    resp = await client.post("/api/v1/auth/logout", json={"refresh_token": tokens["refresh_token"]})
    assert resp.status_code == 204
    resp = await client.post(
        "/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}
    )
    assert resp.status_code == 401


async def test_change_password_revokes_other_sessions(client):
    tokens = await register(client)
    resp = await client.post(
        "/api/v1/auth/change-password",
        headers=bearer(tokens),
        json={"current_password": "Sup3rSecret!", "new_password": "EvenB3tterSecret"},
    )
    assert resp.status_code == 200
    old = await client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert old.status_code == 401
    login = await client.post(
        "/api/v1/auth/login", json={"email": "lifter@example.com", "password": "EvenB3tterSecret"}
    )
    assert login.status_code == 200


async def test_oauth_placeholder(client):
    resp = await client.post("/api/v1/auth/oauth/google")
    assert resp.status_code == 501
    assert resp.json()["error"]["code"] == "not_implemented"


async def test_delete_account(client):
    tokens = await register(client)
    assert (await client.delete("/api/v1/me", headers=bearer(tokens))).status_code == 204
    assert (await client.get("/api/v1/me", headers=bearer(tokens))).status_code == 401
    # Email can be reused afterwards.
    await register(client)
