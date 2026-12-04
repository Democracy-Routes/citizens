# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Versioned, aggregate-only Polis results fetched for an assembly."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from citizens.db.models.base import Base, TZDateTime, new_uuid, utcnow

if TYPE_CHECKING:
    from citizens.db.models.assembly import Assembly
    from citizens.db.models.polis_cycles import PolisCycle


class PolisResultSnapshot(Base):
    __tablename__ = "polis_result_snapshots"
    __table_args__ = (
        UniqueConstraint("assembly_id", "conversation_id", "content_hash"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    assembly_id: Mapped[str] = mapped_column(
        ForeignKey("assemblies.id", ondelete="CASCADE"), index=True
    )
    conversation_id: Mapped[str] = mapped_column(String(120), index=True)
    cycle_id: Mapped[str | None] = mapped_column(
        ForeignKey("polis_cycles.id", ondelete="SET NULL"), index=True
    )
    schema_version: Mapped[str] = mapped_column(String(40))
    # The response timestamp is deliberately outside this digest: fetching the
    # same calculation and votes again must reuse the existing snapshot.
    content_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), index=True)
    math_tick: Mapped[int | None] = mapped_column(Integer)
    generated_at: Mapped[datetime] = mapped_column(TZDateTime())
    fetched_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, index=True)
    payload_json: Mapped[str] = mapped_column(Text)

    assembly: Mapped["Assembly"] = relationship(back_populates="polis_result_snapshots")
    cycle: Mapped["PolisCycle | None"] = relationship(
        back_populates="snapshots", foreign_keys=[cycle_id]
    )
