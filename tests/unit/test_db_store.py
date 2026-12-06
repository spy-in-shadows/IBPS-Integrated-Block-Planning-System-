"""
Database layer (P14): URL handling, Alembic migrations and WorkspaceStore round trips.

Each test gets its own SQLite file under pytest's tmp_path.
"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import inspect

from app.core.clock import IST
from app.db import config as db_config
from app.db.store import MIGRATIONS_DIR, WorkspaceMeta, WorkspaceStore, run_migrations
from app.domain.models import PlanAuditEntry, PlanStatus
from app.services.state_service import StateService, WorkspaceRegistry

WS = "unit-store-ws-1"


@pytest.fixture
def store(tmp_path):
    s = WorkspaceStore(f"sqlite:///{tmp_path / 'store.db'}")
    yield s
    s.dispose()


@pytest.fixture(scope="module")
def solved_state():
    """A memory-only demo workspace (solved once) to copy plans and data from."""
    return StateService()


def _meta(state: StateService) -> WorkspaceMeta:
    return state._meta()


def _save_workspace(store: WorkspaceStore, state: StateService, ws: str = WS) -> None:
    store.replace_dataset(
        ws, _meta(state), state.tasks, state.blocks, state.trains, state.goods, resources=state.resources
    )
    for plan_id, plan in state.plans_registry.items():
        store.save_plan(ws, plan, tasks=state.plan_tasks_registry[plan_id])


# ---------------------------------------------------------------- config


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("postgres://u:p@h:5432/db", "postgresql+psycopg://u:p@h:5432/db"),
        ("postgresql://u:p@h/db?sslmode=require", "postgresql+psycopg://u:p@h/db?sslmode=require"),
        ("postgresql+psycopg://u@h/db", "postgresql+psycopg://u@h/db"),
        ("  sqlite:///tmp/x.db ", "sqlite:///tmp/x.db"),
    ],
)
def test_normalize_database_url(raw, expected):
    assert db_config.normalize_database_url(raw) == expected


def test_database_url_defaults_to_local_sqlite_file(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert db_config.database_url() == f"sqlite:///{db_config.REPO_ROOT / 'ibps.db'}"
    monkeypatch.setenv("DATABASE_URL", "   ")
    assert db_config.database_url().startswith("sqlite:///")
    monkeypatch.setenv("DATABASE_URL", "postgres://a@b/c")
    assert db_config.database_url() == "postgresql+psycopg://a@b/c"


def test_tests_run_on_a_temporary_sqlite_database():
    url = db_config.database_url()
    assert url.startswith("sqlite:///") and "ibps-test-db-" in url


def test_retention_and_auto_migrate_settings(monkeypatch):
    monkeypatch.delenv("IBPS_WORKSPACE_RETENTION_DAYS", raising=False)
    assert db_config.workspace_retention_days() == 30
    monkeypatch.setenv("IBPS_WORKSPACE_RETENTION_DAYS", "0")
    assert db_config.workspace_retention_days() == 0
    monkeypatch.setenv("IBPS_WORKSPACE_RETENTION_DAYS", "abc")
    with pytest.raises(ValueError):
        db_config.workspace_retention_days()
    monkeypatch.setenv("IBPS_DB_AUTO_MIGRATE", "0")
    assert db_config.auto_migrate_enabled() is False
    monkeypatch.delenv("IBPS_DB_AUTO_MIGRATE")
    assert db_config.auto_migrate_enabled() is True


# ------------------------------------------------------------ migrations


def test_migrations_create_schema_and_downgrade_cleanly(store):
    tables = set(inspect(store.engine).get_table_names())
    assert {"workspaces", "datasets", "plans", "plan_audit_log", "alembic_version"} <= tables

    from alembic import command
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    with store.engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "base")
    assert set(inspect(store.engine).get_table_names()) <= {"alembic_version"}

    run_migrations(store.engine)  # back to head, and idempotent
    run_migrations(store.engine)
    assert {"workspaces", "plans"} <= set(inspect(store.engine).get_table_names())


def test_models_match_migrations(store):
    """A model change without a matching Alembic migration fails here."""
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext

    from app.db.models import Base

    with store.engine.connect() as conn:
        assert compare_metadata(MigrationContext.configure(conn), Base.metadata) == []


def test_store_without_migrate_does_not_create_tables(tmp_path):
    s = WorkspaceStore(f"sqlite:///{tmp_path / 'bare.db'}", migrate=False)
    try:
        assert inspect(s.engine).get_table_names() == []
    finally:
        s.dispose()


# ------------------------------------------------------------ round trips


def test_round_trip_keeps_dataset_plans_status_and_audit(store, solved_state):
    _save_workspace(store, solved_state)
    plan = solved_state.optimized_plan.model_copy(deep=True)
    plan.status = PlanStatus.APPROVED
    plan.approved_by = "alice"
    plan.approved_at = datetime(2026, 12, 1, 9, 30, 15, 123456, tzinfo=IST)
    plan.audit_log = [
        PlanAuditEntry(timestamp=datetime(2026, 12, 1, 9, 0, tzinfo=IST), actor="bob", action="STATUS_CHANGE",
                       before={"status": "DRAFT"}, after={"status": "REVIEWED"}),
        PlanAuditEntry(timestamp=plan.approved_at, actor="alice", action="STATUS_CHANGE",
                       before={"status": "REVIEWED"}, after={"status": "APPROVED"}, note="ok"),
    ]
    store.save_plan(WS, plan)

    loaded = store.load_workspace(WS)
    assert loaded is not None
    assert loaded.meta.active_dataset_type == solved_state.active_dataset_type
    assert loaded.meta.plan_sequence == solved_state.plan_sequence
    assert loaded.meta.active_plan_id == solved_state.optimized_plan.plan_id
    assert loaded.meta.baseline_plan_id == solved_state.baseline_plan.plan_id
    assert loaded.meta.emergency_task == solved_state.emergency_task
    assert loaded.tasks == solved_state.tasks
    assert loaded.blocks == solved_state.blocks
    assert loaded.trains == solved_state.trains
    assert loaded.goods == solved_state.goods
    assert loaded.resources == solved_state.resources is not None  # P28: crew pools and machines
    assert [p.plan.plan_id for p in loaded.plans] == list(solved_state.plans_registry)

    stored = {p.plan.plan_id: p for p in loaded.plans}[plan.plan_id]
    assert stored.plan == plan  # assignments, metrics, status, approver and audit log
    assert stored.tasks == solved_state.plan_tasks_registry[plan.plan_id]


def test_audit_log_is_appended_not_duplicated(store, solved_state):
    _save_workspace(store, solved_state)
    plan = solved_state.optimized_plan.model_copy(deep=True)
    entry = PlanAuditEntry(timestamp=datetime(2026, 12, 1, tzinfo=IST), actor="a", action="PIN", task_id="T1")
    plan.audit_log = [entry]
    store.save_plan(WS, plan)
    store.save_plan(WS, plan)  # same plan again: no new rows
    plan.audit_log.append(entry.model_copy(update={"action": "UNPIN"}))
    store.save_plan(WS, plan)
    (stored,) = [p for p in store.load_workspace(WS).plans if p.plan.plan_id == plan.plan_id]
    assert [e.action for e in stored.plan.audit_log] == ["PIN", "UNPIN"]
    # Task snapshot is kept when save_plan is called without tasks.
    assert stored.tasks == solved_state.plan_tasks_registry[plan.plan_id]


def test_replace_dataset_drops_previous_plans_and_audit(store, solved_state):
    _save_workspace(store, solved_state)
    plan = solved_state.optimized_plan.model_copy(deep=True)
    plan.audit_log = [PlanAuditEntry(timestamp=datetime(2026, 12, 1, tzinfo=IST), actor="a", action="PIN")]
    store.save_plan(WS, plan)
    meta = WorkspaceMeta(active_dataset_type="user_uploaded", plan_sequence=0)
    store.replace_dataset(WS, meta, solved_state.tasks[:2], solved_state.blocks, [], [])
    loaded = store.load_workspace(WS)
    assert loaded.plans == [] and len(loaded.tasks) == 2 and loaded.trains == []
    assert loaded.meta.active_dataset_type == "user_uploaded"


def test_dataset_without_resources_loads_as_none(store, solved_state):
    """P28: a dataset stored without crew pools and machines (as before P28) loads with
    resources None, which plans without them."""
    meta = WorkspaceMeta(active_dataset_type="user_uploaded", plan_sequence=0)
    store.replace_dataset(WS, meta, solved_state.tasks[:2], solved_state.blocks, [], [])
    assert store.load_workspace(WS).resources is None


def test_save_plan_for_unknown_workspace_is_rejected(store, solved_state):
    with pytest.raises(ValueError):
        store.save_plan("never-stored-ws", solved_state.optimized_plan)
    assert store.load_workspace("never-stored-ws") is None
    assert store.has_workspace("never-stored-ws") is False


def test_delete_and_purge_idle_workspaces(store, solved_state, monkeypatch):
    _save_workspace(store, solved_state, "old-workspace-1")
    _save_workspace(store, solved_state, "new-workspace-1")
    _save_workspace(store, solved_state, "gone-workspace-1")
    store.delete_workspace("gone-workspace-1")
    assert store.load_workspace("gone-workspace-1") is None

    # Make "old" look untouched for 40 days.
    from app.db import store as store_module
    real_now = store_module._now
    monkeypatch.setattr(store_module, "_now", lambda: real_now() - timedelta(days=40))
    store.save_meta("old-workspace-1", _meta(solved_state))
    monkeypatch.setattr(store_module, "_now", real_now)

    assert store.purge_idle(0) == 0  # 0 = keep forever
    assert store.purge_idle(30) == 1
    assert store.load_workspace("old-workspace-1") is None
    assert store.load_workspace("new-workspace-1") is not None


# ------------------------------------------------------- StateService + store


def test_registry_rebuilds_evicted_workspace_from_store_without_solving(store, monkeypatch):
    registry = WorkspaceRegistry(store_factory=lambda: store)
    state = registry.get(WS)
    assert state.persistent
    plan = state.optimized_plan
    plan.status = PlanStatus.REVIEWED
    state.save_plan(plan)
    registry.clear()  # same as eviction or a restart

    def no_solving(*_a, **_k):
        raise AssertionError("a stored workspace must not be re-solved")

    monkeypatch.setattr(StateService, "_generate_initial_plans", no_solving)
    rebuilt = registry.get(WS)
    assert rebuilt is not state
    assert rebuilt.optimized_plan.plan_id == plan.plan_id
    assert rebuilt.optimized_plan.status == PlanStatus.REVIEWED
    assert rebuilt.baseline_plan.plan_id == state.baseline_plan.plan_id
    assert list(rebuilt.plans_registry) == list(state.plans_registry)
    assert rebuilt.tasks == state.tasks
    assert rebuilt.evaluator is not None


def test_memory_only_states_never_touch_the_store(store):
    assert StateService(read_only=True).persistent is False
    registry = WorkspaceRegistry(store_factory=lambda: store)
    assert registry.default.persistent is False
    assert store.has_workspace(WS) is False


def test_database_write_failure_keeps_request_working(store, caplog):
    registry = WorkspaceRegistry(store_factory=lambda: store)
    state = registry.get(WS)

    def broken(*_a, **_k):
        raise RuntimeError("db down")

    store.save_plan = broken  # type: ignore[method-assign]
    plan = state.optimized_plan
    plan.status = PlanStatus.REVIEWED
    with caplog.at_level("ERROR", logger="ibps.state"):
        state.save_plan(plan)  # logged, not raised
    assert "Could not persist" in caplog.text
    assert state.optimized_plan.status == PlanStatus.REVIEWED
