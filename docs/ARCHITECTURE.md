# Architecture

![Architecture diagram](architecture_diagram.png)

(Source: `architecture_diagram.svg` / regenerate with `dot -Tpng architecture.dot -o architecture_diagram.png`, dot file kept alongside for editing.)

## Components

**Web Dashboard** (`frontend/`) — static HTML/CSS/JS, no build step. Talks
to the API over REST for all mutations and reads, and to `/ws/live` over a
WebSocket for a live-updating Overview tab.

**API process** (`backend/app/`, run via `uvicorn app.main:app`) — a FastAPI
app exposing REST endpoints for auth, organizations, projects, queues, jobs,
workers, and the dashboard summary. It owns the WebSocket hub and a
background task that broadcasts a fresh dashboard snapshot to all connected
sockets every 2 seconds.

**Worker process** (`backend/worker/worker.py`) — one or more independent
OS processes (`python -m worker.worker`, run it multiple times for more
workers). Each worker:
1. Polls every active (non-paused) queue on an interval.
2. Atomically claims the single next-runnable job in a queue (see below).
3. Executes claimed jobs concurrently in a thread pool, bounded by both a
   global `--concurrency` limit and the queue's own `concurrency_limit`.
4. Sends heartbeats to the API (`POST /workers/{id}/heartbeat`) so the
   dashboard can show worker health, and detect workers that silently died
   (no heartbeat within `worker_heartbeat_timeout_seconds` -> shown offline).
5. On failure, applies the queue's configured retry strategy (fixed/linear/
   exponential backoff) or moves the job to the Dead Letter Queue once
   retries are exhausted.
6. Shuts down gracefully on SIGINT/SIGTERM: stops claiming new jobs,
   finishes in-flight jobs, sends a final heartbeat, deregisters, then exits.

**SQLite database** (`backend/scheduler.db`, WAL mode) — single source of
truth for all entities. WAL mode plus a busy-timeout let the API process and
multiple worker processes all read/write the same file concurrently without
"database is locked" errors under normal load. See
[DESIGN_DECISIONS.md](DESIGN_DECISIONS.md) for why SQLite (vs Postgres) was
chosen for this assignment and what changes for a multi-host deployment.

## Why the worker talks to the DB directly (not through the REST API)

Job claiming must be transactionally atomic and low-latency: two workers
racing on the same queue must never both execute the same job. Round-tripping
that through the REST API would add latency and a second place atomicity
could leak. So the worker imports the same SQLAlchemy models the API uses and
talks to the database directly for claiming/execution — the one thing that
*must* be atomic. It still talks to the API over HTTP for registration and
heartbeats, since those are naturally "fire and forget" and exercise the same
REST surface a monitoring tool would use.

## Atomic job claiming

```sql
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
```

This is a single SQL statement, so SQLite executes it as one atomic unit —
there is no window between "read a queued job" and "mark it claimed" for a
second worker to slip into. `tests/test_atomic_claim.py` proves this by
running 8 simulated workers on 8 real OS threads against 40 jobs
concurrently and asserting every job is claimed exactly once.

## Job lifecycle

```
queued/scheduled --(claim)--> claimed --(start)--> running --(success)--> completed
                                                       |
                                                       +--(failure, retries left)--> retrying --(backoff elapses)--> queued
                                                       |
                                                       +--(failure, retries exhausted)--> dead_letter
```

`cancelled` is reachable from any non-terminal state via `POST
/jobs/{id}/cancel`. Dead-lettered or cancelled jobs can be resubmitted via
`POST /jobs/{id}/retry`, which resets the attempt counter and re-queues them.

## Concurrency control

Two independent limits are enforced on every poll cycle:
- **Per-queue**: `queue.concurrency_limit` — at most N jobs from this queue
  may be `claimed`/`running` at once, across *all* workers.
- **Per-worker**: `--concurrency` — a single worker process never runs more
  than N jobs at once (bounded by its `ThreadPoolExecutor`).

A worker only claims a job when both budgets have headroom, so a busy queue
can't starve other queues of a slow worker's attention, and a single worker
can't oversubscribe a queue meant to run at low concurrency (e.g. a
rate-limited third-party API).
