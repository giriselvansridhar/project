"""
Job creation logic shared by the REST API.

Handles the five job types the assignment calls out:
- immediate:  run_at = now, status = queued
- delayed:    run_at = now + delay_seconds, status = scheduled
- scheduled:  run_at = explicit future timestamp, status = scheduled
- recurring:  creates a ScheduledJob template; the worker's scheduler loop
              materializes concrete Job rows each time the cron fires
- batch:      creates N Job rows sharing one batch_id in a single call
"""
import json
import uuid
from datetime import datetime, timedelta

from croniter import croniter
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import models, schemas


def _now():
    return datetime.utcnow()


def _to_naive_utc(dt: datetime) -> datetime:
    """Normalize any incoming datetime (naive or tz-aware) to naive UTC, since
    the whole app standardizes on naive UTC for SQLite compatibility."""
    if dt.tzinfo is not None:
        from datetime import timezone as _tz
        dt = dt.astimezone(_tz.utc).replace(tzinfo=None)
    return dt


def create_jobs(db: Session, payload: schemas.JobCreate) -> list[models.Job]:
    queue = db.get(models.Queue, payload.queue_id)
    if queue is None:
        raise ValueError("Queue not found")

    if payload.job_type == "recurring":
        if not payload.cron_expression:
            raise ValueError("cron_expression is required for recurring jobs")
        if not croniter.is_valid(payload.cron_expression):
            raise ValueError("Invalid cron_expression")
        next_run = croniter(payload.cron_expression, _now()).get_next(datetime)
        scheduled = models.ScheduledJob(
            queue_id=payload.queue_id,
            name=payload.name,
            cron_expression=payload.cron_expression,
            payload=json.dumps(payload.payload or {}),
            next_run_at=next_run,
        )
        db.add(scheduled)
        db.commit()
        db.refresh(scheduled)
        return []  # no Job rows yet -- the scheduler loop will materialize them

    if payload.job_type == "batch":
        if not payload.batch_payloads:
            raise ValueError("batch_payloads must be a non-empty list for batch jobs")
        batch_id = uuid.uuid4().hex
        jobs = []
        for i, item_payload in enumerate(payload.batch_payloads):
            job = models.Job(
                queue_id=payload.queue_id,
                job_type="batch",
                name=f"{payload.name}[{i}]",
                payload=json.dumps(item_payload),
                priority=payload.priority,
                idempotency_key=f"{payload.idempotency_key}-{i}" if payload.idempotency_key else None,
                max_retries=payload.max_retries,
                batch_id=batch_id,
                run_at=_now(),
                status=models.JobStatus.queued.value,
            )
            db.add(job)
            jobs.append(job)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise ValueError("One or more jobs in this batch reuse an idempotency_key already used in this queue")
        for job in jobs:
            db.refresh(job)
        return jobs

    # immediate / delayed / scheduled all produce exactly one Job row
    run_at = _now()
    status = models.JobStatus.queued.value
    if payload.job_type == "delayed":
        if not payload.delay_seconds or payload.delay_seconds <= 0:
            raise ValueError("delay_seconds must be > 0 for delayed jobs")
        run_at = _now() + timedelta(seconds=payload.delay_seconds)
        status = models.JobStatus.scheduled.value
    elif payload.job_type == "scheduled":
        if not payload.run_at:
            raise ValueError("run_at is required for scheduled jobs")
        run_at = _to_naive_utc(payload.run_at)
        status = models.JobStatus.scheduled.value

    job = models.Job(
        queue_id=payload.queue_id,
        job_type=payload.job_type,
        name=payload.name,
        payload=json.dumps(payload.payload or {}),
        priority=payload.priority,
        idempotency_key=payload.idempotency_key,
        max_retries=payload.max_retries,
        run_at=run_at,
        status=status,
    )
    db.add(job)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ValueError("A job with this idempotency_key already exists in this queue")
    db.refresh(job)
    return [job]


def promote_due_jobs(db: Session) -> int:
    """Flip 'scheduled' jobs whose run_at has arrived to 'queued' so workers
    will pick them up. Called periodically by the worker process."""
    now = _now()
    due = (
        db.query(models.Job)
        .filter(models.Job.status == models.JobStatus.scheduled.value, models.Job.run_at <= now)
        .all()
    )
    for job in due:
        job.status = models.JobStatus.queued.value
    if due:
        db.commit()
    return len(due)


def materialize_recurring_jobs(db: Session) -> int:
    """Check ScheduledJob templates and spawn a Job row whenever next_run_at
    has elapsed, then advance next_run_at using croniter."""
    now = _now()
    due_templates = (
        db.query(models.ScheduledJob)
        .filter(models.ScheduledJob.is_active.is_(True), models.ScheduledJob.next_run_at <= now)
        .all()
    )
    created = 0
    for tmpl in due_templates:
        job = models.Job(
            queue_id=tmpl.queue_id,
            job_type="recurring",
            name=tmpl.name,
            payload=tmpl.payload,
            scheduled_job_id=tmpl.id,
            run_at=now,
            status=models.JobStatus.queued.value,
        )
        db.add(job)
        tmpl.last_run_at = now
        tmpl.next_run_at = croniter(tmpl.cron_expression, now).get_next(datetime)
        created += 1
    if created:
        db.commit()
    return created


def promote_retrying_jobs(db: Session) -> int:
    """Flip 'retrying' jobs whose backoff delay has elapsed back to 'queued'."""
    now = _now()
    due = (
        db.query(models.Job)
        .filter(models.Job.status == models.JobStatus.retrying.value, models.Job.next_retry_at <= now)
        .all()
    )
    for job in due:
        job.status = models.JobStatus.queued.value
        job.run_at = now
    if due:
        db.commit()
    return len(due)
