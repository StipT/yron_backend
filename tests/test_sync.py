import uuid

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models import User
from app.schemas.program import ProgramIn
from app.services import programs as program_service
from app.services.sync import decode_cursor
from tests.conftest import bearer, exercise_id, register
from tests.test_workouts import workout_payload


async def pull_all(client, headers, cursor="0", limit=200) -> tuple[dict, str]:
    merged = {"programs": [], "workouts": [], "exercises": [], "profile": None}
    while True:
        resp = await client.get(f"/api/v1/sync/pull?cursor={cursor}&limit={limit}", headers=headers)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        for key in ("programs", "workouts", "exercises"):
            merged[key] += body["changes"][key]
        merged["profile"] = body["changes"]["profile"] or merged["profile"]
        assert decode_cursor(body["cursor"]) >= decode_cursor(cursor)
        cursor = body["cursor"]
        if not body["has_more"]:
            return merged, cursor


async def test_initial_pull_contains_library_and_profile(client, auth):
    changes, cursor = await pull_all(client, auth)
    assert len(changes["exercises"]) == 8
    assert set(changes["exercises"][0]["translations"]) == {"en", "de", "hr"}
    assert changes["profile"]["email"] == "lifter@example.com"

    # Nothing new since the cursor.
    again, cursor2 = await pull_all(client, auth, cursor)
    assert again == {"programs": [], "workouts": [], "exercises": [], "profile": None}
    assert cursor2 == cursor


async def test_pagination_has_more(client, auth):
    resp = await client.get("/api/v1/sync/pull?cursor=0&limit=3", headers=auth)
    body = resp.json()
    assert body["has_more"] is True and len(body["changes"]["exercises"]) == 3
    changes, _ = await pull_all(client, auth, limit=3)
    assert len({e["id"] for e in changes["exercises"]}) == 8


async def test_push_then_pull_roundtrip(client, auth):
    _, cursor = await pull_all(client, auth)
    bench = await exercise_id(client, auth, "bench-press")
    custom_id = str(uuid.uuid4())
    program_id = str(uuid.uuid4())
    workout = workout_payload([(custom_id, [(20, 12)]), (bench, [(80, 10)])], program_id=program_id)
    changes = [
        # Out of dependency order on purpose: the server applies exercises first.
        {"entity": "workout", "op": "upsert", "id": workout["id"], "data": workout},
        {
            "entity": "program",
            "op": "upsert",
            "id": program_id,
            "data": {
                "name": "Offline plan",
                "days": [{"weekday": 0, "exercises": [{"exercise_id": custom_id}]}],
            },
        },
        {
            "entity": "exercise",
            "op": "upsert",
            "id": custom_id,
            "data": {"name": "Band Curl", "primary_muscle": "biceps", "equipment": "band"},
        },
        {"entity": "profile", "op": "upsert", "data": {"display_name": "Offline Ivan"}},
    ]
    resp = await client.post("/api/v1/sync/push", headers=auth, json={"changes": changes})
    assert resp.status_code == 200
    results = resp.json()["results"]
    assert [r["status"] for r in results] == ["applied"] * 4, results
    assert [r["entity"] for r in results] == ["workout", "program", "exercise", "profile"]

    pulled, new_cursor = await pull_all(client, auth, cursor)
    assert decode_cursor(new_cursor) > decode_cursor(cursor)
    assert [p["id"] for p in pulled["programs"]] == [program_id]
    assert [w["id"] for w in pulled["workouts"]] == [workout["id"]]
    assert pulled["workouts"][0]["program_id"] == program_id
    assert [e["id"] for e in pulled["exercises"]] == [custom_id]
    assert pulled["profile"]["display_name"] == "Offline Ivan"

    # Pushing the same batch again is idempotent.
    resp = await client.post("/api/v1/sync/push", headers=auth, json={"changes": changes})
    assert all(r["status"] == "applied" for r in resp.json()["results"])
    assert (await client.get("/api/v1/workouts", headers=auth)).json()["total"] == 1


async def test_push_delete_produces_tombstone(client, auth):
    bench = await exercise_id(client, auth, "bench-press")
    workout = workout_payload([(bench, [(80, 10)])])
    await client.post("/api/v1/workouts", headers=auth, json=workout)
    _, cursor = await pull_all(client, auth)

    resp = await client.post(
        "/api/v1/sync/push",
        headers=auth,
        json={
            "changes": [
                {"entity": "workout", "op": "delete", "id": workout["id"]},
                {"entity": "program", "op": "delete", "id": str(uuid.uuid4())},  # unknown: no-op
            ]
        },
    )
    assert [r["status"] for r in resp.json()["results"]] == ["applied", "applied"]
    pulled, _ = await pull_all(client, auth, cursor)
    assert pulled["workouts"][0]["id"] == workout["id"]
    assert pulled["workouts"][0]["deleted_at"] is not None

    # Last write wins: a later upsert resurrects the record.
    await client.post(
        "/api/v1/sync/push",
        headers=auth,
        json={
            "changes": [{"entity": "workout", "op": "upsert", "id": workout["id"], "data": workout}]
        },
    )
    assert (await client.get(f"/api/v1/workouts/{workout['id']}", headers=auth)).status_code == 200


