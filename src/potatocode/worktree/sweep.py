"""后台过期 worktree 清理（ch16 F33/G10）。

只识别 SubAgent 临时命名模式 `agent-a[0-9a-f]{7}` 的目录，叠加时间过滤与
fail-closed 变更检查（有未提交修改 / 未推送 commit 一律保留）。
"""

from __future__ import annotations

import re
import secrets
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from .git import _run_git
from .lifecycle import ExitOptions

if TYPE_CHECKING:
    from .manager import Manager

# SubAgent 临时 worktree 的命名模式（G10，第一层过滤）
EPHEMERAL_PATTERN = re.compile(r"^agent-a[0-9a-f]{7}$")

# 启动时后台清理的默认保留窗口由调用方传入（cli 用 24h）


def random_agent_name() -> str:
    """生成 SubAgent 临时 worktree 名：`agent-a` + 7 位随机 hex（F21/G10）。

    `secrets.token_hex(4)` 产生 8 个 hex 字符，取前 7 位与 EPHEMERAL_PATTERN 一致。
    """
    return "agent-a" + secrets.token_hex(4)[:7]


async def sweep_stale_worktrees(manager: Manager, cutoff: datetime) -> list[str]:
    """清理过期的临时 worktree，返回被删除的名字列表（F33/AC19）。

    三层过滤：① 名字匹配临时模式；② mtime 早于 cutoff 且不是当前 session；
    ③ fail-closed 变更检查（有未提交修改 / 未推送 commit 的保留）。
    """
    removed: list[str] = []
    if not Path(manager.worktree_dir).exists():
        return removed
    for entry in sorted(Path(manager.worktree_dir).iterdir()):
        if not entry.is_dir():
            continue
        # 第一层：只识别 SubAgent 临时命名模式，手动创建的绝不碰（G10）
        if not EPHEMERAL_PATTERN.fullmatch(entry.name):
            continue
        # 第二层：时间过滤 + 当前 session 保护
        try:
            mtime = datetime.fromtimestamp(entry.stat().st_mtime)
        except OSError:
            continue
        if mtime > cutoff:
            continue
        session = manager.current_session
        if session is not None and (
            Path(session.worktree_path) == entry or session.worktree_name == entry.name
        ):
            continue
        # 第三层：fail-closed 变更检查（git 命令出错也保留）
        try:
            status = await _run_git(str(entry), "status", "--porcelain")
            if status.strip():
                continue  # 有未提交修改：保留
            unpushed = await _run_git(
                str(entry), "rev-list", "--max-count=1", "HEAD", "--not", "--remotes"
            )
            if unpushed.strip():
                continue  # 有未推送 commit：保留
        except RuntimeError:
            continue  # git 本身失败：宁可保留（fail-closed）
        try:
            await manager.remove(entry.name, ExitOptions(discard_changes=True))
        except (ValueError, RuntimeError):
            continue
        removed.append(entry.name)
    return removed
