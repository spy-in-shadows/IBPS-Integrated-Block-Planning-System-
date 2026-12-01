"""Initial schema: workspaces, datasets, plans, plan_audit_log.

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-01
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JsonType = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "workspaces",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("active_dataset_type", sa.String(32), nullable=False),
        sa.Column("plan_sequence", sa.Integer(), nullable=False),
        sa.Column("active_plan_id", sa.String(200), nullable=True),
        sa.Column("baseline_plan_id", sa.String(200), nullable=True),
        sa.Column("emergency_task", JsonType, nullable=True),
        sa.Column("cleaning_report", JsonType, nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_workspaces_updated_at", "workspaces", ["updated_at"])

    op.create_table(
        "datasets",
        sa.Column(
            "workspace_id", sa.String(64),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True,
        ),
        sa.Column("dataset_type", sa.String(32), nullable=False),
        sa.Column("tasks", JsonType, nullable=False),
        sa.Column("blocks", JsonType, nullable=False),
        sa.Column("trains", JsonType, nullable=False),
        sa.Column("goods", JsonType, nullable=False),
        sa.Column("loaded_at", sa.DateTime(), nullable=False),
    )

    op.create_table(
        "plans",
        sa.Column(
            "workspace_id", sa.String(64),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True,
        ),
        sa.Column("plan_id", sa.String(200), primary_key=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("horizon", sa.String(16), nullable=False),
        sa.Column("generated_at", sa.DateTime(), nullable=False),
        sa.Column("approved_by", sa.String(200), nullable=True),
        sa.Column("approved_at", sa.DateTime(), nullable=True),
        sa.Column("plan", JsonType, nullable=False),
        sa.Column("tasks", JsonType, nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_plans_status", "plans", ["status"])

    op.create_table(
        "plan_audit_log",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("workspace_id", sa.String(64), nullable=False),
        sa.Column("plan_id", sa.String(200), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("timestamp", sa.DateTime(), nullable=False),
        sa.Column("actor", sa.String(200), nullable=False),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("task_id", sa.String(200), nullable=True),
        sa.Column("before", JsonType, nullable=False),
        sa.Column("after", JsonType, nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["workspace_id", "plan_id"], ["plans.workspace_id", "plans.plan_id"], ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_plan_audit_log_plan", "plan_audit_log", ["workspace_id", "plan_id", "position"], unique=True,
    )


def downgrade() -> None:
    op.drop_index("ix_plan_audit_log_plan", table_name="plan_audit_log")
    op.drop_table("plan_audit_log")
    op.drop_index("ix_plans_status", table_name="plans")
    op.drop_table("plans")
    op.drop_table("datasets")
    op.drop_index("ix_workspaces_updated_at", table_name="workspaces")
    op.drop_table("workspaces")
