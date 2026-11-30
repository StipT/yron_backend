async def test_update_profile_bumps_version(client, auth):
    before = (await client.get("/api/v1/me", headers=auth)).json()
    resp = await client.patch(
        "/api/v1/me",
        headers=auth,
        json={"display_name": "Ivan", "weight_unit": "lb", "body_weight": 82.5, "locale": "hr"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["display_name"] == "Ivan"
    assert body["weight_unit"] == "lb"
    assert body["body_weight"] == 82.5
    assert body["version"] > before["version"]


async def test_invalid_timezone_rejected(client, auth):
    resp = await client.patch("/api/v1/me", headers=auth, json={"timezone": "Mars/Base"})
    assert resp.status_code == 422


async def test_avatar_upload_flow(client, auth, storage):
    resp = await client.post(
        "/api/v1/me/avatar/upload-url", headers=auth, json={"content_type": "image/png"}
    )
    assert resp.status_code == 200
    upload = resp.json()
    assert upload["method"] == "PUT"
    assert upload["object_key"].endswith(".png")

    # Confirming before the upload happened fails.
    resp = await client.post(
        "/api/v1/me/avatar", headers=auth, json={"object_key": upload["object_key"]}
    )
    assert resp.status_code == 404

    storage.put(upload["object_key"])
    resp = await client.post(
        "/api/v1/me/avatar", headers=auth, json={"object_key": upload["object_key"]}
    )
    assert resp.status_code == 200
    assert resp.json()["avatar_url"] == f"https://cdn.test/{upload['object_key']}"

    resp = await client.delete("/api/v1/me/avatar", headers=auth)
    assert resp.json()["avatar_url"] is None
    assert upload["object_key"] in storage.deleted


async def test_avatar_key_must_belong_to_user(client, auth, storage):
    storage.put("avatars/someone-else/x.png")
    resp = await client.post(
        "/api/v1/me/avatar", headers=auth, json={"object_key": "avatars/someone-else/x.png"}
    )
    assert resp.status_code == 422
