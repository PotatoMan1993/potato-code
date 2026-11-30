"""Worktree 管理器：生命周期状态与并发保护的中枢（ch16 F2/F4/F5/G1）。

Manager 只承载状态与查询；create / enter / exit / remove / auto_cleanup /
sweep_stale 的实现在 create.py / lifecycle.py / sweep.py，以「接收 manager
实例的模块级函数」形态存在，由 Manager 方法委托调用（避免实现模块反向导入
Manager / Worktree 造成循环导入）。
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .session import WorktreeSession, clear_session, load_session_or_clear

logger = logging.getLogger(__name__)

# 创建后设置 C 默认软链的大目录（G4-C）
DEFAULT_SYMLINK_DIRS = ["node_modules", ".venv", "vendor"]


@dataclass
class Worktree:
    """单个 worktree 的元信息（F2）。"""

    name: str  # 原始 slug（可能含 /）
    path: str  # 绝对路径
    branch: str  # worktree-<flat_slug>
    based_on: str  # 创建时的 base 引用（HEAD / SHA）
    head_commit: str  # 创建（或快速恢复）时的 commit SHA
    created: datetime
    manual: bool  # True=用户手动创建（/worktree create 路径），auto_cleanup 跳过


class Manager:
    """Worktree 生命周期管理器（G1）。

    所有状态变更（create / enter / exit / remove）受 `asyncio.Lock` 保护；
    Worktree 内部的 git 操作不持锁或短暂持锁，避免长锁阻塞事件循环（N3）。
    """

    def __init__(self, repo_root: str) -> None:
        self.repo_root = str(Path(repo_root).resolve())
        # 校验 repo_root 是 git 仓库根目录（F5）；失败抛 ValueError，由调用方降级
        probe = subprocess.run(
            ["git", "-C", self.repo_root, "rev-parse", "--show-toplevel"],
            capture_output=True,
        )
        if probe.returncode != 0:
            raise ValueError(f"不是 git 仓库根目录: {self.repo_root}")
        # 不走 text=True（Windows 下会按本地编码 GBK 解码导致乱码/异常），统一手动按 UTF-8 解码
        top = probe.stdout.decode("utf-8", errors="replace").strip()
        if Path(top).resolve() != Path(self.repo_root):
            raise ValueError(f"不是 git 仓库根目录（仓库根在 {top}）: {self.repo_root}")
        self.worktree_dir = Path(self.repo_root) / ".potatocode" / "worktrees"
        self.session_file = Path(self.repo_root) / ".potatocode" / "worktree_session.json"
        self.symlink_dirs = list(DEFAULT_SYMLINK_DIRS)
        self.lock = asyncio.Lock()
        self.active: dict[str, Worktree] = {}
        self.worktree_dir.mkdir(parents=True, exist_ok=True)
        self._current_session: WorktreeSession | None = None
        self._load_session_state()
        self._restore_active_from_fs()
        self._warn_missing_gitignore_entries()

    def _warn_missing_gitignore_entries(self) -> None:
        """.gitignore 缺少 worktree 条目时只警告、不代改（F35，尊重用户配置）。"""
        gitignore = Path(self.repo_root) / ".gitignore"
        try:
            text = gitignore.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        for entry in (".potatocode/worktrees/", ".potatocode/worktree_session.json"):
            if entry not in text:
                error_msg = (
                    f"worktree: .gitignore 缺少 {entry}，"
                    "worktree 副本可能被 git 追踪（建议手动追加）"
                )
                logger.warning(error_msg)
                print(error_msg, file=sys.stderr)

    # ────────────────────────── 会话 ──────────────────────────

    @property
    def current_session(self) -> WorktreeSession | None:
        """当前活跃的 worktree 会话（未进入时为 None）。"""
        return self._current_session

    def _load_session_state(self) -> None:
        """启动时读 session 文件并校验目录仍存在；失效即清空（F31/G11/N5）。"""
        session = load_session_or_clear(self.session_file)
        if session is not None and not Path(session.worktree_path).exists():
            print(
                f"worktree: session worktree gone, cleared: {session.worktree_path}",
                file=sys.stderr,
            )
            clear_session(self.session_file)
            session = None
        self._current_session = session

    # ────────────────────────── 快速恢复 ──────────────────────────

    def _restore_active_from_fs(self) -> None:
        """扫描 worktree_dir 还原 active 映射——只做文件系统读，不调 git（F5/G5）。

        进程重启后丢失原始 slug（含 / 的嵌套名无法从目录名还原），以压平后的
        目录名作为 name 记录；同名 create 会命中快速恢复路径。
        """
        if not self.worktree_dir.exists():
            return
        for child in sorted(self.worktree_dir.iterdir()):
            if not child.is_dir() or not (child / ".git").exists():
                continue
            self.active[child.name] = self._build_worktree(
                name=child.name,
                path=str(child),
                branch=f"worktree-{child.name}",
                based_on="",
                head_commit=_head_sha_or_empty(str(child)),
                created=datetime.fromtimestamp(child.stat().st_mtime),
                manual=False,
            )

    def _build_worktree(
        self,
        *,
        name: str,
        path: str,
        branch: str,
        based_on: str,
        head_commit: str,
        created: datetime,
        manual: bool,
    ) -> Worktree:
        """构造 Worktree 的统一入口（供 create.py 等实现模块复用，避免循环导入）。"""
        return Worktree(
            name=name,
            path=path,
            branch=branch,
            based_on=based_on,
            head_commit=head_commit,
            created=created,
            manual=manual,
        )

    # ────────────────────────── 查询 ──────────────────────────

    def list(self) -> list[Worktree]:
        """按 name 排序返回全部活跃 worktree（F25）。"""
        return [self.active[name] for name in sorted(self.active)]

    def get(self, name: str) -> Worktree | None:
        """按名查找 worktree；未命中返回 None。"""
        return self.active.get(name)


def _head_sha_or_empty(wt_path: str) -> str:
    """快速恢复路径的容错 SHA 读取：失败返回空串（不调 git，G5）。"""
    from .git import _resolve_head_sha_from_fs

    return _resolve_head_sha_from_fs(wt_path) or ""


# ────────────────────────── 生命周期方法委托 ──────────────────────────
# 实现在 create.py / lifecycle.py / sweep.py（模块级函数，接收 manager 实例）；
# 这些模块对 Manager 只有 TYPE_CHECKING 引用，顶层导入无循环。

from .create import create_worktree  # noqa: E402
from .lifecycle import (  # noqa: E402
    auto_cleanup_worktree,
    enter_worktree,
    exit_worktree,
    remove_worktree,
)
from .sweep import sweep_stale_worktrees  # noqa: E402

Manager.create = create_worktree  # type: ignore[method-assign]
Manager.enter = enter_worktree  # type: ignore[method-assign]
Manager.exit = exit_worktree  # type: ignore[method-assign]
Manager.remove = remove_worktree  # type: ignore[method-assign]
Manager.auto_cleanup = auto_cleanup_worktree  # type: ignore[method-assign]
Manager.sweep_stale = sweep_stale_worktrees  # type: ignore[method-assign]
