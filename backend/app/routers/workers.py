from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import models, schemas
from ..config import settings
from ..database import get_db
from ..deps import get_current_user

router = APIRouter(prefix="/workers", tags=["workers"])


@router.post("/register", response_model=schemas.WorkerOut, status_code=201)
def register_worker(payload: schemas.WorkerRegister, db: Session = Depends(get_db)):
    """Called by worker.py on startup. Not behind auth so a worker process
    can be a lightweight service credential in a real deployment; here it's
    open on localhost for simplicity of the demo."""
    worker = models.Worker(name=payload.name, concurrency=payload.concurrency)
    db.add(worker)
    db.commit()
    db.refresh(worker)
    return worker


@router.post("/{worker_id}/heartbeat", response_model=schemas.WorkerOut)
def heartbeat(worker_id: str, payload: schemas.HeartbeatIn, db: Session = Depends(get_db)):
    worker = db.get(models.Worker, worker_id)
    if not worker:
        raise HTTPException(status_code=404, detail="Worker not found")
    now = datetime.utcnow()
    worker.last_heartbeat_at = now
    worker.current_job_count = payload.active_job_count
    worker.status = payload.status
    db.add(models.WorkerHeartbeat(worker_id=worker_id, active_job_count=payload.active_job_count))
    db.commit()
    db.refresh(worker)
    return worker


@router.post("/{worker_id}/deregister", status_code=204)
def deregister(worker_id: str, db: Session = Depends(get_db)):
    worker = db.get(models.Worker, worker_id)
    if worker:
        worker.status = models.WorkerStatus.offline.value
        db.commit()
    return None


@router.get("", response_model=list[schemas.WorkerOut])
def list_workers(db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    workers = db.query(models.Worker).order_by(models.Worker.started_at.desc()).all()
    # Mark workers offline if they've missed their heartbeat window
    cutoff = datetime.utcnow() - timedelta(seconds=settings.worker_heartbeat_timeout_seconds)
    changed = False
    for w in workers:
        if w.status != models.WorkerStatus.offline.value and w.last_heartbeat_at < cutoff:
            w.status = models.WorkerStatus.offline.value
            changed = True
    if changed:
        db.commit()
    return workers
