# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Optional consented participant links and explicit Polis table plans.

Revision ID: 0047
Revises: 0046
"""

import sqlalchemy as sa
from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "polis_participant_links",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("assembly_id", sa.String(length=36), nullable=False),
        sa.Column("cycle_id", sa.String(length=36), nullable=False),
        sa.Column("participant_id", sa.String(length=36), nullable=False),
        sa.Column("xid_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column("xid_encrypted", sa.Text(), nullable=False),
        sa.Column("consent_method", sa.String(length=16), nullable=False),
        sa.Column("consent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("issued_by", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("group_id", sa.Integer()),
        sa.Column("mapping_state", sa.String(length=16), nullable=False),
        sa.Column("mapped_at", sa.DateTime(timezone=True)),
        sa.Column("math_tick", sa.Integer()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKey("assemblies.id", ondelete="CASCADE"),
        sa.ForeignKey("polis_cycles.id", ondelete="CASCADE"),
        sa.ForeignKey("participants.id", ondelete="CASCADE"),
        sa.UniqueConstraint("cycle_id", "participant_id"),
    )
    for name, columns in (
        ("ix_polis_participant_links_assembly_id", ["assembly_id"]),
        ("ix_polis_participant_links_cycle_id", ["cycle_id"]),
        ("ix_polis_participant_links_participant_id", ["participant_id"]),
        ("ix_polis_participant_links_xid_hash", ["xid_hash"]),
    ):
        op.create_index(name, "polis_participant_links", columns)

    op.create_table(
        "polis_table_plans",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("assembly_id", sa.String(length=36), nullable=False),
        sa.Column("cycle_id", sa.String(length=36), nullable=False),
        sa.Column("round_id", sa.String(length=36), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("seed", sa.String(length=120), nullable=False),
        sa.Column("table_size", sa.Integer()),
        sa.Column("table_count", sa.Integer()),
        sa.Column("mapping_hash", sa.String(length=64), nullable=False),
        sa.Column("preview_json", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("applied_at", sa.DateTime(timezone=True)),
        sa.Column("applied_by", sa.String(length=64)),
        sa.ForeignKey("assemblies.id", ondelete="CASCADE"),
        sa.ForeignKey("polis_cycles.id", ondelete="CASCADE"),
        sa.ForeignKey("rounds.id", ondelete="CASCADE"),
        sa.UniqueConstraint(
            "cycle_id", "round_id", "mode", "mapping_hash", "table_size", "table_count", "seed"
        ),
    )
    for name, columns in (
        ("ix_polis_table_plans_assembly_id", ["assembly_id"]),
        ("ix_polis_table_plans_cycle_id", ["cycle_id"]),
        ("ix_polis_table_plans_round_id", ["round_id"]),
    ):
        op.create_index(name, "polis_table_plans", columns)


def downgrade():
    op.drop_table("polis_table_plans")
    op.drop_table("polis_participant_links")
