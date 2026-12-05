"""Daily free-model quota guard."""

from __future__ import annotations

import pytest

from freeagent.platform.quota import DailyQuota
from freeagent.platform.task import ResourceExhausted
from tests.conftest import make_project
from tests.test_server_runs import start_run, wait_run


class Clock:
    def __init__(self):
        self.now = 1_700_000_000.0

    def __call__(self):
        return self.now


def test_quota_counts_and_rolls_over(tmp_path):
    clock = Clock()
    path = tmp_path / "quota.json"
    quota = DailyQuota(path, limit=2, clock=clock)
    quota.check()
    quota.consume()
    quota.consume()
    with pytest.raises(ResourceExhausted) as info:
        quota.check()
    assert "50" not in str(info.value)
    assert quota.summary()["remaining"] == 0

    clock.now += 86400
    quota.check()
    assert quota.summary()["used"] == 0
    assert quota.summary()["remaining"] == 2

    reloaded = DailyQuota(path, limit=2, clock=clock)
    reloaded.consume()
    assert reloaded.used == 1


def test_server_returns_429_when_daily_quota_is_used(server_factory, monkeypatch):
    monkeypatch.setenv("FREEAGENT_DAILY_REQUESTS", "1")
    client = server_factory(lambda role, step, messages: ("final", f"{role} done"))
    project_id = make_project(client)
    run_id = start_run(client, project_id)
    wait_run(client, run_id)

    response = client.post(f"/api/projects/{project_id}/runs", json={"goal": "another task"})
    assert response.status_code == 429
    assert "daily free-model request budget" in response.json()["detail"]
