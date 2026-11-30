from tests.conftest import bearer, register

CUSTOM = {
    "name": "Landmine Press",
    "description": "Angled pressing with a landmine.",
    "steps": ["Set up the bar", "Press up and forward"],
    "primary_muscle": "shoulders",
    "secondary_muscles": ["chest", "triceps"],
    "equipment": "barbell",
}


async def test_list_and_localization(client, auth):
    resp = await client.get("/api/v1/exercises", headers=auth)
    assert resp.status_code == 200
    page = resp.json()
    assert page["total"] == 8
    names = [e["name"] for e in page["items"]]
    assert names == sorted(names)

    en = (await client.get("/api/v1/exercises/bench-press", headers=auth)).json()
    de = (
        await client.get(
            "/api/v1/exercises/bench-press", headers={**auth, "Accept-Language": "de-DE,de;q=0.9"}
        )
    ).json()
    hr = (await client.get("/api/v1/exercises/bench-press?locale=hr", headers=auth)).json()
    assert en["locale"] == "en" and de["locale"] == "de" and hr["locale"] == "hr"
    assert len({en["name"], de["name"], hr["name"]}) >= 2
    assert en["steps"] and en["description"]

    # Unsupported locale falls back to English.
    fr = (
        await client.get("/api/v1/exercises/bench-press", headers={**auth, "Accept-Language": "fr"})
    ).json()
    assert fr["locale"] == "en"


async def test_filters_and_search(client, auth):
    resp = await client.get("/api/v1/exercises?muscle=chest", headers=auth)
    slugs = {e["slug"] for e in resp.json()["items"]}
    assert "bench-press" in slugs and "squat" not in slugs

    resp = await client.get("/api/v1/exercises?q=bench", headers=auth)
    assert [e["slug"] for e in resp.json()["items"]] == ["bench-press"]

    resp = await client.get("/api/v1/exercises?limit=3&offset=3", headers=auth)
    assert len(resp.json()["items"]) == 3


async def test_taxonomy_localized(client, auth):
    resp = await client.get("/api/v1/exercises/taxonomy?locale=de", headers=auth)
    body = resp.json()
    assert body["locale"] == "de"
    assert "chest" in body["muscles"] and body["muscles"]["chest"] != "chest"


async def test_custom_exercise_crud_and_privacy(client, auth):
    resp = await client.post("/api/v1/exercises", headers=auth, json=CUSTOM)
    assert resp.status_code == 201
    ex = resp.json()
    assert ex["is_custom"] is True and ex["slug"] is None

    listed = (await client.get("/api/v1/exercises?scope=custom", headers=auth)).json()
    assert [e["id"] for e in listed["items"]] == [ex["id"]]

    other = bearer(await register(client, email="other@example.com"))
    assert (await client.get(f"/api/v1/exercises/{ex['id']}", headers=other)).status_code == 404
    resp = await client.put(f"/api/v1/exercises/{ex['id']}", headers=other, json=CUSTOM)
    assert resp.status_code == 409

    resp = await client.put(
        f"/api/v1/exercises/{ex['id']}", headers=auth, json={**CUSTOM, "name": "Landmine Press 2"}
    )
    assert resp.json()["name"] == "Landmine Press 2"
    assert resp.json()["version"] > ex["version"]

    assert (await client.delete(f"/api/v1/exercises/{ex['id']}", headers=auth)).status_code == 204
    assert (await client.get(f"/api/v1/exercises/{ex['id']}", headers=auth)).status_code == 404


async def test_users_cannot_edit_global_exercises(client, auth):
    bench = (await client.get("/api/v1/exercises/bench-press", headers=auth)).json()
    resp = await client.put(f"/api/v1/exercises/{bench['id']}", headers=auth, json=CUSTOM)
    assert resp.status_code == 403


async def test_admin_crud(client, auth, admin_auth):
    payload = {
        "slug": "cable-lateral-raise",
        "primary_muscle": "shoulders",
        "equipment": "cable",
        "translations": {
            "en": {"name": "Cable Lateral Raise", "steps": ["Raise"]},
            "de": {"name": "Seitheben am Kabel"},
        },
    }
    assert (
        await client.post("/api/v1/admin/exercises", headers=auth, json=payload)
    ).status_code == 403
    resp = await client.post("/api/v1/admin/exercises", headers=admin_auth, json=payload)
    assert resp.status_code == 201
    created = resp.json()
    assert set(created["translations"]) == {"en", "de"}

    hr = (await client.get("/api/v1/exercises/cable-lateral-raise?locale=hr", headers=auth)).json()
    assert hr["locale"] == "en"  # no Croatian text -> English fallback

    payload["translations"].pop("de")
    resp = await client.put(
        f"/api/v1/admin/exercises/{created['id']}", headers=admin_auth, json=payload
    )
    assert set(resp.json()["translations"]) == {"en"}

    missing_en = {**payload, "translations": {"de": {"name": "x"}}}
    resp = await client.post("/api/v1/admin/exercises", headers=admin_auth, json=missing_en)
    assert resp.status_code == 422

    resp = await client.delete(f"/api/v1/admin/exercises/{created['id']}", headers=admin_auth)
    assert resp.status_code == 204
    resp = await client.get("/api/v1/exercises/cable-lateral-raise", headers=auth)
    assert resp.status_code == 404


async def test_exercise_media_flow(client, auth, admin_auth, storage):
    bench_id = (await client.get("/api/v1/exercises/bench-press", headers=auth)).json()["id"]
    req = {"content_type": "image/webp", "step_index": 1}
    url = f"/api/v1/exercises/{bench_id}/media/upload-url"
    assert (await client.post(url, headers=auth, json=req)).status_code == 403

    resp = await client.post(url, headers=admin_auth, json=req)
    assert resp.status_code == 201
    upload = resp.json()
    assert upload["object_key"].startswith(f"exercises/{bench_id}/")

    # Pending media isn't exposed yet.
    ex = (await client.get(f"/api/v1/exercises/{bench_id}", headers=auth)).json()
    assert ex["media"] == []

    complete = f"/api/v1/exercises/{bench_id}/media/{upload['media_id']}/complete"
    assert (await client.post(complete, headers=admin_auth, json={})).status_code == 404
    storage.put(upload["object_key"])
    resp = await client.post(complete, headers=admin_auth, json={"width": 800, "height": 600})
    assert resp.status_code == 200
    media = resp.json()["media"]
    assert media[0]["step_index"] == 1 and media[0]["url"].startswith("https://cdn.test/")

    resp = await client.delete(
        f"/api/v1/exercises/{bench_id}/media/{upload['media_id']}", headers=admin_auth
    )
    assert resp.status_code == 204
    assert upload["object_key"] in storage.deleted


async def test_owner_can_manage_custom_exercise_media(client, auth, storage):
    ex = (await client.post("/api/v1/exercises", headers=auth, json=CUSTOM)).json()
    resp = await client.post(
        f"/api/v1/exercises/{ex['id']}/media/upload-url",
        headers=auth,
        json={"content_type": "image/jpeg"},
    )
    assert resp.status_code == 201
