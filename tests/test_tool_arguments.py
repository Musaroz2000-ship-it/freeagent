"""Tool arguments and client knobs: small models forget required fields."""

from __future__ import annotations

import pytest

from freeagent.mini.tools import Workspace


def test_missing_content_is_reported_with_a_hint(tmp_path):
    workspace = Workspace(tmp_path)
    output = workspace.dispatch("write_file", {"path": "index.html"})
    assert output.startswith("ERROR:")
    assert "missing required argument(s): content" in output
    assert "full file text" in output
    assert not (tmp_path / "index.html").exists()


def test_missing_path_is_reported(tmp_path):
    workspace = Workspace(tmp_path)
    output = workspace.dispatch("read_file", {})
    assert "missing required argument(s): path" in output


def test_edit_file_requires_all_three_fields(tmp_path):
    workspace = Workspace(tmp_path)
    (tmp_path / "a.txt").write_text("hello", encoding="utf-8")
    output = workspace.dispatch("edit_file", {"path": "a.txt", "old": "hello"})
    assert "missing required argument(s): new" in output


def test_complete_arguments_still_work(tmp_path):
    workspace = Workspace(tmp_path)
    assert workspace.dispatch("write_file", {"path": "a.txt", "content": "hi"}).startswith("wrote")
    assert workspace.dispatch("read_file", {"path": "a.txt"}) == "hi"


def test_client_factory_honours_output_and_timeout_env(monkeypatch):
    from freeagent.platform import orchestrator

    captured = {}

    def fake_build_client(model, **kwargs):
        captured.update(kwargs)
        captured["model"] = model
        return object()

    monkeypatch.setattr("freeagent.ai.providers.build_client", fake_build_client)
    monkeypatch.setenv("FREEAGENT_MAX_TOKENS", "8192")
    monkeypatch.setenv("FREEAGENT_REQUEST_TIMEOUT", "45")
    orchestrator.default_client_factory("nvidia/nemotron-3-ultra-550b-a55b:free")
    assert captured["model"].endswith(":free")
    assert captured["max_tokens"] == 8192
    assert captured["timeout"] == 45.0


def test_client_factory_ignores_bad_env(monkeypatch):
    captured = {}

    def fake_build_client(model, **kwargs):
        captured.update(kwargs)
        return object()

    monkeypatch.setattr("freeagent.ai.providers.build_client", fake_build_client)
    monkeypatch.setenv("FREEAGENT_MAX_TOKENS", "lots")
    monkeypatch.setenv("FREEAGENT_REQUEST_TIMEOUT", "soon")
    from freeagent.platform import orchestrator

    orchestrator.default_client_factory("nvidia/nemotron-3-ultra-550b-a55b:free")
    assert captured == {}
