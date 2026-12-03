"""
API Router - Benchmark results (read-only).

Serves the committed output of `python -m app.benchmark`; nothing is solved here. The
numbers are synthetic benchmark results (seeded generated scenarios), not live data.
"""

import json
import os
from pathlib import Path
from typing import Any, Dict

from fastapi import APIRouter, HTTPException, status

from app.config import REPO_ROOT

router = APIRouter(tags=["Benchmark"])

# Env override, for deployments that keep results/ elsewhere.
ENV_RESULTS_DIR = "IBPS_RESULTS_DIR"
TRADEOFF_FILE = "tradeoff.json"


def tradeoff_path() -> Path:
    return Path(os.getenv(ENV_RESULTS_DIR) or REPO_ROOT / "results") / TRADEOFF_FILE


@router.get(
    "/benchmark/tradeoff",
    response_model=Dict[str, Any],
    summary="Work-slack trade-off (synthetic benchmark results)",
    description=(
        "Returns results/tradeoff.json as written by `python -m app.benchmark`: mean block-hours, tasks "
        "scheduled, priority fulfilled, deferred maintenance risk and clubbed blocks for IBPS at each work slack "
        "(0, 1, 3, 5 %) and for the three greedy baselines, over seeded synthetic scenarios. Read-only: no solving."
    ),
    responses={404: {"description": "The benchmark has not been run (no results/tradeoff.json)"}},
)
def get_tradeoff() -> Dict[str, Any]:
    path = tradeoff_path()
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No benchmark trade-off results; run `python -m app.benchmark` from backend/.",
        )
