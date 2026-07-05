def test_create_org_project_queue(queue_setup):
    assert queue_setup["queue"]["name"] == "test-queue"
    assert queue_setup["queue"]["concurrency_limit"] == 4


def test_queue_name_unique_per_project(queue_setup):
    client = queue_setup["client"]
    project_id = queue_setup["project"]["id"]
    r = client.post("/queues", json={"project_id": project_id, "name": "test-queue"})
    assert r.status_code == 400


def test_pause_and_resume_queue(queue_setup):
    client = queue_setup["client"]
    qid = queue_setup["queue"]["id"]
    r = client.post(f"/queues/{qid}/pause")
    assert r.status_code == 200
    assert r.json()["is_paused"] is True

    r = client.post(f"/queues/{qid}/resume")
    assert r.status_code == 200
    assert r.json()["is_paused"] is False


def test_queue_stats_shape(queue_setup):
    client = queue_setup["client"]
    qid = queue_setup["queue"]["id"]
    r = client.get(f"/queues/{qid}/stats")
    assert r.status_code == 200
    body = r.json()
    for field in ["queued", "scheduled", "claimed", "running", "completed", "failed", "retrying", "dead_letter"]:
        assert field in body


def test_non_member_cannot_access_other_orgs_project(client):
    # user A creates an org/project
    client.post("/auth/register", json={"email": "owner@example.com", "full_name": "Owner", "password": "password123"})
    r = client.post("/auth/login", data={"username": "owner@example.com", "password": "password123"})
    owner_token = r.json()["access_token"]
    r = client.post("/organizations", json={"name": "Private Org"}, headers={"Authorization": f"Bearer {owner_token}"})
    org_id = r.json()["id"]
    r = client.post("/projects", json={"name": "Private Project", "organization_id": org_id},
                     headers={"Authorization": f"Bearer {owner_token}"})
    project_id = r.json()["id"]

    # user B (different account) should be forbidden
    client.post("/auth/register", json={"email": "intruder@example.com", "full_name": "Intruder", "password": "password123"})
    r = client.post("/auth/login", data={"username": "intruder@example.com", "password": "password123"})
    intruder_token = r.json()["access_token"]
    r = client.get(f"/projects/{project_id}", headers={"Authorization": f"Bearer {intruder_token}"})
    assert r.status_code == 403
