from collections.abc import AsyncIterator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings

settings = get_settings()

engine = create_async_engine(settings.database_url, echo=settings.database_echo, pool_pre_ping=True)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)


async def get_db() -> AsyncIterator[AsyncSession]:
    async with SessionLocal() as session:
        yield session


async def next_version(session: AsyncSession) -> tuple[int, int]:
    """New server version plus the current top-level transaction id (assigned if needed)."""
    row = (
        await session.execute(
            text("SELECT nextval('sync_version_seq'), pg_current_xact_id()::text::bigint")
        )
    ).one()
    return int(row[0]), int(row[1])