async def test_partial_failures_do_not_abort_batch(client, auth):
    other = bearer(await register(client, email="other@example.com"))
    bench = await exercise_id(client, auth, "bench-press")
    foreign = workout_payload([(bench, [(80, 10)])])
    await client.post("/api/v1/workouts", headers=other, json=foreign)

    good = workout_payload([(bench, [(90, 8)])])
    changes = [
        {"entity": "workout", "op": "upsert", "id": foreign["id"], "data": foreign},
        {"entity": "workout", "op": "upsert", "id": str(uuid.uuid4()), "data": {"title": ""}},
        {"entity": "program", "op": "upsert", "data": {"name": "no id"}},
        {"entity": "profile", "op": "delete"},
        {"entity": "workout", "op": "upsert", "id": good["id"], "data": good},
    ]
    resp = await client.post("/api/v1/sync/push", headers=auth, json={"changes": changes})
    results = resp.json()["results"]
    assert [r["status"] for r in results] == ["error", "error", "error", "error", "applied"]
    assert results[0]["error"]["code"] == "id_conflict"
    assert results[1]["error"]["code"] == "validation_error"
    assert (await client.get("/api/v1/workouts", headers=auth)).json()["total"] == 1


async def test_users_do_not_see_each_others_data(client, auth):
    bench = await exercise_id(client, auth, "bench-press")
    await client.post("/api/v1/workouts", headers=auth, json=workout_payload([(bench, [(80, 10)])]))
    other = bearer(await register(client, email="other@example.com"))
    pulled, _ = await pull_all(client, other)
    assert pulled["workouts"] == [] and pulled["profile"]["email"] == "other@example.com"


async def test_unpublished_global_exercise_is_tombstoned(client, auth, admin_auth):
    _, cursor = await pull_all(client, auth)
    full = (
        await client.get(
            f"/api/v1/admin/exercises/{await exercise_id(client, auth, 'plank')}",
            headers=admin_auth,
        )
    ).json()
    payload = {
        k: full[k]
        for k in (
            "slug",
            "primary_muscle",
            "secondary_muscles",
            "equipment",
            "difficulty",
            "mechanics",
            "tracking_type",
            "translations",
        )
    }
    resp = await client.put(
        f"/api/v1/admin/exercises/{full['id']}",
        headers=admin_auth,
        json={**payload, "is_published": False},
    )
    assert resp.status_code == 200, resp.text
    pulled, _ = await pull_all(client, auth, cursor)
    assert pulled["exercises"][0]["id"] == full["id"]
    assert pulled["exercises"][0]["deleted_at"] is not None


async def test_out_of_order_commits_are_not_skipped(client, auth):
    """A transaction that took a lower version but commits later must still be pulled."""
    _, cursor = await pull_all(client, auth)
    slow_id = uuid.uuid4()
    async with SessionLocal() as slow:
        user = await slow.scalar(select(User).where(User.email == "lifter@example.com"))
        # Allocates a version and a transaction id, but does not commit yet.
        await program_service.upsert(slow, user, slow_id, ProgramIn(name="Slow"))
        await slow.flush()

        fast = {"id": str(uuid.uuid4()), "name": "Fast"}
        resp = await client.put(f"/api/v1/programs/{fast['id']}", headers=auth, json=fast)
        assert resp.status_code in (200, 201), resp.text

        # The fast write is held back while an older transaction is still running...
        pulled, held_cursor = await pull_all(client, auth, cursor)
        assert pulled["programs"] == []
        assert held_cursor == cursor
        await slow.commit()

    # ...and both arrive once it commits, in commit-safe order.
    pulled, _ = await pull_all(client, auth, held_cursor)
    assert {p["name"] for p in pulled["programs"]} == {"Slow", "Fast"}
    assert [p["name"] for p in pulled["programs"]][0] == "Slow"


async def test_cursor_validation(client, auth):
    resp = await client.get("/api/v1/sync/pull?cursor=garbage", headers=auth)
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_cursor"
    # Legacy numeric cursors restart a full sync.
    legacy = (await client.get("/api/v1/sync/pull?cursor=42", headers=auth)).json()
    assert len(legacy["changes"]["exercises"]) == 8
