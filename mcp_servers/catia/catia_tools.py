"""CATIA MCP 工具注册与 COM 单线程执行器。"""

from __future__ import annotations

import asyncio
import functools
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated, Any

from catia_com_adapter import CatiaAdapter, CatiaComAdapter
from catia_errors import CatiaConnectionError, CatiaError
from catia_session import CatiaSessionManager
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

logger = logging.getLogger("catia_mcp.tools")

SHUTDOWN_TIMEOUT_SECONDS = 30.0


def _init_com_thread() -> None:
    """COM 执行线程启动钩子：初始化 COM；无 pythoncom 时静默跳过。"""
    try:
        import pythoncom
    except ImportError:
        return
    pythoncom.CoInitialize()


def _uninitialize_com_thread() -> None:
    """COM 执行线程收尾：反初始化 COM；无 pythoncom 时静默跳过。"""
    try:
        import pythoncom
    except ImportError:
        return
    try:
        pythoncom.CoUninitialize()
    except Exception:
        logger.debug("反初始化 COM 失败", exc_info=True)


class CatiaToolRuntime:
    """持有 CATIA 会话管理器与单线程 COM 执行器，保证 COM 调用串行执行。"""

    def __init__(self, session_manager: CatiaSessionManager) -> None:
        """创建单线程执行器并绑定会话管理器。"""
        self._session_manager = session_manager
        self._executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="catia-com",
            initializer=_init_com_thread,
        )
        self._shutdown = False

    async def run(self, function: Callable[..., Any], /, *args: Any) -> Any:
        """在 COM 线程中串行执行会话操作并返回其结果。"""
        if self._shutdown:
            raise CatiaConnectionError("CATIA 工具运行时已关闭")
        loop = asyncio.get_running_loop()
        call = functools.partial(function, *args)
        return await loop.run_in_executor(self._executor, call)

    def shutdown(self) -> None:
        """尽力关闭 CATIA 实例并关闭 COM 执行器（幂等）。"""
        if self._shutdown:
            return
        self._shutdown = True
        try:
            future = self._executor.submit(self._cleanup_in_com_thread)
            future.result(timeout=SHUTDOWN_TIMEOUT_SECONDS)
        except Exception as exc:
            logger.warning(f"关闭 CATIA 运行时失败：{exc}")
        finally:
            self._executor.shutdown(wait=False, cancel_futures=True)

    def _cleanup_in_com_thread(self) -> None:
        """在 COM 线程内执行退出清理：尽力关闭 CATIA 后反初始化 COM。"""
        try:
            self._session_manager.close_on_shutdown()
        finally:
            _uninitialize_com_thread()


async def _run_tool_operation(
    runtime: CatiaToolRuntime, function: Callable[..., Any], *args: Any
) -> Any:
    """在 COM 线程执行一次操作，把领域异常与其他异常统一转为 ToolError。"""
    try:
        return await runtime.run(function, *args)
    except CatiaError as exc:
        raise ToolError(str(exc)) from exc
    except Exception as exc:
        logger.exception("CATIA 工具执行出现未预期异常")
        raise ToolError(f"CATIA 工具执行失败：{exc}") from exc


def create_catia_mcp_server(
    adapter: CatiaAdapter | None = None,
) -> tuple[MCPServer, CatiaToolRuntime]:
    """创建注册 4 个 CATIA 工具的 MCPServer 及运行时，可注入 Fake 适配器。"""
    # 第1步：构造会话管理器、运行时与 MCP server
    session_manager = CatiaSessionManager(adapter or CatiaComAdapter())
    runtime = CatiaToolRuntime(session_manager)
    server = MCPServer(
        name="catia",
        version="0.1.0",
        instructions="本地 CATIA 自动化：启动、打开 .CATpart、偏置曲面并另存、关闭。",
    )

    # 第2步：注册 start_catia 工具
    @server.tool(
        name="start_catia",
        description=(
            "启动本地 CATIA 软件实例（每次新建，不附加已有实例）；"
            "当前会话已启动则直接复用，不重复启动。"
        ),
    )
    async def start_catia(
        visible: Annotated[bool, Field(description="是否显示 CATIA 界面，默认 true")] = True,
    ) -> str:
        """启动本地 CATIA 实例并返回运行信息。"""
        result = await _run_tool_operation(runtime, session_manager.start_catia, visible)
        state = "可见" if result.visible else "隐藏"
        process_id = result.process_id if result.process_id is not None else "未知"
        if result.created_new:
            return f"CATIA 已启动（可见性：{state}，PID：{process_id}）"
        return f"CATIA 已在运行（可见性：{state}，PID：{process_id}），未重复启动"

    # 第3步：注册 open_part 工具
    @server.tool(
        name="open_part",
        description=(
            "在本地 CATIA 中打开 .CATpart 文件；未启动时自动启动 CATIA，"
            "文件已打开则直接复用。"
        ),
    )
    async def open_part(
        file_path: Annotated[str, Field(description="输入 .CATpart 文件的路径")],
    ) -> str:
        """在 CATIA 中打开 .CATpart 文件，返回绝对路径与是否复用。"""
        result = await _run_tool_operation(runtime, session_manager.open_part, file_path)
        suffix = "（复用已打开文档）" if result.reused else ""
        return f"已打开 .CATpart：{result.file_path}{suffix}"

    # 第4步：注册 offset_surface 工具
    @server.tool(
        name="offset_surface",
        description=(
            "对 .CATpart 中指定名称的曲面执行偏置，并另存输出 .CATpart"
            "（保留 A 面与新增 B 面，不修改输入文件）。"
        ),
    )
    async def offset_surface(
        file_path: Annotated[str, Field(description="包含源曲面的输入 .CATpart 文件路径")],
        offset_distance: Annotated[
            float,
            Field(
                description=(
                    "带符号偏置距离（单位 mm）：正数沿曲面默认法向，负数反向，不能为 0"
                )
            ),
        ],
        surface_name: Annotated[
            str, Field(description="源曲面在特征树中的名称，默认 A_Surface")
        ] = "A_Surface",
        output_path: Annotated[
            str | None,
            Field(
                description=(
                    "输出 .CATpart 路径；不传则默认输入同目录 <原名>_offset.CATpart，"
                    "已存在则覆盖"
                )
            ),
        ] = None,
    ) -> str:
        """偏置指定曲面并另存输出 .CATpart，返回输出路径与摘要。"""
        result = await _run_tool_operation(
            runtime,
            session_manager.offset_surface,
            file_path,
            surface_name,
            offset_distance,
            output_path,
        )
        return (
            f"偏置完成：源面 {result.surface_name}，"
            f"偏置距离 {result.offset_distance:+g} mm；"
            f"输出文件：{result.output_path}（已保留 A 面与新增 B 面）"
        )

    # 第5步：注册 close_catia 工具
    @server.tool(
        name="close_catia",
        description=(
            "关闭由本工具启动的本地 CATIA 实例（丢弃未保存修改）；"
            "CATIA 未运行时幂等返回。"
        ),
    )
    async def close_catia() -> str:
        """关闭本工具启动的 CATIA 实例并清空会话状态。"""
        result = await _run_tool_operation(runtime, session_manager.close_catia)
        if result.closed:
            return "CATIA 已关闭"
        return "CATIA 当前未运行，无需关闭"

    # 第6步：返回 server 与运行时供入口或测试调用
    return server, runtime


__all__ = ["CatiaToolRuntime", "create_catia_mcp_server"]
