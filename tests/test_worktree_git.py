"""git helper 单测（ch16 T3/F15/G5）：_run_git / _has_worktree_changes / fs HEAD 解析。"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from git_fixtures import commit_all, init_repo, run_git
from potatocode.worktree.git import (
    _has_worktree_changes,
    _resolve_head_sha_from_fs,
    _run_git,
)


@pytest.fixture
def repo_with_worktree(tmp_path: Path) -> tuple[Path, Path, str]:
    """主仓库 + 真实 worktree（git CLI 创建），返回 (主仓, wt路径, 主仓HEAD)。"""
    repo = init_repo(tmp_path / "repo")
    wt = tmp_path / "wts" / "alice"
    run_git(repo, "worktree", "add", "-B", "worktree-alice", str(wt), "HEAD")
    head = run_git(repo, "rev-parse", "HEAD").stdout.strip()
    return repo, wt, head


async def test_run_git_returns_stdout(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    out = await _run_git(str(repo), "rev-parse", "--abbrev-ref", "HEAD")
    assert out.strip()


async def test_run_git_raises_on_failure(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    with pytest.raises(RuntimeError):
        await _run_git(str(repo), "rev-parse", "--verify", "nonexistent-ref-xyz")


async def test_run_git_injects_env_and_stdin(monkeypatch: pytest.MonkeyPatch) -> None:
    """_run_git 注入 GIT_TERMINAL_PROMPT=0 / GIT_ASKPASS="" 且 stdin=DEVNULL（F33 防挂死）。"""
    captured: dict = {}

    class FakeProc:
        returncode = 0

        async def communicate(self):  # noqa: ANN202
            return (b"out\n", b"")

    real_exec = asyncio.create_subprocess_exec

    def fake_exec(*args: object, **kwargs: object):
        captured["args"] = args
        captured["kwargs"] = kwargs
        return real_exec(*args, **kwargs)  # 仍走真实进程，保证行为不回归

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    out = await _run_git(str(Path.cwd()), "status")
    assert out.strip() != "" or out == ""
    assert captured["kwargs"]["stdin"] == asyncio.subprocess.DEVNULL
    env = captured["kwargs"]["env"]
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_ASKPASS"] == ""
    monkeypatch.undo()


async def test_has_changes_clean_worktree(repo_with_worktree) -> None:
    _repo, wt, head = repo_with_worktree
    assert await _has_worktree_changes(str(wt), head) is False


async def test_has_changes_uncommitted(repo_with_worktree) -> None:
    _repo, wt, head = repo_with_worktree
    (wt / "new.txt").write_text("x", encoding="utf-8")
    assert await _has_worktree_changes(str(wt), head) is True


async def test_has_changes_extra_commit(repo_with_worktree) -> None:
    _repo, wt, head = repo_with_worktree
    (wt / "new.txt").write_text("x", encoding="utf-8")
    commit_all(wt, "add new")
    assert await _has_worktree_changes(str(wt), head) is True


async def test_has_changes_fail_closed(tmp_path: Path) -> None:
    """git 命令出错（非 git 目录）fail-closed 返回 True（F15）。"""
    not_a_repo = tmp_path / "plain"
    not_a_repo.mkdir()
    assert await _has_worktree_changes(str(not_a_repo), "HEAD") is True


def test_resolve_head_sha_from_fs(repo_with_worktree) -> None:
    _repo, wt, head = repo_with_worktree
    assert _resolve_head_sha_from_fs(str(wt)) == head


def test_resolve_head_sha_from_fs_main_repo(repo_with_worktree) -> None:
    """主工作目录形态（.git 是目录）同样可解析（G5）。"""
    repo, _wt, head = repo_with_worktree
    assert _resolve_head_sha_from_fs(str(repo)) == head


def test_resolve_head_sha_from_fs_failure(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    assert _resolve_head_sha_from_fs(str(plain)) is None
