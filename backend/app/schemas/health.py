"""
Pydantic Schemas - Health & System Status.
"""

from typing import Optional

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Health check response schema."""
    status: str = Field(default="ok", description="Service health status")
    system: str = Field(default="IBPS", description="Integrated Block Planning System")
    version: str = Field(default="1.0.0", description="API version")
    data_mode: str = Field(default="synthetic", description="Indicates synthetic/demo data mode")
    description: str = Field(
        default="AI-Powered Automatic Block Planning to Maximize Asset Availability for Train Operations on Indian Railways",
        description="SIH Problem Statement 26027 Summary"
    )
    human_in_the_loop_notice: str = Field(
        default="IBPS provides AI-assisted decision support for maintenance block planning. Final approval and override remain with authorized railway personnel.",
        description="Permanent architectural positioning statement"
    )


class WarmupResponse(BaseModel):
    """State of the one-off background solver warm-up."""
    started: bool = Field(description="True if this call started the warm-up")
    status: str = Field(description="idle, running, done or failed")
    seconds: Optional[float] = Field(default=None, description="How long the warm-up solve took, once finished")
