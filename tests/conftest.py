import os

os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://yron@localhost:5433/yron_test")
os.environ.setdefault("JWT_SECRET", "test-secret-key-that-is-long-enough-for-hs256")
os.environ.setdefault("ENVIRONMENT", "test")
os.environ["RATE_LIMIT_BACKEND"] = "memory"
os.environ["EMAIL_BACKEND"] = "console"

from collections.abc import AsyncIterator  # noqa: E402
from typing import Any  # noqa: E402

import pytest  # noqa: E402
from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text, update  # noqa: E402

from app.core.rate_limit import MemoryBackend, get_rate_limiter  # noqa: E402
from app.db.session import SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base, User  # noqa: E402
from app.seed.__main__ import load_seed  # noqa: E402
from app.services import exercises as exercise_service  # noqa: E402
from app.services.email import EmailMessage, get_email_sender  # noqa: E402
from app.services.storage import get_storage  # noqa: E402

SEED_SLUGS = {
    "bench-press",
    "squat",
    "deadlift",
    "overhead-press",
    "barbell-row",
    "biceps-curl",
    "plank",
    "lat-pulldown",
}


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, dict[str, Any]] = {}
        self.deleted: list[str] = []

    def presign_put(self, key: str, content_type: str) -> tuple[str, dict[str, str], int]:
        return f"https://storage.test/upload/{key}?sig=x", {"Content-Type": content_type}, 900

    def url_for(self, key: str) -> str:
        return f"https://cdn.test/{key}"

    async def head(self, key: str) -> dict[str, Any] | None:
        return self.objects.get(key)

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)
        self.deleted.append(key)

    async def upload(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = {"ContentLength": len(data), "ContentType": content_type}

    def put(self, key: str, size: int = 1234) -> None:
        self.objects[key] = {"ContentLength": size, "ContentType": "image/jpeg"}


@pytest.fixture(scope="session", autouse=True)
async def _schema() -> AsyncIterator[None]:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture(autouse=True)
async def _clean_db(_schema) -> AsyncIterator[None]:
    tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    async with SessionLocal() as session:
        for item in load_seed():
            if item.slug in SEED_SLUGS:
                await exercise_service.admin_upsert(session, item)
        await session.commit()
    backend = get_rate_limiter().backend
    if isinstance(backend, MemoryBackend):
        backend.reset()
    yield


class Outbox(list[EmailMessage]):
    async def send(self, message: EmailMessage) -> None:
        self.append(message)

    def token(self, index: int = -1) -> str:
        return self[index].text.split("token=", 1)[1].split()[0]


@pytest.fixture(autouse=True)
def outbox() -> AsyncIterator[Outbox]:
    box = Outbox()
    app.dependency_overrides[get_email_sender] = lambda: box
    yield box
    app.dependency_overrides.pop(get_email_sender, None)


@pytest.fixture
def storage() -> AsyncIterator[FakeStorage]:
    fake = FakeStorage()
    app.dependency_overrides[get_storage] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_storage, None)


@pytest.fixture
async def client(storage) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


async def register(
    client: AsyncClient, email: str = "lifter@example.com", password: str = "Sup3rSecret!", **extra
) -> dict:
    resp = await client.post(
        "/api/v1/auth/register", json={"email": email, "password": password, **extra}
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def bearer(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


@pytest.fixture
async def auth(client) -> dict[str, str]:
    return bearer(await register(client, timezone="Europe/Zagreb"))


@pytest.fixture
async def admin_auth(client) -> dict[str, str]:
    tokens = await register(client, email="admin@example.com")
    async with SessionLocal() as session:
        await session.execute(
            update(User).where(User.email == "admin@example.com").values(is_admin=True)
        )
        await session.commit()
    return bearer(tokens)


async def exercise_id(client: AsyncClient, headers: dict, slug: str) -> str:
    resp = await client.get(f"/api/v1/exercises/{slug}", headers=headers)
    assert resp.status_code == 200, resp.text
    return resp.json()["id"]
