from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from .. import models, schemas
from ..database import get_db
from ..deps import get_current_user
from ..services import job_service
from .queues import _get_queue_or_404

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.post("", response_model=list[schemas.JobOut], status_code=201)
def create_job(
    payload: schemas.JobCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    _get_queue_or_404(db, payload.queue_id, current_user.id)
    try:
        jobs = job_service.create_jobs(db, payload)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return jobs


@router.get("", response_model=schemas.PaginatedResponse)
def list_jobs(
    queue_id: str | None = None,
    status: str | None = None,
    job_type: str | None = None,
    batch_id: str | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=200),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    q = db.query(models.Job)
    if queue_id:
        _get_queue_or_404(db, queue_id, current_user.id)
        q = q.filter(models.Job.queue_id == queue_id)
    else:
        # scope to queues the user can access
        q = (
            q.join(models.Queue)
            .join(models.Project, models.Project.id == models.Queue.project_id)
            .join(models.OrganizationMembership, models.OrganizationMembership.organization_id == models.Project.organization_id)
            .filter(models.OrganizationMembership.user_id == current_user.id)
        )
    if status:
        q = q.filter(models.Job.status == status)
    if job_type:
        q = q.filter(models.Job.job_type == job_type)
    if batch_id:
        q = q.filter(models.Job.batch_id == batch_id)

    total = q.count()
    items = (
        q.order_by(models.Job.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    return schemas.PaginatedResponse(
        total=total, page=page, page_size=page_size,
        items=[schemas.JobOut.model_validate(i) for i in items],
    )


def _get_job_or_404(db: Session, job_id: str, user_id: str) -> models.Job:
    job = db.get(models.Job, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    _get_queue_or_404(db, job.queue_id, user_id)
    return job


@router.get("/{job_id}", response_model=schemas.JobDetailOut)
def get_job(job_id: str, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    return _get_job_or_404(db, job_id, current_user.id)


@router.post("/{job_id}/cancel", response_model=schemas.JobOut)
def cancel_job(job_id: str, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    job = _get_job_or_404(db, job_id, current_user.id)
    if job.status in ("completed", "cancelled", "dead_letter"):
        raise HTTPException(status_code=400, detail=f"Cannot cancel a job in status '{job.status}'")
    job.status = "cancelled"
    db.commit()
    db.refresh(job)
    return job


@router.post("/{job_id}/retry", response_model=schemas.JobOut)
def retry_job(job_id: str, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    """Manually requeue a job from failed/dead_letter (e.g. from the dashboard)."""
    job = _get_job_or_404(db, job_id, current_user.id)
    if job.status not in ("failed", "dead_letter", "cancelled"):
        raise HTTPException(status_code=400, detail=f"Cannot retry a job in status '{job.status}'")
    job.status = "queued"
    job.attempt_count = 0
    job.error = None
    job.claimed_by = None
    job.claimed_at = None
    job.next_retry_at = None
    from datetime import datetime
    job.run_at = datetime.utcnow()
    db.commit()
    db.refresh(job)
    return job


@router.get("/dlq/list", response_model=list[schemas.DeadLetterOut])
def list_dead_letters(
    queue_id: str | None = None,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    q = db.query(models.DeadLetterEntry)
    if queue_id:
        _get_queue_or_404(db, queue_id, current_user.id)
        q = q.filter(models.DeadLetterEntry.queue_id == queue_id)
    else:
        q = (
            q.join(models.Queue, models.Queue.id == models.DeadLetterEntry.queue_id)
            .join(models.Project, models.Project.id == models.Queue.project_id)
            .join(models.OrganizationMembership, models.OrganizationMembership.organization_id == models.Project.organization_id)
            .filter(models.OrganizationMembership.user_id == current_user.id)
        )
    return q.order_by(models.DeadLetterEntry.moved_at.desc()).all()
