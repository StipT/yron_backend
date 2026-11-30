import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, DateTime, MetaData, Numeric, Sequence, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.core.security import utcnow

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    type_annotation_map = {
        uuid.UUID: Uuid,
        datetime: DateTime(timezone=True),
        Decimal: Numeric(10, 2),
    }


# Single global, monotonically increasing sequence used to stamp every write on a
# syncable record. Clients pull "everything with version > cursor".
sync_version_seq = Sequence("sync_version_seq", metadata=Base.metadata)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow)


class SyncMixin(TimestampMixin):
    """Offline-first bookkeeping: server version, tombstone and client clock."""

    version: Mapped[int] = mapped_column(BigInteger, default=0, index=True)
    # Top-level transaction id (xid8) of the last write; drives the sync pull cursor so
    # that rows from transactions that commit out of order are never skipped.
    txid: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0", index=True)
    deleted_at: Mapped[datetime | None] = mapped_column(default=None)
    client_updated_at: Mapped[datetime | None] = mapped_column(default=None)

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None
