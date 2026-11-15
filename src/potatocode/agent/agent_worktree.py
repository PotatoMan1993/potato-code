"""isolation:worktree 子 Agent 的执行分支（ch16 F21/F22/G12）。

SubAgent 定义声明 `isolation: worktree` 时，Agent 工具在本模块的分支里自动
完成：创建临时 worktree → 注入 worktree notice → ctx cwd 包裹执行 →
auto_cleanup（无变更删除，有变更保留并回报告知主 Agent）。
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING

from ..tool.ctx import with_cwd
from ..worktree import random_agent_name

if TYPE_CHECKING:
    from ..conversation import Conversation
    from ..worktree import Manager


def build_worktree_notice(parent_cwd: str, wt_path: str) -> str:
    """构造拼在任务文本前的 worktree 上下文提示（F22）。

    告知子 Agent 它处于隔离副本中：父目录的绝对路径需要翻译成本地路径，
    编辑前必须重新 read_file 避免使用过时内容。
    """
    return (
        "<worktree-context>\n"
        "你当前在一个独立的 Git Worktree 副本中工作，与父 Agent 隔离。\n"
        f"- 父目录: {parent_cwd}\n"
        f"- 你的工作目录: {wt_path}\n"
        "- 父 Agent 提到的绝对路径基于父目录，你需要翻译成本地路径（替换前缀）再读写\n"
        "- 编辑文件前，必须先在本地 Worktree 重新 read_file 一次，避免使用过时内容\n"
        "</worktree-context>"
    )


async def _execute_with_worktree(
    manager: Manager,
    sub_agent: object,
    sub_conv: Conversation,
    prompt: str,
    events: asyncio.Queue,
) -> str:
    """在临时 worktree 里跑完一个子 Agent 并自动清理（F21）。

    返回子 Agent 的最终文本；worktree 因有变更被保留时，把保留路径与分支名
    追加到结果文本，供主 Agent review（G9）。
    """
    name = random_agent_name()
    worktree = await manager.create(name, "HEAD", manual=False)
    parent_cwd = str(Path.cwd())
    notice = build_worktree_notice(parent_cwd, worktree.path)
    task_text = f"{notice}\n\n{prompt}"
    try:
        # ctx cwd 注入：子 Agent 的工具调用相对路径全部以 worktree 为基准（F18/G6）
        with with_cwd(worktree.path):
            final_text = await sub_agent.run_to_completion(sub_conv, task_text, events)  # type: ignore[attr-defined]
    finally:
        # 无论成功失败都清理：无变更删除，有变更保留（G9）
        report = await manager.auto_cleanup(name)
    if report.kept:
        final_text += f"\n[Worktree 保留: {report.path}，分支 {report.branch}]"
    return final_text


__all__ = ["build_worktree_notice"]
