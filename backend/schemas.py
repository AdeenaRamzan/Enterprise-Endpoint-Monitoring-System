"""
Pydantic schemas for the productivity tracking features.
Used for WebSocket payload validation and REST API responses.
"""

from datetime import date, datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator


# ============================================================
# WebSocket Payloads (Agent -> Backend)
# ============================================================

class HeartbeatPayload(BaseModel):
    """Standard heartbeat message from the agent."""
    msg_type: Literal["heartbeat"] = "heartbeat"
    employee_id: str
    status: Literal["active", "idle"]
    active_app: Optional[str] = None


class IdleStateChangePayload(BaseModel):
    """Emitted by the agent when idle state transitions.
    state='idle' means user has been inactive for >= threshold.
    state='active' means user input has resumed."""
    msg_type: Literal["idle_state_change"] = "idle_state_change"
    employee_id: str
    state: Literal["idle", "active"]
    timestamp: datetime
    idle_seconds: float = Field(..., ge=0.0, description="Seconds since last input at the moment of this event")


class AppWindowPayload(BaseModel):
    """Emitted by the agent every 60 seconds with the current foreground window."""
    msg_type: Literal["app_window"] = "app_window"
    employee_id: str
    window_title: str
    timestamp: datetime


# ============================================================
# App Category CRUD Schemas
# ============================================================

class AppCategoryCreate(BaseModel):
    keyword: str = Field(..., min_length=1, max_length=200)
    category: Literal["Productive", "Unproductive", "Neutral", "Communication"]


class AppCategoryResponse(BaseModel):
    id: int
    keyword: str
    category: str
    created_at: datetime

    class Config:
        from_attributes = True


# ============================================================
# Idle Time Schemas
# ============================================================

class IdleTimePeriodResponse(BaseModel):
    id: int
    employee_id: str
    started_at: datetime
    ended_at: Optional[datetime] = None
    duration_seconds: Optional[float] = None

    class Config:
        from_attributes = True


# ============================================================
# App Usage Schemas
# ============================================================

class AppUsageLogResponse(BaseModel):
    id: int
    employee_id: str
    window_title: str
    category: str
    captured_at: datetime

    class Config:
        from_attributes = True


# ============================================================
# Daily Report Schemas
# ============================================================

class DailyReportResponse(BaseModel):
    id: int
    employee_id: str
    report_date: date
    total_active_minutes: float
    total_idle_minutes: float
    productive_minutes: float
    unproductive_minutes: float
    neutral_minutes: float
    communication_minutes: float
    top_apps: list
    ai_summary: str
    productivity_score: int
    generated_at: datetime

    class Config:
        from_attributes = True


# ============================================================
# Aggregated Productivity Stats
# ============================================================

class ProductivityStatsResponse(BaseModel):
    employee_id: str
    date: date
    total_tracked_minutes: float
    total_idle_minutes: float
    total_active_minutes: float
    productive_minutes: float
    unproductive_minutes: float
    neutral_minutes: float
    communication_minutes: float
    uncategorized_minutes: float
    productivity_percentage: float = Field(..., ge=0.0, le=100.0)
    top_apps: List[dict]
    idle_periods_count: int


# ============================================================
# AI Q&A Chat Schemas (Step 2)
# ============================================================

class ChatQueryRequest(BaseModel):
    question: str = Field(..., min_length=1, description="Question regarding employee activity")


class ChatQueryResponse(BaseModel):
    answer: str

