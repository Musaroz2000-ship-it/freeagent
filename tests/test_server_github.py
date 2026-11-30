"""GitHub endpoints: token stays server-side, writes need confirmation."""

from __future__ import annotations

import pytest

from freeagent.mini.github import GitHubNotAllowed


class FakeGitHub:
    def __init__(self, *, allowed: bool = True) -> None:
        self.allowed = allowed

    def list_repos(self, limit: int = 30):
        return [{"full_name": "acme/shop", "private": False}]

    def repo_tree(self, repo, *, ref=None, recursive=True, limit=300):
        return [
            {"path": "README.md", "type": "blob"},
            {"path": "src", "type": "tree"},
            {"path": "src/app.py", "type": "blob"},
        ]

    def read_file(self, repo, path, *, ref=None):
        return {"path": path, "content": "print('hello')\n", "sha": "abc123"}

    def list_branches(self, repo):
        return ["main", "feature/x"]

    def request(self, method, path, *, body=None, params=None):
        if path.endswith("/commits"):
            return [
                {
                    "sha": "a" * 40,
                    "commit": {
                        "message": "Initial commit\n\nbody",
                        "author": {"name": "Dev", "date": "2026-01-01T00:00:00Z"},
                    },
                }
            ]
        if "/compare/" in path:
            return {
                "status": "ahead",
                "ahead_by": 2,
                "behind_by": 0,
                "files": [{"filename": "src/app.py", "status": "modified", "patch": "@@ -1 +1 @@"}],
            }
        raise AssertionError(path)

    def write_file(self, repo, path, content, message, *, branch=None, overwrite=False):
        if not self.allowed:
            raise GitHubNotAllowed("mode read forbids writes")
        return {"path": path, "message": message}


@pytest.fixture
def github(server, monkeypatch):
    from freeagent.server import api_github

    monkeypatch.setattr(api_github, "_client", lambda svc: FakeGitHub())
    return server


def test_status_without_token(server):
    data = server.get("/api/github/status").json()
    assert data["connected"] is False
    assert data["mode"] == "read"


def test_endpoints_need_a_token(server):
    assert server.get("/api/github/repos").status_code == 400
    assert server.get("/api/github/repos/acme/shop/branches").status_code == 400


def test_status_with_token(server_factory, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_token")
    from freeagent.mini.github import GitHubClient

    monkeypatch.setattr(GitHubClient, "whoami", lambda self: {"login": "tester"})
    client = server_factory()
    data = client.get("/api/github/status").json()
    assert data["connected"] is True
    assert data["user"]["login"] == "tester"
    assert "ghp_token" not in client.get("/api/settings").text


def test_read_endpoints(github):
    assert github.get("/api/github/repos").json()["repos"][0]["full_name"] == "acme/shop"
    tree = github.get("/api/github/repos/acme/shop/tree").json()["entries"]
    assert any(entry["path"] == "src/app.py" for entry in tree)
    file_data = github.get("/api/github/repos/acme/shop/file", params={"path": "src/app.py"}).json()
    assert "hello" in file_data["content"]
    assert github.get("/api/github/repos/acme/shop/branches").json()["branches"] == ["main", "feature/x"]
    commits = github.get("/api/github/repos/acme/shop/commits").json()["commits"]
    assert commits[0]["message"] == "Initial commit"
    diff = github.get(
        "/api/github/repos/acme/shop/diff", params={"base": "main", "head": "feature/x"}
    ).json()
    assert diff["ahead_by"] == 2


def test_commit_requires_explicit_confirmation(github):
    response = github.post(
        "/api/github/repos/acme/shop/commit",
        json={"path": "src/app.py", "content": "x", "message": "update"},
    )
    assert response.status_code == 400
    confirmed = github.post(
        "/api/github/repos/acme/shop/commit",
        json={"path": "src/app.py", "content": "x", "message": "update", "confirm": True},
    )
    assert confirmed.status_code == 200


def test_commit_is_forbidden_in_read_mode(server, monkeypatch):
    from freeagent.server import api_github

    monkeypatch.setattr(api_github, "_client", lambda svc: FakeGitHub(allowed=False))
    response = server.post(
        "/api/github/repos/acme/shop/commit",
        json={"path": "a.py", "content": "x", "message": "m", "confirm": True},
    )
    assert response.status_code == 403


def test_push_is_disabled_by_policy(github):
    response = github.post("/api/github/repos/acme/shop/push", json={"branch": "main", "confirm": True})
    assert response.status_code == 501
    assert "disabled" in response.json()["detail"].lower()
