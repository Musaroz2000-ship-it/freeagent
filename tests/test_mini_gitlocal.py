import subprocess

import pytest

from freeagent.mini.gitlocal import GitError, LocalGit


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "a.txt").write_text("hello\n")
    return LocalGit(tmp_path)


@pytest.fixture
def bare_remote(tmp_path):
    path = tmp_path / "remote.git"
    subprocess.run(
        ["git", "init", "--bare", "-b", "main", str(path)], check=True, capture_output=True, text=True
    )
    return path


def test_init_and_status(repo):
    assert repo.init() == "initialized repository on branch main"
    assert repo.is_repo
    assert repo.current_branch() == "main"
    assert "a.txt" in repo.status()


def test_init_is_idempotent(repo):
    repo.init()
    assert repo.init() == "already a git repository"


def test_commit_and_diff(repo):
    repo.init()
    repo.add_all()
    assert "committed" in repo.commit("first commit")

    (repo.root / "a.txt").write_text("changed\n")
    assert "changed" in repo.diff()


def test_staged_diff_only_shows_staged_changes(repo):
    repo.init()
    repo.add_all()
    repo.commit("c1")

    (repo.root / "b.txt").write_text("new\n")
    assert "b.txt" not in repo.diff()
    repo.add_all()
    assert "b.txt" in repo.diff(staged=True)


def test_commit_with_clean_tree_reports_it(repo):
    repo.init()
    repo.add_all()
    repo.commit("c1")
    with pytest.raises(GitError) as excinfo:
        repo.commit("again")
    assert "nothing to commit" in str(excinfo.value)


def test_create_branch_switches_head(repo):
    repo.init()
    repo.add_all()
    repo.commit("c1")
    assert "switched to branch feature" in repo.create_branch("feature")
    assert repo.current_branch() == "feature"


def test_set_remote_url_is_idempotent(repo, bare_remote):
    repo.init()
    assert "added remote" in repo.set_remote_url(str(bare_remote))
    assert "->" in repo.set_remote_url(str(bare_remote))


def test_push_to_local_bare_remote(repo, bare_remote):
    repo.init()
    repo.add_all()
    repo.commit("c1")
    repo.set_remote_url(str(bare_remote))

    output = repo.push(auth=False)

    assert "pushed main" in output
    log = subprocess.run(
        ["git", "-C", str(bare_remote), "log", "--oneline"], capture_output=True, text=True, check=True
    ).stdout
    assert "c1" in log


def test_push_with_auth_without_token_fails(tmp_path):
    git = LocalGit(tmp_path, token="")
    git.init()
    (tmp_path / "a.txt").write_text("x\n")
    git.add_all()
    git.commit("c1")
    git.set_remote_url("https://github.com/example/nope.git")
    with pytest.raises(GitError) as excinfo:
        git.push()
    assert "GITHUB_TOKEN is not set" in str(excinfo.value)


def test_scrub_removes_explicit_token(tmp_path):
    git = LocalGit(tmp_path, token="ghp_explicit_secret_123456")
    assert "ghp_explicit_secret_123456" not in git.scrub("token=ghp_explicit_secret_123456")


def test_token_is_not_passed_on_the_command_line(repo, bare_remote, monkeypatch):
    seen = {}
    original_run = subprocess.run

    def spy(command, *args, **kwargs):
        seen["command"] = command
        seen["env"] = kwargs.get("env") or {}
        return original_run(command, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", spy)
    git = LocalGit(repo.root, token="ghp_cli_leak_check_98765")
    git.init()
    (repo.root / "a.txt").write_text("x\n")
    git.add_all()
    git.commit("c1")
    git.set_remote_url(str(bare_remote))
    git.push()

    assert "ghp_cli_leak_check_98765" not in " ".join(seen["command"])
    assert "GIT_CONFIG_VALUE_0" in seen["env"]
