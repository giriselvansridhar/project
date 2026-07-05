def test_register_and_login(client):
    r = client.post("/auth/register", json={"email": "a@example.com", "full_name": "A", "password": "password123"})
    assert r.status_code == 201
    assert r.json()["email"] == "a@example.com"

    r = client.post("/auth/login", data={"username": "a@example.com", "password": "password123"})
    assert r.status_code == 200
    assert "access_token" in r.json()


def test_duplicate_register_rejected(client):
    client.post("/auth/register", json={"email": "dup@example.com", "full_name": "A", "password": "password123"})
    r = client.post("/auth/register", json={"email": "dup@example.com", "full_name": "B", "password": "password123"})
    assert r.status_code == 400


def test_login_wrong_password_rejected(client):
    client.post("/auth/register", json={"email": "b@example.com", "full_name": "B", "password": "password123"})
    r = client.post("/auth/login", data={"username": "b@example.com", "password": "wrongpass"})
    assert r.status_code == 401


def test_me_requires_token(client):
    r = client.get("/auth/me")
    assert r.status_code == 401


def test_me_returns_current_user(auth_client):
    r = auth_client.get("/auth/me")
    assert r.status_code == 200
    assert "@example.com" in r.json()["email"]
