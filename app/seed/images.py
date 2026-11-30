"""Bulk-import images for the curated exercise library from a directory.

Layout (one folder per exercise slug, see README "Exercise images"):

    <dir>/bench-press/thumbnail.webp      -> kind=thumbnail
    <dir>/bench-press/step-1.jpg          -> kind=image, step_index=0
    <dir>/bench-press/step-2-1.jpg        -> kind=image, step_index=1, position=1
    <dir>/bench-press/image-1.png         -> kind=image (gallery), position=1
    <dir>/bench-press/animation.gif       -> kind=animation

Idempotent: object keys include a content hash, so unchanged files are skipped and changed files
replace the previous upload. Each touched exercise gets a new sync version so clients pick up
the media on their next pull.
"""

import hashlib
import logging
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.security import utcnow
from app.models import Exercise, ExerciseMedia
from app.services.common import touch
from app.services.storage import Storage

logger = logging.getLogger("yron.seed.images")

CONTENT_TYPES = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "gif": "image/gif",
}
_PATTERNS = [
    (re.compile(r"^thumbnail$"), "thumbnail"),
    (re.compile(r"^animation(?:-(?P<position>\d+))?$"), "animation"),
    (re.compile(r"^step-(?P<step>\d+)(?:-(?P<position>\d+))?$"), "image"),
    (re.compile(r"^image-(?P<position>\d+)$"), "image"),
]


@dataclass
class ParsedName:
    kind: str
    step_index: int | None
    position: int


@dataclass
class ImportReport:
    uploaded: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def parse_name(stem: str) -> ParsedName | None:
    for pattern, kind in _PATTERNS:
        match = pattern.match(stem.lower())
        if match:
            groups = match.groupdict()
            step = int(groups["step"]) - 1 if groups.get("step") else None
            if step is not None and not 0 <= step <= 19:
                return None
            return ParsedName(kind, step, int(groups.get("position") or 0))
    return None


def _seed_prefix(exercise: Exercise) -> str:
    return f"exercises/{exercise.id}/seed/"


async def import_images(
    session: AsyncSession,
    storage: Storage,
    root: Path,
    *,
    prune: bool = False,
    dry_run: bool = False,
) -> ImportReport:
    report = ImportReport()
    max_bytes = get_settings().media_max_upload_bytes
    for folder in sorted(p for p in root.iterdir() if p.is_dir()):
        exercise = await session.scalar(
            select(Exercise).where(Exercise.slug == folder.name, Exercise.owner_id.is_(None))
        )
        if exercise is None:
            report.skipped.append(f"{folder.name}/ (unknown exercise slug)")
            continue
        prefix = _seed_prefix(exercise)
        existing = {m.object_key: m for m in exercise.media if m.object_key.startswith(prefix)}
        wanted: set[str] = set()
        changed = False
        for file in sorted(p for p in folder.iterdir() if p.is_file()):
            label = f"{folder.name}/{file.name}"
            ext = file.suffix.lower().lstrip(".")
            parsed = parse_name(file.stem)
            if ext not in CONTENT_TYPES or parsed is None:
                report.skipped.append(f"{label} (unsupported name or type)")
                continue
            data = file.read_bytes()
            if len(data) > max_bytes:
                report.skipped.append(f"{label} (larger than {max_bytes} bytes)")
                continue
            digest = hashlib.sha256(data).hexdigest()[:12]
            key = f"{prefix}{file.stem.lower()}-{digest}.{'jpg' if ext == 'jpeg' else ext}"
            wanted.add(key)
            if key in existing:
                media = existing[key]
                media.kind, media.step_index, media.position = (
                    parsed.kind,
                    parsed.step_index,
                    parsed.position,
                )
                report.unchanged.append(label)
                continue
            report.uploaded.append(label)
            if dry_run:
                continue
            await storage.upload(key, data, CONTENT_TYPES[ext])
            # Replace an older version of the same file (same stem, different hash).
            for old_key, old in list(existing.items()):
                if old_key.startswith(f"{prefix}{file.stem.lower()}-") and old_key != key:
                    exercise.media.remove(old)
                    await storage.delete(old_key)
                    existing.pop(old_key)
            exercise.media.append(
                ExerciseMedia(
                    id=uuid.uuid4(),
                    exercise_id=exercise.id,
                    kind=parsed.kind,
                    step_index=parsed.step_index,
                    position=parsed.position,
                    object_key=key,
                    content_type=CONTENT_TYPES[ext],
                    size_bytes=len(data),
                    status="ready",
                    created_at=utcnow(),
                    updated_at=utcnow(),
                )
            )
            changed = True
        if prune:
            for old_key, old in existing.items():
                if old_key not in wanted:
                    report.removed.append(f"{folder.name}/{old_key.rsplit('/', 1)[-1]}")
                    if not dry_run:
                        exercise.media.remove(old)
                        await storage.delete(old_key)
                        changed = True
        if changed:
            await touch(session, exercise)
            await session.flush()
    return report
