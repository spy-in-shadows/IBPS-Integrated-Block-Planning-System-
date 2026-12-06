"""
WorkspaceStore - reads and writes workspace state to the database.

StateService keeps working in memory (the solver never touches the DB). After each
change it calls this store so the change survives an API restart:

- ``replace_dataset``: a dataset load / upload / reset. Drops the workspace's old
  plans and audit rows and writes the new dataset.
- ``save_plan``: a plan was registered or changed (status, pins, moves). Upserts the
  plan row and appends audit entries not yet stored.
- ``save_meta``: the workspace row only (active plan, plan counter, emergency task).
- ``load_workspace``: everything above, for rebuilding a StateService.

Each method runs in its own transaction.
"""

import logging
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import create_engine, delete, event, func, select
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import Session, sessionmaker

from app.core.clock import now_ist
from app.db.config import auto_migrate_enabled, database_url
from app.db.models import DatasetRow, PlanAuditRow, PlanRow, WorkspaceRow
from app.domain.models import (
    BlockPlan,
    BlockWindow,
    GoodsForecast,
    MaintenanceTask,
    PlanAuditEntry,
    ResourcePools,
    TrainMovement,
)

logger = logging.getLogger("ibps.db")

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "migrations"


def _dump(models) -> List[Dict[str, Any]]:
    return [m.model_dump(mode="json") for m in models]


def _now() -> datetime:
    return now_ist()


@dataclass
class WorkspaceMeta:
    """Workspace-level fields stored in the ``workspaces`` row."""
    active_dataset_type: str
    plan_sequence: int
    active_plan_id: Optional[str] = None
    baseline_plan_id: Optional[str] = None
    emergency_task: Optional[MaintenanceTask] = None
    cleaning_report: Optional[Dict[str, Any]] = None


@dataclass
class StoredPlan:
    plan: BlockPlan
    tasks: List[MaintenanceTask]


@dataclass
class StoredWorkspace:
    meta: WorkspaceMeta
    tasks: List[MaintenanceTask]
    blocks: List[BlockWindow]
    trains: List[TrainMovement]
    goods: List[GoodsForecast]
    plans: List[StoredPlan] = field(default_factory=list)  # registration order
    resources: Optional[ResourcePools] = None


def create_db_engine(url: str) -> Engine:
    """Engine for ``url``. SQLite gets a busy timeout, cross-thread use and FK cascades."""
    parsed = make_url(url)
    if parsed.get_backend_name() == "sqlite":
        if parsed.database and parsed.database != ":memory:":
            Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record):  # pragma: no cover - trivial
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        return engine
    return create_engine(url, pool_pre_ping=True)


def run_migrations(engine: Engine) -> None:
    """Upgrade the database behind ``engine`` to the newest Alembic revision."""
    from alembic import command
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    with engine.begin() as connection:
        cfg.attributes["connection"] = connection
        command.upgrade(cfg, "head")


