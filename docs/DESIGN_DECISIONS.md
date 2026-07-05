# Design Decisions & Trade-offs

## 1. SQLite (WAL mode) instead of PostgreSQL

**Decision**: SQLite, with WAL journal mode and a 30s busy-timeout, no
Docker required.

**Why**: the brief explicitly asked to avoid Docker, and grading/demo
convenience (clone, `pip install`, run — no external DB server, no
connection strings, no migration step) matters more here than production
scale. WAL mode is what makes this viable at all: it lets the API process
and several worker processes read/write the same file concurrently without
constant "database is locked" errors, because readers don't block writers.

**Trade-off**: SQLite serializes writers (only one write transaction
commits at a time), and it doesn't scale across multiple machines — the
worker's direct-DB-access design (see #2) only works because API and
workers share one filesystem. **What changes for production**: swap
`DATABASE_URL` to Postgres, replace the raw `UPDATE ... RETURNING`
claim query with `SELECT ... FOR UPDATE SKIP LOCKED` (Postgres's
purpose-built mechanism for exactly this "many workers, one queue" pattern),
and the rest of the codebase — ORM models, routers, retry logic — is
unchanged, since none of it is SQLite-specific except `database.py`'s
pragmas.

## 2. Worker talks to the DB directly, not through the REST API

**Decision**: `worker/worker.py` imports the same SQLAlchemy models as the
API and claims/executes jobs via direct DB transactions. It only uses HTTP
for register/heartbeat/deregister.

**Why**: job claiming has to be atomic and low-latency, polled continuously.
Doing it as `UPDATE ... WHERE id = (SELECT ...) RETURNING id` in one
statement is trivially atomic under SQLite/Postgres. Wrapping that in a REST
call would add a network hop to the hottest path in the system and move the
atomicity guarantee from "one SQL statement" to "correctly implemented
distributed locking in the API layer" — more moving parts for no benefit
here, since worker and API already share the same codebase and (in this
deployment) the same machine/filesystem.

**Trade-off**: this only works because the worker has direct database
credentials/access. In a stricter multi-tenant production system you might
want workers to be less trusted than the API (e.g., they run
customer-provided code) — at that point you'd push claiming behind a
minimal internal RPC (gRPC/HTTP) that does nothing but the atomic claim, so
the worker process itself never touches the DB directly.

## 3. Polling-based dashboard broadcast instead of a message bus

**Decision**: the WebSocket hub (`app/websocket_manager.py`) doesn't receive
push events from the worker. Instead, a background `asyncio` task in the API
process polls the DB every 2 seconds and broadcasts a snapshot to all
connected dashboards.

**Why**: the worker is a separate OS process; getting it to push events to
the API's in-memory WebSocket connections would need a pub/sub layer (Redis,
a message queue) purely to fan out "a job finished" notifications — real
infrastructure for what a 2-second poll already delivers convincingly for a
dashboard. This keeps the whole system dependency-free.

**Trade-off**: worst case 2s of staleness on the live view, and every
connected dashboard client causes one extra DB query every 2s regardless of
whether anything changed. Fine at demo scale (single digits of dashboard
clients); **what changes for production**: emit real events (e.g. to Redis
pub/sub or a message queue) from the worker on state transitions, and have
the API subscribe and forward — true push, no polling, no staleness window.

## 4. Thread pool (not asyncio) for job execution in the worker

**Decision**: `worker.py` uses a `ThreadPoolExecutor` for concurrent job
execution rather than `asyncio` tasks.

**Why**: the job handler a real integrator plugs in (`job_handlers.py`) is
almost certainly going to call blocking libraries (a database driver, a
requests-style HTTP client, a subprocess). Building the worker on asyncio
would push "must be careful to use only async-safe libraries in every job
handler" onto every future job type. A thread pool means job handlers can be
ordinary blocking Python and still run concurrently, at the cost of some
thread overhead and the GIL capping true CPU parallelism (acceptable — most
job workloads here are I/O-bound: HTTP calls, DB writes, file I/O).

## 5. Naive (timezone-less) UTC datetimes everywhere

**Decision**: every stored/compared timestamp is naive UTC
(`datetime.utcnow()`), normalized at the API boundary if a client sends a
timezone-aware ISO string.

