"""
Pytest configuration and shared fixtures for IBPS testing.
"""

import os
import shutil
import sys
import tempfile
from pathlib import Path
import pytest

# Add backend directory to sys.path
backend_dir = Path(__file__).resolve().parent.parent / "backend"
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

# Every test run uses its own temporary SQLite database (never ibps.db or a real
# DATABASE_URL). Set before any app module opens the database; removed at the end.
TEST_DB_DIR = Path(tempfile.mkdtemp(prefix="ibps-test-db-"))
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB_DIR / 'ibps-test.db'}"


def pytest_sessionfinish(session, exitstatus):
    from app.db.store import reset_store

    reset_store()
    shutil.rmtree(TEST_DB_DIR, ignore_errors=True)

from app.data.generator import get_demo_fixture_data
from app.domain.models import MaintenanceTask, BlockWindow, TrainMovement, GoodsForecast


@pytest.fixture
def demo_fixture():
    """Provides the standard 12-element deterministic demo fixture."""
    tasks, blocks, trains, goods, emergency = get_demo_fixture_data()
    return {
        "tasks": tasks,
        "blocks": blocks,
        "trains": trains,
        "goods": goods,
        "emergency_task": emergency,
    }
