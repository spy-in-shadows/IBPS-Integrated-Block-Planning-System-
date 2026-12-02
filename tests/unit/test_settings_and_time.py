"""
P17: one settings module, an installable backend package and IST-aware datetimes.

Covers:
- ``app.config.ServerSettings`` reads HOST / PORT / CORS_ORIGINS (pydantic-settings);
  the old ``app.core.config`` module is gone.
- ``backend/pyproject.toml`` lists every runtime requirement in requirements.txt, and
  main.py / cli.py no longer edit sys.path.
- ``app.core.clock``: naive values are read as IST, aware ones converted to IST.
- Domain models, CSV ingestion, the database and the API all carry Asia/Kolkata times.
"""

import importlib
import re
import tomllib
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Column, Integer, MetaData, Table, create_engine, insert, select

from app.config import DEFAULT_CORS_ORIGINS, ServerSettings
from app.core.clock import IST, ist_datetime, now_ist, to_ist
from app.db.models import ISTDateTime
from app.domain.enums import Direction, TrainType
from app.domain.models import TrainMovement
from app.services.data_ingestion_service import DataIngestionService

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND = REPO_ROOT / "backend"
IST_OFFSET = timedelta(hours=5, minutes=30)


# ─── Settings ─────────────────────────────────────────────────────────────────

@pytest.fixture
def clean_server_env(monkeypatch):
    for name in ("HOST", "PORT", "CORS_ORIGINS"):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_server_settings_defaults(clean_server_env):
    s = ServerSettings()
    assert s.host == "0.0.0.0"
    assert s.port == 8000
    assert s.cors_origins == [o for o in DEFAULT_CORS_ORIGINS.split(",")]
    assert s.api_prefix == "/api"


def test_server_settings_read_from_env(clean_server_env):
    clean_server_env.setenv("HOST", "127.0.0.1")
    clean_server_env.setenv("PORT", "9100")
    clean_server_env.setenv("CORS_ORIGINS", " https://a.example , https://b.example,, ")
    s = ServerSettings()
    assert (s.host, s.port) == ("127.0.0.1", 9100)
    assert s.cors_origins == ["https://a.example", "https://b.example"]


def test_server_settings_reject_bad_port(clean_server_env):
    clean_server_env.setenv("PORT", "not-a-port")
    with pytest.raises(ValueError):
        ServerSettings()


def test_old_core_config_module_is_gone():
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("app.core.config")


# ─── Packaging ────────────────────────────────────────────────────────────────

def _requirement_names(lines):
    names = set()
    for line in lines:
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        names.add(re.split(r"[\[<>=!~ ;]", line, maxsplit=1)[0].lower().replace("_", "-"))
    return names


def test_pyproject_lists_every_runtime_requirement():
    project = tomllib.loads((BACKEND / "pyproject.toml").read_text())["project"]
    pinned = _requirement_names((REPO_ROOT / "requirements.txt").read_text().splitlines())
    declared = _requirement_names(project["dependencies"])
    assert pinned == declared
    assert project["scripts"]["ibps-demo"] == "app.cli:main"


@pytest.mark.parametrize("path", ["app/main.py", "app/cli.py", "migrations/env.py"])
def test_no_sys_path_hacks(path):
    assert "sys.path" not in (BACKEND / path).read_text()


# ─── Clock helpers ────────────────────────────────────────────────────────────

def test_now_ist_is_aware_and_in_kolkata():
    now = now_ist()
    assert now.tzinfo is IST
    assert now.utcoffset() == IST_OFFSET


def test_to_ist_reads_naive_as_ist_and_converts_aware():
    naive = datetime(2026, 9, 1, 6, 0)
    assert to_ist(naive) == ist_datetime(2026, 9, 1, 6, 0)
    assert to_ist(naive).utcoffset() == IST_OFFSET
    utc = datetime(2026, 9, 1, 0, 30, tzinfo=timezone.utc)
    converted = to_ist(utc)
    assert converted == utc
    assert (converted.hour, converted.minute, converted.tzinfo) == (6, 0, IST)


def test_domain_models_hold_ist_aware_times():
    train = TrainMovement(
        train_id="T1", corridor_id="C1", train_type=TrainType.MAIL_EXPRESS, direction=Direction.UP,
        start_time="2026-09-01T10:00:00", end_time="2026-09-01T04:45:00Z", operational_priority=2, disruption_penalty=1.0,
    )
    assert train.start_time == ist_datetime(2026, 9, 1, 10, 0)
    assert train.end_time == ist_datetime(2026, 9, 1, 10, 15)
    assert train.start_time.tzinfo is IST and train.end_time.tzinfo is IST
    assert train.model_dump(mode="json")["start_time"] == "2026-09-01T10:00:00+05:30"


@pytest.mark.parametrize("raw", ["2026-09-01 10:00", "01/09/2026 10:00", "2026-09-01T10:00:00+05:30"])
def test_csv_ingestion_parses_ist_aware(raw):
    parsed = DataIngestionService.parse_datetime(raw)
    assert parsed == ist_datetime(2026, 9, 1, 10, 0)
    assert parsed.tzinfo is IST


# ─── Database ─────────────────────────────────────────────────────────────────

def test_ist_datetime_column_round_trip():
    engine = create_engine("sqlite://")
    table = Table("t", MetaData(), Column("id", Integer, primary_key=True), Column("at", ISTDateTime))
    table.metadata.create_all(engine)
    utc = datetime(2026, 12, 1, 3, 30, tzinfo=timezone.utc)
    with engine.begin() as conn:
        conn.execute(insert(table), [{"id": 1, "at": utc}, {"id": 2, "at": datetime(2026, 12, 1, 9, 0)}, {"id": 3, "at": None}])
        rows = dict(conn.execute(select(table.c.id, table.c.at)).all())
    assert rows[1] == ist_datetime(2026, 12, 1, 9, 0) and rows[1].tzinfo is IST
    assert rows[2] == ist_datetime(2026, 12, 1, 9, 0)  # naive values are IST wall time
    assert rows[3] is None


# ─── API ──────────────────────────────────────────────────────────────────────

def test_api_returns_ist_offsets():
    from app.main import app
    from app.services.state_service import WORKSPACE_HEADER

    client = TestClient(app, headers={WORKSPACE_HEADER: f"test-ist-{uuid.uuid4().hex[:8]}"})
    task = client.get("/api/tasks").json()[0]
    assert task["earliest_start"].endswith("+05:30")
    assert task["deadline"].endswith("+05:30")
    block = client.get("/api/blocks").json()[0]
    assert block["start_time"].endswith("+05:30")
