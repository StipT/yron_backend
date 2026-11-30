from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import utcnow
from app.db.session import next_version


async def touch(session: AsyncSession, obj: Any) -> int:
    """Stamp a syncable record with a fresh server version and updated_at."""
    obj.version, obj.txid = await next_version(session)
    obj.updated_at = utcnow()
    return obj.version


def to_decimal(value: float | None) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def to_float(value: Decimal | float | None) -> float | None:
    return None if value is None else float(value)
