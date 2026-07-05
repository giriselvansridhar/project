"""
Pytest fixtures.

Each test session gets its own throwaway SQLite file (never the dev
scheduler.db) so tests never clobber real data and can run in parallel
with a running dev server.
"""
import os
import tempfile

import pytest

_tmp_dir = tempfile.mkdtemp(prefix="scheduler_test_")
_db_path = os.path.join(_tmp_dir, "test.db")
os.environ["DATABASE_URL"] = f"sqlite:///{_db_path}"
os.environ["JWT_SECRET"] = "test-secret"

from fastapi.testclient import TestClient  # noqa: E402

from app.database import init_db  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _setup_db():
    init_db()
    yield


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture()
def auth_client(client):
    """A TestClient plus a bearer token for a freshly registered user."""
    email = f"user_{os.urandom(4).hex()}@example.com"
    password = "password123"
    r = client.post("/auth/register", json={"email": email, "full_name": "Test User", "password": password})
    assert r.status_code == 201, r.text
    r = client.post("/auth/login", data={"username": email, "password": password})
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    client.headers.update({"Authorization": f"Bearer {token}"})
    return client


@pytest.fixture()
def queue_setup(auth_client):
    """Creates org -> project -> queue and returns their ids plus the client."""
    org = auth_client.post("/organizations", json={"name": "Test Org"}).json()
    project = auth_client.post("/projects", json={"name": "Test Project", "organization_id": org["id"]}).json()
    queue = auth_client.post("/queues", json={
        "project_id": project["id"], "name": "test-queue", "priority": 0, "concurrency_limit": 4,
        "retry_policy": {"strategy": "fixed", "max_retries": 2, "base_delay_seconds": 1, "max_delay_seconds": 10},
    }).json()
    return {"client": auth_client, "org": org, "project": project, "queue": queue}
