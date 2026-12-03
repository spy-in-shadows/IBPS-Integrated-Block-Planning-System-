"""
Solver warm-up (P24): one tiny CP-SAT solve in a background thread.

The frontend calls ``POST /api/health/warm`` once ``/api/health`` answers after a cold
start, so the first plan a visitor generates does not also pay for loading and starting
the solver's code paths. It runs at most once per process (the first call starts it;
later calls only report its state), so the endpoint is safe to leave open.
"""

import logging
import threading
import time
from typing import Optional

from app.config import AppConfig
from app.data.generator import get_demo_fixture_data
from app.domain.enums import PlanHorizon
from app.optimization.optimizer import BlockPlanOptimizer

logger = logging.getLogger("ibps.warmup")

# Tasks of the demo fixture in the warm-up model, and its time limit.
WARMUP_TASKS = 3
WARMUP_TIME_LIMIT_SECONDS = 2.0

STATUS_IDLE = "idle"
STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_FAILED = "failed"


class SolverWarmup:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.status: str = STATUS_IDLE
        self.seconds: Optional[float] = None
        self._thread: Optional[threading.Thread] = None

    def start(self) -> bool:
        """Start the warm-up solve unless it already ran or runs. True if this call started it."""
        with self._lock:
            if self.status != STATUS_IDLE:
                return False
            self.status = STATUS_RUNNING
            self._thread = threading.Thread(target=self._run, name="ibps-solver-warmup", daemon=True)
            self._thread.start()
            return True

    def join(self, timeout: Optional[float] = None) -> None:
        if self._thread is not None:
            self._thread.join(timeout)

    def _run(self) -> None:
        started = time.perf_counter()
        try:
            tasks, blocks, trains, goods, _ = get_demo_fixture_data()
            cfg = AppConfig()
            cfg.solver_settings.time_limit_seconds = WARMUP_TIME_LIMIT_SECONDS
            cfg.possession_pass.time_limit_seconds = WARMUP_TIME_LIMIT_SECONDS
            BlockPlanOptimizer(tasks[:WARMUP_TASKS], blocks, trains, goods, config=cfg).solve(horizon=PlanHorizon.WEEKLY)
            status = STATUS_DONE
        except Exception:
            logger.exception("Solver warm-up failed")
            status = STATUS_FAILED
        with self._lock:
            self.seconds = round(time.perf_counter() - started, 3)
            self.status = status
        logger.info("Solver warm-up %s in %.2f s", status, self.seconds)


solver_warmup = SolverWarmup()
