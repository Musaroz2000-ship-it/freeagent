"""Append-only journal of every model request attempt.

One row per HTTP attempt, retries included, so the AI Router can reason about
real failure rates, latency and token usage per provider and model. Only
metadata is stored: prompts, tool output, API keys and passwords never reach
this file. Error text is redacted before it is written.
"""

from __future__ import annotations

import math
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..mini.safety import redact

SCHEMA = """
CREATE TABLE IF NOT EXISTS ai_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    created_at TEXT NOT NULL,
    run_id TEXT,
    task_id TEXT,
    agent TEXT,
    role TEXT,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    response_model TEXT,
    attempt INTEGER NOT NULL DEFAULT 1,
    status TEXT NOT NULL,
    http_status INTEGER,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    cost_usd REAL NOT NULL DEFAULT 0,
    latency_ms REAL,
    error_kind TEXT,
    error_detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_ai_requests_run ON ai_requests(run_id, ts);
CREATE INDEX IF NOT EXISTS idx_ai_requests_ts ON ai_requests(ts);
"""

STATUS_OK = "ok"
STATUS_ERROR = "error"

DETAIL_LIMIT = 500
FIELD_LIMIT = 200


def provider_for(model_id: str) -> str:
    """Best-effort provider name for a model id, never raising."""
    from ..models import provider_of

    try:
        return provider_of(model_id or "")
    except Exception:
        head = (model_id or "").split("/", 1)[0]
        return head or "unknown"


def _clean(value: Any, limit: int = DETAIL_LIMIT) -> str | None:
    if value is None:
        return None
    try:
        text = redact(value)
    except Exception:
        text = str(value)
    return text[:limit]


def _percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, math.ceil(pct / 100.0 * len(ordered)) - 1))
    return round(ordered[index], 1)


def _aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    attempts = len(rows)
    ok_rows = [row for row in rows if row["status"] == STATUS_OK]
    latencies = [float(row["latency_ms"]) for row in ok_rows if row["latency_ms"] is not None]
    providers: dict[str, dict[str, Any]] = {}
    models: dict[str, dict[str, Any]] = {}
    errors: dict[str, int] = {}
    failovers = 0
    last_provider: dict[tuple[str, str], str] = {}

    for row in rows:
        provider = row["provider"] or "unknown"
        model_id = row["model"] or ""
        success = row["status"] == STATUS_OK
        entry = providers.setdefault(provider, {"attempts": 0, "ok": 0, "failed": 0, "latency_ms": []})
        entry["attempts"] += 1
        entry["ok" if success else "failed"] += 1
        if success and row["latency_ms"] is not None:
            entry["latency_ms"].append(float(row["latency_ms"]))
        model_entry = models.setdefault(
            model_id, {"model": model_id, "provider": provider, "attempts": 0, "ok": 0, "failed": 0, "latency_ms": [], "last_used": 0.0}
        )
        model_entry["attempts"] += 1
        model_entry["ok" if success else "failed"] += 1
        model_entry["last_used"] = max(model_entry["last_used"], float(row["ts"] or 0))
        if success and row["latency_ms"] is not None:
            model_entry["latency_ms"].append(float(row["latency_ms"]))
        if not success and row["error_kind"]:
            errors[row["error_kind"]] = errors.get(row["error_kind"], 0) + 1

        chain = (row["run_id"] or "", row["task_id"] or "")
        previous = last_provider.get(chain)
        if previous is not None and previous != provider:
            failovers += 1
        last_provider[chain] = provider

    def _provider_view(entry: dict[str, Any]) -> dict[str, Any]:
        values = entry.pop("latency_ms")
        entry["latency_ms_avg"] = round(sum(values) / len(values), 1) if values else None
        return entry

    for entry in providers.values():
        _provider_view(entry)
    for entry in models.values():
        _provider_view(entry)

    return {
        "attempts": attempts,
        "ok": len(ok_rows),
        "failed": attempts - len(ok_rows),
        "success_rate": round(len(ok_rows) / attempts, 4) if attempts else None,
        "latency_ms": {
            "avg": round(sum(latencies) / len(latencies), 1) if latencies else None,
            "p50": _percentile(latencies, 50),
            "p95": _percentile(latencies, 95),
        },
        "failovers": failovers,
        "by_provider": providers,
        "by_model": sorted(models.values(), key=lambda item: (-item["attempts"], item["model"]))[:25],
        "error_kinds": dict(sorted(errors.items(), key=lambda item: -item[1])),
    }


