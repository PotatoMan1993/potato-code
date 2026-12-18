"""CATIA MCP 真机端到端验证脚本：启动→打开→正负偏置→覆盖→关闭→自动补位。"""

from __future__ import annotations

import asyncio
import ctypes
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[3]
SERVER_SCRIPT = ROOT / "mcp_servers" / "catia" / "catia_mcp_server.py"
INPUT_PART = ROOT / "docs" / "part1.CATPart"
TOOL_NAMES = ["close_catia", "offset_surface", "open_part", "start_catia"]

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def sha256_file(path: Path) -> str:
    """计算文件内容的 SHA-256，用于确认输入 CATpart 未被修改。"""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def process_exists(process_id: int) -> bool:
    """通过 Win32 OpenProcess 判断指定 PID 是否仍在运行。"""
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(0x1000, False, process_id)
    if not handle:
        return False
    kernel32.CloseHandle(handle)
    return True


def parse_pid(text: str) -> int | None:
    """从工具返回文本中提取 PID 字段。"""
    match = re.search(r"PID：(\d+)", text)
    return int(match.group(1)) if match else None


def result_text(result) -> str:
    """把 CallToolResult 的文本块拼接成字符串。"""
    return "\n".join(getattr(block, "text", "") for block in result.content)


def is_error(result) -> bool:
    """读取 CallToolResult 的错误标志（兼容不同字段命名）。"""
    return getattr(result, "is_error", getattr(result, "isError", False)) is True


async def call_tool(session: ClientSession, name: str, arguments: dict | None = None) -> str:
    """调用 MCP 工具、打印结果并在 isError 时抛出异常。"""
    payload = arguments or {}
    print(f"[call] {name} {json.dumps(payload, ensure_ascii=False)}", flush=True)
    result = await session.call_tool(name, payload)
    text = result_text(result)
    print(f"[result] is_error={is_error(result)} text={text}", flush=True)
    if is_error(result):
        raise RuntimeError(f"{name} 调用失败：{text}")
    return text


async def wait_process_exit(process_id: int, timeout: float = 20.0) -> bool:
    """轮询等待进程退出，超时返回 False。"""
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if not process_exists(process_id):
            return True
        await asyncio.sleep(0.2)
    return not process_exists(process_id)


async def main() -> int:
    """执行完整真机端到端场景并输出证据 JSON。"""
    evidence: dict[str, object] = {"steps": []}
    input_hash_before = sha256_file(INPUT_PART)
    default_output = INPUT_PART.with_name("part1_offset.CATpart")
    if default_output.exists():
        default_output.unlink()

    params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER_SCRIPT)],
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )
    with tempfile.TemporaryDirectory(prefix="catia_mcp_e2e_") as temp_dir:
        temp_path = Path(temp_dir)
        try:
            async with stdio_client(params) as (read_stream, write_stream):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()
                    listed = await session.list_tools()
                    names = sorted(tool.name for tool in listed.tools)
                    print(f"[tools] {names}", flush=True)
                    assert names == TOOL_NAMES, names
                    evidence["tools"] = names

                    started = await call_tool(session, "start_catia", {"visible": True})
                    pid = parse_pid(started)
                    assert pid is not None and process_exists(pid)
                    evidence["pid"] = pid

                    opened = await call_tool(session, "open_part", {"file_path": str(INPUT_PART)})
                    assert str(INPUT_PART) in opened

                    offset_positive = await call_tool(
                        session,
                        "offset_surface",
                        {
                            "file_path": str(INPUT_PART),
                            "surface_name": "A_Surface",
                            "offset_distance": 5,
                        },
                    )
                    assert default_output.is_file() and default_output.stat().st_size > 0
                    output_bytes = default_output.read_bytes()
                    assert b"A_Surface" in output_bytes
                    evidence["positive_output"] = {
                        "path": str(default_output),
                        "size": default_output.stat().st_size,
                        "has_source_surface": True,
                        "has_offset_feature": b"A_Surface_Offset" in output_bytes,
                        "message": offset_positive,
                    }

                    # 再次写入同一默认输出路径，验证已存在目标被覆盖
                    await call_tool(
                        session,
                        "offset_surface",
                        {
                            "file_path": str(INPUT_PART),
                            "surface_name": "A_Surface",
                            "offset_distance": 5,
                        },
                    )
                    assert default_output.is_file()
                    evidence["overwrite_checked"] = True

                    negative_output = temp_path / "nested" / "part1_offset_neg.CATpart"
                    offset_negative = await call_tool(
                        session,
                        "offset_surface",
                        {
                            "file_path": str(INPUT_PART),
                            "surface_name": "A_Surface",
                            "offset_distance": -5,
                            "output_path": str(negative_output),
                        },
                    )
                    assert negative_output.is_file() and negative_output.stat().st_size > 0
                    evidence["negative_output"] = {
                        "path": str(negative_output),
                        "size": negative_output.stat().st_size,
                        "message": offset_negative,
                    }

                    closed = await call_tool(session, "close_catia")
                    assert "已关闭" in closed
                    assert await wait_process_exit(pid), f"PID {pid} 未退出"
                    evidence["closed_pid"] = pid

                    # 自动补位路径：不调用 start/open，直接偏置
                    auto_output = temp_path / "auto" / "part1_auto.CATpart"
                    offset_auto = await call_tool(
                        session,
                        "offset_surface",
                        {
                            "file_path": str(INPUT_PART),
                            "surface_name": "A_Surface",
                            "offset_distance": 3,
                            "output_path": str(auto_output),
                        },
                    )
                    assert auto_output.is_file() and auto_output.stat().st_size > 0
                    running_after_auto = await call_tool(session, "start_catia", {})
                    assert "已在运行" in running_after_auto
                    auto_pid = parse_pid(running_after_auto)
                    assert auto_pid is not None and process_exists(auto_pid)
                    await call_tool(session, "close_catia")
                    assert await wait_process_exit(auto_pid), f"自动补位 PID {auto_pid} 未退出"
                    evidence["auto_fill"] = {
                        "output_path": str(auto_output),
                        "size": auto_output.stat().st_size,
                        "message": offset_auto,
                        "pid": auto_pid,
                    }

            input_hash_after = sha256_file(INPUT_PART)
            assert input_hash_before == input_hash_after, "输入文件被修改"
            evidence["input_hash_before"] = input_hash_before
            evidence["input_hash_after"] = input_hash_after
            evidence["input_unchanged"] = True
            print(json.dumps(evidence, ensure_ascii=False, indent=2), flush=True)
            return 0
        finally:
            if default_output.exists():
                default_output.unlink()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
