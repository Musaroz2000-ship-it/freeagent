#!/usr/bin/env python3
"""Consistent backup and integrity check for the Free-Ares data directory.

    python scripts/backup.py --data-dir ./data --out /backups/fa-2026-12-08
    python scripts/backup.py --check /backups/fa-2026-12-08

The databases are copied through the SQLite online backup API, so the snapshot
is consistent even while the server is writing (a plain ``cp`` of a WAL
database can capture a torn state). Project trees are copied as they are,
symlinks included and never followed.

The backup contains password hashes, session tokens and — unless
``--no-secrets`` is passed — the generated admin password file. Treat it as
secret material: keep it on an encrypted volume, never commit it.

Exit codes: 0 ok, 1 the backup is incomplete or failed the check, 2 bad usage.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any

DB_SNAPSHOTS = ("freeagent.db", "ai/journal.db")
COPY_DIRS = ("projects", "trash", "cloud", "ai")
COPY_FILES = ("quota.json", "telegram-state.json")
SECRET_FILES = ("admin-password.txt",)
DB_SIDECARS = ("-wal", "-shm")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _table_counts(path: Path) -> dict[str, int]:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        return {name: con.execute(f"SELECT count(*) FROM {name}").fetchone()[0] for name in tables}
    finally:
        con.close()


def _snapshot_db(source: Path, target: Path) -> dict[str, Any]:
    target.parent.mkdir(parents=True, exist_ok=True)
    src = sqlite3.connect(str(source), timeout=30)
    dst = sqlite3.connect(str(target))
    try:
        with dst:
            src.backup(dst)
        # The copied header keeps the source journal mode; switch the snapshot
        # back to a single self-contained file so a restore is one copy.
        dst.execute("PRAGMA journal_mode=DELETE")
        integrity = dst.execute("PRAGMA integrity_check").fetchone()[0]
    finally:
        src.close()
        dst.close()
    for suffix in DB_SIDECARS:
        sidecar = target.with_name(target.name + suffix)
        if sidecar.exists():
            sidecar.unlink()
    return {
        "path": target.name,
        "bytes": target.stat().st_size,
        "sha256": _sha256(target),
        "integrity": integrity,
        "tables": _table_counts(target),
    }


def _copy_tree(source: Path, target: Path, ignore: Any = None) -> None:
    shutil.copytree(source, target, symlinks=True, ignore=ignore, dirs_exist_ok=True)


def create_backup(data_dir: Path, out_dir: Path, *, include_secrets: bool) -> dict[str, Any]:
    if not data_dir.is_dir():
        raise SystemExit(f"data directory not found: {data_dir}")
    if out_dir.exists() and any(out_dir.iterdir()):
        raise SystemExit(f"refusing to overwrite non-empty directory: {out_dir}")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_dir.chmod(0o700)

    databases: dict[str, Any] = {}
    for relative in DB_SNAPSHOTS:
        source = data_dir / relative
        if source.is_file():
            databases[relative] = _snapshot_db(source, out_dir / relative)

    journal_ignore = shutil.ignore_patterns("journal.db", "journal.db-wal", "journal.db-shm")
    for name in COPY_DIRS:
        source = data_dir / name
        if not source.is_dir():
            continue
        _copy_tree(source, out_dir / name, journal_ignore if name == "ai" else None)

    for name in COPY_FILES:
        source = data_dir / name
        if source.is_file():
            shutil.copy2(source, out_dir / name)

    if include_secrets:
        for name in SECRET_FILES:
            source = data_dir / name
            if source.is_file():
                shutil.copy2(source, out_dir / name)

    files = [p for p in out_dir.rglob("*") if p.is_file() and p.name != "manifest.json"]
    projects: list[str] = []
    db_path = out_dir / "freeagent.db"
    if db_path.is_file():
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            projects = [r[0] for r in con.execute("SELECT id FROM projects WHERE deleted = 0 ORDER BY id")]
        finally:
            con.close()

    manifest = {
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source": str(data_dir.resolve()),
        "contains_admin_password": include_secrets and (out_dir / "admin-password.txt").is_file(),
        "databases": databases,
        "projects": projects,
        "files": len(files),
        "bytes": sum(p.stat().st_size for p in files),
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def check_backup(out_dir: Path) -> list[str]:
    problems: list[str] = []
    manifest_path = out_dir / "manifest.json"
    if not manifest_path.is_file():
        return [f"missing manifest: {manifest_path}"]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    for relative, recorded in manifest.get("databases", {}).items():
        path = out_dir / relative
        if not path.is_file():
            problems.append(f"missing database: {relative}")
            continue
        if path.stat().st_size != recorded["bytes"]:
            problems.append(f"size mismatch: {relative}")
        if _sha256(path) != recorded["sha256"]:
            problems.append(f"checksum mismatch: {relative}")
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            result = con.execute("PRAGMA integrity_check").fetchone()[0]
            if result != "ok":
                problems.append(f"integrity check failed: {relative}: {result}")
            tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            if "projects" in tables:
                for (project_id,) in con.execute("SELECT id FROM projects WHERE deleted = 0"):
                    if not (out_dir / "projects" / project_id).is_dir():
                        problems.append(f"missing project tree: {project_id}")
        finally:
            con.close()

    files = [p for p in out_dir.rglob("*") if p.is_file() and p.name != "manifest.json"]
    if len(files) != manifest.get("files"):
        problems.append(f"file count mismatch: {len(files)} != {manifest.get('files')}")
    total = sum(p.stat().st_size for p in files)
    if total != manifest.get("bytes"):
        problems.append(f"byte count mismatch: {total} != {manifest.get('bytes')}")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--check", type=Path, metavar="DIR")
    parser.add_argument("--no-secrets", action="store_true", help="skip admin-password.txt")
    args = parser.parse_args(argv)

    if args.check:
        problems = check_backup(args.check)
        if problems:
            for problem in problems:
                print(f"FAIL {problem}", file=sys.stderr)
            return 1
        print(f"backup ok: {args.check}")
        return 0

    if not args.out:
        parser.error("--out is required to create a backup")

    manifest = create_backup(args.data_dir, args.out, include_secrets=not args.no_secrets)
    print(f"backup written: {args.out}")
    print(f"files={manifest['files']} bytes={manifest['bytes']} projects={len(manifest['projects'])}")
    for relative, recorded in manifest["databases"].items():
        print(f"{relative}: integrity={recorded['integrity']} tables={recorded['tables']}")
    if manifest["contains_admin_password"]:
        print("warning: the backup contains admin-password.txt; encrypt it before uploading")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
