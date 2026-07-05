"""
Reliability & Concurrency: prove that job claiming is atomic.

Many "simulated workers" (real DB sessions, real SQL, running on real OS
threads) hammer the same queue concurrently. If the UPDATE ... WHERE id =
(SELECT ...) pattern in worker.worker.Worker.claim_next_job were not atomic,
two threads could claim the same job -- this test would catch that as a
duplicate in the claimed-ids list.
"""
import threading
from concurrent.futures import ThreadPoolExecutor

from app import models
from app.database import SessionLocal
from worker.worker import Worker


def _make_sim_worker(name, real_worker_id):
    w = Worker(name=name, concurrency=1, api_base="http://unused", poll_interval=1, heartbeat_interval=999)
    w.worker_id = real_worker_id  # a row that satisfies jobs.claimed_by's FK constraint
    return w


def test_concurrent_workers_never_claim_the_same_job(queue_setup):
    client, qid = queue_setup["client"], queue_setup["queue"]["id"]
    n_jobs = 40
    for i in range(n_jobs):
        r = client.post("/jobs", json={"queue_id": qid, "name": f"race-job-{i}", "job_type": "immediate"})
        assert r.status_code == 201

    claims = []
    claims_lock = threading.Lock()
    n_sim_workers = 8

    # jobs.claimed_by has a FK to workers.id, so each simulated worker needs a
    # real row (mirrors what worker.py's register() call does in production).
    real_worker_ids = []
    for i in range(n_sim_workers):
        r = client.post("/workers/register", json={"name": f"sim-worker-{i}", "concurrency": 1})
        assert r.status_code == 201
        real_worker_ids.append(r.json()["id"])

    def hammer(worker_name, real_worker_id):
        sim = _make_sim_worker(worker_name, real_worker_id)
        local_claims = []
        db = SessionLocal()
        try:
            while True:
                job = sim.claim_next_job(db, qid)
                if job is None:
                    break
                local_claims.append(job.id)
        finally:
            db.close()
        with claims_lock:
            claims.extend(local_claims)

    with ThreadPoolExecutor(max_workers=n_sim_workers) as pool:
        futures = [pool.submit(hammer, f"sim-worker-{i}", real_worker_ids[i]) for i in range(n_sim_workers)]
        for f in futures:
            f.result()

    assert len(claims) == n_jobs, f"expected exactly {n_jobs} claims, got {len(claims)}"
    assert len(set(claims)) == n_jobs, "a job was claimed more than once -- atomicity violated"

    # every job should now be in 'claimed' status with a claimed_by set
    db = SessionLocal()
    try:
        jobs = db.query(models.Job).filter(models.Job.queue_id == qid, models.Job.name.like("race-job-%")).all()
        assert all(j.status == "claimed" for j in jobs)
        assert all(j.claimed_by is not None for j in jobs)
    finally:
        db.close()