class WorkspaceStore:
    def __init__(self, url: str, migrate: bool = True):
        self.url = url
        self.engine = create_db_engine(url)
        if migrate:
            run_migrations(self.engine)
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)

    def dispose(self) -> None:
        self.engine.dispose()

    def transaction(self):
        """A session inside one transaction (``with store.transaction() as session:``).

        Used by modules that keep their own tables in this database (app.auth.users).
        """
        return self._sessions.begin()

    # ------------------------------------------------------------------ writes

    @staticmethod
    def _write_meta(session: Session, workspace_id: str, meta: WorkspaceMeta) -> None:
        now = _now()
        row = session.get(WorkspaceRow, workspace_id)
        if row is None:
            row = WorkspaceRow(id=workspace_id, created_at=now)
            session.add(row)
        row.active_dataset_type = meta.active_dataset_type
        row.plan_sequence = meta.plan_sequence
        row.active_plan_id = meta.active_plan_id
        row.baseline_plan_id = meta.baseline_plan_id
        row.emergency_task = meta.emergency_task.model_dump(mode="json") if meta.emergency_task else None
        row.cleaning_report = meta.cleaning_report
        row.updated_at = now
        session.flush()

    def save_meta(self, workspace_id: str, meta: WorkspaceMeta) -> None:
        with self._sessions.begin() as session:
            self._write_meta(session, workspace_id, meta)

    def replace_dataset(
        self,
        workspace_id: str,
        meta: WorkspaceMeta,
        tasks: List[MaintenanceTask],
        blocks: List[BlockWindow],
        trains: List[TrainMovement],
        goods: List[GoodsForecast],
        resources: Optional[ResourcePools] = None,
    ) -> None:
        """Store a freshly loaded dataset and drop every plan of the previous one."""
        with self._sessions.begin() as session:
            self._write_meta(session, workspace_id, meta)
            session.execute(delete(PlanAuditRow).where(PlanAuditRow.workspace_id == workspace_id))
            session.execute(delete(PlanRow).where(PlanRow.workspace_id == workspace_id))
            row = session.get(DatasetRow, workspace_id)
            if row is None:
                row = DatasetRow(workspace_id=workspace_id)
                session.add(row)
            row.dataset_type = meta.active_dataset_type
            row.tasks = _dump(tasks)
            row.blocks = _dump(blocks)
            row.trains = _dump(trains)
            row.goods = _dump(goods)
            row.resources = resources.model_dump(mode="json") if resources is not None else None
            row.loaded_at = _now()

    def save_plan(
        self,
        workspace_id: str,
        plan: BlockPlan,
        tasks: Optional[List[MaintenanceTask]] = None,
        meta: Optional[WorkspaceMeta] = None,
    ) -> None:
        """Upsert ``plan`` and append its new audit entries.

        ``tasks`` replaces the stored task snapshot (given when the plan is registered);
        ``None`` keeps the stored one. ``meta`` also updates the workspace row.
        """
        with self._sessions.begin() as session:
            if meta is not None:
                self._write_meta(session, workspace_id, meta)
            elif session.get(WorkspaceRow, workspace_id) is None:
                raise ValueError(f"Workspace '{workspace_id}' is not stored; save its dataset first.")
            now = _now()
            row = session.get(PlanRow, (workspace_id, plan.plan_id))
            if row is None:
                last = session.scalar(
                    select(func.max(PlanRow.position)).where(PlanRow.workspace_id == workspace_id)
                )
                row = PlanRow(
                    workspace_id=workspace_id,
                    plan_id=plan.plan_id,
                    position=(last if last is not None else -1) + 1,
                    tasks=_dump(tasks or []),
                )
                session.add(row)
            elif tasks is not None:
                row.tasks = _dump(tasks)
            row.status = plan.status.value
            row.horizon = plan.horizon.value
            row.generated_at = plan.generated_at
            row.approved_by = plan.approved_by
            row.approved_at = plan.approved_at
            row.plan = plan.model_dump(mode="json", exclude={"audit_log"})
            row.updated_at = now
            session.flush()

            stored = session.scalar(
                select(func.count()).select_from(PlanAuditRow).where(
                    PlanAuditRow.workspace_id == workspace_id, PlanAuditRow.plan_id == plan.plan_id
                )
            ) or 0
            # The audit log is append-only, so only entries past the stored count are new.
            for position, entry in enumerate(plan.audit_log[stored:], start=stored):
                dumped = entry.model_dump(mode="json", include={"before", "after"})
                session.add(PlanAuditRow(
                    workspace_id=workspace_id,
                    plan_id=plan.plan_id,
                    position=position,
                    timestamp=entry.timestamp,
                    actor=entry.actor,
                    action=entry.action,
                    task_id=entry.task_id,
                    before=dumped["before"],
                    after=dumped["after"],
                    note=entry.note,
                ))
            ws = session.get(WorkspaceRow, workspace_id)
            ws.updated_at = now

    def delete_workspace(self, workspace_id: str) -> None:
        with self._sessions.begin() as session:
            self._delete(session, [workspace_id])

    @staticmethod
    def _delete(session: Session, ids: List[str]) -> None:
        if not ids:
            return
        session.execute(delete(PlanAuditRow).where(PlanAuditRow.workspace_id.in_(ids)))
        session.execute(delete(PlanRow).where(PlanRow.workspace_id.in_(ids)))
        session.execute(delete(DatasetRow).where(DatasetRow.workspace_id.in_(ids)))
        session.execute(delete(WorkspaceRow).where(WorkspaceRow.id.in_(ids)))

    def purge_idle(self, days: int) -> int:
        """Delete workspaces not changed for ``days`` days. Returns how many were deleted."""
        if days <= 0:
            return 0
        cutoff = _now() - timedelta(days=days)
        with self._sessions.begin() as session:
            ids = list(session.scalars(select(WorkspaceRow.id).where(WorkspaceRow.updated_at < cutoff)))
            self._delete(session, ids)
            return len(ids)

    # ------------------------------------------------------------------- reads

    def has_workspace(self, workspace_id: str) -> bool:
        with self._sessions() as session:
            return session.get(WorkspaceRow, workspace_id) is not None

    def load_workspace(self, workspace_id: str) -> Optional[StoredWorkspace]:
        """Everything needed to rebuild the workspace, or None if it was never stored."""
        with self._sessions() as session:
            ws = session.get(WorkspaceRow, workspace_id)
            ds = session.get(DatasetRow, workspace_id)
            if ws is None or ds is None:
                return None
            meta = WorkspaceMeta(
                active_dataset_type=ws.active_dataset_type,
                plan_sequence=ws.plan_sequence,
                active_plan_id=ws.active_plan_id,
                baseline_plan_id=ws.baseline_plan_id,
                emergency_task=MaintenanceTask.model_validate(ws.emergency_task) if ws.emergency_task else None,
                cleaning_report=ws.cleaning_report,
            )
            audits: Dict[str, List[PlanAuditEntry]] = {}
            for a in session.scalars(
                select(PlanAuditRow)
                .where(PlanAuditRow.workspace_id == workspace_id)
                .order_by(PlanAuditRow.plan_id, PlanAuditRow.position)
            ):
                audits.setdefault(a.plan_id, []).append(PlanAuditEntry(
                    timestamp=a.timestamp, actor=a.actor, action=a.action, task_id=a.task_id,
                    before=a.before or {}, after=a.after or {}, note=a.note,
                ))
            plans = []
            for p in session.scalars(
                select(PlanRow).where(PlanRow.workspace_id == workspace_id).order_by(PlanRow.position)
            ):
                plan = BlockPlan.model_validate({**p.plan, "audit_log": []})
                plan.audit_log = audits.get(p.plan_id, [])
                plans.append(StoredPlan(plan=plan, tasks=[MaintenanceTask.model_validate(t) for t in p.tasks]))
            return StoredWorkspace(
                meta=meta,
                tasks=[MaintenanceTask.model_validate(t) for t in ds.tasks],
                blocks=[BlockWindow.model_validate(b) for b in ds.blocks],
                trains=[TrainMovement.model_validate(t) for t in ds.trains],
                goods=[GoodsForecast.model_validate(g) for g in ds.goods],
                plans=plans,
                resources=ResourcePools.model_validate(ds.resources) if ds.resources is not None else None,
            )


_store: Optional[WorkspaceStore] = None
_store_lock = threading.Lock()


def get_store() -> WorkspaceStore:
    """Process-wide store for ``DATABASE_URL``; created (and migrated) on first use."""
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                url = database_url()
                logger.info("Opening database %s", make_url(url).render_as_string(hide_password=True))
                _store = WorkspaceStore(url, migrate=auto_migrate_enabled())
    return _store


def reset_store() -> None:
    """Close the current store so the next ``get_store()`` re-reads ``DATABASE_URL``."""
    global _store
    with _store_lock:
        if _store is not None:
            _store.dispose()
        _store = None
