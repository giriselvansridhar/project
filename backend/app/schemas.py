"""Pydantic request/response schemas."""
from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, EmailStr, Field, ConfigDict


# ---------- Auth ----------
class UserCreate(BaseModel):
    email: EmailStr
    full_name: str
    password: str = Field(min_length=6)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    email: str
    full_name: str
    created_at: datetime


class Token(BaseModel):
    access_token: str
    token_type: str = "bearer"


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


# ---------- Organizations / Projects ----------
class OrganizationCreate(BaseModel):
    name: str


class OrganizationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    created_at: datetime


class ProjectCreate(BaseModel):
    name: str
    description: Optional[str] = None
    organization_id: str


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    description: Optional[str] = None
    organization_id: str
    created_at: datetime


# ---------- Retry policy ----------
class RetryPolicyCreate(BaseModel):
    name: str = "default"
    strategy: str = Field(default="exponential", pattern="^(fixed|linear|exponential)$")
    max_retries: int = Field(default=3, ge=0, le=50)
    base_delay_seconds: float = Field(default=5.0, ge=0)
    max_delay_seconds: float = Field(default=3600.0, ge=0)


class RetryPolicyOut(RetryPolicyCreate):
    model_config = ConfigDict(from_attributes=True)
    id: str


# ---------- Queue ----------
class QueueCreate(BaseModel):
    project_id: str
    name: str
    priority: int = 0
    concurrency_limit: int = Field(default=4, ge=1, le=256)
    retry_policy: Optional[RetryPolicyCreate] = None


class QueueUpdate(BaseModel):
    priority: Optional[int] = None
    concurrency_limit: Optional[int] = Field(default=None, ge=1, le=256)
    is_paused: Optional[bool] = None


class QueueOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    project_id: str
    name: str
    priority: int
    concurrency_limit: int
    is_paused: bool
    retry_policy_id: Optional[str] = None
    created_at: datetime


class QueueStats(BaseModel):
    queue_id: str
    queued: int
    scheduled: int
    claimed: int
    running: int
    completed: int
    failed: int
    retrying: int
    dead_letter: int
    cancelled: int
    avg_duration_ms: Optional[float] = None
    throughput_last_hour: int = 0


# ---------- Jobs ----------
class JobCreate(BaseModel):
    queue_id: str
    name: str = "job"
    job_type: str = Field(default="immediate", pattern="^(immediate|delayed|scheduled|recurring|batch)$")
    payload: Optional[dict[str, Any]] = None
    priority: int = 0
    idempotency_key: Optional[str] = None
    max_retries: Optional[int] = None

    # delayed
    delay_seconds: Optional[float] = None
    # scheduled (one-off future run)
    run_at: Optional[datetime] = None
    # recurring
    cron_expression: Optional[str] = None
    # batch
    batch_payloads: Optional[list[dict[str, Any]]] = None


class JobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    queue_id: str
    job_type: str
    status: str
    priority: int
    name: str
    payload: Optional[str] = None
    idempotency_key: Optional[str] = None
    run_at: Optional[datetime] = None
    batch_id: Optional[str] = None
    attempt_count: int
    max_retries: Optional[int] = None
    claimed_by: Optional[str] = None
    claimed_at: Optional[datetime] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    next_retry_at: Optional[datetime] = None
    result: Optional[str] = None
    error: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class JobExecutionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    job_id: str
    worker_id: Optional[str] = None
    attempt_number: int
    status: str
    started_at: datetime
    finished_at: Optional[datetime] = None
    duration_ms: Optional[int] = None
    error_message: Optional[str] = None


class JobLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    job_id: str
    level: str
    message: str
    created_at: datetime


class JobDetailOut(JobOut):
    executions: list[JobExecutionOut] = []
    logs: list[JobLogOut] = []


class PaginatedResponse(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[Any]


# ---------- Workers ----------
class WorkerOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    status: str
    concurrency: int
    current_job_count: int
    started_at: datetime
    last_heartbeat_at: datetime


class WorkerRegister(BaseModel):
    name: str
    concurrency: int = 4


class HeartbeatIn(BaseModel):
    active_job_count: int
    status: str = "idle"


# ---------- Dead letter ----------
class DeadLetterOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    job_id: str
    queue_id: str
    payload: Optional[str] = None
    error_message: Optional[str] = None
    attempt_count: int
    moved_at: datetime
    reprocessed: bool


# ---------- Scheduled jobs ----------
class ScheduledJobCreate(BaseModel):
    queue_id: str
    name: str
    cron_expression: str
    payload: Optional[dict[str, Any]] = None


class ScheduledJobOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    queue_id: str
    name: str
    cron_expression: str
    is_active: bool
    next_run_at: Optional[datetime] = None
    last_run_at: Optional[datetime] = None
