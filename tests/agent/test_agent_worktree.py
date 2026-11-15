"""_execute_with_worktree 单测（ch16 T11/F21-F22/G9/G12/AC15-AC16）。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from fakes import FakeProvider, FakeTool, make_agent, text_turn

from git_fixtures import init_repo
from potatocode.agent.agent_tool import AgentTool
from potatocode.agent.agent_worktree import _execute_with_worktree, build_worktree_notice
from potatocode.conversation import Conversation
from potatocode.subagent import load_catalog
from potatocode.task import Manager as TaskManager
from potatocode.tool import Registry
from potatocode.tool.ctx import cwd_from_ctx
from potatocode.worktree import Manager as WorktreeManager

WT_AGENT_MD = """---
name: wt-agent
description: 在 worktree 里干活的测试角色
maxTurns: 5
isolation: worktree
---

你是 worktree 测试角色。
"""


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


class FakeSubAgent:
    """最小子 Agent 桩：记录 task_text 与 ctx cwd，可选在 cwd 里写文件。"""

    def __init__(self, dirty: bool = False) -> None:
        self.dirty = dirty
        self.task_text = ""
        self.cwd_seen: str | None = None

    async def run_to_completion(
        self, conv: Conversation, task_text: str, events: asyncio.Queue
    ) -> str:
        self.task_text = task_text
        self.cwd_seen = cwd_from_ctx()
        if self.dirty and self.cwd_seen:
            Path(self.cwd_seen, "output.txt").write_text("subagent wrote this", encoding="utf-8")
        return "SUB DONE"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return init_repo(tmp_path / "repo")


def test_build_worktree_notice_contains_context() -> None:
    notice = build_worktree_notice("/parent/dir", "/wt/dir")
    assert "<worktree-context>" in notice
    assert "</worktree-context>" in notice
    assert "/parent/dir" in notice  # 父目录
    assert "/wt/dir" in notice  # 工作目录
    assert "read_file" in notice


async def test_execute_with_worktree_clean_auto_removed(repo: Path) -> None:
    """无变更子 Agent：跑完 auto_cleanup 直接删除 worktree（G9）。"""
    manager = WorktreeManager(str(repo))
    sub = FakeSubAgent(dirty=False)
    final_text = await _execute_with_worktree(
        manager, sub, Conversation(), "任务", asyncio.Queue()
    )
    assert final_text == "SUB DONE"
    assert "[Worktree 保留" not in final_text
    # worktree 已被清理：active 空、目录不残留
    assert manager.list() == []
    leftovers = list((repo / ".potatocode" / "worktrees").glob("agent-a*"))
    assert leftovers == []


async def test_execute_with_worktree_dirty_kept_and_reported(repo: Path) -> None:
    """有变更子 Agent：worktree 保留，保留信息追加到结果文本（G9/AC15）。"""
    manager = WorktreeManager(str(repo))
    sub = FakeSubAgent(dirty=True)
    final_text = await _execute_with_worktree(
        manager, sub, Conversation(), "任务", asyncio.Queue()
    )
    assert "[Worktree 保留" in final_text
    assert "worktree-agent-a" in final_text
    kept = manager.list()
    assert len(kept) == 1
    assert kept[0].name.startswith("agent-a")


async def test_execute_with_worktree_ctx_cwd_points_into_worktree(repo: Path) -> None:
    """子 Agent 执行期间 ctx cwd 指向 worktree（F18/AC13 集成断言）。"""
    manager = WorktreeManager(str(repo))
    sub = FakeSubAgent()
    await _execute_with_worktree(manager, sub, Conversation(), "任务", asyncio.Queue())
    assert sub.cwd_seen is not None
    assert str(repo / ".potatocode" / "worktrees") in sub.cwd_seen
    assert "agent-a" in sub.cwd_seen


async def test_execute_with_worktree_notice_prepended(repo: Path) -> None:
    manager = WorktreeManager(str(repo))
    sub = FakeSubAgent()
    await _execute_with_worktree(manager, sub, Conversation(), "原始任务", asyncio.Queue())
    assert sub.task_text.startswith("<worktree-context>")
    assert "原始任务" in sub.task_text


# ────────────────────────── AgentTool 集成（T12/AC15） ──────────────────────────


def _make_tool(
    repo: Path, worktree_mgr: object | None, provider: FakeProvider | None = None
) -> AgentTool:
    project_dir = repo / "agents"
    _write(project_dir / "wt-agent.md", WT_AGENT_MD)
    catalog = load_catalog(str(repo), user_dir=repo / "absent", project_dir=project_dir)
    tool = AgentTool(catalog, TaskManager(), bg_enabled=True, worktree_mgr=worktree_mgr)
    registry = Registry()
    registry.register(FakeTool("echo", read_only=True))
    parent = make_agent(provider or FakeProvider(), registry, root=str(repo))
    tool.set_parent(parent)
    return tool


def _args(**kwargs: object) -> str:
    return json.dumps(kwargs, ensure_ascii=False)


async def test_agent_tool_isolation_runs_in_worktree(repo: Path) -> None:
    """isolation:worktree 的 SubAgent 经 AgentTool 启动时自动创建并清理 worktree（AC15）。"""
    worktree_mgr = WorktreeManager(str(repo))
    provider = FakeProvider([text_turn("WT OK")])
    tool = _make_tool(repo, worktree_mgr, provider)
    result = await tool.execute(
        _args(prompt="改点东西", description="worktree 测试", subagent_type="wt-agent")
    )
    assert not result.is_error
    assert result.content == "WT OK"
    # 无变更：worktree 已自动清理
    assert worktree_mgr.list() == []


async def test_agent_tool_isolation_without_manager_is_error(repo: Path) -> None:
    """worktree_mgr 未配置时返回 is_error=True（T12）。"""
    tool = _make_tool(repo, None)
    result = await tool.execute(
        _args(prompt="任务", description="d", subagent_type="wt-agent")
    )
    assert result.is_error
    assert "worktree manager not configured" in result.content


async def test_agent_tool_isolation_forces_foreground(repo: Path) -> None:
    """isolation:worktree + run_in_background=True 也强制前台，返回最终文本（F23 最小实现）。"""
    provider = FakeProvider([text_turn("FG OK")])
    worktree_mgr = WorktreeManager(str(repo))
    tool = _make_tool(repo, worktree_mgr, provider)
    result = await tool.execute(
        _args(
            prompt="任务",
            description="d",
            subagent_type="wt-agent",
            run_in_background=True,
        )
    )
    assert not result.is_error
    assert "task_id" not in result.content  # 未走后台 launch
    assert result.content == "FG OK"
