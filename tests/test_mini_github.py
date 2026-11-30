import base64

import pytest

from freeagent.mini.github import (
    GitHubAuthError,
    GitHubClient,
    GitHubError,
    GitHubNotAllowed,
    GitHubNotFound,
    GitHubPermissionError,
    GitHubPolicy,
)

TOKEN = "ghp_test_token_1234567890"


def make_client(mode: str = "read", handler=None) -> GitHubClient:
    def transport(method, path, body=None, params=None):
        return handler(method, path, body, params)

    return GitHubClient(token=TOKEN, policy=GitHubPolicy(mode), transport=transport)


def test_policy_levels():
    assert GitHubPolicy().can_write is False and GitHubPolicy().can_push is False
    assert GitHubPolicy("write").can_write and not GitHubPolicy("write").can_push
    assert GitHubPolicy("push").can_push


def test_unknown_policy_mode_is_rejected():
    with pytest.raises(ValueError):
        GitHubPolicy("admin")


def test_policy_from_env(monkeypatch):
    monkeypatch.setenv("FREEAGENT_GITHUB_MODE", "push")
    assert GitHubPolicy.from_env().mode == "push"


def test_missing_token_raises_before_any_request():
    client = GitHubClient(token="", transport=lambda *a, **k: pytest.fail("no request expected"))
    with pytest.raises(GitHubAuthError):
        client.request("GET", "/user")


def test_list_repos_summarises_response():
    def handler(method, path, body, params):
        assert method == "GET" and path == "/user/repos"
        assert params["per_page"] == 5
        return [
            {
                "full_name": "me/a",
                "private": True,
                "default_branch": "main",
                "description": None,
                "updated_at": "2026-01-01",
            }
        ]

    repos = make_client(handler=handler).list_repos(5)
    assert repos == [
        {
            "full_name": "me/a",
            "private": True,
            "default_branch": "main",
            "description": "",
            "updated_at": "2026-01-01",
        }
    ]


def test_read_file_decodes_base64():
    text = "print('hi')\n"

    def handler(method, path, body, params):
        return {
            "type": "file",
            "path": "a.py",
            "sha": "abc123def456",
            "size": len(text),
            "encoding": "base64",
            "content": base64.b64encode(text.encode()).decode(),
        }

    data = make_client(handler=handler).read_file("me/a", "a.py")
    assert data["text"] == text
    assert data["sha"] == "abc123def456"


def test_read_file_falls_back_to_blob_api_for_large_files():
    def handler(method, path, body, params):
        if path.endswith("/contents/big.txt"):
            return {"type": "file", "path": "big.txt", "sha": "s1", "size": 10, "encoding": "none", "content": ""}
        if "/git/blobs/" in path:
            return {"content": base64.b64encode(b"0123456789").decode()}
        raise AssertionError(f"unexpected path {path}")

    assert make_client(handler=handler).read_file("me/a", "big.txt")["text"] == "0123456789"


def test_reading_a_directory_is_rejected():
    client = make_client(handler=lambda *a: [{"name": "x", "type": "file"}])
    with pytest.raises(GitHubError):
        client.read_file("me/a", "some-dir")


def test_repo_tree_uses_default_branch():
    seen = {}

    def handler(method, path, body, params):
        if path == "/repos/me/a":
            return {"full_name": "me/a", "private": False, "default_branch": "main", "description": ""}
        seen["path"] = path
        seen["params"] = params
        return {"tree": [{"path": "README.md", "type": "blob", "size": 10}], "truncated": False}

    entries = make_client(handler=handler).repo_tree("me/a")
    assert seen["path"] == "/repos/me/a/git/trees/main"
    assert seen["params"] == {"recursive": "1"}
    assert entries == [{"path": "README.md", "type": "blob", "size": 10}]


def test_write_is_refused_in_read_mode():
    client = make_client()
    with pytest.raises(GitHubNotAllowed):
        client.write_file("me/a", "x.py", "1", "msg")


def test_write_refuses_to_overwrite_without_flag():
    def handler(method, path, body, params):
        if method == "GET":
            return {
                "type": "file",
                "path": "x.py",
                "sha": "old",
                "size": 1,
                "encoding": "base64",
                "content": base64.b64encode(b"1").decode(),
            }
        raise AssertionError("PUT must not be sent")

    with pytest.raises(GitHubNotAllowed):
        make_client("write", handler).write_file("me/a", "x.py", "2", "msg")


def test_write_creates_new_file():
    sent = {}

    def handler(method, path, body, params):
        if method == "GET":
            raise GitHubNotFound("missing")
        sent.update(body)
        return {"content": {"path": "x.py"}, "commit": {"sha": "c0ffee1234"}}

    result = make_client("write", handler).write_file("me/a", "x.py", "print(1)", "add x")
    assert result["created"] is True
    assert base64.b64decode(sent["content"]).decode() == "print(1)"
    assert sent["message"] == "add x"


def test_create_repo_requires_write_mode():
    with pytest.raises(GitHubNotAllowed):
        make_client().create_repo("demo")


def test_create_repo_posts_private_by_default():
    sent = {}

    def handler(method, path, body, params):
        assert method == "POST" and path == "/user/repos"
        sent.update(body)
        return {"full_name": "me/demo", "private": True, "default_branch": "main"}

    info = make_client("write", handler).create_repo("demo")
    assert sent["private"] is True
    assert info["full_name"] == "me/demo"


def test_create_branch_reads_source_ref_then_posts():
    calls = []

    def handler(method, path, body, params):
        calls.append((method, path, body))
        if method == "GET" and path == "/repos/me/a":
            return {"full_name": "me/a", "private": False, "default_branch": "main", "description": ""}
        if method == "GET" and path.startswith("/repos/me/a/git/ref/heads/"):
            return {"object": {"sha": "abc123"}}
        if method == "POST" and path == "/repos/me/a/git/refs":
            return {"ref": body["ref"]}
        raise AssertionError(f"unexpected {method} {path}")

    info = make_client("write", handler).create_branch("me/a", "feature")
    assert info == {"branch": "feature", "from": "main", "sha": "abc123"}
    assert calls[-1][2] == {"ref": "refs/heads/feature", "sha": "abc123"}


def test_status_codes_map_to_specific_errors():
    client = GitHubClient(token=TOKEN)
    assert isinstance(client._translate(401, "", "GET", "/x"), GitHubAuthError)
    assert isinstance(client._translate(403, "forbidden", "GET", "/x"), GitHubPermissionError)
    assert isinstance(client._translate(403, "API rate limit exceeded", "GET", "/x"), GitHubError)
    assert isinstance(client._translate(404, "", "GET", "/x"), GitHubNotFound)
    assert isinstance(client._translate(500, "boom", "GET", "/x"), GitHubError)


def test_token_never_appears_in_error_text():
    client = GitHubClient(token=TOKEN)
    error = client._translate(403, f"bad credentials for {TOKEN}", "GET", "/x")
    assert TOKEN not in str(error)
    assert "***redacted***" in str(error)
