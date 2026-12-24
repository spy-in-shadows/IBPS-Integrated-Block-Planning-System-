"""
State Service - In-Memory Deterministic State Manager.
Maintains active dataset, current baseline & optimized plans, and adapters.

State is kept per *workspace* so one visitor's upload or reset never changes what
another visitor sees. The browser sends a random ``X-Workspace-Id`` header; the
API layer resolves it to a ``StateService`` through ``WorkspaceRegistry`` and
binds it to the current request with ``bind_state``. Requests without the header
use a shared, read-only default workspace (the demo fixture).

Workspaces created through the registry are persisted (``app.db.store``): every
dataset load, plan registration and plan change is written to the database, and a
workspace that is not in memory (evicted, or the API restarted) is rebuilt from it.
The solver still runs in memory. The read-only default workspace and StateService
objects built directly (tests, CLI) have no store and stay memory-only.
"""

from collections import OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple
import hashlib
import logging
import re
import threading
import time
import uuid

from app.domain.models import (
    MaintenanceTask,
    BlockWindow,
    TrainMovement,
    GoodsForecast,
    BlockPlan,
    ResourcePools,
)
from app.core.clock import now_ist
from app.config import settings
from app.domain.enums import PlanHorizon
from app.data.durg_nagpur import DATASET_ID as DURG_NAGPUR, get_durg_nagpur_data
from app.data.generator import (
    generate_full_synthetic_dataset,
    generate_full_synthetic_resources,
    get_demo_fixture_data,
    get_demo_fixture_resources,
)
from app.scoring.priority_engine import PriorityEngine
from app.optimization.baseline import BaselineScheduler
from app.optimization.horizon import scope_for_horizon
from app.optimization.optimizer import BlockPlanOptimizer
from app.metrics.evaluator import MetricsEvaluator
from app.adapters.synthetic import (
    SyntheticTMSAdapter,
    SyntheticSMMSAdapter,
    SyntheticTDMSAdapter,
    SyntheticCOAAdapter,
)
from app.db.store import StoredWorkspace, WorkspaceMeta, WorkspaceStore, get_store

logger = logging.getLogger("ibps.state")


# ---------------------------------------------------------------------------
# Initial plans of the built-in datasets, shared by all workspaces of this process
# ---------------------------------------------------------------------------

_CACHEABLE_DATASETS = ("demo_fixture", "full_dataset", DURG_NAGPUR)
_INITIAL_PLAN_CACHE: Dict[str, Tuple[BlockPlan, BlockPlan]] = {}
_INITIAL_PLAN_CACHE_LOCK = threading.Lock()


def _initial_plans_key(scope, trains, goods, config, block_timing, resources=None) -> str:
    """Fingerprint of everything the initial plans depend on: data, horizon and solver settings."""
    digest = hashlib.sha256()
    for item in (*scope.tasks, *scope.blocks, *trains, *goods):
        digest.update(item.model_dump_json().encode())
    digest.update((resources.model_dump_json() if resources is not None else "no-resources").encode())
    digest.update(f"{scope.start}|{scope.end}|{block_timing}".encode())
    digest.update((config or settings).model_dump_json().encode())
    return digest.hexdigest()


def _with_fresh_id(plan: BlockPlan) -> BlockPlan:
    prefix = plan.plan_id.rsplit("-", 1)[0]
    return plan.model_copy(
        deep=True, update={"plan_id": f"{prefix}-{uuid.uuid4().hex[:6].upper()}", "generated_at": now_ist()}
    )


def _cached_initial_plans(key: str) -> Optional[Tuple[BlockPlan, BlockPlan]]:
    with _INITIAL_PLAN_CACHE_LOCK:
        cached = _INITIAL_PLAN_CACHE.get(key)
    if cached is None:
        return None
    return _with_fresh_id(cached[0]), _with_fresh_id(cached[1])


def _store_initial_plans(key: str, baseline: BlockPlan, optimized: BlockPlan) -> None:
    with _INITIAL_PLAN_CACHE_LOCK:
        _INITIAL_PLAN_CACHE[key] = (baseline.model_copy(deep=True), optimized.model_copy(deep=True))


