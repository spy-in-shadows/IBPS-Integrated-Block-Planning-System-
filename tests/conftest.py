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

from app.auth.dependencies import require_planner
from app.auth.users import Role, User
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


# Most API tests are about planning, not login. They run as this stand-in planner:
# endpoints that change data see a PLANNER login without a token. Tests marked
# ``@pytest.mark.real_auth`` (tests/api/test_api_auth.py, test_api_plan_review.py)
# get no stand-in and log in for real with the ``login`` fixture.
TEST_PLANNER = User(username="planner", role=Role.PLANNER)


@pytest.fixture(autouse=True)
def _stand_in_planner(request):
    if request.node.get_closest_marker("real_auth"):
        yield
        return
    from app.main import app

    app.dependency_overrides[require_planner] = lambda: TEST_PLANNER
    try:
        yield
    finally:
        app.dependency_overrides.pop(require_planner, None)


@pytest.fixture
def login():
    """``login(username, role="PLANNER", display_name=None)`` -> Authorization headers.

    Creates (or updates) the user in the test database with a random password and logs
    in through POST /api/auth/token, like the frontend does.
    """
    import secrets

    from fastapi.testclient import TestClient

    from app.auth.users import upsert_user
    from app.main import app

    def _login(username: str, role: str = "PLANNER", display_name=None) -> dict:
        password = secrets.token_urlsafe(16)
        upsert_user(username, password, Role(role), display_name)
        res = TestClient(app).post("/api/auth/token", data={"username": username, "password": password})
        assert res.status_code == 200, res.text
        return {"Authorization": f"Bearer {res.json()['access_token']}"}

    return _login
