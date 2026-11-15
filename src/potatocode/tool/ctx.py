"""explicit cwd 协程上下文：工具的 cwd 注入通道（ch16 F16/G6）。

与 SUBAGENT_DEPTH 同范式：`contextvars.ContextVar` 承载当前协程的工作目录，
工具执行前经 `with_cwd(...)` 注入，工具内部用 `resolve_path` 解析相对路径。
进程级 cwd 保持不变——cwd 成为随协程传递的值，而非全局同步点（N4）。
"""

from __future__ import annotations

import contextvars
from contextlib import contextmanager
from pathlib import Path

# 当前协程的显式工作目录；None = 未注入，回落进程 cwd
_ctx_cwd: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "potatocode_tool_cwd", default=None
)


@contextmanager
def with_cwd(directory: str):
    """在上下文块内把 `directory` 设为工具解析相对路径的基准（F16）。

    directory 为空串时是 no-op（保持外层注入，避免意外清空）。
    """
    if not directory:
        yield
        return
    token = _ctx_cwd.set(directory)
    try:
        yield
    finally:
        _ctx_cwd.reset(token)


def cwd_from_ctx() -> str | None:
    """取回当前协程注入的 cwd；未注入返回 None（F16）。"""
    return _ctx_cwd.get()


def resolve_path(p: str) -> str:
    """把工具参数里的路径解析为绝对路径（F16）。

    绝对路径原样返回；相对路径以 ctx cwd（优先）或进程 cwd 为基准拼接；
    空串返回基准目录本身（bash 工具用 `resolve_path("")` 取 cwd）。
    """
    base = _ctx_cwd.get() or str(Path.cwd())
    if not p:
        return base
    path = Path(p)
    if path.is_absolute():
        return str(path)
    return str(Path(base) / path)


__all__ = ["cwd_from_ctx", "resolve_path", "with_cwd"]
