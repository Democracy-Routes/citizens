# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Optional consented xid links and explicitly applied Polis table plans."""

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from citizens.db.models.base import Base, TZDateTime, new_uuid, utcnow

if TYPE_CHECKING:
    from citizens.db.models.assembly import Participant, Round
    from citizens.db.models.polis_cycles import PolisCycle

LINK_MAPPING_STATES = ("PENDING", "MAPPED", "UNGROUPED")
TABLE_PLAN_STATUSES = ("PREVIEW", "APPLIED")


class PolisParticipantLink(Base):
    __tablename__ = "polis_participant_links"
    __table_args__ = (UniqueConstraint("cycle_id", "participant_id"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    assembly_id: Mapped[str] = mapped_column(
        ForeignKey("assemblies.id", ondelete="CASCADE"), index=True
    )
    cycle_id: Mapped[str] = mapped_column(
        ForeignKey("polis_cycles.id", ondelete="CASCADE"), index=True
    )
    participant_id: Mapped[str] = mapped_column(
        ForeignKey("participants.id", ondelete="CASCADE"), index=True
    )
    # Random reusable voting credential: SHA-256 for lookup, Fernet vault only
    # so the organizer can re-view the participant's own link.
    xid_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    xid_encrypted: Mapped[str] = mapped_column(Text)
    consent_method: Mapped[str] = mapped_column(String(16))
    consent_at: Mapped[datetime] = mapped_column(TZDateTime())
    issued_by: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(TZDateTime())
    revoked_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    group_id: Mapped[int | None] = mapped_column(Integer)
    mapping_state: Mapped[str] = mapped_column(String(16), default="PENDING")
    mapped_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    math_tick: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)

    cycle: Mapped["PolisCycle"] = relationship(back_populates="participant_links")
    participant: Mapped["Participant"] = relationship()


class PolisTablePlan(Base):
    __tablename__ = "polis_table_plans"
    __table_args__ = (
        UniqueConstraint(
            "cycle_id", "round_id", "mode", "mapping_hash", "table_size", "table_count", "seed"
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    assembly_id: Mapped[str] = mapped_column(
        ForeignKey("assemblies.id", ondelete="CASCADE"), index=True
    )
    cycle_id: Mapped[str] = mapped_column(
        ForeignKey("polis_cycles.id", ondelete="CASCADE"), index=True
    )
    round_id: Mapped[str] = mapped_column(ForeignKey("rounds.id", ondelete="CASCADE"), index=True)
    mode: Mapped[str] = mapped_column(String(16))
    seed: Mapped[str] = mapped_column(String(120))
    table_size: Mapped[int | None] = mapped_column(Integer)
    table_count: Mapped[int | None] = mapped_column(Integer)
    mapping_hash: Mapped[str] = mapped_column(String(64))
    preview_json: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="PREVIEW")
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    applied_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    applied_by: Mapped[str | None] = mapped_column(String(64))

    cycle: Mapped["PolisCycle"] = relationship(back_populates="table_plans")
    round: Mapped["Round"] = relationship()
