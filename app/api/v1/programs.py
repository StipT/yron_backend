import uuid

from fastapi import APIRouter, Response, status

from app.api.deps import DB, CurrentUser
from app.core.errors import NotFoundError
from app.schemas.program import ActivateProgramRequest, ProgramIn, ProgramOut, ProgramPatch
from app.services import programs as program_service

router = APIRouter(prefix="/programs", tags=["programs"])


@router.get("", response_model=list[ProgramOut])
async def list_programs(user: CurrentUser, db: DB, include_deleted: bool = False):
    return await program_service.list_programs(db, user, include_deleted)


@router.get("/active", response_model=ProgramOut)
async def get_active_program(user: CurrentUser, db: DB):
    program = await program_service.get_active(db, user)
    if program is None:
        raise NotFoundError("No active program", code="no_active_program")
    return await program_service.to_out(db, program)


@router.post("", response_model=ProgramOut, status_code=status.HTTP_201_CREATED)
async def create_program(body: ProgramIn, user: CurrentUser, db: DB):
    """Create a program (weekly split). Supply `id` (client UUID) to make retries idempotent."""
    program = await program_service.upsert(db, user, body.id or uuid.uuid4(), body)
    await db.commit()
    return await program_service.to_out(db, program)


@router.get("/{program_id}", response_model=ProgramOut)
async def get_program(program_id: uuid.UUID, user: CurrentUser, db: DB):
    program = await program_service.get_owned(db, user, program_id)
    return await program_service.to_out(db, program)


@router.put("/{program_id}", response_model=ProgramOut)
async def put_program(program_id: uuid.UUID, body: ProgramIn, user: CurrentUser, db: DB):
    """Create or fully replace a program including days and exercises."""
    program = await program_service.upsert(db, user, program_id, body)
    await db.commit()
    return await program_service.to_out(db, program)


@router.patch("/{program_id}", response_model=ProgramOut)
async def patch_program(program_id: uuid.UUID, body: ProgramPatch, user: CurrentUser, db: DB):
    program = await program_service.get_owned(db, user, program_id)
    await program_service.patch(db, user, program, body)
    await db.commit()
    return await program_service.to_out(db, program)


@router.post("/{program_id}/activate", response_model=ProgramOut)
async def activate_program(
    program_id: uuid.UUID, user: CurrentUser, db: DB, body: ActivateProgramRequest | None = None
):
    """Make this the active program (deactivates any other) starting on `started_on`."""
    program = await program_service.get_owned(db, user, program_id)
    await program_service.activate(db, user, program, body.started_on if body else None)
    await db.commit()
    return await program_service.to_out(db, program)


@router.post("/{program_id}/deactivate", response_model=ProgramOut)
async def deactivate_program(program_id: uuid.UUID, user: CurrentUser, db: DB):
    program = await program_service.get_owned(db, user, program_id)
    await program_service.deactivate(db, program)
    await db.commit()
    return await program_service.to_out(db, program)


@router.delete("/{program_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_program(program_id: uuid.UUID, user: CurrentUser, db: DB):
    program = await program_service.get_owned(db, user, program_id, include_deleted=True)
    await program_service.soft_delete(db, program)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
