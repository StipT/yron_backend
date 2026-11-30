import uuid
from datetime import UTC, datetime, timedelta

from tests.conftest import exercise_id


def workout_payload(exercises: list[tuple[str, list[tuple[float, int]]]], *, at=None, **extra):
    completed = at or datetime(2025, 3, 10, 18, 0, tzinfo=UTC)
    return {
        "id": str(uuid.uuid4()),
        "title": "Chest & Triceps",
        "started_at": (completed - timedelta(minutes=60)).isoformat(),
        "completed_at": completed.isoformat(),
        "session_rpe": 7.5,
        "exercises": [
            {
                "id": str(uuid.uuid4()),
                "exercise_id": ex_id,
                "sets": [{"id": str(uuid.uuid4()), "weight": w, "reps": r} for w, r in sets],
            }
            for ex_id, sets in exercises
        ],
        **extra,
    }


async def test_log_and_read_workout(client, auth):
    bench = await exercise_id(client, auth, "bench-press")
    payload = workout_payload([(bench, [(100, 8), (100, 8), (60, 10)])])
    payload["exercises"][0]["sets"][2]["set_type"] = "warmup"
    resp = await client.post("/api/v1/workouts", headers=auth, json=payload)
    assert resp.status_code == 201, resp.text
    workout = resp.json()
    assert workout["duration_seconds"] == 3600
    assert workout["completed_sets"] == 3 and workout["total_sets"] == 3
    assert workout["volume"] == 1600.0  # warmup excluded
    assert workout["volume_unit"] == "kg"
    assert workout["exercises"][0]["sets"][0]["weight_unit"] == "kg"

    listing = (await client.get("/api/v1/workouts", headers=auth)).json()
    assert listing["total"] == 1 and "exercises" not in listing["items"][0]


async def test_mixed_units_are_normalized(client, auth):
    bench = await exercise_id(client, auth, "bench-press")
    payload = workout_payload([(bench, [(100, 1)])])
    payload["exercises"][0]["sets"].append({"weight": 220.462262, "reps": 1, "weight_unit": "lb"})
    workout = (await client.post("/api/v1/workouts", headers=auth, json=payload)).json()
    assert workout["volume"] == 200.0


async def test_put_replaces_sets_and_patch(client, auth):
    bench = await exercise_id(client, auth, "bench-press")
    payload = workout_payload([(bench, [(100, 8), (100, 8)])])
    created = (
        await client.put(f"/api/v1/workouts/{payload['id']}", headers=auth, json=payload)
    ).json()

    payload["exercises"][0]["sets"].pop()
    payload["exercises"][0]["sets"][0]["reps"] = 10
    updated = (
        await client.put(f"/api/v1/workouts/{payload['id']}", headers=auth, json=payload)
    ).json()
    assert updated["total_sets"] == 1 and updated["volume"] == 1000.0
    assert updated["version"] > created["version"]

    patched = (
        await client.patch(f"/api/v1/workouts/{payload['id']}", headers=auth, json={"notes": "PR!"})
    ).json()
    assert patched["notes"] == "PR!" and patched["title"] == "Chest & Triceps"


async def test_validation(client, auth):
    bench = await exercise_id(client, auth, "bench-press")
    payload = workout_payload([(bench, [(100, 8)])])
    payload["completed_at"], payload["started_at"] = payload["started_at"], payload["completed_at"]
    assert (await client.post("/api/v1/workouts", headers=auth, json=payload)).status_code == 422

    payload = workout_payload([(bench, [(2500, 8)])])
    assert (await client.post("/api/v1/workouts", headers=auth, json=payload)).status_code == 422


async def test_unknown_program_link_is_dropped(client, auth):
    bench = await exercise_id(client, auth, "bench-press")
    payload = workout_payload([(bench, [(100, 8)])], program_id=str(uuid.uuid4()))
    workout = (await client.post("/api/v1/workouts", headers=auth, json=payload)).json()
    assert workout["program_id"] is None


async def test_filter_and_delete(client, auth):
    bench = await exercise_id(client, auth, "bench-press")
    early = workout_payload([(bench, [(100, 8)])], at=datetime(2025, 1, 5, 10, tzinfo=UTC))
    late = workout_payload([(bench, [(100, 8)])], at=datetime(2025, 2, 5, 10, tzinfo=UTC))
    for p in (early, late):
        await client.post("/api/v1/workouts", headers=auth, json=p)

    resp = await client.get("/api/v1/workouts?from=2025-02-01T00:00:00Z", headers=auth)
    assert [w["id"] for w in resp.json()["items"]] == [late["id"]]

    assert (await client.delete(f"/api/v1/workouts/{late['id']}", headers=auth)).status_code == 204
    assert (await client.get(f"/api/v1/workouts/{late['id']}", headers=auth)).status_code == 404
    assert (await client.get("/api/v1/workouts", headers=auth)).json()["total"] == 1
