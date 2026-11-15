"""WorktreeAccessor 协议的 TUI 侧实现：适配 worktree.Manager（ch16 T14/F28）。

command 包不导入 worktree 包（plan 技术决策），由 TUI 侧做双向适配：
handler 经 WorktreeAccessor 操作 Manager；enter 成功后经 set_active_cwd 回调
把 worktree 路径写回 App.active_cwd，主 Agent 下一轮 Run 据此注入 ctx cwd。
"""

from __future__ import annotations

from collections.abc import Callable

from ..command.ui import WorktreeSummary
from ..worktree import ExitAction, ExitOptions, Manager


class WorktreeAdapter:
    """把 worktree.Manager 适配成 command.WorktreeAccessor 协议。"""

    def __init__(self, manager: Manager, set_active_cwd: Callable[[str], None]) -> None:
        self._manager = manager
        self._set_active_cwd = set_active_cwd

    async def create(self, name: str) -> tuple[str, str]:
        """手动创建 worktree（manual=True，不走 auto_cleanup，G13）。"""
        worktree = await self._manager.create(name, "HEAD", manual=True)
        return worktree.path, worktree.branch

    def list(self) -> list[WorktreeSummary]:
        """列出全部 worktree，标记当前 session 所在项与手动创建项（F25）。"""
        session = self._manager.current_session
        return [
            WorktreeSummary(
                name=worktree.name,
                path=worktree.path,
                branch=worktree.branch,
                active=session is not None and session.worktree_path == worktree.path,
                manual=worktree.manual,
            )
            for worktree in self._manager.list()
        ]

    async def enter(self, name: str) -> str:
        """进入 worktree 并把路径写回 App.active_cwd（F28/G6）。"""
        session = await self._manager.enter(name)
        self._set_active_cwd(session.worktree_path)
        return session.worktree_path

    async def exit(self, action: str, discard: bool) -> bool:
        """退出当前 session；keep 时同时把 active_cwd 还原为主目录（G8）。"""
        session = self._manager.current_session
        if session is None:
            raise ValueError("当前没有活跃的 worktree 会话")
        exit_action = ExitAction.REMOVE if action == "remove" else ExitAction.KEEP
        report = await self._manager.exit(
            session.worktree_name, exit_action, ExitOptions(discard_changes=discard)
        )
        self._set_active_cwd("")  # 空 = 回到进程 cwd（F28）
        return report.removed

    async def remove(self, name: str, discard: bool) -> None:
        """删除指定 worktree（变更保护由 Manager 负责，G8）。"""
        await self._manager.remove(name, ExitOptions(discard_changes=discard))


__all__ = ["WorktreeAdapter"]
