from freeagent.cli import build_parser, main


def test_models_command_runs(capsys):
    assert main(["models"]) == 0
    out = capsys.readouterr().out
    assert "openrouter/openrouter/free" in out


def test_parser_has_expected_commands():
    parser = build_parser()
    actions = [a for a in parser._actions if a.dest == "command"]
    assert actions
    assert {"run", "models", "doctor", "scaffold"} <= set(actions[0].choices)


def test_scaffold_unknown_kind_returns_error(tmp_path, capsys):
    assert main(["scaffold", "nope", str(tmp_path / "x")]) == 2


def test_scaffold_refuses_non_empty(tmp_path):
    dest = tmp_path / "site"
    dest.mkdir()
    (dest / "keep.txt").write_text("x")
    assert main(["scaffold", "website", str(dest)]) == 2
    assert main(["scaffold", "website", str(dest), "--force"]) == 0


def test_load_dotenv_does_not_override(tmp_path, monkeypatch):
    from freeagent.cli import _load_dotenv

    env_file = tmp_path / ".env"
    env_file.write_text("FREEAGENT_TEST_KEY=from_file\n# comment\nOTHER=1\n")
    monkeypatch.delenv("FREEAGENT_TEST_KEY", raising=False)
    monkeypatch.setenv("OTHER", "already")
    _load_dotenv(str(env_file))
    import os

    assert os.environ["FREEAGENT_TEST_KEY"] == "from_file"
    assert os.environ["OTHER"] == "already"
