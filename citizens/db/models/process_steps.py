# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Linear Citizens and Polis steps belonging to one process assembly."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from citizens.db.models.base import Base, TZDateTime, new_uuid, utcnow

if TYPE_CHECKING:
    from citizens.db.models.assembly import Assembly, Round
    from citizens.db.models.polis_cycles import PolisCycle

PROCESS_STEP_TYPES = ("CITIZENS_SESSION", "POLIS_POLL")
PROCESS_STEP_STATUSES = (
    "PLANNED",
    "READY",
    "ACTIVE",
    "WAITING_REVIEW",
    "COMPLETE",
    "FAILED",
)


class ProcessStep(Base):
    __tablename__ = "process_steps"
    __table_args__ = (
        UniqueConstraint("assembly_id", "position"),
        UniqueConstraint("round_id"),
        UniqueConstraint("cycle_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    assembly_id: Mapped[str] = mapped_column(
        ForeignKey("assemblies.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    type: Mapped[str] = mapped_column(String(24))
    status: Mapped[str] = mapped_column(String(24), default="PLANNED", index=True)
    title: Mapped[str] = mapped_column(String(200))
    configuration_json: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")
    round_id: Mapped[str | None] = mapped_column(
        ForeignKey("rounds.id", ondelete="SET NULL")
    )
    cycle_id: Mapped[str | None] = mapped_column(
        ForeignKey("polis_cycles.id", ondelete="SET NULL")
    )
    source_snapshot_id: Mapped[str | None] = mapped_column(
        ForeignKey("polis_result_snapshots.id", ondelete="SET NULL")
    )
    activated_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    completed_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, onupdate=utcnow)

    assembly: Mapped["Assembly"] = relationship(back_populates="process_steps")
    round: Mapped["Round | None"] = relationship()
    cycle: Mapped["PolisCycle | None"] = relationship()
