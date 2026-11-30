"""Seed the curated exercise library: `python -m app.seed` (idempotent, matched by slug)."""

import asyncio
import json
from pathlib import Path

from app.db.session import SessionLocal
from app.schemas.exercise import AdminExerciseIn
from app.services import exercises as exercise_service

DATA_FILE = Path(__file__).parent / "data" / "exercises.json"


def load_seed() -> list[AdminExerciseIn]:
    raw = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    return [AdminExerciseIn.model_validate({**item, "is_published": True}) for item in raw]


async def seed_exercises(session) -> int:
    items = load_seed()
    for item in items:
        await exercise_service.admin_upsert(session, item)
    return len(items)


async def main() -> None:
    async with SessionLocal() as session:
        count = await seed_exercises(session)
        await session.commit()
    print(f"Seeded {count} exercises")


if __name__ == "__main__":
    asyncio.run(main())
