"""
Pluggable job execution logic.

In a real deployment this module would dispatch on `job.name` to real
business logic (send an email, render a video, call a webhook, ...). For
this assignment it simulates work so the full lifecycle (running, retries,
backoff, DLQ) is observable end-to-end without external dependencies.

Convention used by the simulated handler (purely for demoing failure paths):
- payload {"fail": true}            -> always raises (exhausts retries -> DLQ)
- payload {"fail_times": N}         -> fails on the first N attempts, then succeeds
- payload {"duration_ms": N}        -> sleeps N ms to simulate work
- anything else                     -> succeeds immediately
"""
import json
import random
import time


class JobExecutionError(Exception):
    pass


def execute(job_name: str, payload_json: str | None, attempt_number: int) -> str:
    """Returns a short result string on success, raises JobExecutionError on failure.

    Runs synchronously (blocking) -- the worker calls this inside a
    ThreadPoolExecutor so many jobs execute concurrently without needing an
    async rewrite of every handler a real integrator would plug in here.
    """
    payload = {}
    if payload_json:
        try:
            payload = json.loads(payload_json)
        except json.JSONDecodeError:
            payload = {}

    duration_ms = payload.get("duration_ms", random.randint(20, 150))
    time.sleep(duration_ms / 1000.0)

    if payload.get("fail") is True:
        raise JobExecutionError(f"Simulated permanent failure for job '{job_name}'")

    fail_times = payload.get("fail_times", 0)
    if isinstance(fail_times, int) and attempt_number <= fail_times:
        raise JobExecutionError(
            f"Simulated transient failure for job '{job_name}' (attempt {attempt_number}/{fail_times})"
        )

    return f"'{job_name}' completed successfully in {duration_ms}ms (attempt {attempt_number})"
