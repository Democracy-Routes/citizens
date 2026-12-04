# SPDX-FileCopyrightText: 2026 Philip <philip@decentsoftwa.re>
# SPDX-License-Identifier: AGPL-3.0-or-later
"""Repeated Polis cycles, with a lossless backfill of the legacy fields.

Revision ID: 0046
Revises: 0045
"""

import uuid

import sqlalchemy as sa
from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "polis_cycles",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "assembly_id", sa.String(length=36),
            sa.ForeignKey("assemblies.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("conversation_id", sa.String(length=120), unique=True),
        sa.Column("origin", sa.String(length=16), nullable=False),
        sa.Column("direction", sa.String(length=24), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("polis_url", sa.String(length=500)),
        sa.Column("polis_moderation_url", sa.String(length=500)),
        sa.Column("polis_report_url", sa.String(length=500)),
        sa.Column("round_id", sa.String(length=36), sa.ForeignKey("rounds.id", ondelete="SET NULL")),
        sa.Column(
            "result_snapshot_id", sa.String(length=36),
            sa.ForeignKey("polis_result_snapshots.id", ondelete="SET NULL"),
        ),
        sa.Column("pushed_at", sa.DateTime(timezone=True)),
        sa.Column("results_fetched_at", sa.DateTime(timezone=True)),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_polis_cycles_assembly_id", "polis_cycles", ["assembly_id"])
    op.create_index("ix_polis_cycles_status", "polis_cycles", ["status"])
    with op.batch_alter_table("assemblies") as batch:
        batch.add_column(sa.Column("active_polis_cycle_id", sa.String(length=36), nullable=True))
        batch.add_column(sa.Column("polis_published_url", sa.String(length=500), nullable=True))
    with op.batch_alter_table("statement_seeds") as batch:
        batch.add_column(
            sa.Column(
                "polis_cycle_id", sa.String(length=36),
                sa.ForeignKey("polis_cycles.id", ondelete="SET NULL"), nullable=True,
            )
        )
        batch.create_index("ix_statement_seeds_polis_cycle_id", ["polis_cycle_id"])
    with op.batch_alter_table("polis_result_snapshots") as batch:
        batch.add_column(
            sa.Column(
                "cycle_id", sa.String(length=36),
                sa.ForeignKey("polis_cycles.id", ondelete="SET NULL"), nullable=True,
            )
        )
        batch.create_index("ix_polis_result_snapshots_cycle_id", ["cycle_id"])

    bind = op.get_bind()
    legacy = list(bind.execute(sa.text(
        "select id, created_by, polis_conversation_id, polis_url, polis_moderation_url, "
        "polis_report_url, polis_pushed_at, polis_published_at, created_at "
        "from assemblies where polis_conversation_id is not null"
    )).mappings())
    for row in legacy:
        cycle_id = str(uuid.uuid4())
        now = row["created_at"]
        bind.execute(
            sa.text(
                "insert into polis_cycles "
                "(id, assembly_id, conversation_id, origin, direction, status, polis_url, "
                "polis_moderation_url, polis_report_url, pushed_at, created_at, updated_at) "
                "values (:id, :assembly_id, :conversation_id, 'CITIZENS', 'BIDIRECTIONAL', "
                "'ACTIVE', :url, :moderation_url, :report_url, :pushed_at, :created_at, :updated_at)"
            ),
            {
                "id": cycle_id, "assembly_id": row["id"],
                "conversation_id": row["polis_conversation_id"], "url": row["polis_url"],
                "moderation_url": row["polis_moderation_url"],
                "report_url": row["polis_report_url"], "pushed_at": row["polis_pushed_at"],
                "created_at": now, "updated_at": now,
            },
        )
        latest = bind.execute(
            sa.text(
                "select id from polis_result_snapshots where assembly_id = :assembly_id "
                "and conversation_id = :conversation_id and status = 'ready' "
                "order by fetched_at desc, id desc limit 1"
            ),
            {"assembly_id": row["id"], "conversation_id": row["polis_conversation_id"]},
        ).scalar_one_or_none()
        bind.execute(
            sa.text(
                "update polis_cycles set result_snapshot_id = :snapshot_id, "
                "results_fetched_at = (select max(fetched_at) from polis_result_snapshots "
                "where assembly_id = :assembly_id and conversation_id = :conversation_id) "
                "where id = :cycle_id"
            ),
            {"snapshot_id": latest, "assembly_id": row["id"],
             "conversation_id": row["polis_conversation_id"], "cycle_id": cycle_id},
        )
        bind.execute(
            sa.text(
                "update assemblies set active_polis_cycle_id = :cycle_id, "
                "polis_published_url = case when polis_published_at is not null "
                "then polis_url else polis_published_url end where id = :assembly_id"
            ),
            {"cycle_id": cycle_id, "assembly_id": row["id"]},
        )
        params = {"cycle_id": cycle_id, "assembly_id": row["id"],
                  "conversation_id": row["polis_conversation_id"]}
        bind.execute(sa.text(
            "update statement_seeds set polis_cycle_id = :cycle_id "
            "where assembly_id = :assembly_id and polis_conversation_id = :conversation_id"
        ), params)
        bind.execute(sa.text(
            "update polis_result_snapshots set cycle_id = :cycle_id "
            "where assembly_id = :assembly_id and conversation_id = :conversation_id"
        ), params)


def downgrade():
    with op.batch_alter_table("polis_result_snapshots") as batch:
        batch.drop_index("ix_polis_result_snapshots_cycle_id")
        batch.drop_column("cycle_id")
    with op.batch_alter_table("statement_seeds") as batch:
        batch.drop_index("ix_statement_seeds_polis_cycle_id")
        batch.drop_column("polis_cycle_id")
    with op.batch_alter_table("assemblies") as batch:
        batch.drop_column("polis_published_url")
        batch.drop_column("active_polis_cycle_id")
    op.drop_table("polis_cycles")
