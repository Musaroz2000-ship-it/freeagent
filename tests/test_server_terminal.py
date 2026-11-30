"""Terminal restrictions, streaming, timeouts and the preview server."""

from __future__ import annotations

from tests.conftest import make_project


def _run(client, project_id, command):
    return client.post(f"/api/projects/{project_id}/terminal/execute", json={"command": command})


def test_execute_returns_exit_code_and_output(server):
    project_id = make_project(server)
    response = _run(server, project_id, "python -c \"print(6*7)\"")
    assert response.status_code == 200
    result = response.json()["result"]
    assert result["exit_code"] == 0
    assert result["output"].strip() == "42"


def test_non_zero_exit_is_reported(server):
    project_id = make_project(server)
    result = _run(server, project_id, "python -c \"raise SystemExit(3)\"").json()["result"]
    assert result["exit_code"] == 3


def test_dangerous_programs_are_blocked(server):
    project_id = make_project(server)
    for command in ("rm -rf /", "sudo ls", "curl http://example.com", "bash -c id", "ls; cat /etc/passwd"):
        assert _run(server, project_id, command).status_code == 403, command


def test_absolute_paths_outside_workspace_are_blocked(server):
    project_id = make_project(server)
    assert _run(server, project_id, "cat /etc/passwd").status_code == 403


def test_commands_run_inside_the_project_workspace(server):
    project_id = make_project(server)
    server.put(f"/api/projects/{project_id}/file", json={"path": "hello.txt", "content": "inside"})
    result = _run(server, project_id, "cat hello.txt").json()["result"]
    assert result["output"].strip() == "inside"
    assert _run(server, project_id, "cat ../outside.txt").status_code == 403


def test_terminal_streaming(server):
    project_id = make_project(server)
    with server.stream(
        "POST",
        f"/api/projects/{project_id}/terminal/stream",
        json={"command": "python -c \"print('streamed')\""},
    ) as response:
        body = "".join(response.iter_text())
    assert '"type": "start"' in body
    assert '"type": "output"' in body
    assert "streamed" in body
    assert '"type": "exit"' in body


def test_silent_command_times_out(server_factory):
    client = server_factory(terminal_timeout=0.4)
    project_id = make_project(client)
    result = _run(client, project_id, "python -c \"import time; time.sleep(10)\"").json()["result"]
    assert result["timed_out"] is True
    assert result["exit_code"] != 0


def test_stop_without_process_is_reported(server):
    project_id = make_project(server)
    assert server.post(f"/api/projects/{project_id}/terminal/stop").json()["ok"] is False


def test_preview_serves_files_and_stops(server):
    project_id = make_project(server)
    server.put(
        f"/api/projects/{project_id}/file",
        json={"path": "index.html", "content": "<h1>preview-works</h1>"},
    )
    started = server.post(f"/api/projects/{project_id}/preview/start", json={})
    assert started.status_code == 200
    assert started.json()["preview"]["alive"] is True
    proxied = server.get(f"/api/projects/{project_id}/preview/")
    assert proxied.status_code == 200
    assert "preview-works" in proxied.text
    assert server.get(f"/api/projects/{project_id}/preview").json()["preview"]["alive"] is True
    assert server.post(f"/api/projects/{project_id}/preview/stop").json()["ok"] is True
    assert server.get(f"/api/projects/{project_id}/preview").json()["preview"] is None
    assert server.get(f"/api/projects/{project_id}/preview/").status_code == 404


def test_preview_command_is_validated(server):
    project_id = make_project(server)
    response = server.post(f"/api/projects/{project_id}/preview/start", json={"command": "rm -rf /"})
    assert response.status_code == 400
