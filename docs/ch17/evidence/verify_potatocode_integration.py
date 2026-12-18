"""PotatoCode MCP 客户端接入 CATIA server 的验证脚本。"""

from __future__ import annotations

import asyncio
import json
import sys

from potatocode.mcp import Config, load_config, new_manager

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


async def main() -> int:
    """通过 PotatoCode Manager 连接配置中的 catia server 并验证工具与调用。"""
    loaded = load_config(".")
    catia_server = loaded.servers["catia"]
    assert catia_server.timeout == 300.0
    manager = await new_manager(Config(servers={"catia": catia_server}), "verify")
    try:
        tools = manager.tools()
        tool_names = sorted(tool.name() for tool in tools)
        print("tools:", tool_names, flush=True)
        assert tool_names == [
            "mcp__catia__close_catia",
            "mcp__catia__offset_surface",
            "mcp__catia__open_part",
            "mcp__catia__start_catia",
        ]
        assert all(tool.timeout == 300.0 for tool in tools)
        assert all(tool.read_only() is False for tool in tools)

        close_tool = next(tool for tool in tools if tool.name() == "mcp__catia__close_catia")
        close_result = await close_tool.execute("{}")
        print("close_catia:", close_result, flush=True)
        assert close_result.is_error is False
        assert "未运行" in close_result.content

        open_tool = next(tool for tool in tools if tool.name() == "mcp__catia__open_part")
        error_result = await open_tool.execute(
            json.dumps({"file_path": "E:/potato-code/docs/not-exists.CATpart"})
        )
        print("open_part missing:", error_result, flush=True)
        assert error_result.is_error is True
        assert "输入文件不存在" in error_result.content

        print(
            json.dumps(
                {
                    "tools": tool_names,
                    "timeout": catia_server.timeout,
                    "read_only": False,
                    "close_result": close_result.content,
                    "error_result": error_result.content,
                },
                ensure_ascii=False,
                indent=2,
            ),
            flush=True,
        )
        return 0
    finally:
        await manager.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
