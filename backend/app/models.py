"""
SQLAlchemy ORM models.

Entity list (matches the assignment spec exactly):
Users, Organizations, Projects, Queues, Jobs, Job Executions, Retry
Policies, Workers, Worker Heartbeats, Job Logs, Scheduled Jobs, Dead
Letter Queue entries.

Design notes (see docs/DESIGN_DECISIONS.md for the full write-up):
- Enums are stored as plain strings (SQLAlchemy `String` + Python `Enum`
  validated at the Pydantic layer) rather than native SQL ENUM types, since
  SQLite has no first-class enum support and this keeps migrations trivial.
- Cascading deletes are explicit: deleting a Project cascades to its Queues,
  Jobs, Executions, Logs, ScheduledJobs and DLQ entries so an org can be torn
  down without orphaned rows.
- All FK columns that are frequently filtered on (queue_id, status, job_id,
  worker_id) are indexed.
"""
import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text,
    UniqueConstraint, Index
)
from sqlalchemy.orm import relationship

from .database import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    """Naive UTC datetime. SQLite has no real timezone-aware storage, so the
    whole app standardizes on naive UTC everywhere to avoid
    aware/naive comparison errors -- see docs/DESIGN_DECISIONS.md."""
    return datetime.utcnow()


class JobType(str, enum.Enum):
    immediate = "immediate"
    delayed = "delayed"
    scheduled = "scheduled"
    recurring = "recurring"
    batch = "batch"


class JobStatus(str, enum.Enum):
    queued = "queued"
    scheduled = "scheduled"
    claimed = "claimed"
    running = "running"
    completed = "completed"
    failed = "failed"
    retrying = "retrying"
    cancelled = "cancelled"
    dead_letter = "dead_letter"


class RetryStrategy(str, enum.Enum):
    fixed = "fixed"
    linear = "linear"
    exponential = "exponential"


class WorkerStatus(str, enum.Enum):
    idle = "idle"
    busy = "busy"
    offline = "offline"


class OrgRole(str, enum.Enum):
    owner = "owner"
    admin = "admin"
    member = "member"


