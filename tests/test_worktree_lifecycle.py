"""生命周期单测（ch16 T6/F11-F14/G6/G8-G9）：enter / exit / remove / auto_cleanup。"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from git_fixtures import init_repo
from potatocode.worktree import (
    ExitAction,
    ExitOptions,
    Manager,
    WorktreeHasChangesError,
    load_session,
)


@pytest.fixture
def manager(tmp_path: Path) -> tuple[Manager, Path]:
    repo = init_repo(tmp_path / "repo")
    return Manager(str(repo)), repo


async def test_enter_does_not_change_cwd(manager) -> None:
    mgr, repo = manager
    wt = await mgr.create("alice", "HEAD", manual=True)
    before = Path.cwd()
    session = await mgr.enter("alice")
    assert Path.cwd() == before  # 不调 os.chdir（G6/AC9）
    assert session.worktree_path == wt.path
    assert session.worktree_name == "alice"
    assert session.original_cwd == str(before)
    assert session.session_id


async def test_enter_unknown_name_raises(manager) -> None:
    mgr, _repo = manager
    with pytest.raises(ValueError):
        await mgr.enter("nope")


async def test_enter_persists_session(manager) -> None:
    mgr, repo = manager
    await mgr.create("alice", "HEAD", manual=True)
    session = await mgr.enter("alice")
    persisted = load_session(repo / ".potatocode" / "worktree_session.json")
    assert persisted == session


async def test_exit_requires_current_session(manager) -> None:
    mgr, _repo = manager
    await mgr.create("alice", "HEAD", manual=True)
    with pytest.raises(ValueError, match="当前会话"):
        await mgr.exit("alice", ExitAction.KEEP, ExitOptions())


async def test_exit_keep_clears_session_keeps_dir(manager) -> None:
    mgr, repo = manager
    wt = await mgr.create("alice", "HEAD", manual=True)
    await mgr.enter("alice")
    report = await mgr.exit("alice", ExitAction.KEEP, ExitOptions())
    assert report.removed is False
    assert Path(wt.path).is_dir()
    assert mgr.current_session is None
    persisted = load_session(repo / ".potatocode" / "worktree_session.json")
    assert persisted is None


async def test_exit_remove_blocks_on_changes(manager) -> None:
    """有未提交修改时拒绝删除，目录保留（G8/AC10）。"""
    mgr, _repo = manager
    wt = await mgr.create("alice", "HEAD", manual=True)
    await mgr.enter("alice")
    Path(wt.path, "modified.txt").write_text("dirty", encoding="utf-8")
    with pytest.raises(WorktreeHasChangesError):
        await mgr.exit("alice", ExitAction.REMOVE, ExitOptions())
    assert Path(wt.path).is_dir()
    assert mgr.current_session is not None  # 仍在会话中


async def test_exit_remove_discard_deletes_dir_and_branch(manager) -> None:
    mgr, repo = manager
    wt = await mgr.create("alice", "HEAD", manual=True)
    await mgr.enter("alice")
    report = await mgr.exit("alice", ExitAction.REMOVE, ExitOptions(discard_changes=True))
    assert report.removed is True
    assert not Path(wt.path).exists()  # AC11
    proc_b = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "worktree-alice"],
        capture_output=True,
    )
    assert proc_b.returncode != 0  # 分支已删
    assert mgr.current_session is None


async def test_exit_restores_original_cwd(manager, tmp_path: Path) -> None:
    """exit 把进程 cwd 兜底切回进入前的位置（F12-3/AC：os.chdir 兜底）。"""
    mgr, repo = manager
    await mgr.create("alice", "HEAD", manual=True)
    original = Path.cwd()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(exist_ok=True)
    try:
        os.chdir(elsewhere)
        await mgr.enter("alice")
        os.chdir(tmp_path)  # session 期间残留的 cwd 漂移
        await mgr.exit("alice", ExitAction.KEEP, ExitOptions())
        assert Path.cwd() == elsewhere  # 回到 original_cwd
    finally:
        os.chdir(original)


async def test_remove_allows_non_current_session(manager) -> None:
    mgr, _repo = manager
    wt = await mgr.create("alice", "HEAD", manual=True)
    await mgr.remove("alice", ExitOptions())  # 无变更，未进入过会话也能删
    assert not Path(wt.path).exists()
    assert mgr.get("alice") is None


async def test_remove_blocks_on_changes(manager) -> None:
    mgr, _repo = manager
    wt = await mgr.create("alice", "HEAD", manual=True)
    Path(wt.path, "dirty.txt").write_text("x", encoding="utf-8")
    with pytest.raises(WorktreeHasChangesError):
        await mgr.remove("alice", ExitOptions())
    assert Path(wt.path).is_dir()
    await mgr.remove("alice", ExitOptions(discard_changes=True))
    assert not Path(wt.path).exists()


async def test_auto_cleanup_manual_always_kept(manager) -> None:
    mgr, _repo = manager
    wt = await mgr.create("alice", "HEAD", manual=True)  # 手动创建
    report = await mgr.auto_cleanup("alice")
    assert report.kept is True
    assert report.path == wt.path
    assert Path(wt.path).is_dir()  # AC12


async def test_auto_cleanup_removes_when_clean(manager) -> None:
    mgr, _repo = manager
    wt = await mgr.create("agent-a0000001", "HEAD", manual=False)
    report = await mgr.auto_cleanup("agent-a0000001")
    assert report.kept is False
    assert not Path(wt.path).exists()


async def test_auto_cleanup_keeps_when_dirty(manager) -> None:
    mgr, _repo = manager
    wt = await mgr.create("agent-a0000002", "HEAD", manual=False)
    Path(wt.path, "result.txt").write_text("subagent output", encoding="utf-8")
    report = await mgr.auto_cleanup("agent-a0000002")
    assert report.kept is True
    assert report.branch == "worktree-agent-a0000002"
    assert Path(wt.path).is_dir()  # 保留供主 Agent review（G9）
