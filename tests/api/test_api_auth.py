"""
Login and roles (P15).

- POST /api/auth/token (OAuth2 password flow) gives a JWT; users live in the DB with
  bcrypt hashes; the demo planner (and optional viewer) are seeded from env vars.
- Every endpoint that changes data needs a PLANNER login: 401 anonymous, 403 VIEWER,
  except the few a guest may use in public demo mode (GUEST_WRITES; P24, covered in
  test_api_guest_mode.py): a VIEWER still gets 403 there, and so does anyone in the shared
  workspace; an anonymous visitor gets 401 there when public demo mode is off.
- Reads are open to anonymous visitors in public demo mode (IBPS_PUBLIC_DEMO, on by
  default); with it off they need a VIEWER or PLANNER login.
- approved_by and audit-log actors are the logged-in planner, never a request field.
"""

import io
import re
import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect

from app.auth import settings as auth_settings
from app.auth.security import create_access_token, hash_password, verify_password
from app.auth.users import Role, authenticate, get_user, seed_demo_users, upsert_user
from app.db.models import UserRow
from app.db.store import get_store
from app.main import app
from app.services.state_service import WORKSPACE_HEADER

# serial: runs CP-SAT solves with wall-clock time limits; under pytest-xdist the workers
# share the CPU and a solve can stop at its limit, so this module never runs under xdist.
pytestmark = [pytest.mark.real_auth, pytest.mark.serial]

TASKS_CSV = (
    "task_id,department,asset_id,asset_type,corridor_id,location,defect_type,severity,"
    "criticality,safety_risk,overdue_days,estimated_duration_min,crew_required\n"
    "AUTH-T1,ENGINEERING,AST-1,RAIL_TRACK,CSTM-KYN,KM 10/2,RAIL_CRACK,CRITICAL,9,9,3,60,4\n"
)

EMERGENCY = {
    "task": {
        "task_id": "EMG-AUTH-1",
        "department": "ENGINEERING",
        "corridor_id": "KYN-PUN",
        "severity": "CRITICAL",
        "duration_minutes": 60,
        "crew_required": 2,
    }
}


# The only writes a guest (anonymous visitor, public demo mode) may make (P24).
GUEST_WRITES = {
    "/api/joint-plan/load",
    "/api/plans/baseline",
    "/api/plans/optimize",
    "/api/plans/what-if",
    "/api/plans/contingency",
    "/api/plans/what-if/export/csv",
    "/api/plans/contingency/export/csv",
    "/api/ingest/reset-demo",
}


def _ws() -> str:
    return f"auth-{uuid.uuid4().hex[:12]}"


def _client(headers=None, ws=None) -> TestClient:
    return TestClient(app, headers={WORKSPACE_HEADER: ws or _ws(), **(headers or {})})


