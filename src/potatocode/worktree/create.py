"""Worktree 创建：git worktree add、快速恢复与创建后环境初始化（ch16 F6-F10/G3-G5）。

创建后设置（复制本地配置 / git hooks / 软链大目录 / .worktreeinclude）均为
best-effort：任何子步骤失败只 stderr 警告，不中断创建（G4/N2）。
"""

from __future__ import annotations

import logging
import shutil
import sys
from datetime import datetime
from fnmatch import fnmatch
from pathlib import Path
from typing import TYPE_CHECKING

from .git import _resolve_head_sha_from_fs, _run_git, warn_stderr
from .slug import flat_slug, validate_slug

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from .manager import Manager

# 创建后设置 A：需要复制进 worktree 的本地配置文件（G4-A）
LOCAL_CONFIG_FILES = [".potatocode/config.yaml", ".potatocode/settings.local.yaml"]

# 创建后设置 D：被忽略但运行需要的文件清单（G4-D）
WORKTREE_INCLUDE_FILE = ".worktreeinclude"


async def create_worktree(
    manager: Manager, name: str, base_ref: str, manual: bool
) -> Worktree:  # noqa: F821 - Worktree 仅类型引用
    """创建一个 worktree 并完成环境初始化（F6）。

    目录已存在时走快速恢复路径：纯文件系统读还原元信息，不调任何 git
    子进程，毫秒级返回（G5/AC4）。
    """

    validate_slug(name)
    async with manager.lock:
        if name in manager.active:
            raise ValueError(f"worktree 已存在，拒绝重复创建: {name}")
        flat = flat_slug(name)
        wt_path = Path(manager.worktree_dir) / flat
        branch = f"worktree-{flat}"

        # 快速恢复路径：目录已存在，只读文件系统还原（G5，不调 git）
        if wt_path.exists():
            head_sha = _resolve_head_sha_from_fs(str(wt_path)) or ""
            worktree = manager._build_worktree(
                name=name,
                path=str(wt_path),
                branch=branch,
                based_on=base_ref,
                head_commit=head_sha,
                created=datetime.fromtimestamp(wt_path.stat().st_mtime),
                manual=manual,
            )
            manager.active[name] = worktree
            return worktree

        # 常规路径：git worktree add -B（-B 重置残留孤儿分支，不让 create 失败）
        try:
            await _run_git(
                manager.repo_root, "worktree", "add", "-B", branch, str(wt_path), base_ref
            )
        except Exception:
            # 失败时清理可能残留的半成品目录（F6-5）
            shutil.rmtree(wt_path, ignore_errors=True)
            raise

        # 创建后环境初始化：best-effort，失败只警告（G4/N2）
        await _perform_post_creation_setup(manager.repo_root, wt_path, manager.symlink_dirs)

        head_commit = await _run_git(str(wt_path), "rev-parse", "HEAD")
        worktree = manager._build_worktree(
            name=name,
            path=str(wt_path),
            branch=branch,
            based_on=base_ref,
            head_commit=head_commit,
            created=datetime.now(),
            manual=manual,
        )
        manager.active[name] = worktree
        return worktree


async def _perform_post_creation_setup(
    repo_root: str, wt_path: Path, symlink_dirs: list[str]
) -> None:
    """四类创建后设置，每个子步骤独立 try/except，失败仅 stderr 警告（F7-F10/N2）。"""
    steps: list[tuple[str, str, object]] = [
        ("copy_local_configs", "A", _copy_local_configs_step(repo_root, wt_path)),
        ("setup_git_hooks", "B", setup_git_hooks(repo_root, wt_path)),
        ("symlink_large_dirs", "C", _symlink_large_dirs_step(repo_root, wt_path, symlink_dirs)),
        ("copy_included_ignored", "D", copy_included_ignored(repo_root, wt_path)),
    ]
    for step_name, step_label, step_coro in steps:
        try:
            await step_coro
        except Exception as exc:  # best-effort：单个步骤失败不拖垮创建（N2）
            msg = f"worktree: setup {step_name} ({step_label}): {exc}"
            print(msg, file=sys.stderr)
            logger.warning(msg)


