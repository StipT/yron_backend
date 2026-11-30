"""Seed commands.

python -m app.seed                       # curated exercise library (idempotent, by slug)
python -m app.seed images DIR [--prune] [--dry-run]
                                         # attach images to library exercises
"""

import argparse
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


async def run_exercises() -> None:
    async with SessionLocal() as session:
        count = await seed_exercises(session)
        await session.commit()
    print(f"Seeded {count} exercises")


async def run_images(directory: Path, prune: bool, dry_run: bool) -> None:
    from app.seed.images import import_images
    from app.services.storage import get_storage

    async with SessionLocal() as session:
        report = await import_images(
            session, get_storage(), directory, prune=prune, dry_run=dry_run
        )
        if not dry_run:
            await session.commit()
    for title, items in (
        ("Uploaded", report.uploaded),
        ("Unchanged", report.unchanged),
        ("Removed", report.removed),
        ("Skipped", report.skipped),
    ):
        print(f"{title}: {len(items)}")
        for item in items:
            print(f"  {item}")
    if dry_run:
        print("(dry run: nothing was changed)")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.seed")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("exercises", help="Seed the curated exercise library (default)")
    images = sub.add_parser("images", help="Attach images from DIR/<slug>/<file>")
    images.add_argument("directory", type=Path)
    images.add_argument("--prune", action="store_true", help="Remove seeded images not in DIR")
    images.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "images":
        if not args.directory.is_dir():
            parser.error(f"{args.directory} is not a directory")
        asyncio.run(run_images(args.directory, args.prune, args.dry_run))
    else:
        asyncio.run(run_exercises())


if __name__ == "__main__":
    main()
