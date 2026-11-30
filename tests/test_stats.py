import uuid
from datetime import UTC, datetime

import pytest

from tests.conftest import exercise_id
from tests.test_workouts import workout_payload


def at(day: int, hour: int = 17, minute: int = 0) -> datetime:
    return datetime(2025, 3, day, hour, minute, tzinfo=UTC)


@pytest.fixture
async def history(client, auth) -> dict[str, str]:
    """Four workouts in March 2025 (user timezone Europe/Zagreb, UTC+1)."""
    ids = {s: await exercise_id(client, auth, s) for s in ("bench-press", "squat", "deadlift")}
    workouts = [
        workout_payload([(ids["bench-press"], [(100, 5)]), (ids["squat"], [(140, 5)])], at=at(3)),
        workout_payload([(ids["bench-press"], [(105, 5)])], at=at(5)),
        workout_payload([(ids["bench-press"], [(110, 3)]), (ids["squat"], [(150, 5)])], at=at(10)),
        # 23:30 UTC on the 11th is 00:30 on the 12th in Zagreb.
        workout_payload([(ids["deadlift"], [(200, 1)])], at=at(11, 23, 30)),
    ]
    for w in workouts:
        resp = await client.post("/api/v1/workouts", headers=auth, json=w)
        assert resp.status_code == 201, resp.text
    return ids


async def test_summary_with_planned_workouts(client, auth, history):
    program = {
        "id": str(uuid.uuid4()),
        "name": "Split",
        "weeks": 8,
        "is_active": True,
        "started_on": "2025-03-03",
        "days": [
            {"weekday": 0, "exercises": [{"exercise_id": history["bench-press"]}]},
            {"weekday": 1, "is_rest": True},
            {"weekday": 2, "exercises": [{"exercise_id": history["squat"]}]},
        ],
    }
    assert (await client.post("/api/v1/programs", headers=auth, json=program)).status_code == 201
    resp = await client.get("/api/v1/stats/summary?from=2025-03-01&to=2025-03-31", headers=auth)
    s = resp.json()
    assert s["workouts_completed"] == 4
    assert s["workouts_planned"] == 9  # 5 Mondays + 4 Wednesdays in March from the 3rd
    assert s["total_volume"] == 3005.0
    assert s["total_sets"] == 6 and s["total_reps"] == 24
    assert s["average_session_rpe"] == 7.5


async def test_summary_in_pounds(client, auth, history):
    resp = await client.get(
        "/api/v1/stats/summary?from=2025-03-01&to=2025-03-31&unit=lb", headers=auth
    )
    assert resp.json()["unit"] == "lb"
    assert resp.json()["total_volume"] == pytest.approx(3005 * 2.20462262, abs=0.05)


async def test_volume_series(client, auth, history):
    resp = await client.get(
        "/api/v1/stats/volume?from=2025-03-03&to=2025-03-23&bucket=week", headers=auth
    )
    points = resp.json()["points"]
    assert [p["period_start"] for p in points] == ["2025-03-03", "2025-03-10", "2025-03-17"]
    assert [p["volume"] for p in points] == [1725.0, 1280.0, 0.0]
    assert [p["workouts"] for p in points] == [2, 2, 0]

    resp = await client.get(
        f"/api/v1/stats/volume?from=2025-03-03&to=2025-03-16&exercise_id={history['squat']}",
        headers=auth,
    )
    assert [(p["volume"], p["workouts"]) for p in resp.json()["points"]] == [(700.0, 1), (750.0, 1)]


async def test_strength_trend(client, auth, history):
    resp = await client.get(
        f"/api/v1/stats/exercises/{history['bench-press']}/trend?from=2025-03-01&to=2025-03-31",
        headers=auth,
    )
    trend = resp.json()
    assert trend["exercise_name"] == "Barbell Bench Press" or trend["exercise_name"]
    assert [(p["period_start"], p["value"]) for p in trend["points"]] == [
        ("2025-03-03", 122.5),
        ("2025-03-10", 121.0),
    ]
    assert trend["change"] == -1.5

    resp = await client.get(
        f"/api/v1/stats/exercises/{history['bench-press']}/trend"
        "?from=2025-03-01&to=2025-03-31&metric=max_weight",
        headers=auth,
    )
    assert [p["value"] for p in resp.json()["points"]] == [105.0, 110.0]


async def test_personal_bests(client, auth, history):
    resp = await client.get(
        f"/api/v1/stats/personal-bests?exercise_id={history['bench-press']}", headers=auth
    )
    [pb] = resp.json()
    assert pb["max_weight"]["value"] == 110.0
    assert pb["best_e1rm"]["value"] == 122.5 and pb["best_e1rm"]["weight"] == 105.0
    assert pb["max_reps"]["value"] == 5 and pb["max_reps"]["achieved_at"].startswith("2025-03-03")
    assert pb["max_set_volume"]["value"] == 525.0

    all_pbs = (await client.get("/api/v1/stats/personal-bests", headers=auth)).json()
    assert [p["exercise_id"] for p in all_pbs][0] == history["deadlift"]  # sorted by e1RM
    assert len(all_pbs) == 3


async def test_contributions_calendar(client, auth, history):
    resp = await client.get(
        "/api/v1/stats/contributions?from=2025-03-01&to=2025-03-14", headers=auth
    )
    cal = resp.json()
    assert cal["timezone"] == "Europe/Zagreb"
    assert len(cal["days"]) == 14
    active = {d["date"]: d for d in cal["days"] if d["count"]}
    assert set(active) == {"2025-03-03", "2025-03-05", "2025-03-10", "2025-03-12"}
    assert cal["total_workouts"] == 4 and cal["active_days"] == 4
    assert active["2025-03-03"]["level"] == 4  # highest volume day
    assert active["2025-03-12"]["level"] == 1  # lowest volume day
    assert {d["level"] for d in cal["days"] if not d["count"]} == {0}
    assert cal["longest_streak_days"] == 1
    assert cal["longest_streak_weeks"] == 2 and cal["current_streak_weeks"] == 2


async def test_contributions_default_range(client, auth):
    cal = (await client.get("/api/v1/stats/contributions", headers=auth)).json()
    assert len(cal["days"]) == 365 and cal["total_workouts"] == 0


async def test_dashboard(client, auth):
    now = datetime.now(UTC).replace(microsecond=0)
    squat = await exercise_id(client, auth, "squat")
    workout = workout_payload([(squat, [(100, 5), (100, 5)])], at=now)
    await client.post("/api/v1/workouts", headers=auth, json=workout)
    dash = (await client.get("/api/v1/stats/dashboard", headers=auth)).json()
    assert dash["summary"]["workouts_completed"] >= 0
    assert [t["exercise_id"] for t in dash["trends"]] == [squat]
    assert dash["personal_bests"][0]["max_weight"]["value"] == 100.0
    volume = dash["volume"]
    assert volume["bucket"] == "week" and len(volume["points"]) == 5
    assert volume["points"][-1]["volume"] == 1000.0 and volume["points"][0]["volume"] == 0

    daily = (
        await client.get("/api/v1/stats/dashboard?weeks=1&volume_bucket=day", headers=auth)
    ).json()["volume"]
    assert daily["bucket"] == "day" and 1 <= len(daily["points"]) <= 7
    assert daily["points"][-1]["volume"] == 1000.0


async def test_range_validation(client, auth):
    resp = await client.get("/api/v1/stats/summary?from=2025-03-10&to=2025-03-01", headers=auth)
    assert resp.status_code == 422
