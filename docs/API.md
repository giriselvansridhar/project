# API Documentation

Full interactive documentation (auto-generated from the code, always
up to date) is served by the running API at **`/docs`** (Swagger UI) and
**`/redoc`**. This document is a human-readable companion covering auth,
conventions, and a summary of every endpoint.

Base URL (local dev): `http://127.0.0.1:8000`

## Authentication

All endpoints except `/auth/register`, `/auth/login`, `/health`, `/`,
`/workers/register` and `/workers/{id}/heartbeat` require a JWT bearer
token.

```
Authorization: Bearer <token>
```

Get a token:

```bash
curl -X POST localhost:8000/auth/register -H 'Content-Type: application/json' \
  -d '{"email":"you@example.com","full_name":"You","password":"password123"}'

curl -X POST localhost:8000/auth/login \
  -d 'username=you@example.com&password=password123'
# -> {"access_token": "...", "token_type": "bearer"}
```

(`/auth/login` takes `application/x-www-form-urlencoded`, per the OAuth2
password-flow convention FastAPI's security helpers expect — note the field
is `username`, holding the email.)

## Conventions

- **Pagination**: list-jobs supports `page` (1-indexed) and `page_size`
  (max 200), returning `{total, page, page_size, items}`.
- **Filtering**: `GET /jobs` accepts `queue_id`, `status`, `job_type`,
  `batch_id` as query parameters, all optional and combinable.
- **Errors**: structured JSON `{"detail": "..."}` with a matching HTTP
  status (400 validation, 401 unauthenticated, 403 not a member of the
  owning organization, 404 not found, 429 rate-limited).
- **Rate limiting**: 120 requests/minute per client by default (bonus
  feature); responses include `X-RateLimit-Limit` / `X-RateLimit-Remaining`,
  and a 429 includes `Retry-After`.
- **Authorization model**: access to a project/queue/job requires the
  caller's user to be a member (any role) of the owning organization —
  enforced on every read and write, not just creation.

## Endpoints

### Auth
| Method | Path | Description |
|---|---|---|
| POST | `/auth/register` | Create a user account |
| POST | `/auth/login` | Exchange email+password for a JWT |
| GET | `/auth/me` | Current authenticated user |

### Organizations & Projects
| Method | Path | Description |
|---|---|---|
| POST | `/organizations` | Create an organization (caller becomes `owner`) |
| GET | `/organizations` | List organizations the caller belongs to |
| GET | `/organizations/{id}` | Get one organization |
| POST | `/projects` | Create a project under an organization |
| GET | `/projects?organization_id=` | List projects (optionally filtered by org) |
| GET | `/projects/{id}` | Get one project |

### Queues
| Method | Path | Description |
|---|---|---|
| POST | `/queues` | Create a queue (with an inline retry policy) under a project |
| GET | `/queues?project_id=` | List queues (optionally filtered by project) |
| GET | `/queues/{id}` | Get one queue |
| PATCH | `/queues/{id}` | Update priority / concurrency_limit / is_paused |
| POST | `/queues/{id}/pause` | Pause a queue (workers stop claiming from it) |
| POST | `/queues/{id}/resume` | Resume a paused queue |
| GET | `/queues/{id}/stats` | Status counts, average duration, last-hour throughput |

### Jobs
| Method | Path | Description |
|---|---|---|
| POST | `/jobs` | Create job(s) — see job types below. Returns a list (batch creates many; recurring creates zero Job rows, just a template) |
| GET | `/jobs?queue_id=&status=&job_type=&batch_id=&page=&page_size=` | Paginated, filterable job list |
| GET | `/jobs/{id}` | Job detail, including execution history and logs |
| POST | `/jobs/{id}/cancel` | Cancel a non-terminal job |
| POST | `/jobs/{id}/retry` | Requeue a failed/dead-lettered/cancelled job from scratch |
| GET | `/jobs/dlq/list?queue_id=` | List Dead Letter Queue entries |

**Job creation payload** (`POST /jobs`):

```jsonc
{
  "queue_id": "...",
  "name": "send_welcome_email",
  "job_type": "immediate",      // immediate | delayed | scheduled | recurring | batch
  "payload": {"to": "user@example.com"},
  "priority": 0,
  "idempotency_key": "optional-unique-per-queue-key",
  "max_retries": null,           // null = fall back to the queue's retry policy

  "delay_seconds": 30,           // required for job_type=delayed
  "run_at": "2026-08-01T09:00:00Z",   // required for job_type=scheduled
  "cron_expression": "0 * * * *",     // required for job_type=recurring
  "batch_payloads": [{"to": "a@x.com"}, {"to": "b@x.com"}]  // required for job_type=batch
}
```

### Workers
| Method | Path | Description |
|---|---|---|
| POST | `/workers/register` | Called by `worker.py` on startup (no auth — service credential in a real deployment) |
| POST | `/workers/{id}/heartbeat` | Called periodically by the worker |
| POST | `/workers/{id}/deregister` | Called on graceful shutdown |
| GET | `/workers` | List workers (auto-marks stale ones `offline`) |

### Dashboard & realtime
| Method | Path | Description |
|---|---|---|
| GET | `/dashboard/summary` | Aggregated status counts, worker/queue summaries, hourly throughput, DLQ pending count |
| WS | `/ws/live` | Bonus feature: pushes a `dashboard_snapshot` event every 2s to connected dashboards |

### Misc
| Method | Path | Description |
|---|---|---|
| GET | `/` | Service banner + links |
| GET | `/health` | Liveness check |
