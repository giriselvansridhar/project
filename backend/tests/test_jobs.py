from datetime import datetime, timedelta, timezone


def _create(client, queue_id, **kwargs):
    body = {"queue_id": queue_id, "name": "job", "job_type": "immediate", **kwargs}
    return client.post("/jobs", json=body)


def test_create_immediate_job(queue_setup):
    r = _create(queue_setup["client"], queue_setup["queue"]["id"])
    assert r.status_code == 201
    jobs = r.json()
    assert len(jobs) == 1
    assert jobs[0]["status"] == "queued"


def test_create_delayed_job_requires_delay(queue_setup):
    client, qid = queue_setup["client"], queue_setup["queue"]["id"]
    r = _create(client, qid, job_type="delayed")
    assert r.status_code == 400

    r = _create(client, qid, job_type="delayed", delay_seconds=30)
    assert r.status_code == 201
    assert r.json()[0]["status"] == "scheduled"


def test_create_scheduled_job_requires_run_at(queue_setup):
    client, qid = queue_setup["client"], queue_setup["queue"]["id"]
    r = _create(client, qid, job_type="scheduled")
    assert r.status_code == 400

    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    r = _create(client, qid, job_type="scheduled", run_at=future)
    assert r.status_code == 201
    assert r.json()[0]["status"] == "scheduled"


def test_create_recurring_job_requires_valid_cron(queue_setup):
    client, qid = queue_setup["client"], queue_setup["queue"]["id"]
    r = _create(client, qid, job_type="recurring")
    assert r.status_code == 400

    r = _create(client, qid, job_type="recurring", cron_expression="not a cron")
    assert r.status_code == 400

    r = _create(client, qid, job_type="recurring", cron_expression="0 0 * * *")
    assert r.status_code == 201
    assert r.json() == []  # recurring creates a template, not a Job row yet


def test_create_batch_job_creates_multiple_rows(queue_setup):
    client, qid = queue_setup["client"], queue_setup["queue"]["id"]
    r = _create(client, qid, job_type="batch", batch_payloads=[{"i": 1}, {"i": 2}, {"i": 3}])
    assert r.status_code == 201
    jobs = r.json()
    assert len(jobs) == 3
    batch_ids = {j["batch_id"] for j in jobs}
    assert len(batch_ids) == 1  # all share the same batch id


def test_idempotency_key_unique_per_queue(queue_setup):
    client, qid = queue_setup["client"], queue_setup["queue"]["id"]
    r1 = _create(client, qid, idempotency_key="order-123")
    assert r1.status_code == 201
    r2 = _create(client, qid, idempotency_key="order-123")
    assert r2.status_code >= 400  # DB unique constraint should surface as an error, not a silent duplicate


def test_list_jobs_pagination_and_filtering(queue_setup):
    client, qid = queue_setup["client"], queue_setup["queue"]["id"]
    for i in range(5):
        _create(client, qid, name=f"job-{i}")

    r = client.get(f"/jobs?queue_id={qid}&page=1&page_size=2")
    assert r.status_code == 200
    body = r.json()
    assert body["page_size"] == 2
    assert len(body["items"]) == 2
    assert body["total"] >= 5

    r = client.get(f"/jobs?queue_id={qid}&status=queued")
    assert all(j["status"] == "queued" for j in r.json()["items"])


def test_cancel_job(queue_setup):
    client, qid = queue_setup["client"], queue_setup["queue"]["id"]
    job = _create(client, qid).json()[0]
    r = client.post(f"/jobs/{job['id']}/cancel")
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled"

    # cancelling an already-cancelled job should fail
    r = client.post(f"/jobs/{job['id']}/cancel")
    assert r.status_code == 400


def test_retry_requires_terminal_failure_state(queue_setup):
    client, qid = queue_setup["client"], queue_setup["queue"]["id"]
    job = _create(client, qid).json()[0]
    # freshly queued job cannot be "retried"
    r = client.post(f"/jobs/{job['id']}/retry")
    assert r.status_code == 400
