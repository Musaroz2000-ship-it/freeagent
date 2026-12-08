"""File explorer API: safe operations, limits, isolation."""

from __future__ import annotations

from tests.conftest import make_project


def _write(client, project_id, path, content="x"):
    return client.put(f"/api/projects/{project_id}/file", json={"path": path, "content": content})


def test_write_read_tree_roundtrip(server):
    project_id = make_project(server)
    assert _write(server, project_id, "src/app.py", "print('hi')\n").status_code == 200
    content = server.get(f"/api/projects/{project_id}/file", params={"path": "src/app.py"}).json()
    assert content["content"] == "print('hi')\n"
    assert content["binary"] is False
    tree = server.get(f"/api/projects/{project_id}/tree").json()["tree"]
    assert tree[0]["name"] == "src"
    assert tree[0]["type"] == "dir"
    assert tree[0]["children"][0]["path"] == "src/app.py"


def test_path_traversal_is_blocked(server):
    project_id = make_project(server)
    for bad in ("../escape.txt", "/etc/passwd", "a/../../escape.txt"):
        response = _write(server, project_id, bad)
        assert response.status_code in (400, 422), f"{bad} should be rejected"


def test_symlink_escape_is_blocked(server, tmp_path):
    project_id = make_project(server)
    services = server.app.state.services
    workspace = services.projects.workspace_dir(project_id)
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    (workspace / "link.txt").symlink_to(outside)
    response = server.get(f"/api/projects/{project_id}/file", params={"path": "link.txt"})
    assert response.status_code == 400


def test_delete_requires_confirm(server):
    project_id = make_project(server)
    _write(server, project_id, "gone.txt", "bye")
    body = {"path": "gone.txt"}
    assert server.post(f"/api/projects/{project_id}/delete", json=body).status_code == 400
    assert server.post(f"/api/projects/{project_id}/delete", json={**body, "confirm": True}).status_code == 200
    assert server.get(f"/api/projects/{project_id}/file", params={"path": "gone.txt"}).status_code == 404


def test_mkdir_and_rename(server):
    project_id = make_project(server)
    assert server.post(f"/api/projects/{project_id}/mkdir", json={"path": "docs/api"}).status_code == 200
    _write(server, project_id, "a.txt", "a")
    renamed = server.post(f"/api/projects/{project_id}/rename", json={"path": "a.txt", "to": "docs/b.txt"})
    assert renamed.status_code == 200
    assert server.get(f"/api/projects/{project_id}/file", params={"path": "docs/b.txt"}).status_code == 200
    conflict = server.post(f"/api/projects/{project_id}/rename", json={"path": "docs/b.txt", "to": "docs"})
    assert conflict.status_code == 409


def test_upload_and_download(server):
    project_id = make_project(server)
    payload = b"hello bytes"
    uploaded = server.post(
        f"/api/projects/{project_id}/upload", params={"path": "notes/raw.bin"}, content=payload
    )
    assert uploaded.status_code == 200
    downloaded = server.get(f"/api/projects/{project_id}/download", params={"path": "notes/raw.bin"})
    assert downloaded.content == payload


def test_binary_files_are_not_edited_as_text(server):
    project_id = make_project(server)
    server.post(f"/api/projects/{project_id}/upload", params={"path": "blob.bin"}, content=b"\x00\x01\x02")
    data = server.get(f"/api/projects/{project_id}/file", params={"path": "blob.bin"}).json()
    assert data["binary"] is True
    assert data["content"] == ""


def test_file_size_limit(server_factory):
    client = server_factory(max_file_bytes=32)
    project_id = make_project(client)
    response = _write(client, project_id, "big.txt", "x" * 100)
    assert response.status_code == 413


def test_hidden_internal_dirs_are_not_listed(server):
    project_id = make_project(server)
    services = server.app.state.services
    workspace = services.projects.workspace_dir(project_id)
    (workspace / ".freeagent").mkdir(exist_ok=True)
    (workspace / ".freeagent" / "state.json").write_text("{}")
    _write(server, project_id, "visible.txt", "ok")
    names = [item["name"] for item in server.get(f"/api/projects/{project_id}/tree").json()["tree"]]
    assert names == ["visible.txt"]


def test_projects_do_not_share_files(server):
    first = make_project(server, name="A")
    second = make_project(server, name="B")
    _write(server, first, "same.txt", "first")
    _write(server, second, "same.txt", "second")
    assert server.get(f"/api/projects/{first}/file", params={"path": "same.txt"}).json()["content"] == "first"
    assert server.get(f"/api/projects/{second}/file", params={"path": "same.txt"}).json()["content"] == "second"


def test_unknown_project_returns_404(server):
    assert server.get("/api/projects/p-missing/tree").status_code == 404
    assert server.get("/api/projects/p-missing/file", params={"path": "x"}).status_code == 404


def test_tree_does_not_follow_symlinked_directories(server):
    project_id = make_project(server)
    workspace = server.app.state.services.projects.workspace_dir(project_id)
    (workspace / "note.txt").write_text("x")
    (workspace / "etc").symlink_to("/etc")
    (workspace / "passwd").symlink_to("/etc/passwd")

    response = server.get(f"/api/projects/{project_id}/tree")
    tree = response.json()["tree"]
    by_name = {item["name"]: item for item in tree}

    assert by_name["etc"]["type"] == "symlink"
    assert "children" not in by_name["etc"]
    assert by_name["passwd"]["type"] == "symlink"
    assert "children" not in by_name["passwd"]
    assert by_name["note.txt"]["type"] == "file"
    assert not any(item["path"].startswith("etc/") for item in tree)
    assert "alternatives" not in response.text
