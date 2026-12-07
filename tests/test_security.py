import pytest
from fastapi.testclient import TestClient

from app.core import security
from app import main
from app.main import app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(security, "ADMIN_USERNAME", "workspace-admin")
    monkeypatch.setattr(
        security,
        "ADMIN_PASSWORD_HASH",
        security.hash_password("correct horse battery staple"),
    )
    monkeypatch.setattr(security, "AUTH_SECRET_KEY", "s" * 48)
    monkeypatch.setattr(security, "AUTH_SESSION_SECONDS", 3600)
    monkeypatch.setattr(security, "AUTH_COOKIE_SECURE", False)
    security._login_failures.clear()
    return TestClient(app)


def test_document_search_and_invoice_routes_require_admin(client):
    assert client.get("/api/documents/").status_code == 401
    assert client.get("/api/search").status_code == 401
    assert client.post("/api/invoices/not-an-id/approve").status_code == 401


def test_admin_login_sets_secure_session_and_csrf_protection(client):
    response = client.post(
        "/api/auth/login",
        json={
            "username": "workspace-admin",
            "password": "correct horse battery staple",
        },
    )

    assert response.status_code == 200
    assert response.json()["user"]["role"] == "admin"
    assert "httponly" in response.headers["set-cookie"].lower()
    assert "samesite=strict" in response.headers["set-cookie"].lower()
    csrf_token = response.json()["csrf_token"]
    profile = client.get("/api/auth/me")
    assert profile.json()["role"] == "admin"
    assert profile.json()["csrf_token"] == csrf_token

    blocked = client.post("/api/invoices/not-an-id/approve")
    assert blocked.status_code == 403
    allowed_past_auth = client.post(
        "/api/invoices/not-an-id/approve",
        headers={"X-CSRF-Token": csrf_token},
    )
    assert allowed_past_auth.status_code == 404


def test_login_uses_generic_errors_and_rate_limits_failures(client):
    for _ in range(security.LOGIN_FAILURE_LIMIT):
        response = client.post(
            "/api/auth/login",
            json={"username": "unknown", "password": "wrong password"},
        )
        assert response.status_code == 401
        assert response.json()["detail"] == "Invalid username or password."

    limited = client.post(
        "/api/auth/login",
        json={"username": "workspace-admin", "password": "correct horse battery staple"},
    )
    assert limited.status_code == 429


def test_auth_configuration_rejects_wildcard_cors(monkeypatch):
    monkeypatch.setattr(security, "ADMIN_USERNAME", "workspace-admin")
    monkeypatch.setattr(security, "ADMIN_PASSWORD_HASH", security.hash_password("strong test password"))
    monkeypatch.setattr(security, "AUTH_SECRET_KEY", "s" * 48)
    monkeypatch.setattr(security, "AUTH_SESSION_SECONDS", 3600)
    monkeypatch.setattr(security, "APP_ENV", "development")
    monkeypatch.setattr(security, "AUTH_COOKIE_SECURE", False)
    monkeypatch.setattr(security, "CORS_ORIGINS", ["*"])

    with pytest.raises(RuntimeError, match="CORS_ORIGINS"):
        security.validate_auth_configuration()


@pytest.mark.asyncio
async def test_startup_replaces_the_old_unique_file_hash_index(monkeypatch):
    class FakeDocuments:
        def __init__(self):
            self.dropped = []
            self.created = []

        async def index_information(self):
            return {"sha256_1": {"unique": True}}

        async def drop_index(self, name):
            self.dropped.append(name)

        async def create_index(self, keys, **options):
            self.created.append((keys, options))

    documents = FakeDocuments()
    monkeypatch.setattr(main, "documents", documents)
    monkeypatch.setattr(main, "validate_auth_configuration", lambda: None)

    await main.startup()

    assert documents.dropped == ["sha256_1"]
    assert documents.created[0] == ("sha256", {})
