"""CATIA MCP 工具的领域异常定义。"""

from __future__ import annotations


class CatiaError(Exception):
    """CATIA MCP 工具的领域异常基类，消息面向模型与用户。"""


class CatiaUnavailableError(CatiaError):
    """CATIA 未安装或 COM 自动化组件不可用时抛出。"""


class CatiaConnectionError(CatiaError):
    """启动 CATIA、连接 COM 实例或调用 CATIA 接口失败时抛出。"""


class CatiaPartFileError(CatiaError):
    """输入文件、输出路径或工具参数不合法时抛出。"""


class CatiaSurfaceLookupError(CatiaError):
    """指定曲面未找到或存在多个同名曲面时抛出，可携带候选名称。"""

    def __init__(self, message: str, candidates: list[str] | None = None) -> None:
        """保存面向用户的错误消息与可用曲面/特征候选名称列表。"""
        super().__init__(message)
        self.candidates = list(candidates or [])


class CatiaOffsetError(CatiaError):
    """CATIA 创建偏置曲面失败时抛出。"""


class CatiaOutputError(CatiaError):
    """将结果另存为输出 .CATpart 文件失败时抛出。"""
