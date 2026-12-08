"""Backup and restore of the Free-Ares data directory."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

from freeagent.server.db import Database

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backup.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True)


def _build_data(tmp_path: Path) -> Path:
    data = tmp_path / "data"
    workspace = data / "projects" / "p-1" / "workspace"
    (workspace / ".freeagent" / "platform").mkdir(parents=True)
    (workspace / "main.py").write_text("print('hello')\n", encoding="utf-8")
    (workspace / ".freeagent" / "platform" / "state.json").write_text("{}", encoding="utf-8")
    (data / "trash" / "p-old" / "workspace").mkdir(parents=True)
    (data / "cache").mkdir()
    (data / "cache" / "models.json").write_text("{}", encoding="utf-8")
    (data / "admin-password.txt").write_text("admin:secret\n", encoding="utf-8")
    (data / "server.log").write_text("noise\n", encoding="utf-8")
    (data / "telegram-state.json").write_text("{}", encoding="utf-8")

    db = Database(data / "freeagent.db")
    db.execute(
        "INSERT INTO users(id, username, password_hash, created_at) VALUES(?,?,?,?)",
        ("u-1", "admin", "hash", 1.0),
    )
    db.execute(
        "INSERT INTO projects(id, owner_id, name, created_at, updated_at) VALUES(?,?,?,?,?)",
        ("p-1", "u-1", "demo", 1.0, 1.0),
    )
    db.close()
    return data


def test_backup_snapshots_databases_and_project_trees(tmp_path):
    data = _build_data(tmp_path)
    out = tmp_path / "backup"

    result = _run("--data-dir", str(data), "--out", str(out))

    assert result.returncode == 0, result.stderr
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["databases"]["freeagent.db"]["integrity"] == "ok"
    assert manifest["databases"]["freeagent.db"]["tables"]["projects"] == 1
    assert manifest["projects"] == ["p-1"]
    assert (out / "projects" / "p-1" / "workspace" / "main.py").read_text(encoding="utf-8") == "print('hello')\n"
    assert (out / "trash" / "p-old" / "workspace").is_dir()
    assert (out / "telegram-state.json").is_file()
    assert not (out / "cache").exists()
    assert not (out / "server.log").exists()
    assert not list(out.glob("*.db-wal"))


def test_backup_can_skip_the_admin_password(tmp_path):
    data = _build_data(tmp_path)
    out = tmp_path / "backup"

    result = _run("--data-dir", str(data), "--out", str(out), "--no-secrets")

    assert result.returncode == 0, result.stderr
    assert not (out / "admin-password.txt").exists()
    assert json.loads((out / "manifest.json").read_text(encoding="utf-8"))["contains_admin_password"] is False


def test_check_accepts_a_complete_backup(tmp_path):
    data = _build_data(tmp_path)
    out = tmp_path / "backup"
    assert _run("--data-dir", str(data), "--out", str(out)).returncode == 0

    result = _run("--check", str(out))

    assert result.returncode == 0, result.stderr
    assert "backup ok" in result.stdout


def test_check_rejects_a_backup_with_a_missing_project_tree(tmp_path):
    data = _build_data(tmp_path)
    out = tmp_path / "backup"
    assert _run("--data-dir", str(data), "--out", str(out)).returncode == 0
    shutil.rmtree(out / "projects" / "p-1")

    result = _run("--check", str(out))

    assert result.returncode == 1
    assert "missing project tree: p-1" in result.stderr


def test_restored_backup_keeps_the_database_and_files(tmp_path):
    data = _build_data(tmp_path)
    out = tmp_path / "backup"
    assert _run("--data-dir", str(data), "--out", str(out)).returncode == 0
    restored = tmp_path / "restored"
    shutil.copytree(out, restored, ignore=shutil.ignore_patterns("manifest.json"))

    db = Database(restored / "freeagent.db")
    try:
        row = db.fetchone("SELECT name FROM projects WHERE id = ?", ("p-1",))
    finally:
        db.close()

    assert row is not None and row["name"] == "demo"
    assert (restored / "projects" / "p-1" / "workspace" / "main.py").read_text(encoding="utf-8") == "print('hello')\n"


def test_backup_refuses_to_overwrite_a_non_empty_directory(tmp_path):
    data = _build_data(tmp_path)
    out = tmp_path / "backup"
    out.mkdir()
    (out / "keep.txt").write_text("existing", encoding="utf-8")

    result = _run("--data-dir", str(data), "--out", str(out))

    assert result.returncode != 0
    assert "refusing to overwrite" in result.stderr
    assert (out / "keep.txt").read_text(encoding="utf-8") == "existing"
