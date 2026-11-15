"""Worktree 进入 / 退出 / 删除 / 自动清理（ch16 F11-F15/G6/G8-G9）。

explicit cwd 约定：enter 不调 os.chdir（G6），只记录会话并持久化；
exit/remove 是全项目唯一允许 os.chdir 的位置（N4，兜底防 Bash 残留）。
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import secrets
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING

from .git import _has_worktree_changes, _run_git
from .session import WorktreeSession, save_session

if TYPE_CHECKING:
    from .manager import Manager, Worktree


class ExitAction(Enum):
    """退出时的处置动作（F12）：保留目录或删除。"""

    KEEP = "keep"
    REMOVE = "remove"


@dataclass
class ExitOptions:
    """退出的附加选项：discard_changes=True 时跳过变更保护（G8）。"""

    discard_changes: bool = False


@dataclass
class ExitReport:
    """exit 的结果报告（F12-6）。"""

    removed: bool
    path: str
    branch: str


@dataclass
class AutoCleanupReport:
    """auto_cleanup 的结果报告（F14）：kept=True 时携带路径与分支供结果文本引用。"""

    kept: bool
    path: str = ""
    branch: str = ""


class WorktreeHasChangesError(Exception):
    """Worktree 有未提交修改或本地多于 base 的 commit，拒绝删除（G8）。"""


async def enter_worktree(manager: Manager, name: str) -> WorktreeSession:
    """进入 worktree：记录会话并持久化，不改进程 cwd（F11/G6/AC9）。"""
    async with manager.lock:
        worktree = manager.active.get(name)
        if worktree is None:
            raise ValueError(f"未找到 worktree: {name}")
        original_cwd = str(Path.cwd())
        try:
            original_branch = await _run_git(manager.repo_root, "rev-parse", "--abbrev-ref", "HEAD")
            original_head = await _run_git(manager.repo_root, "rev-parse", "HEAD")
        except RuntimeError:
            # 主仓库 HEAD 读取失败（裸仓库等边缘场景）：留空兜底，不阻断进入
            original_branch = ""
            original_head = ""
        session = WorktreeSession(
            original_cwd=original_cwd,
            worktree_path=worktree.path,
            worktree_name=name,
            original_branch=original_branch,
            original_head_commit=original_head,
            session_id=secrets.token_hex(8),
        )
        manager._current_session = session
        save_session(manager.session_file, session)
        return session


async def exit_worktree(
    manager: Manager, name: str, action: ExitAction, opts: ExitOptions
) -> ExitReport:
    """退出当前 worktree 会话；action=REMOVE 时按变更保护决定是否可删（F12/G8）。"""
    async with manager.lock:
        session = manager._current_session
        if session is None or session.worktree_name != name:
            raise ValueError(f"当前会话不在 worktree {name} 中，只能退出当前会话")
        worktree = manager.active.get(name)
        if worktree is None:
            raise ValueError(f"未找到 worktree: {name}")
        if action is ExitAction.REMOVE and not opts.discard_changes:
            if await _has_worktree_changes(worktree.path, worktree.head_commit):
                raise WorktreeHasChangesError(
                    f"worktree 有未提交修改或新增 commit，拒绝删除（可用 --discard 强制）: "
                    f"{worktree.path}"
                )
        # 兜底切回进入前的 cwd：防 session 期间 Bash 等组件改了进程 cwd（F12-3/N4）
        with contextlib.suppress(OSError):
            os.chdir(session.original_cwd)
        manager._current_session = None
        save_session(manager.session_file, None)
        removed = False
        if action is ExitAction.REMOVE:
            await _remove_worktree_git_side(manager.repo_root, worktree)
            manager.active.pop(name, None)
            removed = True
        return ExitReport(removed=removed, path=worktree.path, branch=worktree.branch)


async def remove_worktree(manager: Manager, name: str, opts: ExitOptions) -> None:
    """独立删除入口：允许删除非当前 session 的 worktree，变更保护同 exit（F13）。"""
    async with manager.lock:
        worktree = manager.active.get(name)
        if worktree is None:
            raise ValueError(f"未找到 worktree: {name}")
        if not opts.discard_changes:
            if await _has_worktree_changes(worktree.path, worktree.head_commit):
                raise WorktreeHasChangesError(
                    f"worktree 有未提交修改或新增 commit，拒绝删除（可用 --discard 强制）: "
                    f"{worktree.path}"
                )
        # 若删的正是当前 session 所在 worktree：先兜底退出（切回 cwd + 清会话）
        session = manager._current_session
        if session is not None and session.worktree_name == name:
            with contextlib.suppress(OSError):
                os.chdir(session.original_cwd)
            manager._current_session = None
            save_session(manager.session_file, None)
        await _remove_worktree_git_side(manager.repo_root, worktree)
        manager.active.pop(name, None)


async def auto_cleanup_worktree(manager: Manager, name: str) -> AutoCleanupReport:
    """SubAgent 退出后的自动清理：无变更删除，有变更保留供主 Agent review（G9/F14）。"""
    worktree = manager.active.get(name)
    if worktree is None:
        raise ValueError(f"未找到 worktree: {name}")
    if worktree.manual:  # 手动创建的 worktree 不走自动清理（G13）
        return AutoCleanupReport(kept=True, path=worktree.path, branch=worktree.branch)
    has_changes = await _has_worktree_changes(worktree.path, worktree.head_commit)
    if not has_changes:
        await manager.remove(name, ExitOptions(discard_changes=True))
        return AutoCleanupReport(kept=False)
    return AutoCleanupReport(kept=True, path=worktree.path, branch=worktree.branch)


async def _remove_worktree_git_side(repo_root: str, worktree: Worktree) -> None:
    """git 侧删除：worktree remove --force → 短暂等待避 lockfile 竞态 → 删分支。

    100ms 等待是 git lockfile 竞态的经验值（plan 技术决策）；分支删除失败
    （如已不存在）不阻断——目录删除才是主目标。
    """
    await _run_git(repo_root, "worktree", "remove", "--force", worktree.path)
    await asyncio.sleep(0.1)
    with contextlib.suppress(RuntimeError):
        await _run_git(repo_root, "branch", "-D", worktree.branch)
