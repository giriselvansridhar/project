from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import models, schemas
from ..database import get_db
from ..deps import get_current_user
from .projects import _get_project_or_404

router = APIRouter(prefix="/queues", tags=["queues"])


@router.post("", response_model=schemas.QueueOut, status_code=201)
def create_queue(
    payload: schemas.QueueCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    _get_project_or_404(db, payload.project_id, current_user.id)
    existing = (
        db.query(models.Queue)
        .filter_by(project_id=payload.project_id, name=payload.name)
        .first()
    )
    if existing:
        raise HTTPException(status_code=400, detail="Queue name already exists in this project")

    retry_policy = None
    if payload.retry_policy:
        retry_policy = models.RetryPolicy(**payload.retry_policy.model_dump())
    else:
        retry_policy = models.RetryPolicy()  # sane defaults
    db.add(retry_policy)
    db.flush()

    queue = models.Queue(
        project_id=payload.project_id,
        name=payload.name,
        priority=payload.priority,
        concurrency_limit=payload.concurrency_limit,
        retry_policy_id=retry_policy.id,
    )
    db.add(queue)
    db.commit()
    db.refresh(queue)
    return queue


@router.get("", response_model=list[schemas.QueueOut])
def list_queues(
    project_id: str | None = None,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    q = db.query(models.Queue)
    if project_id:
        _get_project_or_404(db, project_id, current_user.id)
        q = q.filter(models.Queue.project_id == project_id)
    else:
        q = (
            q.join(models.Project)
            .join(models.OrganizationMembership, models.OrganizationMembership.organization_id == models.Project.organization_id)
            .filter(models.OrganizationMembership.user_id == current_user.id)
        )
    return q.order_by(models.Queue.priority.desc()).all()


def _get_queue_or_404(db: Session, queue_id: str, user_id: str) -> models.Queue:
    queue = db.get(models.Queue, queue_id)
    if not queue:
        raise HTTPException(status_code=404, detail="Queue not found")
    _get_project_or_404(db, queue.project_id, user_id)
    return queue


@router.get("/{queue_id}", response_model=schemas.QueueOut)
def get_queue(queue_id: str, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    return _get_queue_or_404(db, queue_id, current_user.id)


@router.patch("/{queue_id}", response_model=schemas.QueueOut)
def update_queue(
    queue_id: str,
    payload: schemas.QueueUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    queue = _get_queue_or_404(db, queue_id, current_user.id)
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(queue, field, value)
    db.commit()
    db.refresh(queue)
    return queue


@router.post("/{queue_id}/pause", response_model=schemas.QueueOut)
def pause_queue(queue_id: str, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    queue = _get_queue_or_404(db, queue_id, current_user.id)
    queue.is_paused = True
    db.commit()
    db.refresh(queue)
    return queue


@router.post("/{queue_id}/resume", response_model=schemas.QueueOut)
def resume_queue(queue_id: str, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    queue = _get_queue_or_404(db, queue_id, current_user.id)
    queue.is_paused = False
    db.commit()
    db.refresh(queue)
    return queue


@router.get("/{queue_id}/stats", response_model=schemas.QueueStats)
def queue_stats(queue_id: str, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    _get_queue_or_404(db, queue_id, current_user.id)

    rows = (
        db.query(models.Job.status, func.count(models.Job.id))
        .filter(models.Job.queue_id == queue_id)
        .group_by(models.Job.status)
        .all()
    )
    counts = {status: 0 for status in [
        "queued", "scheduled", "claimed", "running", "completed", "failed", "retrying", "dead_letter", "cancelled"
    ]}
    for status, count in rows:
        counts[status] = count

    avg_duration = (
        db.query(func.avg(models.JobExecution.duration_ms))
        .join(models.Job)
        .filter(models.Job.queue_id == queue_id, models.JobExecution.status == "completed")
        .scalar()
    )

    one_hour_ago = datetime.utcnow() - timedelta(hours=1)
    throughput = (
        db.query(func.count(models.Job.id))
        .filter(
            models.Job.queue_id == queue_id,
            models.Job.status == "completed",
            models.Job.completed_at >= one_hour_ago,
        )
        .scalar()
    )

    return schemas.QueueStats(
        queue_id=queue_id,
        queued=counts["queued"],
        scheduled=counts["scheduled"],
        claimed=counts["claimed"],
        running=counts["running"],
        completed=counts["completed"],
        failed=counts["failed"],
        retrying=counts["retrying"],
        dead_letter=counts["dead_letter"],
        cancelled=counts["cancelled"],
        avg_duration_ms=avg_duration,
        throughput_last_hour=throughput or 0,
    )
