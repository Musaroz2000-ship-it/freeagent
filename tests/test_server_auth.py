"""Authentication, sessions, headers and rate limiting."""

from __future__ import annotations

from tests.conftest import SERVER_PASSWORD


def test_unauthenticated_requests_are_rejected(server_factory):
    client = server_factory(login=False)
    assert client.get("/api/projects").status_code == 401
    assert client.get("/api/settings").status_code == 401
    assert client.get("/api/auth/me").status_code == 401


def test_login_and_me(server):
    data = server.get("/api/auth/me").json()
    assert data["user"]["username"] == "admin"


def test_login_rejects_bad_password(server_factory):
    client = server_factory(login=False)
    response = client.post("/api/auth/login", json={"username": "admin", "password": "wrong-password"})
    assert response.status_code == 401


def test_login_does_not_reveal_unknown_user(server_factory):
    client = server_factory(login=False)
    response = client.post("/api/auth/login", json={"username": "nobody", "password": "whatever"})
    assert response.status_code == 401
    assert "not found" not in response.text.lower()


def test_session_cookie_is_httponly(server_factory):
    client = server_factory(login=False)
    response = client.post("/api/auth/login", json={"username": "admin", "password": SERVER_PASSWORD})
    cookie = response.headers["set-cookie"]
    assert "httponly" in cookie.lower()
    assert "samesite=lax" in cookie.lower()


def test_logout_invalidates_session(server_factory):
    client = server_factory(login=False)
    client.post("/api/auth/login", json={"username": "admin", "password": SERVER_PASSWORD})
    assert client.get("/api/projects").status_code == 200
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/projects").status_code == 401


def test_password_change_requires_current(server_factory):
    client = server_factory(login=False)
    client.post("/api/auth/login", json={"username": "admin", "password": SERVER_PASSWORD})
    response = client.post(
        "/api/auth/password", json={"current_password": "nope", "new_password": "another-password"}
    )
    assert response.status_code == 403
    response = client.post(
        "/api/auth/password", json={"current_password": SERVER_PASSWORD, "new_password": "short"}
    )
    assert response.status_code == 400


def test_password_change_works_and_revokes_sessions(server):
    response = server.post(
        "/api/auth/password",
        json={"current_password": SERVER_PASSWORD, "new_password": "a-new-password-42"},
    )
    assert response.status_code == 200
    assert server.get("/api/projects").status_code == 401


def test_security_headers_are_present(server):
    headers = server.get("/api/health").headers
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["x-frame-options"] == "SAMEORIGIN"
    assert "default-src 'self'" in headers["content-security-policy"]
    assert headers["cache-control"] == "no-store"


def test_health_endpoint(server):
    data = server.get("/api/health").json()
    assert data["status"] == "ok"
    assert data["github_configured"] is False


def test_login_rate_limit(server_factory):
    client = server_factory(login=False)
    codes = [
        client.post("/api/auth/login", json={"username": "admin", "password": "bad"}).status_code
        for _ in range(11)
    ]
    assert codes[-1] == 429


def test_security_helpers_hash_and_guard():
    from freeagent.server.security import (
        CommandPolicy,
        SecurityError,
        hash_password,
        safe_join,
        verify_password,
    )

    digest = hash_password("secret-value")
    assert verify_password(digest, "secret-value")
    assert not verify_password(digest, "other")

    policy = CommandPolicy(("ls", "python"), ("rm", "sudo"))
    assert policy.parse("ls -la") == ["ls", "-la"]
    for blocked in ("rm -rf /", "sudo ls", "sh -c id"):
        try:
            policy.parse(blocked)
        except SecurityError:
            continue
        raise AssertionError(f"{blocked} should be blocked")

    import pytest

    with pytest.raises(SecurityError):
        safe_join("/tmp/base", "../escape")


def test_health_reports_product_and_version(server):
    data = server.get("/api/health").json()
    assert data["product"] == "Free-Ares"
    assert data["version"] == "1.0.0"
