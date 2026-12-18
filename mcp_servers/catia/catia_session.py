"""CATIA 会话状态机与参数/路径校验：实现共享会话、自动补位与失活恢复。"""

from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from catia_com_adapter import CatiaAdapter, CatiaApplicationHandle
from catia_errors import CatiaPartFileError, CatiaSurfaceLookupError

logger = logging.getLogger("catia_mcp.session")


@dataclass
class StartResult:
    """启动工具的执行结果。"""

    created_new: bool
    visible: bool
    process_id: int | None


@dataclass
class OpenPartResult:
    """打开部件工具的执行结果。"""

    file_path: str
    reused: bool


@dataclass
class OffsetSurfaceResult:
    """偏置曲面工具的执行结果。"""

    output_path: str
    surface_name: str
    offset_distance: float


@dataclass
class CloseResult:
    """关闭工具的执行结果，closed=False 表示调用前本就未运行。"""

    closed: bool


def _paths_equal(first: Path, second: Path) -> bool:
    """判断两个路径是否指向同一位置（Windows 下忽略大小写）。"""
    return os.path.normcase(str(first)) == os.path.normcase(str(second))


def validate_part_file_path(file_path: str) -> Path:
    """校验输入 .CATpart 路径非空、存在且扩展名合法，返回绝对路径。"""
    if not isinstance(file_path, str) or not file_path.strip():
        raise CatiaPartFileError("文件路径不能为空")
    path = Path(file_path).expanduser().resolve()
    if path.suffix.lower() != ".catpart":
        raise CatiaPartFileError(f"输入文件必须是 .CATpart 格式：{file_path}")
    if not path.is_file():
        raise CatiaPartFileError(f"输入文件不存在或不是文件：{path}")
    return path


def validate_offset_distance(offset_distance: float) -> float:
    """校验偏置距离为非零有限数值（拒绝布尔值），返回 float。"""
    if isinstance(offset_distance, bool) or not isinstance(offset_distance, (int, float)):
        raise CatiaPartFileError("偏置距离必须是数值（单位 mm）")
    value = float(offset_distance)
    if not math.isfinite(value):
        raise CatiaPartFileError("偏置距离必须是有限数值")
    if value == 0:
        raise CatiaPartFileError("偏置距离不能为 0")
    return value


def validate_surface_name(surface_name: str) -> str:
    """校验源曲面名称非空，返回去除首尾空白后的名称。"""
    if not isinstance(surface_name, str) or not surface_name.strip():
        raise CatiaPartFileError("曲面名称不能为空")
    return surface_name.strip()


def resolve_output_part_path(input_path: Path, output_path: str | None) -> Path:
    """解析输出 .CATpart 路径：缺省同目录 _offset 命名，禁止与输入同路径。"""
    if output_path is None or (isinstance(output_path, str) and not output_path.strip()):
        resolved = input_path.with_name(f"{input_path.stem}_offset.CATpart")
    else:
        if not isinstance(output_path, str):
            raise CatiaPartFileError("输出路径必须是字符串")
        candidate = Path(output_path).expanduser().resolve()
        if candidate.suffix.lower() != ".catpart":
            raise CatiaPartFileError(f"输出文件必须是 .CATpart 格式：{output_path}")
        resolved = candidate
    if _paths_equal(resolved, input_path):
        raise CatiaPartFileError("输出路径不能与输入文件相同，以免覆盖输入文件")
    return resolved


