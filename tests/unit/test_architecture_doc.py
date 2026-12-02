"""ARCHITECTURE.md must match the code: every file path it names has to exist."""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_every_path_in_architecture_md_exists():
    text = (REPO_ROOT / "ARCHITECTURE.md").read_text()
    paths = set(re.findall(r"`((?:backend|frontend)/[\w./-]+\.(?:py|ts|tsx|json))`", text))
    assert len(paths) >= 15
    missing = sorted(p for p in paths if not (REPO_ROOT / p).is_file())
    assert not missing, f"ARCHITECTURE.md names files that do not exist: {missing}"


def test_mermaid_service_nodes_exist():
    """Node labels like ``services/plan_service.py`` are relative to backend/app/."""
    text = (REPO_ROOT / "ARCHITECTURE.md").read_text()
    labels = set(re.findall(r"\b((?:api|auth|services|optimization|scoring|metrics|db|data|domain|core)/\w+\.py)", text))
    missing = sorted(p for p in labels if not (REPO_ROOT / "backend" / "app" / p).is_file())
    assert not missing, missing