**Why**: SQLite has no native timezone-aware column type — mixing naive and
aware `datetime` objects raises `TypeError` on comparison the moment a value
round-trips through SQLite and comes back naive while another value in the
same comparison is still aware. Standardizing on naive UTC everywhere (with
one normalization point) is simpler and more reliable than trying to keep
tz-awareness consistent through an ORM + a DB engine that doesn't support it.

## 6. JWT bearer tokens (not server sessions)

**Decision**: stateless JWTs, 24h expiry, `python-jose` + `passlib[bcrypt]`.

**Why**: no session store needed (consistent with "no extra infrastructure"
elsewhere in this design), and it's the standard fit for a SPA-style
dashboard talking to a REST API. **Trade-off**: no server-side revocation —
a leaked token is valid until it expires. Acceptable for this assignment;
production would add a short-lived access token + refresh token pair, or a
revocation list.

## 7. Retry policies as their own table, configurable per queue

**Decision**: `RetryPolicy(strategy, max_retries, base_delay_seconds,
max_delay_seconds)` is a separate table referenced by `Queue`, with an
optional per-job `max_retries` override.

**Why**: different queues have very different failure-retry needs (a
webhook-delivery queue wants exponential backoff over hours; a
cache-warming queue wants a fixed 1s retry, twice, then give up). Modeling
this as data rather than code means adding a new queue with different retry
behavior needs zero code changes.

## 8. Idempotency via a unique constraint, not a dedupe cache

**Decision**: `Job` has `UNIQUE(queue_id, idempotency_key)`. Submitting the
same idempotency key twice in the same queue returns a 400, not a silent
duplicate.

**Why**: this is the simplest mechanism that actually prevents double
execution from a retried "create job" API call, and it's enforced by the
database itself rather than application logic that could race. **Trade-off**:
the caller has to handle the 400 (typically: treat it as "already
submitted, fine") rather than getting back the original job; a fancier
implementation would return the existing job on conflict. Kept simple here
since job *creation* idempotency is a different concern from job *execution*
idempotency (the latter — safe-to-run-twice job handlers — is the
responsibility of whatever real handler gets plugged into
`job_handlers.py`, same as in any job queue system).

## 9. In-memory rate limiting (bonus feature), not distributed

**Decision**: a sliding-window counter keyed by client IP/token, held in
process memory (`app/rate_limit.py`).

**Why**: demonstrates the mechanism (429 + `Retry-After` + rate-limit
headers) without adding Redis just for this. **Trade-off**: limits are
per-process, so running multiple API replicas behind a load balancer would
let a client get `N × replica_count` requests through. Production fix: move
the counter to Redis (`INCR` + `EXPIRE`), which is a small, contained change
since the middleware already isolates the counting logic.

## 10. No frontend build step

**Decision**: the dashboard is plain HTML/CSS/JS loaded directly by the
browser, with Chart.js from a CDN — no React/webpack/npm install.

**Why**: this assignment is evaluated by someone who has to clone and run
it. A build step is one more thing that can fail on an unfamiliar machine
(Node version mismatches, lockfile drift). A ~350-line vanilla JS app is
small enough that the usual reasons to reach for a framework (component
reuse at scale, complex state management) don't apply yet. **Trade-off**:
this doesn't scale gracefully if the dashboard grows much larger — that
would be the point to introduce a framework and a build step.

## 11. Testing strategy: fast unit/integration tests over full-process E2E

**Decision**: the automated test suite (`pytest`, 26 tests) uses FastAPI's
`TestClient` against an isolated throwaway SQLite file, plus one test that
exercises the *actual* worker claiming code (`worker.worker.Worker.claim_next_job`)
directly from multiple threads — rather than spinning up real `uvicorn` +
`worker.py` OS processes in CI.

**Why**: this covers the reliability-critical path (atomic claiming under
real concurrency, with real SQL, real threads) without the flakiness of
managing subprocess lifecycles in CI. The full multi-process scenario
(two real `python -m worker.worker` processes against a running API) was
run manually during development — see the worked example in
`README.md` §4 — and is easy to reproduce by hand, but isn't part of the
automated suite because process orchestration in CI is a different (and
noisier) engineering problem than what this suite is trying to prove.
