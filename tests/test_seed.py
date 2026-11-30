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


async def test_import_seed_images(client, auth, storage, tmp_path):
    from app.seed.images import import_images, parse_name

    assert parse_name("step-2-1").step_index == 1
    assert parse_name("Thumbnail").kind == "thumbnail"
    assert parse_name("step-0") is None and parse_name("cover") is None

    bench = tmp_path / "bench-press"
    bench.mkdir()
    (bench / "thumbnail.webp").write_bytes(b"thumb")
    (bench / "step-1.jpg").write_bytes(b"step one")
    (bench / "step-2-1.JPEG").write_bytes(b"step two, second image")
    (bench / "image-1.png").write_bytes(b"gallery")
    (bench / "notes.txt").write_text("ignored")
    (tmp_path / "no-such-exercise").mkdir()

    before = (await client.get("/api/v1/exercises/bench-press", headers=auth)).json()
    async with SessionLocal() as session:
        report = await import_images(session, storage, tmp_path)
        await session.commit()
    assert len(report.uploaded) == 4 and len(report.skipped) == 2

    ex = (await client.get("/api/v1/exercises/bench-press", headers=auth)).json()
    assert ex["version"] > before["version"]
    media = {(m["kind"], m["step_index"], m["position"]): m for m in ex["media"]}
    assert set(media) == {
        ("thumbnail", None, 0),
        ("image", None, 1),
        ("image", 0, 0),
        ("image", 1, 1),
    }
    assert all(m["url"].startswith("https://cdn.test/exercises/") for m in ex["media"])

    # Re-running is a no-op; changing a file replaces only that image.
    (bench / "step-1.jpg").write_bytes(b"step one, retaken")
    (bench / "image-1.png").unlink()
    async with SessionLocal() as session:
        report = await import_images(session, storage, tmp_path, prune=True)
        await session.commit()
    assert len(report.uploaded) == 1 and len(report.unchanged) == 2 and len(report.removed) == 1
    assert len(storage.deleted) == 2

    # Re-seeding the library keeps the images.
    async with SessionLocal() as session:
        await seed_exercises(session)
        await session.commit()
    ex = (await client.get("/api/v1/exercises/bench-press", headers=auth)).json()
    assert len(ex["media"]) == 3
