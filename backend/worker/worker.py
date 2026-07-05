"""
Distributed Job Scheduler -- Worker Service.

Run (from backend/, with the API server already running):
    python -m worker.worker --name worker-1 --concurrency 8

Responsibilities (per the assignment spec):
  * Poll every active (non-paused) queue.
  * Atomically claim jobs so two worker processes never run the same job.
  * Execute jobs concurrently, bounded by both a global worker concurrency
    limit and each queue's own concurrency_limit.
  * Send periodic heartbeats to the API.
  * Support graceful shutdown (SIGINT/SIGTERM): stop claiming new jobs, let
    in-flight jobs finish, deregister, then exit.
  * Apply configurable retry backoff (fixed/linear/exponential) and move
    permanently-failed jobs to the Dead Letter Queue.

Architecture note: the worker talks to the database directly (through the
same SQLAlchemy models as the API) for job claiming/execution, since that is
the one path that must be transactionally atomic and low-latency. It talks
to the API over HTTP only for registration/heartbeats, which are naturally
"fire and forget" and exercise the same REST surface a monitoring tool would
use. See docs/DESIGN_DECISIONS.md for the trade-offs of this split.
"""
import argparse
import json
import logging
import os
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import httpx
from sqlalchemy import text

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import SessionLocal  # noqa: E402
from app import models  # noqa: E402
from app.services.retry import compute_delay_seconds  # noqa: E402
from app.services.job_service import (  # noqa: E402
    promote_due_jobs, promote_retrying_jobs, materialize_recurring_jobs,
)
from worker.job_handlers import execute as run_handler, JobExecutionError  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
log = logging.getLogger("worker")