class CatiaSessionManager:
    """维护单个 CATIA 实例与文档会话，跨工具调用共享状态。"""

    def __init__(self, adapter: CatiaAdapter) -> None:
        """保存 COM 适配器并初始化空闲会话状态。"""
        self._adapter = adapter
        self._application: CatiaApplicationHandle | None = None
        self._visible = True
        self._document: Any | None = None
        self._document_path: str | None = None

    def start_catia(self, visible: bool = True) -> StartResult:
        """启动 CATIA；已有存活实例则直接复用，不重复启动。"""
        if self._application is not None and self._adapter.is_application_alive(self._application):
            return StartResult(
                created_new=False,
                visible=self._visible,
                process_id=self._application.process_id,
            )
        handle = self._ensure_application(visible)
        return StartResult(created_new=True, visible=self._visible, process_id=handle.process_id)

    def open_part(self, file_path: str) -> OpenPartResult:
        """打开指定 .CATpart；未启动自动启动，已打开则复用。"""
        input_path = validate_part_file_path(file_path)
        _, reused = self._ensure_open_document(input_path)
        return OpenPartResult(file_path=str(input_path), reused=reused)

    def offset_surface(
        self,
        file_path: str,
        surface_name: str,
        offset_distance: float,
        output_path: str | None,
    ) -> OffsetSurfaceResult:
        """校验入参后偏置指定曲面并另存输出 .CATpart，输入文件保持不变。"""
        # 第1步：完成全部参数与输出路径校验，失败不触碰 CATIA 与磁盘
        input_path = validate_part_file_path(file_path)
        cleaned_surface_name = validate_surface_name(surface_name)
        distance = validate_offset_distance(offset_distance)
        resolved_output_path = resolve_output_part_path(input_path, output_path)

        # 第2步：自动补位启动 CATIA 并打开（或复用）输入部件
        document, _ = self._ensure_open_document(input_path)

        # 第3步：按名称查找源曲面，处理未找到与同名多结果
        surfaces = self._adapter.find_named_surfaces(document, cleaned_surface_name)
        if not surfaces:
            candidates = self._safe_collect_surface_names(document)
            message = f"未在 {input_path.name} 中找到名为 {cleaned_surface_name} 的曲面"
            if candidates:
                message += f"；可用曲面/特征名称：{', '.join(candidates)}"
            raise CatiaSurfaceLookupError(message, candidates=candidates)
        if len(surfaces) > 1:
            raise CatiaSurfaceLookupError(
                f"找到 {len(surfaces)} 个同名曲面 {cleaned_surface_name}，无法确定目标"
            )

        # 第4步：创建偏置曲面并另存输出文件，随后记录新的文档路径
        self._adapter.create_offset_surface(
            document, surfaces[0], cleaned_surface_name, distance
        )
        self._adapter.save_document_as(document, str(resolved_output_path))
        self._document_path = str(resolved_output_path)
        return OffsetSurfaceResult(
            output_path=str(resolved_output_path),
            surface_name=cleaned_surface_name,
            offset_distance=distance,
        )

    def close_catia(self) -> CloseResult:
        """关闭本会话启动的 CATIA 实例并清空状态；未运行时幂等返回。"""
        handle = self._application
        self._reset_session()
        if handle is None:
            return CloseResult(closed=False)
        self._adapter.quit_application(handle)
        return CloseResult(closed=True)

    def close_on_shutdown(self) -> None:
        """进程退出前尽力关闭 CATIA 实例，异常仅记录警告不抛出。"""
        try:
            self.close_catia()
        except Exception as exc:
            logger.warning(f"退出时关闭 CATIA 失败：{exc}")

    def _ensure_application(self, visible: bool = True) -> CatiaApplicationHandle:
        """返回存活实例；实例失效或不存在时重置会话并新建实例。"""
        if self._application is not None:
            if self._adapter.is_application_alive(self._application):
                return self._application
            logger.warning("检测到 CATIA 实例已失效，重置会话并重新启动")
            self._reset_session()
        handle = self._adapter.launch_new_application(visible)
        self._application = handle
        self._visible = bool(visible)
        return handle

    def _ensure_open_document(self, input_path: Path) -> tuple[Any, bool]:
        """确保输入部件已打开，返回 (文档对象, 是否复用已打开文档)。"""
        handle = self._ensure_application(visible=True)
        absolute_path = str(input_path)
        document = self._adapter.find_open_part_document(handle, absolute_path)
        reused = document is not None
        if document is None:
            document = self._adapter.open_part_document(handle, absolute_path)
        self._document = document
        self._document_path = absolute_path
        return document, reused

    def _safe_collect_surface_names(self, document: Any) -> list[str]:
        """尽力收集候选曲面名称，收集失败时降级为空列表。"""
        try:
            return self._adapter.collect_surface_names(document)
        except Exception as exc:
            logger.warning(f"收集候选曲面名称失败：{exc}")
            return []

    def _reset_session(self) -> None:
        """清空本地会话引用（不触发 COM 调用）。"""
        self._application = None
        self._document = None
        self._document_path = None


__all__ = [
    "CatiaSessionManager",
    "CloseResult",
    "OffsetSurfaceResult",
    "OpenPartResult",
    "StartResult",
    "resolve_output_part_path",
    "validate_offset_distance",
    "validate_part_file_path",
    "validate_surface_name",
]
