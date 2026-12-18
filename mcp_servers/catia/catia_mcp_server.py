"""CATIA 本地 MCP server 的 stdio 入口。"""

from __future__ import annotations

import logging
import sys

from catia_tools import create_catia_mcp_server


def _configure_stderr_logging() -> None:
    """将 catia_mcp 日志统一输出到 stderr，避免污染 stdio 协议 stdout。"""
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger = logging.getLogger("catia_mcp")
    logger.handlers.clear()
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


def main() -> None:
    """创建 CATIA MCP server 并以 stdio 运行，退出时尽力清理 CATIA 实例。"""
    _configure_stderr_logging()
    server, runtime = create_catia_mcp_server()
    try:
        server.run(transport="stdio")
    finally:
        runtime.shutdown()


if __name__ == "__main__":
    main()
