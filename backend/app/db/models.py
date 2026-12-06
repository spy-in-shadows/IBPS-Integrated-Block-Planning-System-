"""
SQLAlchemy 2 tables for persisted workspace state.

- ``workspaces``: one row per browser workspace (active dataset type, plan counter,
  which plan is active / baseline, the emergency task and the latest cleaning report).
- ``datasets``: the workspace's current tasks, blocks, trains, goods and resource pools (JSON).
- ``plans``: every registered plan version, its status, the full plan as JSON
  (assignments, metrics, pins, block windows) and the task snapshot it was solved on.
- ``plan_audit_log``: one row per planner action on a plan, oldest first.
- ``users``: login accounts (username, bcrypt password hash, role PLANNER or VIEWER).

The schema is created and changed only by Alembic (backend/migrations).
"""

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import JSON, DateTime, ForeignKeyConstraint, Index, Integer, String, Text, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from app.core.clock import IST, to_ist

# JSONB on PostgreSQL, plain JSON (text) on SQLite.
JsonType = JSON().with_variant(JSONB(), "postgresql")


class ISTDateTime(TypeDecorator):
    """A timestamp column holding IST wall-clock time; Python sees IST-aware datetimes.

    The column itself stays ``TIMESTAMP WITHOUT TIME ZONE`` (no migration needed, and
    SQLite has no time zone type). Aware values are converted to IST before they are
    written; values read back get the Asia/Kolkata zone attached.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return to_ist(value).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=IST) if value.tzinfo is None else value.astimezone(IST)


class Base(DeclarativeBase):
    pass


class WorkspaceRow(Base):
    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    active_dataset_type: Mapped[str] = mapped_column(String(32))
    plan_sequence: Mapped[int] = mapped_column(Integer, default=0)
    active_plan_id: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    baseline_plan_id: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    emergency_task: Mapped[Optional[Any]] = mapped_column(JsonType, nullable=True)
    cleaning_report: Mapped[Optional[Any]] = mapped_column(JsonType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(ISTDateTime)
    updated_at: Mapped[datetime] = mapped_column(ISTDateTime, index=True)


class DatasetRow(Base):
    __tablename__ = "datasets"

    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    dataset_type: Mapped[str] = mapped_column(String(32))
    tasks: Mapped[Any] = mapped_column(JsonType)
    blocks: Mapped[Any] = mapped_column(JsonType)
    trains: Mapped[Any] = mapped_column(JsonType)
    goods: Mapped[Any] = mapped_column(JsonType)
    # Crew pools and named machines (P28); NULL for datasets stored before P28.
    resources: Mapped[Optional[Any]] = mapped_column(JsonType, nullable=True)
    loaded_at: Mapped[datetime] = mapped_column(ISTDateTime)


class PlanRow(Base):
    __tablename__ = "plans"

    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    plan_id: Mapped[str] = mapped_column(String(200), primary_key=True)
    # Registration order inside the workspace (plan list order).
    position: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(16), index=True)
    horizon: Mapped[str] = mapped_column(String(16))
    generated_at: Mapped[datetime] = mapped_column(ISTDateTime)
    approved_by: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    approved_at: Mapped[Optional[datetime]] = mapped_column(ISTDateTime, nullable=True)
    # Full BlockPlan JSON without the audit log (that lives in plan_audit_log).
    plan: Mapped[Any] = mapped_column(JsonType)
    # Task snapshot the plan was solved on (needed to review/re-optimise it later).
    tasks: Mapped[Any] = mapped_column(JsonType)
    updated_at: Mapped[datetime] = mapped_column(ISTDateTime)


class PlanAuditRow(Base):
    __tablename__ = "plan_audit_log"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "plan_id"], ["plans.workspace_id", "plans.plan_id"], ondelete="CASCADE"
        ),
        Index("ix_plan_audit_log_plan", "workspace_id", "plan_id", "position", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = mapped_column(String(64))
    plan_id: Mapped[str] = mapped_column(String(200))
    position: Mapped[int] = mapped_column(Integer)
    timestamp: Mapped[datetime] = mapped_column(ISTDateTime)
    actor: Mapped[str] = mapped_column(String(200))
    action: Mapped[str] = mapped_column(String(64))
    task_id: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    before: Mapped[Any] = mapped_column(JsonType)
    after: Mapped[Any] = mapped_column(JsonType)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)


class UserRow(Base):
    __tablename__ = "users"

    username: Mapped[str] = mapped_column(String(80), primary_key=True)
    display_name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    role: Mapped[str] = mapped_column(String(16))
    password_hash: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(ISTDateTime)
    updated_at: Mapped[datetime] = mapped_column(ISTDateTime)
