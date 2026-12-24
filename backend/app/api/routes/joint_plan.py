"""
API Router - Joint weekly plan of the Durg-Nagpur line.
"""

from fastapi import APIRouter, Depends

from app.api.workspace import require_solve_workspace
from app.schemas.joint_plan import JointPlanResponse
from app.services.joint_plan_service import JointPlanService

router = APIRouter(tags=["Joint Weekly Plan"])


@router.get(
    "/joint-plan",
    response_model=JointPlanResponse,
    summary="Get the Joint Weekly Plan",
    description=(
        "The Durg-Nagpur sections with their real maintenance windows and, once the week is loaded in this "
        "workspace, its current plan: proposed blocks with the jobs of each department, the jobs left out with "
        "the reason, and the same week planned by each department alone. The jobs are made up."
    ),
)
def get_joint_plan():
    return JointPlanService.current()


@router.post(
    "/joint-plan/load",
    response_model=JointPlanResponse,
    summary="Load and Plan the Durg-Nagpur Week",
    description=(
        "Replaces this workspace's data with the Durg-Nagpur week and plans it. Planners, and guests in their "
        "own guest workspace (public demo mode; counts towards the guest solve limit)."
    ),
    responses={429: {"description": "Guest solve limit reached; see the Retry-After header"}},
    dependencies=[Depends(require_solve_workspace)],
)
def load_joint_plan():
    return JointPlanService.load()
