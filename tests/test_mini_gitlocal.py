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

    output = repo.push()

    assert "pushed main" in output
    log = subprocess.run(
        ["git", "-C", str(bare_remote), "log", "--oneline"], capture_output=True, text=True, check=True
    ).stdout
    assert "c1" in log


def test_push_to_a_github_remote_is_refused(tmp_path):
    git = LocalGit(tmp_path, token="ghp_secret")
    git.init()
    (tmp_path / "a.txt").write_text("x\n")
    git.add_all()
    git.commit("c1")
    git.set_remote_url("https://github.com/example/nope.git")
    with pytest.raises(GitError) as excinfo:
        git.push()
    assert "GitHub API" in str(excinfo.value)


def test_scrub_removes_explicit_token(tmp_path):
    git = LocalGit(tmp_path, token="ghp_explicit_secret_123456")
    assert "ghp_explicit_secret_123456" not in git.scrub("token=ghp_explicit_secret_123456")


def test_git_never_spawns_a_process_outside_the_sandbox(repo, bare_remote, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("gitlocal must not call subprocess.run")

    monkeypatch.setattr(subprocess, "run", forbidden)
    git = LocalGit(repo.root, token="ghp_cli_leak_check_98765")
    git.init()
    (repo.root / "a.txt").write_text("x\n")
    git.add_all()
    git.commit("c1")
    git.set_remote_url(str(bare_remote))

    assert "pushed main" in git.push()
    assert "ghp_cli_leak_check_98765" not in git.status()


def test_read_entry_returns_regular_file_contents(repo):
    mode, data = repo.read_entry("a.txt")
    assert mode == "100644"
    assert data == b"hello\n"


def test_read_entry_marks_an_executable(repo):
    script = repo.root / "run.sh"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)
    mode, data = repo.read_entry("run.sh", "100755")
    assert mode == "100755"
    assert data == b"#!/bin/sh\n"


def test_read_entry_stores_a_symlink_as_its_target_text(repo):
    (repo.root / "link").symlink_to("/etc/passwd")
    mode, data = repo.read_entry("link")
    assert mode == "120000"
    assert data == b"/etc/passwd"
    assert b"root:" not in data


def test_read_entry_refuses_absolute_paths(repo):
    with pytest.raises(GitError, match="not a relative path"):
        repo.read_entry("/etc/passwd")


def test_read_entry_refuses_parent_traversal(repo):
    with pytest.raises(GitError, match="unsafe path component"):
        repo.read_entry("../secret.txt")
    with pytest.raises(GitError, match="unsafe path component"):
        repo.read_entry("sub/../../secret.txt")


def test_read_entry_refuses_a_symlinked_parent_directory(repo, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("S3CRET\n")
    (repo.root / "sub").symlink_to(outside)
    with pytest.raises(GitError, match="refusing to read"):
        repo.read_entry("sub/secret.txt")


def test_read_entry_refuses_a_parent_directory_symlink_to_dotdot(repo):
    (repo.root / "up").symlink_to("..")
    with pytest.raises(GitError, match="refusing to read"):
        repo.read_entry("up/secret.txt")


def test_read_entry_refuses_the_git_directory(repo):
    with pytest.raises(GitError, match=".git is not project content"):
        repo.read_entry(".git/config")


def test_read_entry_refuses_a_file_swapped_for_a_symlink(repo, monkeypatch):
    import os
    import stat

    (repo.root / "notes.txt").write_text("mine\n")
    (repo.root / "notes.txt").unlink()
    (repo.root / "notes.txt").symlink_to("/etc/passwd")

    real_lstat = os.lstat

    def lying_lstat(path, *, dir_fd=None):
        info = real_lstat(path, dir_fd=dir_fd)
        return os.stat_result((stat.S_IFREG | 0o644, *tuple(info)[1:]))

    monkeypatch.setattr(os, "lstat", lying_lstat)
    with pytest.raises(GitError, match="refusing to read"):
        repo.read_entry("notes.txt")
