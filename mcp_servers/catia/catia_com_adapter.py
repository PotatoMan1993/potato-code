"""CATIA COM 自动化适配层：封装 win32com 对本地 CATIA 的调用。"""

from __future__ import annotations

import logging
import os
import re
import subprocess
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, NoReturn, Protocol

from catia_errors import (
    CatiaConnectionError,
    CatiaError,
    CatiaOffsetError,
    CatiaOutputError,
    CatiaUnavailableError,
)

logger = logging.getLogger("catia_mcp.com_adapter")

# AddNewOffset 的 iOrientation=True 表示反向；正距离使用默认方向 False
POSITIVE_OFFSET_ORIENTATION = False
OFFSET_GEOMETRICAL_SET_NAME = "CATIA_MCP_Offset"
OFFSET_PRECISION = 0.0


@dataclass
class CatiaApplicationHandle:
    """持有 CATIA COM Application 对象与其进程号（进程号尽力获取，可为空）。"""

    application: Any
    process_id: int | None = None


class CatiaAdapter(Protocol):
    """CATIA COM 适配协议，测试中可用 Fake 实现替换真实 COM 调用。"""

    def launch_new_application(self, visible: bool) -> CatiaApplicationHandle:
        """新建独立 CATIA 实例并设置界面可见性，返回应用句柄。"""
        ...

    def is_application_alive(self, handle: CatiaApplicationHandle) -> bool:
        """检测应用句柄对应 CATIA 实例是否仍然可用。"""
        ...

    def find_open_part_document(
        self, handle: CatiaApplicationHandle, absolute_path: str
    ) -> Any | None:
        """在实例已打开文档中按绝对路径查找目标部件文档，未找到返回 None。"""
        ...

    def open_part_document(self, handle: CatiaApplicationHandle, absolute_path: str) -> Any:
        """在实例中打开指定 .CATpart 文档并返回文档对象。"""
        ...

    def find_named_surfaces(self, document: Any, surface_name: str) -> list[Any]:
        """在部件几何图形集中按名称精确查找曲面对象列表。"""
        ...

    def collect_surface_names(self, document: Any) -> list[str]:
        """收集部件几何图形集中的全部特征名称，用于错误提示候选。"""
        ...

    def create_offset_surface(
        self,
        document: Any,
        source_surface: Any,
        surface_name: str,
        offset_distance: float,
    ) -> Any:
        """基于源曲面创建带方向偏置特征并更新部件，返回偏置对象。"""
        ...

    def save_document_as(self, document: Any, output_path: str) -> None:
        """将文档另存为输出路径（已存在则覆盖），不修改输入文件。"""
        ...

    def quit_application(self, handle: CatiaApplicationHandle) -> None:
        """不保存未保存修改地关闭文档并退出 CATIA 实例。"""
        ...


def _normalize_path(path: str) -> str:
    """规范化 Windows 路径用于比较（大小写不敏感、绝对路径）。"""
    return os.path.normcase(os.path.abspath(path))


def _raise_com_error(action: str, exc: Exception, error_cls: type[CatiaError]) -> NoReturn:
    """将非领域异常包装为指定领域异常抛出，领域异常原样抛出。"""
    if isinstance(exc, CatiaError):
        raise exc
    raise error_cls(f"{action}失败：{exc}") from exc


def _import_win32_modules() -> Any:
    """延迟导入 win32com.client，缺失时抛 CATIA 不可用异常。"""
    try:
        import win32com.client
    except ImportError as exc:
        raise CatiaUnavailableError(f"未检测到 pywin32，无法调用 CATIA COM：{exc}") from exc
    return win32com.client


def _list_cnext_process_ids() -> set[int]:
    """通过 tasklist 枚举当前 CNEXT.exe 进程号集合，失败时返回空集合。"""
    try:
        completed = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except Exception:
        return set()
    return {
        int(match.group(1))
        for match in re.finditer(rb'"CNEXT\.exe","(\d+)"', completed.stdout, re.IGNORECASE)
    }


def _iter_hybrid_bodies(container: Any) -> Iterator[Any]:
    """递归产出容器（部件或几何图形集）下的所有几何图形集对象。"""
    hybrid_bodies = getattr(container, "HybridBodies", None)
    if hybrid_bodies is None:
        return
    for index in range(1, int(hybrid_bodies.Count) + 1):
        body = hybrid_bodies.Item(index)
        yield body
        yield from _iter_hybrid_bodies(body)


