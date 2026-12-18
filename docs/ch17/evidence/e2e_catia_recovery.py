"""CATIA MCP 真机恢复与边界错误验证：外部终止后重建、错误面名/参数。"""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import re
import signal
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[3]
SERVER_SCRIPT = ROOT / "mcp_servers" / "catia" / "catia_mcp_server.py"
INPUT_PART = ROOT / "docs" / "part1.CATPart"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def process_exists(process_id: int) -> bool:
    """通过 Win32 OpenProcess 判断 PID 是否仍在运行。"""
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, process_id)
    if not handle:
        return False
    kernel32.CloseHandle(handle)
    return True


def parse_pid(text: str) -> int:
    """从工具返回文本中提取 PID。"""
    match = re.search(r"PID：(\d+)", text)
    assert match is not None, text
    return int(match.group(1))


def result_text(result) -> str:
    """拼接 CallToolResult 文本块。"""
    return "\n".join(getattr(block, "text", "") for block in result.content)


def is_error(result) -> bool:
    """读取错误标志。"""
    return getattr(result, "is_error", getattr(result, "isError", False)) is True


async def wait_process_exit(process_id: int, timeout: float = 15.0) -> bool:
    """轮询等待进程退出。"""
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if not process_exists(process_id):
            return True
        await asyncio.sleep(0.2)
    return not process_exists(process_id)


async def main() -> int:
    """执行外部终止恢复与边界错误场景并输出证据。"""
    evidence: dict[str, object] = {}
    params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_SCRIPT)],
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()

            started = await session.call_tool("start_catia", {"visible": True})
            assert not is_error(started)
            first_pid = parse_pid(result_text(started))
            assert process_exists(first_pid)
            evidence["first_pid"] = first_pid

            os.kill(first_pid, signal.SIGTERM)
            assert await wait_process_exit(first_pid), "模拟外部终止失败"

            opened = await session.call_tool("open_part", {"file_path": str(INPUT_PART)})
            print("open after crash:", result_text(opened), flush=True)
            assert not is_error(opened)
            assert "已打开 .CATpart" in result_text(opened)

            running = await session.call_tool("start_catia", {})
            rebuilt_pid = parse_pid(result_text(running))
            print("rebuilt:", result_text(running), flush=True)
            assert "已在运行" in result_text(running)
            assert rebuilt_pid != first_pid and process_exists(rebuilt_pid)
            evidence["rebuilt_pid"] = rebuilt_pid

            bad_surface = await session.call_tool(
                "offset_surface",
                {
                    "file_path": str(INPUT_PART),
                    "surface_name": "Not_Exist_Surface",
                    "offset_distance": 5,
                },
            )
            bad_surface_text = result_text(bad_surface)
            print("missing surface:", bad_surface_text, flush=True)
            assert is_error(bad_surface) and "A_Surface" in bad_surface_text
            evidence["missing_surface_error"] = bad_surface_text

            zero_distance = await session.call_tool(
                "offset_surface",
                {
                    "file_path": str(INPUT_PART),
                    "surface_name": "A_Surface",
                    "offset_distance": 0,
                },
            )
            print("zero distance:", result_text(zero_distance), flush=True)
            assert is_error(zero_distance) and "不能为 0" in result_text(zero_distance)
            evidence["zero_distance_error"] = result_text(zero_distance)

            wrong_ext = await session.call_tool(
                "offset_surface",
                {
                    "file_path": str(ROOT / "README.md"),
                    "surface_name": "A_Surface",
                    "offset_distance": 5,
                },
            )
            print("wrong ext:", result_text(wrong_ext), flush=True)
            assert is_error(wrong_ext) and ".CATpart" in result_text(wrong_ext)
            evidence["wrong_extension_error"] = result_text(wrong_ext)

            closed = await session.call_tool("close_catia", {})
            assert not is_error(closed) and "已关闭" in result_text(closed)
            assert await wait_process_exit(rebuilt_pid), "重建实例未退出"
            evidence["rebuilt_pid_exited"] = True

    print(json.dumps(evidence, ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
