# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Repeated, owner-scoped Polis conversations belonging to one assembly."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from citizens.db.models.base import Base, TZDateTime, new_uuid, utcnow

if TYPE_CHECKING:
    from citizens.db.models.assembly import Assembly, Round
    from citizens.db.models.polis_participants import PolisParticipantLink, PolisTablePlan
    from citizens.db.models.polis_results import PolisResultSnapshot

CYCLE_ORIGINS = ("CITIZENS", "POLIS")
CYCLE_DIRECTIONS = ("CITIZENS_TO_POLIS", "POLIS_TO_CITIZENS", "BIDIRECTIONAL")
CYCLE_STATUSES = ("PLANNED", "CHECKING", "ACTIVE", "FAILED", "CLOSED")


class PolisCycle(Base):
    __tablename__ = "polis_cycles"

    # This UUID is also the stable, validated cycle_id sent to Polis.
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    assembly_id: Mapped[str] = mapped_column(
        ForeignKey("assemblies.id", ondelete="CASCADE"), index=True
    )
    conversation_id: Mapped[str | None] = mapped_column(String(120), unique=True)
    origin: Mapped[str] = mapped_column(String(16), default="CITIZENS")
    direction: Mapped[str] = mapped_column(String(24), default="CITIZENS_TO_POLIS")
    status: Mapped[str] = mapped_column(String(16), default="PLANNED", index=True)
    polis_url: Mapped[str | None] = mapped_column(String(500))
    polis_moderation_url: Mapped[str | None] = mapped_column(String(500))
    polis_report_url: Mapped[str | None] = mapped_column(String(500))
    round_id: Mapped[str | None] = mapped_column(ForeignKey("rounds.id", ondelete="SET NULL"))
    result_snapshot_id: Mapped[str | None] = mapped_column(
        ForeignKey("polis_result_snapshots.id", ondelete="SET NULL")
    )
    pushed_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    results_fetched_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    closed_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, onupdate=utcnow)

    assembly: Mapped["Assembly"] = relationship(back_populates="polis_cycles")
    round: Mapped["Round | None"] = relationship()
    result_snapshot: Mapped["PolisResultSnapshot | None"] = relationship(
        foreign_keys=[result_snapshot_id]
    )
    snapshots: Mapped[list["PolisResultSnapshot"]] = relationship(
        back_populates="cycle", foreign_keys="PolisResultSnapshot.cycle_id"
    )
    participant_links: Mapped[list["PolisParticipantLink"]] = relationship(
        back_populates="cycle", cascade="all, delete-orphan"
    )
    table_plans: Mapped[list["PolisTablePlan"]] = relationship(
        back_populates="cycle", cascade="all, delete-orphan"
    )
