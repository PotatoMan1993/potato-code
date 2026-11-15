"""sweep_stale 单测（ch16 T7/F33/G10/AC19）：三层过滤 + random_agent_name。"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from git_fixtures import age_directory, commit_all, make_repo_with_remote
from potatocode.worktree import ExitAction, ExitOptions, Manager, random_agent_name
from potatocode.worktree.sweep import EPHEMERAL_PATTERN


@pytest.fixture
def repo_with_remote(tmp_path: Path) -> Path:
    """带已推送 bare 远端的仓库——否则任何 commit 都算「未推送」，无法测通过分支。"""
    repo, _remote = make_repo_with_remote(tmp_path / "repo")
    return repo


async def test_random_agent_name_matches_pattern() -> None:
    for _ in range(20):
        name = random_agent_name()
        assert EPHEMERAL_PATTERN.fullmatch(name)
        assert re.fullmatch(r"agent-a[0-9a-f]{7}", name)


async def test_sweep_removes_stale_clean_worktree(repo_with_remote: Path) -> None:
    mgr = Manager(str(repo_with_remote))
    wt = await mgr.create("agent-a0000001", "HEAD", manual=False)
    age_directory(Path(wt.path))
    removed = await mgr.sweep_stale(datetime.now() - timedelta(hours=24))
    assert removed == ["agent-a0000001"]
    assert not Path(wt.path).exists()


async def test_sweep_keeps_dirty_worktree(repo_with_remote: Path) -> None:
    mgr = Manager(str(repo_with_remote))
    wt = await mgr.create("agent-a0000001", "HEAD", manual=False)
    Path(wt.path, "dirty.txt").write_text("x", encoding="utf-8")
    age_directory(Path(wt.path))
    removed = await mgr.sweep_stale(datetime.now() - timedelta(hours=24))
    assert removed == []
    assert Path(wt.path).exists()  # fail-closed：有未提交修改保留（G10）


async def test_sweep_keeps_unpushed_commit(repo_with_remote: Path) -> None:
    mgr = Manager(str(repo_with_remote))
    wt = await mgr.create("agent-a0000001", "HEAD", manual=False)
    Path(wt.path, "feature.txt").write_text("x", encoding="utf-8")
    commit_all(wt.path, "local work")  # 未推送 → 保留
    age_directory(Path(wt.path))
    removed = await mgr.sweep_stale(datetime.now() - timedelta(hours=24))
    assert removed == []
    assert Path(wt.path).exists()


async def test_sweep_keeps_non_matching_names(repo_with_remote: Path) -> None:
    """第一层过滤：只识别 agent-a[0-9a-f]{7} 模式，手动命名绝不碰（G10）。"""
    mgr = Manager(str(repo_with_remote))
    wt = await mgr.create("alice", "HEAD", manual=True)
    age_directory(Path(wt.path))
    removed = await mgr.sweep_stale(datetime.now() - timedelta(hours=24))
    assert removed == []
    assert Path(wt.path).exists()


async def test_sweep_keeps_recent_worktree(repo_with_remote: Path) -> None:
    """第二层过滤：mtime 晚于 cutoff 的跳过。"""
    mgr = Manager(str(repo_with_remote))
    wt = await mgr.create("agent-a0000001", "HEAD", manual=False)  # mtime = now
    removed = await mgr.sweep_stale(datetime.now() - timedelta(hours=24))
    assert removed == []
    assert Path(wt.path).exists()


async def test_sweep_keeps_current_session(repo_with_remote: Path) -> None:
    """第二层过滤：当前 session 所在目录跳过（AC19）。"""
    mgr = Manager(str(repo_with_remote))
    wt = await mgr.create("agent-a0000001", "HEAD", manual=False)
    age_directory(Path(wt.path))
    await mgr.enter("agent-a0000001")
    try:
        removed = await mgr.sweep_stale(datetime.now() - timedelta(hours=24))
        assert removed == []
        assert Path(wt.path).exists()
    finally:
        await mgr.exit("agent-a0000001", ExitAction.KEEP, ExitOptions())


async def test_sweep_multiple_worktrees(repo_with_remote: Path) -> None:
    mgr = Manager(str(repo_with_remote))
    stale = await mgr.create("agent-a0000001", "HEAD", manual=False)
    recent = await mgr.create("agent-a0000002", "HEAD", manual=False)
    manual = await mgr.create("keep-me", "HEAD", manual=True)
    age_directory(Path(stale.path))
    removed = await mgr.sweep_stale(datetime.now() - timedelta(hours=24))
    assert removed == ["agent-a0000001"]
    assert Path(recent.path).exists()
    assert Path(manual.path).exists()
