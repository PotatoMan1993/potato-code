"""CATIA MCP 工具 schema、返回文本与错误转换单元测试。"""

from __future__ import annotations

import pytest
from catia_tools import create_catia_mcp_server
from mcp.server.mcpserver.exceptions import ToolError


def _result_text(result) -> str:
    """把 CallToolResult 中的文本块拼接为字符串。"""
    return "\n".join(getattr(block, "text", "") for block in result.content)


def _is_error(result) -> bool:
    """兼容 mcp 2.x snake_case 与旧版 camelCase 的错误标志读取。"""
    return getattr(result, "is_error", getattr(result, "isError", False)) is True


@pytest.fixture
def catia_server(fake_adapter):
    """构建注入 Fake 适配器的 MCPServer，并在用例结束后关闭运行时。"""
    server, runtime = create_catia_mcp_server(fake_adapter)
    try:
        yield server, fake_adapter
    finally:
        runtime.shutdown()


@pytest.mark.asyncio
async def test_tools_schema_descriptions_and_no_readonly_annotation(catia_server):
    """tools/list 返回 4 个工具，schema 含默认值、单位与方向说明且无只读注解。"""
    server, _ = catia_server

    tools = await server.list_tools()
    by_name = {tool.name: tool for tool in tools}

    assert set(by_name) == {"start_catia", "open_part", "offset_surface", "close_catia"}
    assert "新建" in by_name["start_catia"].description
    assert "打开" in by_name["open_part"].description
    assert "偏置" in by_name["offset_surface"].description
    assert "关闭" in by_name["close_catia"].description

    offset_schema = by_name["offset_surface"].input_schema
    properties = offset_schema["properties"]
    assert set(offset_schema["required"]) == {"file_path", "offset_distance"}
    assert properties["surface_name"]["default"] == "A_Surface"
    assert "mm" in properties["offset_distance"]["description"]
    assert "正数" in properties["offset_distance"]["description"]
    assert "负数" in properties["offset_distance"]["description"]
    assert "默认" in properties["output_path"]["description"]

    for tool in tools:
        annotations = getattr(tool, "annotations", None)
        assert annotations is None or getattr(annotations, "read_only_hint", None) is not True


@pytest.mark.asyncio
async def test_start_open_offset_close_return_chinese_summaries(
    catia_server, catpart_file
):
    """4 个工具成功调用时返回包含关键信息的中文文本。"""
    server, fake_adapter = catia_server
    fake_adapter.named_surfaces["A_Surface"] = [object()]

    started = await server.call_tool("start_catia", {})
    started_text = _result_text(started)
    assert _is_error(started) is False
    assert "CATIA 已启动" in started_text
    assert "可见性：可见" in started_text
    assert "PID：1000" in started_text
    assert "已在运行" in _result_text(await server.call_tool("start_catia", {"visible": False}))

    opened = await server.call_tool("open_part", {"file_path": str(catpart_file)})
    assert "已打开 .CATpart" in _result_text(opened)
    reopened = await server.call_tool("open_part", {"file_path": str(catpart_file)})
    assert "复用已打开文档" in _result_text(reopened)

    offset = await server.call_tool(
        "offset_surface",
        {"file_path": str(catpart_file), "offset_distance": 5},
    )
    offset_text = _result_text(offset)
    assert _is_error(offset) is False
    assert "偏置完成" in offset_text
    assert "源面 A_Surface" in offset_text
    assert "+5 mm" in offset_text
    expected_output = catpart_file.with_name("part1_offset.CATpart").resolve()
    assert str(expected_output) in offset_text

    closed = await server.call_tool("close_catia", {})
    assert "CATIA 已关闭" in _result_text(closed)
    closed_again = await server.call_tool("close_catia", {})
    assert "未运行" in _result_text(closed_again)


@pytest.mark.asyncio
async def test_domain_error_becomes_tool_error(catia_server, tmp_path):
    """领域异常转为 ToolError 并保留中文错误信息。"""
    server, _ = catia_server

    with pytest.raises(ToolError, match="输入文件不存在") as exc_info:
        await server.call_tool("open_part", {"file_path": str(tmp_path / "missing.CATpart")})

    assert "输入文件不存在" in str(exc_info.value)


@pytest.mark.asyncio
async def test_unexpected_error_becomes_readable_tool_error(catia_server, catpart_file):
    """非领域异常被兜底捕获并转为带中文前缀的 ToolError。"""
    server, fake_adapter = catia_server
    fake_adapter.find_surfaces_error = RuntimeError("boom")

    with pytest.raises(ToolError, match="CATIA 工具执行失败：boom"):
        await server.call_tool(
            "offset_surface",
            {"file_path": str(catpart_file), "offset_distance": 5},
        )


@pytest.mark.asyncio
async def test_zero_offset_distance_rejected_by_tool(catia_server, catpart_file):
    """距离为 0 时工具层返回 ToolError 中文参数错误。"""
    server, fake_adapter = catia_server

    with pytest.raises(ToolError, match="不能为 0"):
        await server.call_tool(
            "offset_surface",
            {"file_path": str(catpart_file), "offset_distance": 0},
        )

    assert fake_adapter.calls == []
