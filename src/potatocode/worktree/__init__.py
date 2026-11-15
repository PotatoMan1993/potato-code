"""worktree：Git Worktree 隔离层（ch16）。

封装 Worktree 完整生命周期——创建、快速恢复、进入、退出、删除、自动清理与
后台过期清理——为 SubAgent 并行场景提供空间维度的文件系统隔离（spec G1-G14）。
只依赖标准库，不反向依赖 agent / command / tui（依赖方向单向）。
"""

from __future__ import annotations

from .git import _has_worktree_changes, _resolve_head_sha_from_fs, _run_git, warn_stderr
from .lifecycle import (
    AutoCleanupReport,
    ExitAction,
    ExitOptions,
    ExitReport,
    WorktreeHasChangesError,
)
from .manager import DEFAULT_SYMLINK_DIRS, Manager, Worktree
from .session import WorktreeSession, clear_session, load_session, save_session
from .slug import SLUG_MAX_LENGTH, flat_slug, validate_slug
from .sweep import EPHEMERAL_PATTERN, random_agent_name

__all__ = [
    "DEFAULT_SYMLINK_DIRS",
    "EPHEMERAL_PATTERN",
    "SLUG_MAX_LENGTH",
    "AutoCleanupReport",
    "ExitAction",
    "ExitOptions",
    "ExitReport",
    "Manager",
    "Worktree",
    "WorktreeHasChangesError",
    "WorktreeSession",
    "clear_session",
    "flat_slug",
    "load_session",
    "random_agent_name",
    "save_session",
    "validate_slug",
    "warn_stderr",
    "_has_worktree_changes",
    "_resolve_head_sha_from_fs",
    "_run_git",
]
