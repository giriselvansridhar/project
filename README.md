# Distributed Job Scheduler

A production-inspired distributed job scheduling platform: a REST API, a
horizontally-scalable worker service, and a web dashboard, built for the
"Distributed Job Scheduler" intern assignment.

- **Backend**: Python, FastAPI, SQLAlchemy, SQLite (WAL mode)
- **Worker**: standalone Python process, atomic job claiming, thread-pool concurrency
- **Frontend**: plain HTML/CSS/JS + Chart.js (no build step)
- **Auth**: JWT bearer tokens
- **Tests**: pytest (26 tests: API, auth, retry math, and a live concurrency race test)

No Docker required — everything runs with a Python virtualenv.

## 1. Project layout

```
job-scheduler/
  backend/
    app/                  FastAPI app: models, schemas, routers, services
    worker/                worker.py (the worker process), job_handlers.py
    tests/                 pytest suite
    requirements.txt
  frontend/
    index.html, css/, js/  static dashboard (no build step)
  docs/
    ARCHITECTURE.md, ER_DIAGRAM, API.md, DESIGN_DECISIONS.md
```

## 2. Setup

Requires Python 3.10+.

```bash
cd backend
python3 -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

## 3. Run the API server

```bash
cd backend
source venv/bin/activate
uvicorn app.main:app --reload --port 8000
```

- API root: http://127.0.0.1:8000/
- Interactive API docs (Swagger UI): http://127.0.0.1:8000/docs
- Health check: http://127.0.0.1:8000/health

The database (`scheduler.db`, a SQLite file) is created automatically on
first run — no separate DB server or migration step needed.

## 4. Run one or more workers

In a second (and third, fourth, ...) terminal:

```bash
cd backend
source venv/bin/activate
python -m worker.worker --name worker-1 --concurrency 8
```

Run it again with a different `--name` in another terminal to see two
workers pull from the same queues without ever double-executing a job.
Stop a worker with `Ctrl+C` — it finishes in-flight jobs before exiting
(graceful shutdown).

Useful flags: `--concurrency N` (max jobs this worker runs at once),
`--poll-interval SECONDS`, `--heartbeat-interval SECONDS`,
`--api-base http://127.0.0.1:8000`.

## 5. Run the dashboard

The frontend is static — no build step. Simplest option:

```bash
cd frontend
python3 -m http.server 5500
```

Then open http://127.0.0.1:5500 in a browser. On the login screen, confirm
the "API base URL" field points at your running API (default
`http://127.0.0.1:8000`), then register a new account (or log in if you
already have one).

From the dashboard you can: create an organization → project → queue,
submit jobs of all five types (immediate/delayed/scheduled/recurring/batch),
watch them move through the job lifecycle in real time (via the WebSocket
live-update feed), pause/resume queues, inspect worker health, and requeue
jobs from the Dead Letter Queue.

## 6. Run the tests

```bash
cd backend
source venv/bin/activate
pytest tests/ -v
```

Tests use their own throwaway SQLite file (created in a temp directory), so
they never touch `scheduler.db` and are safe to run alongside a live server.

## 7. Quick end-to-end smoke test (curl)

```bash
# Register + log in
curl -X POST localhost:8000/auth/register -H 'Content-Type: application/json' \
  -d '{"email":"you@example.com","full_name":"You","password":"password123"}'
TOKEN=$(curl -s -X POST localhost:8000/auth/login \
  -d 'username=you@example.com&password=password123' | python3 -c "import sys,json;print(json.load(sys.stdin)['access_token'])")

# Create org -> project -> queue
ORG=$(curl -s -X POST localhost:8000/organizations -H "Authorization: Bearer $TOKEN" -d '{"name":"Acme"}' -H 'Content-Type: application/json' | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
PROJ=$(curl -s -X POST localhost:8000/projects -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d "{\"name\":\"P\",\"organization_id\":\"$ORG\"}" | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
QUEUE=$(curl -s -X POST localhost:8000/queues -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d "{\"project_id\":\"$PROJ\",\"name\":\"emails\"}" | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")

# Submit a job and watch it run once a worker is up
curl -X POST localhost:8000/jobs -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d "{\"queue_id\":\"$QUEUE\",\"name\":\"hello\",\"job_type\":\"immediate\",\"payload\":{\"duration_ms\":200}}"
```

## 8. Further reading

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — components, request/claim flow, the architecture diagram
- [`docs/ER_DIAGRAM.md`](docs/ER_DIAGRAM.md) — schema, keys, indexes, cascade behavior, the ER diagram
- [`docs/API.md`](docs/API.md) — endpoint reference
- [`docs/DESIGN_DECISIONS.md`](docs/DESIGN_DECISIONS.md) — trade-offs and what would change for a "real" production deployment

## 9. Demo job payload conventions

The worker's job handler is a stand-in for real business logic. It
understands a few payload keys so retries/DLQ/backoff can be demoed without
external dependencies:

| Payload | Behavior |
|---|---|
| `{}` | Succeeds after a short simulated delay |
| `{"duration_ms": 500}` | Simulates 500ms of work |
| `{"fail_times": 2}` | Fails on attempts 1 and 2, succeeds on attempt 3 (demoes retry -> success) |
| `{"fail": true}` | Always fails (demoes retries exhausted -> Dead Letter Queue) |

## Bonus features implemented

- **WebSocket live updates** — the dashboard's Overview tab is pushed a
  fresh snapshot every 2 seconds over `/ws/live`, with automatic reconnect
  and a polling fallback if the socket drops.
- **Rate limiting** — a sliding-window limiter (120 req/min/client by
  default) on the REST API, returning `429` with a `Retry-After` header.
