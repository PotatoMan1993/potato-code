"""CATIA MCP server 的 stdio 协议集成测试（不启动真实 CATIA）。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER_SCRIPT = (
    Path(__file__).resolve().parents[2] / "mcp_servers" / "catia" / "catia_mcp_server.py"
)


def _result_text(result) -> str:
    """把 CallToolResult 中的文本块拼接为字符串。"""
    return "\n".join(getattr(block, "text", "") for block in result.content)


def _is_error(result) -> bool:
    """兼容 mcp 2.x 与旧版错误标志字段名。"""
    return getattr(result, "is_error", getattr(result, "isError", False)) is True


@pytest.mark.asyncio
async def test_stdio_server_lists_tools_and_survives_errors(tmp_path: Path):
    """真实 stdio 子进程完成握手、列出 4 个工具，错误后仍可继续响应。"""
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_SCRIPT)],
        env=dict(os.environ),
    )

    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()

            listed = await session.list_tools()
            assert {tool.name for tool in listed.tools} == {
                "start_catia",
                "open_part",
                "offset_surface",
                "close_catia",
            }

            close_result = await session.call_tool("close_catia", {})
            assert _is_error(close_result) is False
            assert "未运行" in _result_text(close_result)

            error_result = await session.call_tool(
                "open_part", {"file_path": str(tmp_path / "missing.CATpart")}
            )
            assert _is_error(error_result) is True
            assert "输入文件不存在" in _result_text(error_result)

            alive_result = await session.call_tool("close_catia", {})
            assert _is_error(alive_result) is False
            assert "未运行" in _result_text(alive_result)