async def _copy_local_configs_step(repo_root: str, wt_path: Path) -> None:
    copy_local_configs(repo_root, wt_path)


async def _symlink_large_dirs_step(
    repo_root: str, wt_path: Path, symlink_dirs: list[str]
) -> None:
    symlink_large_dirs(repo_root, wt_path, symlink_dirs)


# ────────────────────────── 设置 A：复制本地配置（F7） ──────────────────────────


def copy_local_configs(repo_root: str, wt_path: Path) -> None:
    """把主仓库的本地配置复制到 worktree 同位置；目标已存在或源不存在时跳过。"""
    for rel_path in LOCAL_CONFIG_FILES:
        source = Path(repo_root) / rel_path
        target = wt_path / rel_path
        if not source.is_file() or target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)


# ────────────────────────── 设置 B：git hooks（F8） ──────────────────────────


async def setup_git_hooks(repo_root: str, wt_path: Path) -> None:
    """检测主仓库 hooks 配置（.husky/ 优先，回退 core.hooksPath），写入 worktree。

    `core.hooksPath` 不随 worktree 自动继承，需显式配置到绝对路径。
    """
    husky_dir = Path(repo_root) / ".husky"
    hooks_path = ""
    if husky_dir.is_dir():
        hooks_path = str(husky_dir)
    else:
        try:
            configured = await _run_git(repo_root, "config", "--get", "core.hooksPath")
        except RuntimeError:
            configured = ""  # 未配置（exit 1）属正常情形，静默跳过
        if configured.strip():
            candidate = Path(configured.strip())
            hooks_path = str(candidate if candidate.is_absolute() else Path(repo_root) / candidate)
    if not hooks_path:
        return
    await _run_git(str(wt_path), "config", "core.hooksPath", hooks_path)


# ────────────────────────── 设置 C：软链大目录（F9） ──────────────────────────


def symlink_large_dirs(repo_root: str, wt_path: Path, symlink_dirs: list[str]) -> None:
    """把主仓库的大目录软链进 worktree；Windows 等不支持场景只警告跳过。"""
    for dir_name in symlink_dirs:
        source = Path(repo_root) / dir_name
        target = wt_path / dir_name
        if not source.is_dir() or target.exists():
            continue
        try:
            target.symlink_to(source, target_is_directory=True)
        except OSError as os_error:
            warn_stderr(f"symlink {dir_name} 失败（平台不支持时属预期）: {os_error}")


# ────────────────────────── 设置 D：.worktreeinclude（F10） ──────────────────────────


async def copy_included_ignored(repo_root: str, wt_path: Path) -> None:
    """按项目根 `.worktreeinclude` 复制被 git 忽略但运行需要的文件到 worktree。

    每行一个 glob 模式（如 `*.env`）；主仓库被忽略文件清单来自
    `git ls-files --others --ignored --exclude-standard --directory`。
    """
    include_file = Path(repo_root) / WORKTREE_INCLUDE_FILE
    if not include_file.is_file():
        return  # 大多数项目没有该文件，静默跳过（plan 技术决策）
    patterns = [
        line.strip()
        for line in include_file.read_text(encoding="utf-8", errors="replace").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not patterns:
        return
    ignored_listing = await _run_git(
        repo_root,
        "ls-files",
        "--others",
        "--ignored",
        "--exclude-standard",
        "--directory",
    )
    for rel_path in ignored_listing.splitlines():
        rel = rel_path.strip().rstrip("/")  # --directory 输出带 / 后缀的目录项
        if not rel or rel.endswith("/"):
            continue
        if not any(fnmatch(rel, pattern) for pattern in patterns):
            continue
        source = Path(repo_root) / rel
        if not source.is_file():
            continue
        target = wt_path / rel
        if target.exists():
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