def _name(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


# ------------------------------------------------------------------ login


def test_login_returns_token_and_me_reports_role():
    username, password = _name("planner"), "correct horse battery"
    upsert_user(username, password, Role.PLANNER, "Sr. DEN Pune")
    anon = TestClient(app)

    res = anon.post("/api/auth/token", data={"username": username, "password": password})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["token_type"] == "bearer" and body["role"] == "PLANNER"
    assert body["display_name"] == "Sr. DEN Pune" and body["expires_in"] == 480 * 60

    me = anon.get("/api/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json() == {"username": username, "display_name": "Sr. DEN Pune", "role": "PLANNER", "can_edit": True}


def test_wrong_password_and_unknown_user_get_401():
    username = _name("viewer")
    upsert_user(username, "right-password", Role.VIEWER)
    anon = TestClient(app)
    for form in ({"username": username, "password": "wrong"}, {"username": _name("ghost"), "password": "x"}):
        res = anon.post("/api/auth/token", data=form)
        assert res.status_code == 401
        assert res.headers["www-authenticate"] == "Bearer"
        assert res.json()["error"]["message"] == "Wrong username or password."
    assert anon.get("/api/auth/me").status_code == 401


def test_passwords_are_stored_as_bcrypt_hashes():
    username = _name("hash")
    upsert_user(username, "s3cret-pass", Role.VIEWER)
    with get_store().transaction() as session:
        stored = session.get(UserRow, username).password_hash
    assert stored.startswith("$2b$12$") and "s3cret-pass" not in stored
    assert verify_password("s3cret-pass", stored) and not verify_password("other", stored)
    # bcrypt ignores bytes past 72; such passwords are refused instead of truncated.
    with pytest.raises(ValueError):
        hash_password("x" * 73)
    with pytest.raises(ValueError):
        hash_password("")


def test_users_table_is_created_by_migrations():
    assert "users" in inspect(get_store().engine).get_table_names()


def test_bad_expired_forged_or_orphaned_tokens_get_401():
    username = _name("tok")
    upsert_user(username, "pw-123456", Role.PLANNER)
    expired = create_access_token(username, "PLANNER", expires_minutes=-1)
    forged = jwt.encode(
        {"sub": username, "role": "PLANNER", "exp": datetime.now(timezone.utc) + timedelta(hours=1)},
        "not-the-server-secret-but-long-enough-to-sign-with",
        algorithm="HS256",
    )
    orphan = create_access_token(_name("deleted"), "PLANNER")
    for token in ("garbage", expired, forged, orphan):
        res = _client({"Authorization": f"Bearer {token}"}).get("/api/dashboard")
        assert res.status_code == 401, token
        assert res.headers["www-authenticate"] == "Bearer"


def test_role_comes_from_the_database_not_the_token():
    """A viewer cannot promote themself by editing the token's role claim, and a demotion is immediate."""
    username = _name("demote")
    upsert_user(username, "pw-123456", Role.PLANNER)
    token = create_access_token(username, "PLANNER")
    upsert_user(username, "pw-123456", Role.VIEWER)
    res = _client({"Authorization": f"Bearer {token}"}).post("/api/ingest/reset-demo")
    assert res.status_code == 403


# ------------------------------------------------------------------ roles


def test_viewer_gets_403_on_upload(login):
    """Acceptance: VIEWER gets 403 on upload."""
    viewer = _client(login(_name("viewer"), "VIEWER"))
    res = viewer.post(
        "/api/ingest/upload-files",
        files={"tasks_file": ("tasks.csv", io.BytesIO(TASKS_CSV.encode()), "text/csv")},
    )
    assert res.status_code == 403, res.text
    assert "Only planners can change data" in res.json()["error"]["message"]
    assert viewer.post("/api/ingest/csv", json={"tasks_csv": TASKS_CSV}).status_code == 403
    # The upload changed nothing.
    assert not any(t["task_id"] == "AUTH-T1" for t in viewer.get("/api/tasks").json())


def test_viewer_and_anonymous_cannot_change_anything_but_can_read(login):
    """A VIEWER can change nothing; an anonymous guest only the GUEST_WRITES (in their own
    guest workspace, test_api_guest_mode.py), never a plan's review, pins or status."""
    ws = _ws()
    viewer = _client(login(_name("viewer"), "VIEWER"), ws=ws)
    anon = _client(ws=ws)
    plan_id = viewer.get("/api/plans/latest").json()["plan_id"]
    # The guest has their own workspace (not saved), so their own plan ids.
    anon_plan_id = anon.get("/api/plans/latest").json()["plan_id"]
    writes = [
        ("/api/ingest/csv", {"tasks_csv": TASKS_CSV}),
        ("/api/ingest/reset-demo", None),
        ("/api/datasets/switch", {"dataset_type": "demo_fixture"}),
        ("/api/plans/baseline", None),
        ("/api/plans/optimize", {"horizon": "WEEKLY"}),
        ("/api/plans/what-if", EMERGENCY),
        ("/api/plans/contingency", EMERGENCY),
        ("/api/plans/what-if/export/csv", EMERGENCY),
        (f"/api/plans/{plan_id}/status", {"status": "REVIEWED"}),
        (f"/api/plans/{plan_id}/pin", {"task_id": "TASK-ENG-002"}),
        (f"/api/plans/{plan_id}/unpin", {"task_id": "TASK-ENG-002"}),
        (f"/api/plans/{plan_id}/move", {"task_id": "TASK-ENG-002", "new_block_id": "BLK-KP-ENG-EARLY"}),
        (f"/api/plans/{plan_id}/reoptimize", {}),
    ]
    for path, body in writes:
        assert viewer.post(path, json=body).status_code == 403, path
        if path not in GUEST_WRITES:
            anon_path = path.replace(plan_id, anon_plan_id)
            assert anon.post(anon_path, json=body).status_code == 401, anon_path

    for path in ("/api/dashboard", "/api/tasks", "/api/blocks", "/api/plans/registry",
                 "/api/plans/{}/review", "/api/plans/{}/export/csv", "/api/datasets"):
        assert viewer.get(path.format(plan_id)).status_code == 200, path
        assert anon.get(path.format(anon_plan_id)).status_code == 200, path
    assert viewer.get(f"/api/plans/{plan_id}/review").json()["status"] == "DRAFT"


def test_planner_can_upload_and_approve_as_themself(login):
    """Acceptance: PLANNER can approve; approved_by is the logged-in user, not the request body."""
    planner = _client(login(_name("planner"), "PLANNER", display_name="Sr. DEN Pune"))
    res = planner.post("/api/ingest/csv", json={"tasks_csv": TASKS_CSV})
    assert res.status_code == 200, res.text
    plan_id = res.json()["optimized_plan_id"]

    assert planner.post(f"/api/plans/{plan_id}/status", json={"status": "REVIEWED"}).status_code == 200
    res = planner.post(f"/api/plans/{plan_id}/status", json={"status": "APPROVED", "actor": "Mallory"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "APPROVED"
    assert body["approved_by"] == "Sr. DEN Pune"
    assert [e["actor"] for e in body["audit_log"]] == ["Sr. DEN Pune", "Sr. DEN Pune"]


def test_rolling_replan_is_logged_as_the_planner(login):
    planner = _client(login(_name("roller"), "PLANNER", display_name="R. Sharma"))
    plan = planner.post("/api/plans/optimize", json={"horizon": "WEEKLY", "objective_profile": "fixed_windows"})
    assert plan.status_code == 200, plan.text
    plan_id = plan.json()["plan_id"]
    for s in ("REVIEWED", "APPROVED"):
        assert planner.post(f"/api/plans/{plan_id}/status", json={"status": s}).status_code == 200
    rolled = planner.post(
        "/api/plans/optimize", json={"horizon": "WEEKLY", "objective_profile": "fixed_windows", "rolling": True}
    )
    assert rolled.status_code == 200, rolled.text
    assert rolled.json()["audit_log"][0]["actor"] == "R. Sharma"


def test_every_write_endpoint_requires_a_planner(login, monkeypatch):
    """Guard against a new POST/PUT/PATCH/DELETE route forgetting the PLANNER check.

    Every write operation in the OpenAPI schema is called as a VIEWER (403) and
    anonymously (401); the role check runs before the body is validated or the path
    looked up. The GUEST_WRITES are open to anonymous guests in public demo mode, so they
    are called anonymously with public demo mode off (401), and the set of guest writes
    must be exactly GUEST_WRITES: a new route is never open to guests by accident.
    """
    viewer_headers = login(_name("viewer"), "VIEWER")
    anon, viewer = _client(), _client(viewer_headers)
    # Login, and the solver warm-up (one tiny solve per process, P24).
    open_writes = {"/api/auth/token", "/api/health/warm"}
    checked, guest_paths = [], set()
    write_ops = []
    for path, operations in app.openapi()["paths"].items():
        if path in open_writes:
            continue
        url = re.sub(r"\{[^}]+\}", "X", path)
        for method in operations.keys() & {"post", "put", "patch", "delete"}:
            write_ops.append((method, path, url))
    for method, path, url in write_ops:
        assert viewer.request(method, url).status_code == 403, (method, path)
        if path in GUEST_WRITES:
            continue
        status_code = anon.request(method, url).status_code
        assert status_code == 401, (method, path)
        checked.append(path)
    monkeypatch.setenv(auth_settings.ENV_PUBLIC_DEMO, "0")
    for method, path, url in write_ops:
        if path in GUEST_WRITES:
            assert anon.request(method, url).status_code == 401, (method, path)
            guest_paths.add(path)
            checked.append(path)
    assert guest_paths == GUEST_WRITES
    assert len(checked) >= 15


# ------------------------------------------------------------------ public demo mode


def test_anonymous_read_works_in_public_demo_mode():
    """Acceptance: anonymous read works in demo mode (the default)."""
    anon = TestClient(app)
    for path in ("/api/dashboard", "/api/tasks", "/api/plans/latest", "/api/plans/comparison", "/api/plans/diagnostics"):
        assert anon.get(path).status_code == 200, path
    config = anon.get("/api/auth/config").json()
    assert config["public_demo"] is True and config["user"] is None
    assert config["guest_mode"] is True


def test_reads_need_a_login_when_public_demo_is_off(monkeypatch, login):
    monkeypatch.setenv(auth_settings.ENV_PUBLIC_DEMO, "0")
    anon = TestClient(app)
    res = anon.get("/api/dashboard")
    assert res.status_code == 401
    assert res.headers["www-authenticate"] == "Bearer"
    # Health and the login endpoints stay open.
    assert anon.get("/api/health").status_code == 200
    assert anon.get("/api/auth/config").json()["public_demo"] is False

    viewer = TestClient(app, headers=login(_name("viewer"), "VIEWER"))
    assert viewer.get("/api/dashboard").status_code == 200
    config = viewer.get("/api/auth/config").json()
    assert config["user"]["role"] == "VIEWER" and config["user"]["can_edit"] is False


# ------------------------------------------------------------------ seeding & settings


def test_demo_users_are_seeded_from_env(monkeypatch):
    planner, viewer = _name("demo-planner"), _name("demo-viewer")
    monkeypatch.setenv(auth_settings.ENV_DEMO_PLANNER_USERNAME, planner)
    monkeypatch.setenv(auth_settings.ENV_DEMO_PLANNER_PASSWORD, "first-password")
    monkeypatch.setenv(auth_settings.ENV_DEMO_PLANNER_NAME, "Demo Planner")
    monkeypatch.setenv(auth_settings.ENV_DEMO_VIEWER_USERNAME, viewer)
    monkeypatch.setenv(auth_settings.ENV_DEMO_VIEWER_PASSWORD, "viewer-password")

    seeded = seed_demo_users()
    assert [(u.username, u.role) for u in seeded] == [(planner, Role.PLANNER), (viewer, Role.VIEWER)]
    assert authenticate(planner, "first-password").name == "Demo Planner"
    assert authenticate(viewer, "viewer-password").role == Role.VIEWER

    # Re-seeding with a new password (a redeploy with a rotated env var) updates it.
    monkeypatch.setenv(auth_settings.ENV_DEMO_PLANNER_PASSWORD, "rotated-password")
    seed_demo_users()
    assert authenticate(planner, "first-password") is None
    assert authenticate(planner, "rotated-password") is not None


def test_no_demo_user_without_both_env_vars(monkeypatch):
    for var in (auth_settings.ENV_DEMO_PLANNER_USERNAME, auth_settings.ENV_DEMO_PLANNER_PASSWORD,
                auth_settings.ENV_DEMO_VIEWER_USERNAME, auth_settings.ENV_DEMO_VIEWER_PASSWORD):
        monkeypatch.delenv(var, raising=False)
    username = _name("half")
    monkeypatch.setenv(auth_settings.ENV_DEMO_PLANNER_USERNAME, username)
    assert seed_demo_users() == []
    assert get_user(username) is None


def test_jwt_secret_from_env_must_be_long(monkeypatch):
    monkeypatch.setenv(auth_settings.ENV_JWT_SECRET, "short")
    with pytest.raises(ValueError, match="at least 32"):
        auth_settings.jwt_secret()
    long_secret = "k" * 40
    monkeypatch.setenv(auth_settings.ENV_JWT_SECRET, long_secret)
    assert auth_settings.jwt_secret() == long_secret
    token = create_access_token("someone", "VIEWER")
    assert jwt.decode(token, long_secret, algorithms=["HS256"])["sub"] == "someone"