class AIJournal:
    """SQLite journal, safe to share between worker threads.

    ``record`` never raises: a broken journal must not break a run.
    """

    def __init__(self, path: str | Path, *, clock: Callable[[], float] = time.time) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=5.0)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def record(
        self,
        *,
        provider: str,
        model: str,
        ok: bool,
        attempt: int = 1,
        http_status: int | None = None,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        cost_usd: float = 0.0,
        latency_ms: float | None = None,
        error_kind: str | None = None,
        error_detail: Any = None,
        run_id: str | None = None,
        task_id: str | None = None,
        agent: str | None = None,
        role: str | None = None,
        response_model: str | None = None,
    ) -> bool:
        ts = self._clock()
        created_at = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="milliseconds")
        row = (
            ts,
            created_at,
            _clean(run_id, FIELD_LIMIT),
            _clean(task_id, FIELD_LIMIT),
            _clean(agent, FIELD_LIMIT),
            _clean(role, FIELD_LIMIT),
            _clean(provider, FIELD_LIMIT) or "unknown",
            _clean(model, FIELD_LIMIT) or "",
            _clean(response_model, FIELD_LIMIT),
            max(1, int(attempt or 1)),
            STATUS_OK if ok else STATUS_ERROR,
            None if http_status is None else int(http_status),
            max(0, int(prompt_tokens or 0)),
            max(0, int(completion_tokens or 0)),
            max(0.0, float(cost_usd or 0.0)),
            None if latency_ms is None else max(0.0, float(latency_ms)),
            _clean(error_kind, FIELD_LIMIT),
            _clean(error_detail),
        )
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO ai_requests (ts, created_at, run_id, task_id, agent, role, provider,"
                    " model, response_model, attempt, status, http_status, prompt_tokens,"
                    " completion_tokens, cost_usd, latency_ms, error_kind, error_detail)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    row,
                )
                self._conn.commit()
                return True
            except (sqlite3.Error, OSError, ValueError):
                return False

    def entries(self, *, run_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        """Most recent rows first."""
        sql = "SELECT * FROM ai_requests"
        params: tuple[Any, ...] = ()
        if run_id is not None:
            sql += " WHERE run_id = ?"
            params = (run_id,)
        sql += " ORDER BY id DESC LIMIT ?"
        params += (max(1, int(limit)),)
        with self._lock:
            try:
                return [dict(row) for row in self._conn.execute(sql, params)]
            except sqlite3.Error:
                return []

    def summary(self, *, run_id: str | None = None) -> dict[str, Any]:
        where, params = "", ()
        if run_id is not None:
            where, params = " WHERE run_id = ?", (run_id,)
        with self._lock:
            try:
                rows = [
                    dict(row)
                    for row in self._conn.execute(
                        "SELECT provider, model, status, COUNT(*) AS attempts,"
                        " SUM(prompt_tokens) AS prompt_tokens,"
                        " SUM(completion_tokens) AS completion_tokens,"
                        " SUM(cost_usd) AS cost_usd,"
                        " AVG(latency_ms) AS avg_latency_ms"
                        f" FROM ai_requests{where} GROUP BY provider, model, status",
                        params,
                    )
                ]
            except sqlite3.Error:
                rows = []
        totals = {
            "attempts": sum(int(r["attempts"] or 0) for r in rows),
            "ok": sum(int(r["attempts"] or 0) for r in rows if r["status"] == STATUS_OK),
            "errors": sum(int(r["attempts"] or 0) for r in rows if r["status"] == STATUS_ERROR),
            "prompt_tokens": sum(int(r["prompt_tokens"] or 0) for r in rows),
            "completion_tokens": sum(int(r["completion_tokens"] or 0) for r in rows),
            "cost_usd": round(sum(float(r["cost_usd"] or 0.0) for r in rows), 6),
        }
        return {**totals, "by_model": rows}

    def stats(self, *, since: float | None = None, limit: int = 20000) -> dict[str, Any]:
        """Attempt totals, latency percentiles, failover switches and breakdowns."""
        sql = (
            "SELECT ts, run_id, task_id, provider, model, status, latency_ms, error_kind"
            " FROM ai_requests"
        )
        params: tuple[Any, ...] = ()
        if since is not None:
            sql += " WHERE ts >= ?"
            params = (float(since),)
        sql += " ORDER BY ts DESC, id DESC LIMIT ?"
        params += (max(1, int(limit)),)
        with self._lock:
            try:
                rows = [dict(row) for row in self._conn.execute(sql, params)]
            except sqlite3.Error:
                rows = []
        rows.reverse()
        return _aggregate(rows)

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass


def attach_journal(
    client: Any,
    journal: AIJournal,
    *,
    run_id: str | None = None,
    task_id: str | None = None,
    agent: str | None = None,
    role: str | None = None,
    model: str | None = None,
) -> bool:
    """Send every attempt of ``client`` to the journal.

    Clients without ``add_observer`` (scripted test doubles, future backends
    that do not expose attempts) are left untouched.
    """
    add = getattr(client, "add_observer", None)
    if not callable(add):
        return False

    def observer(event: dict[str, Any]) -> None:
        requested = event.get("model") or model or ""
        journal.record(
            run_id=run_id,
            task_id=task_id,
            agent=agent,
            role=role,
            provider=event.get("provider") or provider_for(requested),
            model=requested,
            response_model=event.get("response_model"),
            attempt=event.get("attempt") or 1,
            ok=bool(event.get("ok")),
            http_status=event.get("http_status"),
            prompt_tokens=event.get("prompt_tokens") or 0,
            completion_tokens=event.get("completion_tokens") or 0,
            cost_usd=event.get("cost_usd") or 0.0,
            latency_ms=event.get("latency_ms"),
            error_kind=event.get("error_kind"),
            error_detail=event.get("error_detail"),
        )

    try:
        add(observer)
    except Exception:
        return False
    return True
