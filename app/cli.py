"""Management commands.

python -m app.cli create-admin EMAIL PASSWORD [--name NAME]
python -m app.cli promote EMAIL
"""

import argparse
import asyncio

from sqlalchemy import select

from app.db.session import SessionLocal
from app.models import User
from app.schemas.common import RegisterRequest
from app.services import auth as auth_service
from app.services.common import touch


async def create_admin(email: str, password: str, name: str | None) -> None:
    async with SessionLocal() as session:
        user, _ = await auth_service.register(
            session,
            RegisterRequest(email=email, password=password, display_name=name),
            auth_service.ClientInfo(user_agent="cli"),
        )
        user.is_admin = True
        await touch(session, user)
        await session.commit()
    print(f"Created admin {email}")


async def promote(email: str) -> None:
    async with SessionLocal() as session:
        user = await session.scalar(
            select(User).where(User.email == auth_service.normalize_email(email))
        )
        if user is None:
            raise SystemExit(f"No user with email {email}")
        user.is_admin = True
        await touch(session, user)
        await session.commit()
    print(f"Promoted {email} to admin")


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create-admin")
    create.add_argument("email")
    create.add_argument("password")
    create.add_argument("--name")
    prom = sub.add_parser("promote")
    prom.add_argument("email")
    args = parser.parse_args()
    if args.command == "create-admin":
        asyncio.run(create_admin(args.email, args.password, args.name))
    else:
        asyncio.run(promote(args.email))


if __name__ == "__main__":
    main()
