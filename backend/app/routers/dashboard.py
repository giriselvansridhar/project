from datetime import datetime, timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func
from sqlalchemy.orm import Session

from .. import models
from ..database import get_db
from ..deps import get_current_user

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


def build_summary(db: Session) -> dict:
    """Single aggregated payload the dashboard (and the WS broadcaster) can
    poll cheaply instead of issuing a dozen small requests."""
    status_rows = db.query(models.Job.status, func.count(models.Job.id)).group_by(models.Job.status).all()
    status_counts = {s: c for s, c in status_rows}

    workers = db.query(models.Worker).all()
    worker_summary = [
        {
            "id": w.id,
            "name": w.name,
            "status": w.status,
            "concurrency": w.concurrency,
            "current_job_count": w.current_job_count,
            "last_heartbeat_at": w.last_heartbeat_at.isoformat(),
        }
        for w in workers
    ]

    queues = db.query(models.Queue).all()
    queue_summary = [
        {"id": q.id, "name": q.name, "is_paused": q.is_paused, "concurrency_limit": q.concurrency_limit}
        for q in queues
    ]

    since = datetime.utcnow() - timedelta(hours=6)
    throughput_rows = (
        db.query(func.strftime("%Y-%m-%d %H:00", models.Job.completed_at).label("bucket"), func.count(models.Job.id))
        .filter(models.Job.status == "completed", models.Job.completed_at >= since)
        .group_by("bucket")
        .order_by("bucket")
        .all()
    )
    throughput = [{"bucket": b, "count": c} for b, c in throughput_rows]

    dlq_count = db.query(func.count(models.DeadLetterEntry.id)).filter(
        models.DeadLetterEntry.reprocessed.is_(False)
    ).scalar()

    return {
        "status_counts": status_counts,
        "workers": worker_summary,
        "queues": queue_summary,
        "throughput_by_hour": throughput,
        "dlq_pending": dlq_count or 0,
        "generated_at": datetime.utcnow().isoformat(),
    }


@router.get("/summary")
def summary(db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    return build_summary(db)
