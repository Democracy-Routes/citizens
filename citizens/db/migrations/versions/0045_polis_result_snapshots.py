# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Versioned aggregate Polis result snapshots, deduplicated by content.

Revision ID: 0045
Revises: 0044
"""

import sqlalchemy as sa
from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "polis_result_snapshots",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "assembly_id",
            sa.String(length=36),
            sa.ForeignKey("assemblies.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("conversation_id", sa.String(length=120), nullable=False),
        sa.Column("schema_version", sa.String(length=40), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("math_tick", sa.Integer(), nullable=True),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.UniqueConstraint("assembly_id", "conversation_id", "content_hash"),
    )
    for name, columns in (
        ("ix_polis_result_snapshots_assembly_id", ["assembly_id"]),
        ("ix_polis_result_snapshots_conversation_id", ["conversation_id"]),
        ("ix_polis_result_snapshots_status", ["status"]),
        ("ix_polis_result_snapshots_fetched_at", ["fetched_at"]),
    ):
        op.create_index(name, "polis_result_snapshots", columns)
    with op.batch_alter_table("assemblies") as batch:
        batch.add_column(sa.Column("polis_published_snapshot_id", sa.String(length=36), nullable=True))


def downgrade():
    with op.batch_alter_table("assemblies") as batch:
        batch.drop_column("polis_published_snapshot_id")
    op.drop_table("polis_result_snapshots")