class StateService:
    """In-memory state for one workspace. Every mutation runs under ``self._lock``."""

    def __init__(
        self,
        read_only: bool = False,
        workspace_id: Optional[str] = None,
        store: Optional[WorkspaceStore] = None,
        _initialize: bool = True,
    ):
        self._lock = threading.RLock()
        self.read_only: bool = read_only
        # Persistence: both set -> every change is written to the database.
        self.workspace_id: Optional[str] = workspace_id
        self._store: Optional[WorkspaceStore] = store if workspace_id else None
        # True while a dataset (re)load registers its initial plans; they are
        # written together with the dataset at the end of the load.
        self._bulk_loading: bool = False
        self.active_dataset_type: str = "demo_fixture"
        self.tasks: List[MaintenanceTask] = []
        self.blocks: List[BlockWindow] = []
        self.trains: List[TrainMovement] = []
        self.goods: List[GoodsForecast] = []
        # Department crew pools and named machines shared by all blocks (P28). None = none
        # (a dataset stored before P28): only each block's own crew limit applies.
        self.resources: Optional[ResourcePools] = None
        self.emergency_task: Optional[MaintenanceTask] = None

        # Adapters
        self.tms_adapter = SyntheticTMSAdapter()
        self.smms_adapter = SyntheticSMMSAdapter()
        self.tdms_adapter = SyntheticTDMSAdapter()
        self.coa_adapter = SyntheticCOAAdapter()

        # Cached Plans, Plan Registry & Evaluator
        self.baseline_plan: Optional[BlockPlan] = None
        self.optimized_plan: Optional[BlockPlan] = None
        self.plans_registry: Dict[str, BlockPlan] = {}
        self.plan_tasks_registry: Dict[str, List[MaintenanceTask]] = {}
        self.plan_sequence: int = 0
        self.latest_cleaning_report: Optional[Dict[str, Any]] = None
        self.evaluator: Optional[MetricsEvaluator] = None
        self.priority_engine = PriorityEngine()

        # Initialize with demo fixture
        if _initialize:
            self.load_dataset("demo_fixture")

    @classmethod
    def from_stored(cls, workspace_id: str, store: WorkspaceStore, stored: StoredWorkspace) -> "StateService":
        """Rebuild a workspace from the database without running the solver."""
        state = cls(workspace_id=workspace_id, store=store, _initialize=False)
        meta = stored.meta
        state.active_dataset_type = meta.active_dataset_type
        state.plan_sequence = meta.plan_sequence
        state.emergency_task = meta.emergency_task
        state.latest_cleaning_report = meta.cleaning_report
        state.tasks, state.blocks, state.trains, state.goods = stored.tasks, stored.blocks, stored.trains, stored.goods
        state.resources = stored.resources
        state._wire_dataset()
        for sp in stored.plans:
            state.plans_registry[sp.plan.plan_id] = sp.plan
            state.plan_tasks_registry[sp.plan.plan_id] = sp.tasks
        state.optimized_plan = state.plans_registry.get(meta.active_plan_id) if meta.active_plan_id else None
        state.baseline_plan = state.plans_registry.get(meta.baseline_plan_id) if meta.baseline_plan_id else None
        return state

    # ---------------------------------------------------------------- persistence

    @property
    def persistent(self) -> bool:
        return self._store is not None

    def _meta(self) -> WorkspaceMeta:
        def registered_id(plan: Optional[BlockPlan]) -> Optional[str]:
            return plan.plan_id if plan is not None and plan.plan_id in self.plans_registry else None

        return WorkspaceMeta(
            active_dataset_type=self.active_dataset_type,
            plan_sequence=self.plan_sequence,
            active_plan_id=registered_id(self.optimized_plan),
            baseline_plan_id=registered_id(self.baseline_plan),
            emergency_task=self.emergency_task,
            cleaning_report=self.latest_cleaning_report,
        )

    def _persist(self, what: str, fn: Callable[[WorkspaceStore], None]) -> None:
        """Run a store write. A DB failure is logged; the in-memory state stays usable."""
        if self._store is None or self._bulk_loading:
            return
        try:
            fn(self._store)
        except Exception:
            logger.exception("Could not persist %s for workspace %s", what, self.workspace_id)

    def _persist_dataset(self) -> None:
        """Write the whole workspace: dataset, meta and every registered plan."""
        def write(store: WorkspaceStore) -> None:
            store.replace_dataset(
                self.workspace_id, self._meta(), self.tasks, self.blocks, self.trains, self.goods,
                resources=self.resources,
            )
            for plan_id, plan in self.plans_registry.items():
                store.save_plan(self.workspace_id, plan, tasks=self.plan_tasks_registry.get(plan_id, []))

        self._persist("dataset", write)

    def save_plan(self, plan: BlockPlan) -> None:
        """Persist an in-place change to a registered plan (status, pins, moves, audit log)."""
        with self._lock:
            if plan.plan_id not in self.plans_registry:
                return
            self._persist(f"plan {plan.plan_id}", lambda store: store.save_plan(self.workspace_id, plan))

    def _wire_dataset(self) -> None:
        """Point adapters and the evaluator at the current dataset. Caller holds the lock."""
        self.tms_adapter.set_tasks(self.tasks)
        self.smms_adapter.set_tasks(self.tasks)
        self.tdms_adapter.set_tasks(self.tasks)
        self.coa_adapter.set_data(self.blocks, self.trains, self.goods)
        self.evaluator = MetricsEvaluator(self.tasks, self.blocks, self.trains, self.goods)

    @classmethod
    def get_instance(cls) -> "StateService":
        """Return the shared read-only default workspace."""
        return workspace_registry.default

    def load_dataset(self, dataset_type: str = "demo_fixture") -> None:
        """Loads and scores dataset, resetting plan caches."""
        with self._lock:
            self.active_dataset_type = dataset_type
            self.baseline_plan = None
            self.optimized_plan = None
            self.plans_registry.clear()
            self.plan_tasks_registry.clear()
            self.plan_sequence = 0
            self.latest_cleaning_report = None
            if dataset_type == "full_dataset":
                t, b, tr, g = generate_full_synthetic_dataset(seed=42)
                _, _, _, _, em = get_demo_fixture_data()
                self.tasks = t
                self.blocks = b
                self.trains = tr
                self.goods = g
                self.resources = generate_full_synthetic_resources()
                self.emergency_task = em
            elif dataset_type == DURG_NAGPUR:
                self.tasks, self.blocks, self.resources = get_durg_nagpur_data()
                self.trains, self.goods = [], []
                self.emergency_task = None
            else:
                t, b, tr, g, em = get_demo_fixture_data()
                self.tasks = t
                self.blocks = b
                self.trains = tr
                self.goods = g
                self.resources = get_demo_fixture_resources()
                self.emergency_task = em

            # Score all tasks
            self.priority_engine.score_all(self.tasks)
            if self.emergency_task:
                self.priority_engine.score_task(self.emergency_task)

            # Adapters and evaluator
            self._wire_dataset()

            # Pre-generate deterministic baseline & optimized plans
            self._generate_initial_plans_and_persist()

    def _generate_initial_plans_and_persist(self) -> None:
        """Solve the initial plans, then write dataset + plans in one go. Caller holds the lock."""
        self._bulk_loading = True
        try:
            self._generate_initial_plans()
        finally:
            self._bulk_loading = False
        self._persist_dataset()

    def _generate_initial_plans(self) -> None:
        """Computes baseline and optimized plans deterministically. Caller holds the lock.

        Both cover the default WEEKLY horizon (7 days from midnight of the first block's day).

        On the demo fixture the optimized plan uses the "fixed_windows" profile (balanced
        weights, whole-window possessions: the benchmark's setting), so the screens show the
        numbers of the benchmark's demo-fixture row without a manual step. Every optimal plan
        of the fixture has the same KPIs, so this does not depend on the solver's tie-breaks.
        Other datasets keep the default profile (flexible block timing).
        """
        scope = scope_for_horizon(self.tasks, self.blocks, PlanHorizon.WEEKLY)
        if self.active_dataset_type == "demo_fixture":
            # Imported here: plan_service imports this module.
            from app.services.plan_service import _profile_settings

            config, _, block_timing = _profile_settings("fixed_windows")
        else:
            config, block_timing = None, None

        # The built-in datasets are the same for every workspace, so their initial plans are
        # solved once per process and copied (fresh plan ids) into each new workspace. That
        # keeps a first visit fast. Uploaded data is always solved.
        cache_key = None
        if self.active_dataset_type in _CACHEABLE_DATASETS:
            cache_key = _initial_plans_key(scope, self.trains, self.goods, config, block_timing, self.resources)
            cached = _cached_initial_plans(cache_key)
            if cached is not None:
                baseline, optimized = cached
                self.baseline_plan = self.register_plan(baseline, tasks=scope.tasks)
                self.optimized_plan = self.register_plan(optimized, tasks=scope.tasks, make_active=True)
                return

        evaluator = MetricsEvaluator(scope.tasks, scope.blocks, self.trains, self.goods)

        # 1. Baseline
        baseline_scheduler = BaselineScheduler(
            scope.tasks, scope.blocks, self.trains, self.goods, resources=self.resources
        )
        self.baseline_plan = baseline_scheduler.solve(horizon=PlanHorizon.WEEKLY)
        self.baseline_plan.plan_start, self.baseline_plan.horizon_end = scope.start, scope.end
        evaluator.evaluate_plan(self.baseline_plan)

        # 2. Optimized
        optimizer = BlockPlanOptimizer(
            scope.tasks, scope.blocks, self.trains, self.goods, config=config, resources=self.resources
        )
        self.optimized_plan = optimizer.solve(
            horizon=PlanHorizon.WEEKLY, enable_objective=True, block_timing=block_timing
        )
        self.optimized_plan.plan_start, self.optimized_plan.horizon_end = scope.start, scope.end
        evaluator.evaluate_plan(self.optimized_plan)

        if cache_key is not None:
            _store_initial_plans(cache_key, self.baseline_plan, self.optimized_plan)
        self.register_plan(self.baseline_plan, tasks=scope.tasks)
        self.register_plan(self.optimized_plan, tasks=scope.tasks, make_active=True)

    def set_user_dataset(
        self,
        tasks: List[MaintenanceTask],
        blocks: Optional[List[BlockWindow]] = None,
        trains: Optional[List[TrainMovement]] = None,
        goods: Optional[List[GoodsForecast]] = None,
        report: Optional[Dict[str, Any]] = None,
        resources: Optional[ResourcePools] = None,
    ) -> None:
        """Applies user-uploaded CSV dataset to state, recalculates priority and initial plans.

        `resources` replaces the crew pools and machines; None keeps the current ones (as
        for blocks and trains). The caller has checked every task's machines against them.
        """
        with self._lock:
            self.active_dataset_type = "user_uploaded"
            self.baseline_plan = None
            self.optimized_plan = None
            self.plans_registry.clear()
            self.plan_tasks_registry.clear()
            self.plan_sequence = 0
            self.emergency_task = None
            self.tasks = tasks
            if blocks is not None and len(blocks) > 0:
                self.blocks = blocks
            if trains is not None and len(trains) > 0:
                self.trains = trains
            if goods is not None:
                self.goods = goods
            if resources is not None:
                self.resources = resources

            # Score all tasks
            self.priority_engine.score_all(self.tasks)
            self.latest_cleaning_report = report

            # Adapters and evaluator
            self._wire_dataset()

            # Re-generate initial plans
            self._generate_initial_plans_and_persist()

    def get_plan_by_id(self, plan_id: str) -> Optional[BlockPlan]:
        """Retrieves a plan from the registry or current active plans."""
        if plan_id in self.plans_registry:
            return self.plans_registry[plan_id]
        if self.optimized_plan and self.optimized_plan.plan_id == plan_id:
            return self.optimized_plan
        if self.baseline_plan and self.baseline_plan.plan_id == plan_id:
            return self.baseline_plan
        return None

    def register_plan(
        self,
        plan: BlockPlan,
        tasks: Optional[List[MaintenanceTask]] = None,
        make_active: bool = False,
        make_baseline: bool = False,
    ) -> BlockPlan:
        """Persist a plan version and the task snapshot used to produce it."""
        with self._lock:
            self.plans_registry[plan.plan_id] = plan
            self.plan_tasks_registry[plan.plan_id] = [
                task.model_copy(deep=True) for task in (tasks if tasks is not None else self.tasks)
            ]
            if make_active:
                self.optimized_plan = plan
            if make_baseline:
                self.baseline_plan = plan
            snapshot = self.plan_tasks_registry[plan.plan_id]
            self._persist(
                f"plan {plan.plan_id}",
                lambda store: store.save_plan(self.workspace_id, plan, tasks=snapshot, meta=self._meta()),
            )
            return plan

    def register_contingency_plan(
        self,
        base_plan_id: str,
        plan: BlockPlan,
        tasks: List[MaintenanceTask],
        emergency_task: MaintenanceTask,
    ) -> BlockPlan:
        """Number, register and activate a contingency re-plan as one atomic step."""
        with self._lock:
            plan.plan_id = f"{base_plan_id}-CONT-{self.next_plan_sequence():02d}"
            self.emergency_task = emergency_task
            return self.register_plan(plan, tasks=tasks, make_active=True)

    def set_optimized_plan(self, plan: BlockPlan) -> None:
        """Set the active optimized plan without adding it to the registry."""
        with self._lock:
            self.optimized_plan = plan
            if plan.plan_id in self.plans_registry:
                self._persist("active plan", lambda store: store.save_meta(self.workspace_id, self._meta()))

    def get_tasks_for_plan(self, plan_id: str) -> List[MaintenanceTask]:
        """Return the task snapshot associated with a plan version."""
        return self.plan_tasks_registry.get(plan_id, self.tasks)

    def next_plan_sequence(self) -> int:
        with self._lock:
            self.plan_sequence += 1
            return self.plan_sequence

    def list_registered_plans(self) -> List[BlockPlan]:
        """Return plan versions in generation order."""
        with self._lock:
            return list(self.plans_registry.values())