def _iter_part_bodies(part: Any) -> Iterator[Any]:
    """遍历 Part.Bodies 返回全部 Body 对象（含主实体/曲面体）。"""
    bodies = getattr(part, "Bodies", None)
    if bodies is None:
        return
    for index in range(1, int(bodies.Count) + 1):
        yield bodies.Item(index)


def _iter_container_hybrid_shapes(container: Any) -> Iterator[tuple[str, Any]]:
    """遍历 Body 或几何图形集直接包含的 HybridShapes，产出 (名称, 特征对象)。"""
    shapes = getattr(container, "HybridShapes", None)
    if shapes is None:
        return
    for index in range(1, int(shapes.Count) + 1):
        shape = shapes.Item(index)
        name = str(getattr(shape, "Name", ""))
        if name:
            yield name, shape


def _iter_all_hybrid_shapes(part: Any) -> Iterator[tuple[str, Any]]:
    """遍历部件内 Body 与全部几何图形集中的 HybridShapes。"""
    for body in _iter_part_bodies(part):
        yield from _iter_container_hybrid_shapes(body)
    for hybrid_body in _iter_hybrid_bodies(part):
        yield from _iter_container_hybrid_shapes(hybrid_body)


class CatiaComAdapter:
    """基于 win32com 动态绑定的 CATIA COM 适配实现。"""

    def launch_new_application(self, visible: bool) -> CatiaApplicationHandle:
        """通过 DispatchEx 新建独立 CATIA 实例，设置可见性与禁弹窗选项。"""
        try:
            win32com_client = _import_win32_modules()
            before_pids = _list_cnext_process_ids()
            application = win32com_client.DispatchEx("CATIA.Application")
            application.Visible = bool(visible)
            application.DisplayFileAlerts = False
            new_pids = _list_cnext_process_ids() - before_pids
            process_id = min(new_pids) if new_pids else None
            return CatiaApplicationHandle(application=application, process_id=process_id)
        except Exception as exc:
            _raise_com_error("启动 CATIA", exc, CatiaConnectionError)

    def is_application_alive(self, handle: CatiaApplicationHandle) -> bool:
        """尝试读取文档集数量，能读取即视为存活，异常视为已失效。"""
        try:
            _ = handle.application.Documents.Count
            return True
        except Exception:
            return False

    def find_open_part_document(
        self, handle: CatiaApplicationHandle, absolute_path: str
    ) -> Any | None:
        """遍历实例已打开文档，按规范化 FullName 匹配目标路径。"""
        try:
            target = _normalize_path(absolute_path)
            documents = handle.application.Documents
            for index in range(1, int(documents.Count) + 1):
                document = documents.Item(index)
                full_name = str(getattr(document, "FullName", ""))
                if full_name and _normalize_path(full_name) == target:
                    return document
            return None
        except Exception as exc:
            _raise_com_error("查找已打开文档", exc, CatiaConnectionError)

    def open_part_document(self, handle: CatiaApplicationHandle, absolute_path: str) -> Any:
        """打开指定 .CATpart 文档并确认其具备 Part 接口。"""
        try:
            document = handle.application.Documents.Open(os.path.normpath(absolute_path))
            _ = document.Part
            return document
        except Exception as exc:
            _raise_com_error("打开 CATpart 文件", exc, CatiaConnectionError)

    def find_named_surfaces(self, document: Any, surface_name: str) -> list[Any]:
        """按名称查找曲面特征；命中 Body 名称时解析为其包含的曲面特征。"""
        try:
            part = document.Part
            matches = [
                shape
                for name, shape in _iter_all_hybrid_shapes(part)
                if name == surface_name
            ]
            for body in _iter_part_bodies(part):
                if str(getattr(body, "Name", "")) == surface_name:
                    matches.extend(
                        shape for _, shape in _iter_container_hybrid_shapes(body)
                    )
            return matches
        except Exception as exc:
            _raise_com_error("查找曲面", exc, CatiaConnectionError)

    def collect_surface_names(self, document: Any) -> list[str]:
        """收集并排序 Body 名与曲面特征名，供未找到曲面时提示候选。"""
        try:
            part = document.Part
            names = {name for name, _ in _iter_all_hybrid_shapes(part)}
            names.update(
                str(body.Name)
                for body in _iter_part_bodies(part)
                if str(getattr(body, "Name", ""))
            )
            return sorted(names)
        except Exception as exc:
            _raise_com_error("收集曲面名称", exc, CatiaConnectionError)

    def create_offset_surface(
        self,
        document: Any,
        source_surface: Any,
        surface_name: str,
        offset_distance: float,
    ) -> Any:
        """用 AddNewOffset 创建偏置曲面，追加到几何图形集并更新部件。"""
        try:
            part = document.Part
            reference = part.CreateReferenceFromObject(source_surface)
            orientation = (
                POSITIVE_OFFSET_ORIENTATION
                if offset_distance > 0
                else not POSITIVE_OFFSET_ORIENTATION
            )
            offset_shape = part.HybridShapeFactory.AddNewOffset(
                reference, abs(float(offset_distance)), orientation, OFFSET_PRECISION
            )
            try:
                offset_shape.Name = f"{surface_name}_Offset"
            except Exception:
                logger.debug("设置偏置特征名称失败，保留 CATIA 默认名称")
            target_set = self._find_or_create_offset_set(part)
            target_set.AppendHybridShape(offset_shape)
            part.Update()
            return offset_shape
        except Exception as exc:
            _raise_com_error("创建偏置曲面", exc, CatiaOffsetError)

    def save_document_as(self, document: Any, output_path: str) -> None:
        """创建父目录并覆盖另存文档：关闭占用目标的旧文档，避免 SaveAs 冲突。"""
        try:
            target = os.path.abspath(output_path)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            current_full_name = str(getattr(document, "FullName", ""))
            if current_full_name and _normalize_path(current_full_name) == _normalize_path(target):
                document.Save()
                return
            self._close_other_document_with_path(document, _normalize_path(target))
            if os.path.exists(target):
                os.remove(target)
            document.SaveAs(target)
        except Exception as exc:
            _raise_com_error("保存输出 CATpart", exc, CatiaOutputError)

    def _close_other_document_with_path(self, document: Any, target_normalized: str) -> None:
        """关闭同一 CATIA 实例中占用输出路径的其他文档，释放覆盖保存目标。"""
        application = getattr(document, "Application", None)
        if application is None:
            return
        documents = application.Documents
        for index in range(int(documents.Count), 0, -1):
            other = documents.Item(index)
            full_name = str(getattr(other, "FullName", ""))
            if full_name and _normalize_path(full_name) == target_normalized:
                try:
                    other.Saved = True
                except Exception:
                    logger.debug("设置待关闭文档 Saved 标志失败")
                other.Close()

    def quit_application(self, handle: CatiaApplicationHandle) -> None:
        """禁弹窗并将打开文档标记已保存后关闭，最后退出 CATIA 实例。"""
        try:
            application = handle.application
            try:
                application.DisplayFileAlerts = False
            except Exception:
                logger.debug("关闭前设置 DisplayFileAlerts 失败")
            documents = application.Documents
            for index in range(int(documents.Count), 0, -1):
                document = documents.Item(index)
                try:
                    document.Saved = True
                except Exception:
                    logger.debug("设置文档 Saved 标志失败，继续关闭文档")
                try:
                    document.Close()
                except Exception as exc:
                    logger.warning(f"关闭 CATIA 文档失败：{exc}")
            application.Quit()
            handle.application = None
        except Exception as exc:
            _raise_com_error("关闭 CATIA", exc, CatiaConnectionError)

    def _find_or_create_offset_set(self, part: Any) -> Any:
        """查找或新建用于存放偏置结果的几何图形集。"""
        for body in _iter_hybrid_bodies(part):
            try:
                if str(body.Name) == OFFSET_GEOMETRICAL_SET_NAME:
                    return body
            except Exception:
                continue
        new_set = part.HybridBodies.Add()
        try:
            new_set.Name = OFFSET_GEOMETRICAL_SET_NAME
        except Exception:
            logger.debug("设置偏置结果几何图形集名称失败")
        return new_set


__all__ = [
    "CatiaAdapter",
    "CatiaApplicationHandle",
    "CatiaComAdapter",
    "OFFSET_GEOMETRICAL_SET_NAME",
    "POSITIVE_OFFSET_ORIENTATION",
]
