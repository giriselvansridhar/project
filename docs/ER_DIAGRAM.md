# Database Design / ER Diagram

![ER diagram](er_diagram.png)

(Source: `er.dot` / regenerate with `dot -Tpng er.dot -o er_diagram.png`.)

Entities map 1:1 onto the assignment spec: **Users, Organizations, Projects,
Queues, Jobs, Job Executions, Retry Policies, Workers, Worker Heartbeats,
Job Logs, Scheduled Jobs, Dead Letter Queue entries.**

## Keys, indexes, and why

| Table | Primary key | Notable indexes / constraints | Why |
|---|---|---|---|
| `users` | `id` (UUID) | unique `email` | fast login lookup by email |
| `organization_memberships` | `id` | unique `(user_id, organization_id)` | one role per user per org (RBAC), also the join table an org's access-control checks query on |
| `projects` | `id` | index `organization_id` | list-projects-by-org is the common query |
| `queues` | `id` | unique `(project_id, name)`; index `(project_id, is_paused)` | queue names must be unique within a project; the dashboard's "show active queues for this project" query filters on both columns |
| `jobs` | `id` | index `(queue_id, status, run_at)`; index `batch_id`; unique `(queue_id, idempotency_key)` | the composite index is the one the worker's claim query hits on every poll — `queue_id` narrows to one queue, `status='queued'` narrows to runnable rows, `run_at` orders/filters delayed jobs. The idempotency unique constraint lets a client safely retry a "create job" API call without risking a duplicate. |
| `job_executions` | `id` | index `job_id` | one row per attempt; "show retry history for this job" is the primary read pattern |
| `job_logs` | `id` | index `job_id` | freeform execution log lines, queried per-job |
| `retry_policies` | `id` | — | small, rarely-queried reference table |
| `workers` | `id` | — | small table, read in full for the dashboard's worker list |
| `worker_heartbeats` | `id` | index `(worker_id, heartbeat_at)` | "last heartbeat for worker X" / time-series pruning |
| `scheduled_jobs` | `id` | index `next_run_at` | the cron materializer's query is "templates whose next_run_at has elapsed" |
| `dead_letter_entries` | `id` | index `job_id`, index `queue_id` | DLQ browser is filtered per-queue |

## Normalization

The schema is in 3NF: every non-key column depends on the whole primary key
and nothing but the key. Notably:
- `RetryPolicy` is its own table (not columns on `Queue`) so a policy's
  definition isn't duplicated if reused, and so `Queue` doesn't grow a new
  column every time a new backoff parameter is added.
- `JobExecution` is separate from `Job` specifically so retry history isn't
  lossy: a job that fails twice then succeeds has three `JobExecution` rows
  and one `Job` row, rather than overwriting attempt data in place.
- `OrganizationMembership` is a proper join table (not a `role` column
  directly on `User`) since a user can belong to multiple organizations with
  different roles in each.

The one deliberate denormalization: `DeadLetterEntry` copies `payload` and
`error_message` from the job at the moment it's dead-lettered, rather than
just pointing at `job_id`. This is intentional — it means the DLQ browser
survives if the parent `Job` is later purged, and it snapshots the exact
failure context instead of "whatever the job's error column happens to say
now."

## Cascading behavior

Deletes cascade downward through the ownership hierarchy so tearing down an
organization or project never leaves orphaned rows:

```
Organization --CASCADE--> Project --CASCADE--> Queue --CASCADE--> Job --CASCADE--> JobExecution
                                        |                  |
                                        +--CASCADE--> ScheduledJob   +--CASCADE--> JobLog
                                        |
                                        +--CASCADE--> DeadLetterEntry
```

`Worker` deletion is `SET NULL` on `Job.claimed_by` and
`JobExecution.worker_id` rather than cascading — a worker process going away
(or being pruned) should not delete the historical record of jobs it ran.
`ScheduledJob` deletion similarly `SET NULL`s `Job.scheduled_job_id` so
materialized job history survives if the recurring template is removed.

## Performance considerations

- **WAL mode + busy_timeout** (set in `app/database.py`) let the API and
  multiple worker processes read/write the same SQLite file concurrently.
  Readers never block writers and vice versa in WAL mode; the busy_timeout
  makes a writer retry for up to 30s instead of raising "database is
  locked" if two writers do briefly collide.
- **The `(queue_id, status, run_at)` composite index on `jobs`** is the most
  performance-critical index in the schema — it's hit on every single
  worker poll cycle, across every worker, for every active queue.
- **Naive (timezone-less) UTC timestamps everywhere.** SQLite has no native
  timezone-aware storage; mixing naive/aware datetimes is a classic source
  of silent bugs (comparisons that raise, or that quietly compare wrong
  values). The whole codebase standardizes on naive UTC and normalizes any
  incoming timezone-aware datetime at the API boundary.
