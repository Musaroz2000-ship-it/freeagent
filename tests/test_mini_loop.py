import json
from pathlib import Path

from freeagent.mini.client import OpenRouterClient
from freeagent.mini.loop import AgentLoop
from freeagent.mini.tools import Workspace

USAGE = {"prompt_tokens": 10, "completion_tokens": 5}


def tool_response(name, arguments, call_id="call_1", text="", cost=0.0):
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": text,
                    "tool_calls": [
                        {
                            "id": call_id,
                            "type": "function",
                            "function": {"name": name, "arguments": json.dumps(arguments)},
                        }
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
        "usage": {**USAGE, "cost": cost},
    }


def final_response(text="done", cost=0.0):
    return {
        "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
        "usage": {**USAGE, "cost": cost},
    }


def build(tmp_path, responses, **loop_kwargs):
    scripted = list(responses)
    requests = []

    def transport(payload):
        requests.append(payload)
        if not scripted:
            raise AssertionError("agent sent more requests than scripted")
        return scripted.pop(0)

    client = OpenRouterClient(model="some/model:free", api_key="k" * 10, transport=transport, sleep=lambda s: None)
    return AgentLoop(client, Workspace(tmp_path), **loop_kwargs), requests


def test_loop_creates_file_with_tool_and_runs_it(tmp_path):
    loop, requests = build(
        tmp_path,
        [
            tool_response("write_file", {"path": "hello.py", "content": "print('hi')\n"}),
            tool_response("run_command", {"command": "python hello.py"}, call_id="call_2"),
            final_response("created and ran hello.py"),
        ],
    )
    result = loop.run("create hello.py and run it")

    assert result.ok and result.reason == "completed"
    assert (tmp_path / "hello.py").read_text() == "print('hi')\n"
    assert result.steps == 3
    assert "hello.py" in result.files_touched

    tool_messages = [m for m in requests[-1]["messages"] if m["role"] == "tool"]
    assert "exit=0" in tool_messages[-1]["content"]
    assert "hi" in tool_messages[-1]["content"]


def test_transcript_is_saved_and_redacted(tmp_path, monkeypatch):
    secret = "sk-or-v1-transcriptsecret987654"
    monkeypatch.setenv("OPENROUTER_API_KEY", secret)
    loop, _ = build(tmp_path, [final_response(f"used {secret}")])

    result = loop.run("say hi")

    transcript = Path(result.transcript_path) / "transcript.json"
    assert transcript.is_file()
    text = transcript.read_text(encoding="utf-8")
    assert secret not in text
    assert "***redacted***" in text
    assert (Path(result.transcript_path) / "result.md").is_file()


def test_step_limit_stops_the_run(tmp_path):
    responses = [
        tool_response("write_file", {"path": f"f{i}.txt", "content": "x"}, call_id=f"c{i}") for i in range(5)
    ]
    loop, requests = build(tmp_path, responses, max_steps=3)

    result = loop.run("loop forever")

    assert not result.ok
    assert result.reason == "max_steps"
    assert result.steps == 3
    assert len(requests) == 3


def test_identical_tool_call_triggers_repeat_guard(tmp_path):
    same = {"command": "python -V"}
    responses = [tool_response("run_command", same, call_id=f"c{i}") for i in range(5)]
    loop, _ = build(tmp_path, responses, max_steps=10, max_repeats=2)

    result = loop.run("get stuck")

    assert not result.ok
    assert result.reason == "repeated_tool_call"
    assert result.steps == 3


def test_invalid_json_arguments_are_reported_to_the_model(tmp_path):
    bad = {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {"id": "c1", "type": "function", "function": {"name": "write_file", "arguments": "{not json"}}
                    ],
                },
                "finish_reason": "tool_calls",
            }
        ],
        "usage": {**USAGE, "cost": 0.0},
    }
    loop, requests = build(tmp_path, [bad, final_response()])

    result = loop.run("write something")

    assert result.ok
    tool_messages = [m for m in requests[-1]["messages"] if m["role"] == "tool"]
    assert tool_messages[-1]["content"].startswith("ERROR: invalid JSON")


def test_wall_clock_limit_stops_the_run(tmp_path):
    loop, _ = build(tmp_path, [tool_response("write_file", {"path": "a.txt", "content": "x"})], max_steps=10)
    ticks = iter([0.0, 0.0, 10_000.0, 10_000.0])
    loop._clock = lambda: next(ticks)

    result = loop.run("slow task")

    assert not result.ok
    assert result.reason == "timeout"
    assert result.steps == 1


def test_cost_is_accumulated_across_steps(tmp_path):
    loop, _ = build(
        tmp_path,
        [
            tool_response("write_file", {"path": "a.txt", "content": "x"}, cost=0.002),
            final_response("done", cost=0.003),
        ],
    )

    result = loop.run("anything")

    assert result.ok
    assert result.cost_usd == 0.005


def test_tool_errors_are_counted_and_stop_the_run(tmp_path):
    responses = [tool_response("read_file", {"path": f"missing{i}.txt"}, call_id=f"c{i}") for i in range(6)]
    loop, _ = build(tmp_path, responses, max_steps=10, max_tool_errors=2)

    result = loop.run("read missing files")

    assert not result.ok
    assert result.reason == "too_many_tool_errors"


def test_system_prompt_forbids_unverified_claims(tmp_path):
    loop, requests = build(tmp_path, [final_response()])
    loop.run("anything")
    assert "Do not claim a result you have not produced" in requests[0]["messages"][0]["content"]