WORKSPACE_HEADER = "X-Workspace-Id"
WORKSPACE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
MAX_WORKSPACES = 50
WORKSPACE_IDLE_SECONDS = 2 * 60 * 60
# Registry key prefix of guest workspaces; ':' never occurs in a workspace id.
GUEST_KEY_PREFIX = "guest:"


def is_valid_workspace_id(workspace_id: str) -> bool:
    return bool(WORKSPACE_ID_PATTERN.fullmatch(workspace_id))


class WorkspaceRegistry:
    """Keeps one StateService per workspace id: LRU-bounded and evicted after idle time.

    Eviction only frees memory: with a store, an evicted workspace is rebuilt from the
    database the next time it is requested (so is every workspace after a restart).
    """

    def __init__(
        self,
        max_workspaces: int = MAX_WORKSPACES,
        idle_seconds: float = WORKSPACE_IDLE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        store_factory: Optional[Callable[[], Optional[WorkspaceStore]]] = get_store,
    ):
        self.max_workspaces = max_workspaces
        self.idle_seconds = idle_seconds
        self._clock = clock
        # Called on first use so importing this module never opens the database.
        self._store_factory = store_factory
        self._lock = threading.Lock()
        # workspace_id -> (state, last_access); most recently used at the end.
        self._workspaces: "OrderedDict[str, tuple[StateService, float]]" = OrderedDict()
        self._default: Optional[StateService] = None

    @property
    def default(self) -> StateService:
        """Shared read-only demo workspace used when no workspace id is sent."""
        if self._default is None:
            with self._lock:
                if self._default is None:
                    self._default = StateService(read_only=True)
        return self._default

    def get(self, workspace_id: str, guest: bool = False) -> StateService:
        """Return the workspace's state, creating it (demo fixture) on first use.

        ``guest=True`` (an anonymous visitor in public demo mode, app/auth/guest.py) gives
        the visitor's guest workspace instead: kept apart from the saved workspace with the
        same id, held in memory only and never written to the database.
        """
        now = self._clock()
        key = f"{GUEST_KEY_PREFIX}{workspace_id}" if guest else workspace_id
        with self._lock:
            self._evict_idle(now)
            entry = self._workspaces.pop(key, None)
            state = entry[0] if entry else None
            if state is None:
                state = StateService() if guest else self._load_or_create(workspace_id)
            self._workspaces[key] = (state, now)
            while len(self._workspaces) > self.max_workspaces:
                self._workspaces.popitem(last=False)
            return state

    @property
    def store(self) -> Optional[WorkspaceStore]:
        return self._store_factory() if self._store_factory is not None else None

    def _load_or_create(self, workspace_id: str) -> StateService:
        """Rebuild the workspace from the database, or start it on the demo fixture."""
        store = self.store
        if store is not None:
            stored = store.load_workspace(workspace_id)
            if stored is not None:
                return StateService.from_stored(workspace_id, store, stored)
        return StateService(workspace_id=workspace_id, store=store)

    def _evict_idle(self, now: float) -> None:
        cutoff = now - self.idle_seconds
        # Ordered by last access, so stop at the first one still fresh.
        while self._workspaces:
            oldest_id, (_, last_access) = next(iter(self._workspaces.items()))
            if last_access > cutoff:
                break
            del self._workspaces[oldest_id]

    def __contains__(self, workspace_id: str) -> bool:
        with self._lock:
            return workspace_id in self._workspaces

    def __len__(self) -> int:
        with self._lock:
            return len(self._workspaces)

    def clear(self) -> None:
        with self._lock:
            self._workspaces.clear()


workspace_registry = WorkspaceRegistry()

_current_state: ContextVar[Optional[StateService]] = ContextVar("ibps_current_state", default=None)


def set_current_state(state: StateService) -> None:
    """Bind ``state`` to the current context (one request) without resetting it later."""
    _current_state.set(state)


@contextmanager
def bind_state(state: StateService) -> Iterator[StateService]:
    """Make ``state`` the one returned by ``get_state()`` inside this block."""
    token = _current_state.set(state)
    try:
        yield state
    finally:
        _current_state.reset(token)


def get_state() -> StateService:
    """State of the workspace bound to the current request (default workspace if none)."""
    state = _current_state.get()
    return state if state is not None else workspace_registry.default