class Worker:
    def __init__(self, name: str, concurrency: int, api_base: str, poll_interval: float, heartbeat_interval: float):
        self.name = name
        self.concurrency = concurrency
        self.api_base = api_base.rstrip("/")
        self.poll_interval = poll_interval
        self.heartbeat_interval = heartbeat_interval

        self.worker_id: str | None = None
        self.http = httpx.Client(timeout=5.0, trust_env=False)
        self.executor = ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="job")
        self.shutdown_event = threading.Event()
        self._inflight_lock = threading.Lock()
        self._inflight: set[str] = set()  # job ids currently executing

    # ---------- lifecycle ----------
    def register(self):
        r = self.http.post(f"{self.api_base}/workers/register", json={"name": self.name, "concurrency": self.concurrency})
        r.raise_for_status()
        self.worker_id = r.json()["id"]
        log.info("Registered as worker_id=%s (%s, concurrency=%d)", self.worker_id, self.name, self.concurrency)

    def deregister(self):
        if self.worker_id:
            try:
                self.http.post(f"{self.api_base}/workers/{self.worker_id}/deregister")
            except Exception as e:
                log.warning("Deregister failed: %s", e)

    def send_heartbeat(self):
        if not self.worker_id:
            return
        active = len(self._inflight)
        status = "busy" if active > 0 else "idle"
        try:
            self.http.post(
                f"{self.api_base}/workers/{self.worker_id}/heartbeat",
                json={"active_job_count": active, "status": status},
            )
        except Exception as e:
            log.warning("Heartbeat failed: %s", e)

    def install_signal_handlers(self):
        def _handle(signum, frame):
            log.info("Received signal %s -- finishing in-flight jobs, then shutting down gracefully...", signum)
            self.shutdown_event.set()

        signal.signal(signal.SIGINT, _handle)
        signal.signal(signal.SIGTERM, _handle)

    # ---------- claiming ----------
    def claim_next_job(self, db, queue_id: str) -> models.Job | None:
        """Atomically claim the single highest-priority runnable job in a
        queue. Uses UPDATE ... WHERE id = (SELECT ...) RETURNING id, which
        SQLite executes as one indivisible statement -- two worker processes
        racing on the same queue can never both claim the same row."""
        now = datetime.utcnow()
        result = db.execute(
            text(
                """
                UPDATE jobs
                SET status = 'claimed', claimed_by = :worker_id, claimed_at = :now
                WHERE id = (
                    SELECT id FROM jobs
                    WHERE queue_id = :queue_id
                      AND status = 'queued'
                      AND (run_at IS NULL OR run_at <= :now)
                    ORDER BY priority DESC, created_at ASC
                    LIMIT 1
                )
                AND status = 'queued'
                RETURNING id
                """
            ),
            {"worker_id": self.worker_id, "now": now, "queue_id": queue_id},
        )
        row = result.fetchone()
        db.commit()
        if row is None:
            return None
        return db.get(models.Job, row[0])

    def active_count_for_queue(self, db, queue_id: str) -> int:
        return (
            db.query(models.Job)
            .filter(models.Job.queue_id == queue_id, models.Job.status.in_(["claimed", "running"]))
            .count()
        )

    def poll_and_dispatch(self):
        db = SessionLocal()
        try:
            promote_due_jobs(db)
            promote_retrying_jobs(db)
            materialize_recurring_jobs(db)

            queues = db.query(models.Queue).filter(models.Queue.is_paused.is_(False)).order_by(models.Queue.priority.desc()).all()
            for queue in queues:
                if self.shutdown_event.is_set():
                    break
                global_slots_free = self.concurrency - len(self._inflight)
                if global_slots_free <= 0:
                    break
                active_in_queue = self.active_count_for_queue(db, queue.id)
                queue_slots_free = max(0, queue.concurrency_limit - active_in_queue)
                slots = min(global_slots_free, queue_slots_free)
                for _ in range(slots):
                    job = self.claim_next_job(db, queue.id)
                    if job is None:
                        break
                    with self._inflight_lock:
                        self._inflight.add(job.id)
                    self.executor.submit(self._run_job_safely, job.id)
        finally:
            db.close()

    # ---------- execution ----------
    def _run_job_safely(self, job_id: str):
        try:
            self._run_job(job_id)
        except Exception:
            log.exception("Unhandled error executing job %s", job_id)
        finally:
            with self._inflight_lock:
                self._inflight.discard(job_id)

    def _run_job(self, job_id: str):
        db = SessionLocal()
        try:
            job = db.get(models.Job, job_id)
            if job is None:
                return
            queue = db.get(models.Queue, job.queue_id)
            retry_policy = queue.retry_policy if queue and queue.retry_policy else None

            attempt_number = job.attempt_count + 1
            job.status = models.JobStatus.running.value
            job.started_at = datetime.utcnow()
            db.commit()

            execution = models.JobExecution(
                job_id=job.id, worker_id=self.worker_id, attempt_number=attempt_number, status="running"
            )
            db.add(execution)
            db.add(models.JobLog(job_id=job.id, level="info", message=f"Attempt {attempt_number} started on {self.name}"))
            db.commit()

            start = time.monotonic()
            try:
                result = run_handler(job.name, job.payload, attempt_number)
                duration_ms = int((time.monotonic() - start) * 1000)

                job.status = models.JobStatus.completed.value
                job.completed_at = datetime.utcnow()
                job.attempt_count = attempt_number
                job.result = result
                execution.status = "completed"
                execution.finished_at = datetime.utcnow()
                execution.duration_ms = duration_ms
                db.add(models.JobLog(job_id=job.id, execution_id=execution.id, level="info", message=result))
                db.commit()
                log.info("Job %s (%s) completed in %dms", job.id, job.name, duration_ms)

            except JobExecutionError as e:
                duration_ms = int((time.monotonic() - start) * 1000)
                execution.status = "failed"
                execution.finished_at = datetime.utcnow()
                execution.duration_ms = duration_ms
                execution.error_message = str(e)
                job.attempt_count = attempt_number
                job.error = str(e)

                strategy = retry_policy.strategy if retry_policy else "exponential"
                base_delay = retry_policy.base_delay_seconds if retry_policy else 5.0
                max_delay = retry_policy.max_delay_seconds if retry_policy else 3600.0
                max_retries = job.max_retries if job.max_retries is not None else (
                    retry_policy.max_retries if retry_policy else 3
                )

                db.add(models.JobLog(job_id=job.id, execution_id=execution.id, level="error", message=str(e)))

                if attempt_number <= max_retries:
                    delay = compute_delay_seconds(strategy, attempt_number, base_delay, max_delay)
                    job.status = models.JobStatus.retrying.value
                    job.next_retry_at = datetime.utcnow() + timedelta(seconds=delay)
                    db.add(models.JobLog(
                        job_id=job.id, level="warn",
                        message=f"Will retry in {delay:.1f}s (attempt {attempt_number}/{max_retries}, strategy={strategy})",
                    ))
                    log.warning("Job %s failed (attempt %d/%d), retrying in %.1fs", job.id, attempt_number, max_retries, delay)
                else:
                    job.status = models.JobStatus.dead_letter.value
                    job.completed_at = datetime.utcnow()
                    db.add(models.DeadLetterEntry(
                        job_id=job.id, queue_id=job.queue_id, payload=job.payload,
                        error_message=str(e), attempt_count=attempt_number,
                        original_created_at=job.created_at,
                    ))
                    db.add(models.JobLog(job_id=job.id, level="error", message="Retries exhausted -- moved to Dead Letter Queue"))
                    log.error("Job %s exhausted retries (%d) -- moved to DLQ", job.id, max_retries)

                db.commit()
        finally:
            db.close()

    # ---------- main loop ----------
    def run(self):
        self.install_signal_handlers()
        self.register()
        last_heartbeat = 0.0
        try:
            while not self.shutdown_event.is_set():
                self.poll_and_dispatch()
                now = time.monotonic()
                if now - last_heartbeat >= self.heartbeat_interval:
                    self.send_heartbeat()
                    last_heartbeat = now
                self.shutdown_event.wait(self.poll_interval)
        finally:
            log.info("Shutting down: waiting for %d in-flight job(s) to finish...", len(self._inflight))
            self.executor.shutdown(wait=True)
            self.send_heartbeat()
            self.deregister()
            log.info("Worker %s stopped cleanly.", self.name)


def main():
    parser = argparse.ArgumentParser(description="Distributed Job Scheduler worker process")
    parser.add_argument("--name", default=f"worker-{os.getpid()}")
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--api-base", default="http://127.0.0.1:8000")
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument("--heartbeat-interval", type=float, default=5.0)
    args = parser.parse_args()

    worker = Worker(
        name=args.name,
        concurrency=args.concurrency,
        api_base=args.api_base,
        poll_interval=args.poll_interval,
        heartbeat_interval=args.heartbeat_interval,
    )
    worker.run()


if __name__ == "__main__":
    main()
