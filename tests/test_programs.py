import uuid

from tests.conftest import bearer, exercise_id, register


async def build_program(client, auth, **overrides) -> dict:
    bench = await exercise_id(client, auth, "bench-press")
    squat = await exercise_id(client, auth, "squat")
    plank = await exercise_id(client, auth, "plank")
    days = [
        {
            "id": str(uuid.uuid4()),
            "weekday": 0,
            "title_key": "chestTriceps",
            "exercises": [
                {"id": str(uuid.uuid4()), "exercise_id": bench, "sets": 4, "reps": 8},
                {"id": str(uuid.uuid4()), "exercise_id": plank, "reps": 60},
            ],
        },
        {"id": str(uuid.uuid4()), "weekday": 1, "title_key": "rest", "is_rest": True},
        {
            "id": str(uuid.uuid4()),
            "weekday": 2,
            "custom_title": "Leg day",
            "exercises": [{"id": str(uuid.uuid4()), "exercise_id": squat, "sets": 5, "reps": 5}],
        },
    ]
    return {
        "id": str(uuid.uuid4()),
        "name": "Iron Foundation",
        "philosophy": "Progressive overload",
        "focus": "strength",
        "weeks": 8,
        "days": days,
        **overrides,
    }


async def test_create_and_read_program(client, auth):
    payload = await build_program(client, auth)
    resp = await client.post("/api/v1/programs", headers=auth, json=payload)
    assert resp.status_code == 201, resp.text
    program = resp.json()
    assert program["id"] == payload["id"]
    assert program["total_sets"] == 4 + 3 + 5
    assert [d["weekday"] for d in program["days"]] == [0, 1, 2]
    assert program["days"][0]["exercises"][1]["rest_seconds"] == 90  # app default

    # POST with the same client id is idempotent (retry-safe).
    again = await client.post("/api/v1/programs", headers=auth, json=payload)
    assert again.status_code == 201
    assert len((await client.get("/api/v1/programs", headers=auth)).json()) == 1


async def test_put_diffs_children_and_moves_exercises(client, auth):
    payload = await build_program(client, auth)
    created = (
        await client.put(f"/api/v1/programs/{payload['id']}", headers=auth, json=payload)
    ).json()
    bench_row = payload["days"][0]["exercises"][0]

    # Move bench from Monday to Wednesday, drop the plank, delete the rest day.
    payload["days"][2]["exercises"].append(bench_row)
    payload["days"][0]["exercises"] = []
    del payload["days"][1]
    resp = await client.put(f"/api/v1/programs/{payload['id']}", headers=auth, json=payload)
    assert resp.status_code == 200, resp.text
    updated = resp.json()
    assert updated["version"] > created["version"]
    assert len(updated["days"]) == 2
    wednesday = updated["days"][1]
    assert [e["id"] for e in wednesday["exercises"]] == [
        payload["days"][1]["exercises"][0]["id"],
        bench_row["id"],
    ]
    assert updated["days"][0]["exercises"] == []


async def test_unknown_exercise_rejected(client, auth):
    payload = await build_program(client, auth)
    payload["days"][0]["exercises"][0]["exercise_id"] = str(uuid.uuid4())
    resp = await client.post("/api/v1/programs", headers=auth, json=payload)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "unknown_exercise"


async def test_other_users_custom_exercise_rejected(client, auth):
    other = bearer(await register(client, email="other@example.com"))
    custom = (
        await client.post(
            "/api/v1/exercises",
            headers=other,
            json={"name": "Secret", "primary_muscle": "chest", "equipment": "machine"},
        )
    ).json()
    payload = await build_program(client, auth)
    payload["days"][0]["exercises"][0]["exercise_id"] = custom["id"]
    assert (await client.post("/api/v1/programs", headers=auth, json=payload)).status_code == 422


async def test_activate_single_active_program(client, auth):
    a = (
        await client.post("/api/v1/programs", headers=auth, json=await build_program(client, auth))
    ).json()
    b = (
        await client.post("/api/v1/programs", headers=auth, json=await build_program(client, auth))
    ).json()

    resp = await client.post(
        f"/api/v1/programs/{a['id']}/activate", headers=auth, json={"started_on": "2024-01-01"}
    )
    assert resp.json()["is_active"] is True
    assert resp.json()["current_week"] == 8  # long finished -> clamped to last week

    await client.post(f"/api/v1/programs/{b['id']}/activate", headers=auth)
    active = (await client.get("/api/v1/programs/active", headers=auth)).json()
    assert active["id"] == b["id"] and active["current_week"] == 1
    assert (await client.get(f"/api/v1/programs/{a['id']}", headers=auth)).json()[
        "is_active"
    ] is False


async def test_patch_and_delete(client, auth):
    program = (
        await client.post("/api/v1/programs", headers=auth, json=await build_program(client, auth))
    ).json()
    resp = await client.patch(f"/api/v1/programs/{program['id']}", headers=auth, json={"weeks": 12})
    assert resp.json()["weeks"] == 12 and resp.json()["name"] == "Iron Foundation"

    assert (
        await client.delete(f"/api/v1/programs/{program['id']}", headers=auth)
    ).status_code == 204
    assert (await client.get(f"/api/v1/programs/{program['id']}", headers=auth)).status_code == 404
    assert (await client.get("/api/v1/programs", headers=auth)).json() == []
    deleted = (await client.get("/api/v1/programs?include_deleted=true", headers=auth)).json()
    assert deleted[0]["deleted_at"] is not None


async def test_programs_are_private(client, auth):
    program = (
        await client.post("/api/v1/programs", headers=auth, json=await build_program(client, auth))
    ).json()
    other = bearer(await register(client, email="other@example.com"))
    assert (await client.get(f"/api/v1/programs/{program['id']}", headers=other)).status_code == 404
    payload = await build_program(client, other, id=program["id"])
    assert (
        await client.put(f"/api/v1/programs/{program['id']}", headers=other, json=payload)
    ).status_code == 409
