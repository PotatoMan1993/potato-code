"""ch16 端到端冒烟（checklist 场景 1/2/3/5/6 的 Windows 无头版）：真实 PotatoCodeApp 驱动。

沿用 test_ch15_e2e 的做法：Textual `run_test()` 无头跑真实 App，fake provider
脚本化响应，不发起真实网络请求。覆盖 isolation:worktree 子 Agent 隔离链路
（场景 1/2）、/worktree 手动管理与 explicit cwd 注入（场景 3/5）与 slug 防遍历
（场景 6）。
"""

from __future__ import annotations

import json
from pathlib import Path

from potatocode.agent.agent_tool import AgentTool
from potatocode.config import ProviderConfig
from potatocode.llm import StreamEvent, ToolCall
from potatocode.subagent import load_catalog
from potatocode.task import Manager, SendMessageTool, TaskGetTool, TaskListTool, TaskStopTool
from potatocode.tool import new_default_registry
from potatocode.tui.app import PotatoCodeApp
from potatocode.worktree import Manager as WorktreeManager
from test_ch15_e2e import _tool_results_text
from test_skills_e2e import ScriptedProvider, wait_until_idle

WT_WRITER_MD = """---
name: worktree-writer
description: 在 Worktree 内写文件的测试 Agent
permissionMode: dontAsk
maxTurns: 5
isolation: worktree
---

你是一个测试 Agent。当用户让你写文件时,直接用 write_file 工具写,不要询问。
"""


def _prepare_workspace(workspace: Path) -> WorktreeManager:
    """预置角色定义、bypass 权限与 git 仓库，返回 worktree 管理器。"""
    import subprocess

    workspace.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(workspace)], check=True, capture_output=True)
    for args in (
        ["config", "user.email", "test@example.com"],
        ["config", "user.name", "test"],
    ):
        subprocess.run(["git", "-C", str(workspace), *args], check=True, capture_output=True)
    (workspace / "README.md").write_text("hello ch16\n", encoding="utf-8")
    # 与真实仓库一致：运行时配置不入库，否则创建后设置 A 的复制会弄脏 worktree
    (workspace / ".gitignore").write_text(
        ".potatocode/config.yaml\n.potatocode/settings.local.yaml\n", encoding="utf-8"
    )
    subprocess.run(
        ["git", "-C", str(workspace), "add", "-A"], check=True, capture_output=True
    )
    subprocess.run(
        ["git", "-C", str(workspace), "commit", "-q", "-m", "init"],
        check=True,
        capture_output=True,
    )
    agents_dir = workspace / ".potatocode" / "agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    (agents_dir / "worktree-writer.md").write_text(WT_WRITER_MD, encoding="utf-8")
    (workspace / ".potatocode" / "settings.local.yaml").write_text(
        "default_mode: bypassPermissions\n", encoding="utf-8"
    )
    return WorktreeManager(str(workspace))


def make_ch16_app(workspace: Path, provider: ScriptedProvider) -> tuple:
    """按 cli.py 装配顺序构造无头测试 App（注入 ch16 worktree 管理器）。"""
    import potatocode.tui.app as app_module
    from potatocode.permission import new_engine

    app_module.new_provider = lambda cfg: provider  # 替换 provider 构造（不触网）
    worktree_mgr = _prepare_workspace(workspace)

    registry = new_default_registry()
    catalog = load_catalog(str(workspace))
    task_mgr = Manager()
    for tool in (
        TaskListTool(task_mgr),
        TaskGetTool(task_mgr),
        TaskStopTool(task_mgr),
        SendMessageTool(task_mgr),
    ):
        registry.register(tool)
    agent_tool = AgentTool(catalog, task_mgr, bg_enabled=True, worktree_mgr=worktree_mgr)
    registry.register(agent_tool)
    engine, _ = new_engine(str(workspace))
    app = PotatoCodeApp(
        [ProviderConfig(name="fake", protocol="anthropic", api_key="dummy", model="fake-model")],
        "test-0.0",
        registry,
        engine,
        runtime=None,
        workspace=str(workspace),
        task_mgr=task_mgr,
        subagent_catalog=catalog,
        worktree_mgr=worktree_mgr,
    )
    agent_tool.set_parent_getter(app.ensure_agent)
    agent_tool.set_parent_conv_getter(lambda: app.conv)
    return app, worktree_mgr


def _agent_call(input_payload: dict) -> StreamEvent:
    return StreamEvent(
        tool_calls=[ToolCall(id="x", name="Agent", input=json.dumps(input_payload))]
    )


def _tool_call(name: str, payload: dict) -> StreamEvent:
    return StreamEvent(tool_calls=[ToolCall(id="x", name=name, input=json.dumps(payload))])


def _text(text: str) -> list[StreamEvent]:
    return [StreamEvent(text=text), StreamEvent(done=True)]


