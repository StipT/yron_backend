from collections import Counter

from app.db.session import SessionLocal
from app.seed.__main__ import load_seed, seed_exercises


def test_seed_file_is_complete():
    items = load_seed()
    assert len(items) >= 50
    assert not [s for s, n in Counter(i.slug for i in items).items() if n > 1]
    for item in items:
        assert set(item.translations) == {"en", "de", "hr"}, item.slug
        for tr in item.translations.values():
            assert tr.description and tr.steps, item.slug


async def test_seed_is_idempotent(client, auth):
    async with SessionLocal() as session:
        count = await seed_exercises(session)
        await seed_exercises(session)
        await session.commit()
    resp = await client.get("/api/v1/exercises?limit=1", headers=auth)
    assert resp.json()["total"] == count