class User(Base):
    __tablename__ = "users"

    id = Column(String, primary_key=True, default=_uuid)
    email = Column(String, unique=True, index=True, nullable=False)
    full_name = Column(String, nullable=False)
    hashed_password = Column(String, nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    memberships = relationship("OrganizationMembership", back_populates="user", cascade="all, delete-orphan")


class Organization(Base):
    __tablename__ = "organizations"

    id = Column(String, primary_key=True, default=_uuid)
    name = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    memberships = relationship("OrganizationMembership", back_populates="organization", cascade="all, delete-orphan")
    projects = relationship("Project", back_populates="organization", cascade="all, delete-orphan")


class OrganizationMembership(Base):
    """Join table giving a User a Role within an Organization (RBAC)."""
    __tablename__ = "organization_memberships"
    __table_args__ = (UniqueConstraint("user_id", "organization_id", name="uq_user_org"),)

    id = Column(String, primary_key=True, default=_uuid)
    user_id = Column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    organization_id = Column(String, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    role = Column(String, default=OrgRole.member.value, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    user = relationship("User", back_populates="memberships")
    organization = relationship("Organization", back_populates="memberships")


class Project(Base):
    __tablename__ = "projects"

    id = Column(String, primary_key=True, default=_uuid)
    organization_id = Column(String, ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    organization = relationship("Organization", back_populates="projects")
    queues = relationship("Queue", back_populates="project", cascade="all, delete-orphan")


class RetryPolicy(Base):
    __tablename__ = "retry_policies"

    id = Column(String, primary_key=True, default=_uuid)
    name = Column(String, nullable=False, default="default")
    strategy = Column(String, default=RetryStrategy.exponential.value, nullable=False)
    max_retries = Column(Integer, default=3, nullable=False)
    base_delay_seconds = Column(Float, default=5.0, nullable=False)
    max_delay_seconds = Column(Float, default=3600.0, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    queues = relationship("Queue", back_populates="retry_policy")


class Queue(Base):
    __tablename__ = "queues"
    __table_args__ = (
        UniqueConstraint("project_id", "name", name="uq_queue_name_per_project"),
        Index("ix_queue_project_paused", "project_id", "is_paused"),
    )

    id = Column(String, primary_key=True, default=_uuid)
    project_id = Column(String, ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String, nullable=False)
    priority = Column(Integer, default=0, nullable=False)  # higher claims first
    concurrency_limit = Column(Integer, default=4, nullable=False)
    is_paused = Column(Boolean, default=False, nullable=False)
    retry_policy_id = Column(String, ForeignKey("retry_policies.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    project = relationship("Project", back_populates="queues")
    retry_policy = relationship("RetryPolicy", back_populates="queues")
    jobs = relationship("Job", back_populates="queue", cascade="all, delete-orphan")
    scheduled_jobs = relationship("ScheduledJob", back_populates="queue", cascade="all, delete-orphan")


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        # The core "find next runnable job" query filters on these three columns.
        Index("ix_jobs_claim_lookup", "queue_id", "status", "run_at"),
        Index("ix_jobs_batch", "batch_id"),
        UniqueConstraint("queue_id", "idempotency_key", name="uq_job_idempotency"),
    )

    id = Column(String, primary_key=True, default=_uuid)
    queue_id = Column(String, ForeignKey("queues.id", ondelete="CASCADE"), nullable=False, index=True)
    job_type = Column(String, nullable=False, default=JobType.immediate.value)
    status = Column(String, nullable=False, default=JobStatus.queued.value, index=True)
    priority = Column(Integer, default=0, nullable=False)

    name = Column(String, nullable=False, default="job")
    payload = Column(Text, nullable=True)  # JSON-encoded
    idempotency_key = Column(String, nullable=True)

    run_at = Column(DateTime(timezone=True), nullable=True, index=True)  # null = run ASAP
    batch_id = Column(String, nullable=True)
    scheduled_job_id = Column(String, ForeignKey("scheduled_jobs.id", ondelete="SET NULL"), nullable=True)

    attempt_count = Column(Integer, default=0, nullable=False)
    max_retries = Column(Integer, nullable=True)  # falls back to queue's retry policy if null

    claimed_by = Column(String, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True)
    claimed_at = Column(DateTime(timezone=True), nullable=True)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    next_retry_at = Column(DateTime(timezone=True), nullable=True)

    result = Column(Text, nullable=True)
    error = Column(Text, nullable=True)

    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    queue = relationship("Queue", back_populates="jobs")
    executions = relationship("JobExecution", back_populates="job", cascade="all, delete-orphan")
    logs = relationship("JobLog", back_populates="job", cascade="all, delete-orphan")


class JobExecution(Base):
    """One row per *attempt* of a job (so retries build a full history)."""
    __tablename__ = "job_executions"
    __table_args__ = (Index("ix_execution_job", "job_id"),)

    id = Column(String, primary_key=True, default=_uuid)
    job_id = Column(String, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    worker_id = Column(String, ForeignKey("workers.id", ondelete="SET NULL"), nullable=True)
    attempt_number = Column(Integer, nullable=False)
    status = Column(String, nullable=False)  # running/completed/failed
    started_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    duration_ms = Column(Integer, nullable=True)
    error_message = Column(Text, nullable=True)

    job = relationship("Job", back_populates="executions")


class JobLog(Base):
    __tablename__ = "job_logs"
    __table_args__ = (Index("ix_log_job", "job_id"),)

    id = Column(String, primary_key=True, default=_uuid)
    job_id = Column(String, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    execution_id = Column(String, ForeignKey("job_executions.id", ondelete="CASCADE"), nullable=True)
    level = Column(String, default="info", nullable=False)
    message = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    job = relationship("Job", back_populates="logs")


class ScheduledJob(Base):
    """Template for recurring (cron) jobs. The worker's scheduler loop spawns
    a concrete Job row each time `next_run_at` elapses."""
    __tablename__ = "scheduled_jobs"

    id = Column(String, primary_key=True, default=_uuid)
    queue_id = Column(String, ForeignKey("queues.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String, nullable=False)
    cron_expression = Column(String, nullable=False)
    payload = Column(Text, nullable=True)
    is_active = Column(Boolean, default=True, nullable=False)
    next_run_at = Column(DateTime(timezone=True), nullable=True, index=True)
    last_run_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    queue = relationship("Queue", back_populates="scheduled_jobs")


class Worker(Base):
    __tablename__ = "workers"

    id = Column(String, primary_key=True, default=_uuid)
    name = Column(String, nullable=False)
    status = Column(String, default=WorkerStatus.idle.value, nullable=False)
    concurrency = Column(Integer, default=4, nullable=False)
    current_job_count = Column(Integer, default=0, nullable=False)
    started_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_heartbeat_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    heartbeats = relationship("WorkerHeartbeat", back_populates="worker", cascade="all, delete-orphan")


class WorkerHeartbeat(Base):
    __tablename__ = "worker_heartbeats"
    __table_args__ = (Index("ix_heartbeat_worker_time", "worker_id", "heartbeat_at"),)

    id = Column(String, primary_key=True, default=_uuid)
    worker_id = Column(String, ForeignKey("workers.id", ondelete="CASCADE"), nullable=False, index=True)
    heartbeat_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    active_job_count = Column(Integer, default=0, nullable=False)

    worker = relationship("Worker", back_populates="heartbeats")


class DeadLetterEntry(Base):
    __tablename__ = "dead_letter_entries"

    id = Column(String, primary_key=True, default=_uuid)
    job_id = Column(String, ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    queue_id = Column(String, ForeignKey("queues.id", ondelete="CASCADE"), nullable=False, index=True)
    payload = Column(Text, nullable=True)
    error_message = Column(Text, nullable=True)
    attempt_count = Column(Integer, nullable=False)
    original_created_at = Column(DateTime(timezone=True), nullable=True)
    moved_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    reprocessed = Column(Boolean, default=False, nullable=False)
