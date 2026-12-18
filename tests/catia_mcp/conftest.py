"""CATIA MCP 测试夹具：Fake COM 适配器与样例部件文件。"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from catia_com_adapter import CatiaApplicationHandle


def _normalize(path: str) -> str:
    """规范化路径用于 Fake 文档表查找。"""
    return os.path.normcase(os.path.abspath(str(path)))


class FakeCatiaAdapter:
    """可配置的假 COM 适配器：记录调用顺序并模拟 CATIA 行为。"""

    def __init__(self) -> None:
        """初始化调用记录、文档表、句柄存活状态与可注入错误。"""
        self.calls: list[str] = []
        self.launched_visibility: list[bool] = []
        self.open_calls: list[str] = []
        self.saved_paths: list[str] = []
        self.offset_calls: list[tuple[str, float]] = []
        self.quit_calls = 0
        self.named_surfaces: dict[str, list[Any]] = {}
        self.available_names: list[str] = ["A_Surface"]
        self.connection_alive = True
        self.launch_error: Exception | None = None
        self.quit_error: Exception | None = None
        self.find_surfaces_error: Exception | None = None
        self._next_pid = 1000
        self._documents: dict[str, Any] = {}
        self._live_handles: set[int] = set()

    def launch_new_application(self, visible: bool) -> CatiaApplicationHandle:
        """模拟新建 CATIA 实例并返回带自增 PID 的句柄。"""
        self.calls.append("launch_new_application")
        self.launched_visibility.append(bool(visible))
        if self.launch_error is not None:
            raise self.launch_error
        self.connection_alive = True
        handle = CatiaApplicationHandle(
            application=SimpleNamespace(name="fake-catia", documents=self._documents),
            process_id=self._next_pid,
        )
        self._next_pid += 1
        self._live_handles.add(id(handle))
        return handle

    def is_application_alive(self, handle: CatiaApplicationHandle) -> bool:
        """依据连接标志与句柄登记表返回存活状态。"""
        return self.connection_alive and id(handle) in self._live_handles

    def simulate_crash(self) -> None:
        """模拟 CATIA 进程意外退出：连接失效并清空已打开文档。"""
        self.connection_alive = False
        self._live_handles.clear()
        self._documents.clear()

    def find_open_part_document(
        self, handle: CatiaApplicationHandle, absolute_path: str
    ) -> Any | None:
        """按规范化路径在已打开文档表中查找。"""
        self.calls.append("find_open_part_document")
        return self._documents.get(_normalize(absolute_path))

    def open_part_document(self, handle: CatiaApplicationHandle, absolute_path: str) -> Any:
        """模拟打开 CATpart 文档并登记到已打开文档表。"""
        self.calls.append("open_part_document")
        self.open_calls.append(absolute_path)
        document = SimpleNamespace(path=absolute_path, full_name=absolute_path)
        self._documents[_normalize(absolute_path)] = document
        return document

    def find_named_surfaces(self, document: Any, surface_name: str) -> list[Any]:
        """按名称返回配置好的假曲面列表，可注入异常。"""
        self.calls.append("find_named_surfaces")
        if self.find_surfaces_error is not None:
            raise self.find_surfaces_error
        return list(self.named_surfaces.get(surface_name, []))

    def collect_surface_names(self, document: Any) -> list[str]:
        """返回配置好的候选特征名称列表。"""
        self.calls.append("collect_surface_names")
        return list(self.available_names)

    def create_offset_surface(
        self,
        document: Any,
        source_surface: Any,
        surface_name: str,
        offset_distance: float,
    ) -> Any:
        """记录偏置调用并返回假偏置对象。"""
        self.calls.append("create_offset_surface")
        self.offset_calls.append((surface_name, offset_distance))
        return SimpleNamespace(name=f"{surface_name}_Offset")

    def save_document_as(self, document: Any, output_path: str) -> None:
        """记录另存路径，并模拟 CATIA SaveAs 后文档路径切换到输出文件。"""
        self.calls.append("save_document_as")
        self.saved_paths.append(output_path)
        old_path = getattr(document, "path", None)
        if old_path is not None:
            self._documents.pop(_normalize(old_path), None)
        document.path = output_path
        self._documents[_normalize(output_path)] = document

    def quit_application(self, handle: CatiaApplicationHandle) -> None:
        """记录退出调用，按配置抛错，并移除句柄存活标记。"""
        self.calls.append("quit_application")
        self.quit_calls += 1
        if self.quit_error is not None:
            raise self.quit_error
        self._live_handles.discard(id(handle))
        self._documents.clear()


@pytest.fixture
def fake_adapter() -> FakeCatiaAdapter:
    """提供一个全新的 FakeCatiaAdapter 实例。"""
    return FakeCatiaAdapter()


@pytest.fixture
def catpart_file(tmp_path: Path) -> Path:
    """创建一个样例 .CATPart 输入文件并返回路径。"""
    path = tmp_path / "part1.CATPart"
    path.write_bytes(b"fake-catpart-content")
    return path
