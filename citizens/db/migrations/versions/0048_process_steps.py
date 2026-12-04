# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Linear process steps joining Citizens rounds and Polis cycles.

Revision ID: 0048
Revises: 0047
"""

import sqlalchemy as sa
from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "process_steps",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("assembly_id", sa.String(length=36), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("type", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("configuration_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("round_id", sa.String(length=36), nullable=True),
        sa.Column("cycle_id", sa.String(length=36), nullable=True),
        sa.Column("source_snapshot_id", sa.String(length=36), nullable=True),
        sa.Column("activated_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKey("assemblies.id", ondelete="CASCADE"),
        sa.ForeignKey("polis_cycles.id", ondelete="SET NULL"),
        sa.ForeignKey("polis_result_snapshots.id", ondelete="SET NULL"),
        sa.ForeignKey("rounds.id", ondelete="SET NULL"),
        sa.UniqueConstraint("assembly_id", "position"),
        sa.UniqueConstraint("cycle_id"),
        sa.UniqueConstraint("round_id"),
    )
    op.create_index("ix_process_steps_assembly_id", "process_steps", ["assembly_id"])
    op.create_index("ix_process_steps_status", "process_steps", ["status"])


def downgrade():
    op.drop_table("process_steps")