async def test_e2e_worktree_subagent_isolates_writes(tmp_path: Path) -> None:
    """场景 1：worktree 子 Agent 写文件——主目录不变，副本已改，auto_cleanup 保留。"""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "scratch_ch16.txt").write_text("MAIN", encoding="utf-8")
    provider = ScriptedProvider(
        [
            [
                _agent_call(
                    {
                        "prompt": "把 scratch_ch16.txt 的内容覆盖为 SUBAGENT，只用 write_file 工具",
                        "description": "worktree 写文件",
                        "subagent_type": "worktree-writer",
                    }
                ),
                StreamEvent(done=True),
            ],
            [
                _tool_call("write_file", {"path": "scratch_ch16.txt", "content": "SUBAGENT"}),
                StreamEvent(done=True),
            ],
            _text("写完了"),
            _text("主对话收尾"),
        ]
    )
    app, worktree_mgr = make_ch16_app(workspace, provider)
    async with app.run_test():
        app.conv.add_user("用 worktree-writer 改文件")
        app._start_turn()
        await wait_until_idle(app, timeout_seconds=60)
        # 主目录未被改（AC16）
        assert (workspace / "scratch_ch16.txt").read_text(encoding="utf-8") == "MAIN"
        # worktree 副本已改
        kept_dirs = list((workspace / ".potatocode" / "worktrees").glob("agent-a*"))
        assert len(kept_dirs) == 1
        copy_text = (kept_dirs[0] / "scratch_ch16.txt").read_text(encoding="utf-8")
        assert copy_text == "SUBAGENT"
        # tool_result 末尾含保留报告（G9）
        results = _tool_results_text(app.conv)
        assert "[Worktree 保留" in results
        assert "worktree-agent-a" in results
        assert worktree_mgr.list()  # manual=False 但有变更 → kept


async def test_e2e_worktree_subagent_clean_auto_removed(tmp_path: Path) -> None:
    """场景 2：worktree 子 Agent 只读不写——auto_cleanup 直接清理，无保留报告。"""
    workspace = tmp_path / "ws"
    provider = ScriptedProvider(
        [
            [
                _agent_call(
                    {
                        "prompt": "用 read_file 读 README.md 并用 30 字总结",
                        "description": "只读任务",
                        "subagent_type": "worktree-writer",
                    }
                ),
                StreamEvent(done=True),
            ],
            [_tool_call("read_file", {"path": "README.md"}), StreamEvent(done=True)],
            _text("README 介绍了项目。"),
            _text("主对话收尾"),
        ]
    )
    app, worktree_mgr = make_ch16_app(workspace, provider)
    async with app.run_test():
        app.conv.add_user("只读一下")
        app._start_turn()
        await wait_until_idle(app, timeout_seconds=60)
        results = _tool_results_text(app.conv)
        assert "Worktree 保留" not in results  # 无变更 → 直接清理
        assert worktree_mgr.list() == []
        leftovers = list((workspace / ".potatocode" / "worktrees").glob("agent-a*"))
        assert leftovers == []


async def test_e2e_slash_worktree_manual_and_cwd(tmp_path: Path) -> None:
    """场景 3/5：/worktree create + list + enter 后 explicit cwd 生效，exit 后还原。"""
    workspace = tmp_path / "ws"
    provider = ScriptedProvider(
        [
            [_tool_call("read_file", {"path": "probe.txt"}), StreamEvent(done=True)],
            _text("读到 probe 内容"),
            [_tool_call("read_file", {"path": "probe.txt"}), StreamEvent(done=True)],
            _text("失败收尾"),
        ]
    )
    app, worktree_mgr = make_ch16_app(workspace, provider)
    async with app.run_test():
        # 场景 3：手动创建 + 列表
        await app.dispatch_slash("/worktree create cwd-test")
        wt_path = workspace / ".potatocode" / "worktrees" / "cwd-test"
        assert wt_path.is_dir()
        created = worktree_mgr.get("cwd-test")
        assert created is not None and created.manual is True
        # 场景 5：写入 probe 文件并进入
        (wt_path / "probe.txt").write_text("in-worktree-only", encoding="utf-8")
        await app.dispatch_slash("/worktree enter cwd-test")
        assert app.active_cwd == str(wt_path)
        assert worktree_mgr.current_session is not None
        # 主 Agent 相对路径读文件 → 命中 worktree 副本（AC：explicit cwd）
        app.conv.add_user("读 probe.txt")
        app._start_turn()
        await wait_until_idle(app, timeout_seconds=30)
        assert "in-worktree-only" in _tool_results_text(app.conv)
        # 退出后回到主目录 cwd，probe.txt 不存在 → 工具报错
        await app.dispatch_slash("/worktree exit")
        assert app.active_cwd == ""
        assert worktree_mgr.current_session is None
        app.conv.add_user("再读 probe.txt")
        app._start_turn()
        await wait_until_idle(app, timeout_seconds=30)
        assert "文件不存在" in _tool_results_text(app.conv)
        # 清理
        await app.dispatch_slash("/worktree remove cwd-test --discard")
        assert not wt_path.exists()
        assert worktree_mgr.list() == []


async def test_e2e_slash_worktree_slug_validation(tmp_path: Path) -> None:
    """场景 6：/worktree create ../etc 被拒绝，不产生任何目录。"""
    workspace = tmp_path / "ws"
    provider = ScriptedProvider([])
    app, worktree_mgr = make_ch16_app(workspace, provider)
    async with app.run_test():
        await app.dispatch_slash("/worktree create ../etc")  # dispatch 层捕获异常展示
        await app.dispatch_slash("/worktree create ..")
        # 没有任何 worktree 落地，也没有路径逃逸（AC：场景 6）
        assert worktree_mgr.list() == []
        assert not (workspace / ".potatocode" / "etc").exists()
        assert list((workspace / ".potatocode" / "worktrees").iterdir()) == []
