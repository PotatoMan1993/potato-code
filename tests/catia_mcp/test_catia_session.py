"""CATIA 会话状态机与参数/路径校验单元测试。"""

from __future__ import annotations

import math
from pathlib import Path

import pytest
from catia_errors import (
    CatiaConnectionError,
    CatiaPartFileError,
    CatiaSurfaceLookupError,
)
from catia_session import (
    CatiaSessionManager,
    resolve_output_part_path,
    validate_offset_distance,
    validate_part_file_path,
    validate_surface_name,
)


def test_validate_part_file_path_accepts_catpart_case_insensitive(tmp_path: Path):
    """存在且扩展名为 .CATpart（忽略大小写）的文件通过校验并返回绝对路径。"""
    upper = tmp_path / "part1.CATPart"
    lower = tmp_path / "part2.catpart"
    upper.write_bytes(b"x")
    lower.write_bytes(b"x")

    assert validate_part_file_path(str(upper)) == upper.resolve()
    assert validate_part_file_path(str(lower)) == lower.resolve()


@pytest.mark.parametrize("file_path", ["", "   "])
def test_validate_part_file_path_rejects_blank(file_path: str):
    """空路径或纯空白路径返回参数错误。"""
    with pytest.raises(CatiaPartFileError, match="不能为空"):
        validate_part_file_path(file_path)


def test_validate_part_file_path_rejects_wrong_suffix_and_missing(tmp_path: Path):
    """扩展名非法或不存在的文件返回明确错误。"""
    wrong = tmp_path / "model.stp"
    wrong.write_bytes(b"x")
    with pytest.raises(CatiaPartFileError, match=".CATpart"):
        validate_part_file_path(str(wrong))
    with pytest.raises(CatiaPartFileError, match="不存在"):
        validate_part_file_path(str(tmp_path / "missing.CATPart"))


@pytest.mark.parametrize("value", [0, 0.0, False, True, math.inf, math.nan, "5", None])
def test_validate_offset_distance_rejects_invalid_values(value):
    """距离为 0、布尔、非有限值、非数值时均返回参数错误。"""
    with pytest.raises(CatiaPartFileError):
        validate_offset_distance(value)


def test_validate_offset_distance_accepts_signed_numbers():
    """正负有限数值通过校验并规范化为 float。"""
    assert validate_offset_distance(5) == 5.0
    assert validate_offset_distance(-2.5) == -2.5


def test_validate_surface_name_strips_and_rejects_blank():
    """曲面名称去除首尾空白，空白名称返回参数错误。"""
    assert validate_surface_name("  A_Surface  ") == "A_Surface"
    with pytest.raises(CatiaPartFileError, match="曲面名称"):
        validate_surface_name("   ")


def test_resolve_output_part_path_defaults_to_offset_suffix(tmp_path: Path):
    """未传输出路径时默认生成在输入同目录的 <原名>_offset.CATpart。"""
    input_path = tmp_path / "part1.CATPart"

    result = resolve_output_part_path(input_path, None)

    assert result == tmp_path / "part1_offset.CATpart"


def test_resolve_output_part_path_validates_explicit_path(tmp_path: Path):
    """显式输出路径扩展名必须为 .CATpart，且不能与输入文件相同。"""
    input_path = tmp_path / "part1.CATPart"
    output = tmp_path / "out" / "result.catpart"

    assert resolve_output_part_path(input_path, str(output)) == output.resolve()
    with pytest.raises(CatiaPartFileError, match=".CATpart"):
        resolve_output_part_path(input_path, str(tmp_path / "result.stp"))
    with pytest.raises(CatiaPartFileError, match="不能与输入文件相同"):
        resolve_output_part_path(input_path, str(input_path))


def test_start_catia_creates_once_and_reuses_alive_instance(fake_adapter):
    """首次启动新建实例，实例存活时重复调用不重复启动且保留原可见性。"""
    manager = CatiaSessionManager(fake_adapter)

    first = manager.start_catia(visible=True)
    second = manager.start_catia(visible=False)

    assert first.created_new is True
    assert first.visible is True
    assert first.process_id == 1000
    assert second.created_new is False
    assert second.visible is True
    assert second.process_id == 1000
    assert fake_adapter.launched_visibility == [True]


def test_open_part_auto_starts_and_reuses_open_document(fake_adapter, catpart_file):
    """open_part 未启动时自动启动 CATIA，重复打开同一文件复用已开文档。"""
    manager = CatiaSessionManager(fake_adapter)

    first = manager.open_part(str(catpart_file))
    second = manager.open_part(str(catpart_file))

    assert first.file_path == str(catpart_file.resolve())
    assert first.reused is False
    assert second.reused is True
    assert fake_adapter.launched_visibility == [True]
    assert len(fake_adapter.open_calls) == 1


def test_offset_surface_runs_full_flow_with_default_output(
    fake_adapter, catpart_file
):
    """偏置成功流程按序调用 COM，并返回默认输出路径与摘要。"""
    fake_adapter.named_surfaces["A_Surface"] = [object()]
    manager = CatiaSessionManager(fake_adapter)
    expected_output = catpart_file.with_name("part1_offset.CATpart")

    result = manager.offset_surface(str(catpart_file), "A_Surface", 5, None)

    assert result.output_path == str(expected_output.resolve())
    assert result.surface_name == "A_Surface"
    assert result.offset_distance == 5.0
    assert fake_adapter.offset_calls == [("A_Surface", 5.0)]
    assert fake_adapter.saved_paths == [str(expected_output.resolve())]
    assert fake_adapter.calls == [
        "launch_new_application",
        "find_open_part_document",
        "open_part_document",
        "find_named_surfaces",
        "create_offset_surface",
        "save_document_as",
    ]


def test_offset_surface_supports_explicit_output_and_negative_distance(
    fake_adapter, catpart_file, tmp_path: Path
):
    """显式输出路径与负距离正确传递，输出目录自动创建由适配器处理。"""
    fake_adapter.named_surfaces["A_Surface"] = [object()]
    manager = CatiaSessionManager(fake_adapter)
    output = tmp_path / "nested" / "result.CATPart"

    result = manager.offset_surface(
        str(catpart_file), "A_Surface", -2.5, str(output)
    )

    assert result.output_path == str(output.resolve())
    assert fake_adapter.offset_calls == [("A_Surface", -2.5)]
    assert fake_adapter.saved_paths == [str(output.resolve())]


def test_offset_surface_missing_surface_reports_candidates(fake_adapter, catpart_file):
    """未找到曲面时抛出带候选名称的领域异常，且不创建/保存输出。"""
    fake_adapter.available_names = ["A_Surface", "B_Surface"]
    manager = CatiaSessionManager(fake_adapter)

    with pytest.raises(CatiaSurfaceLookupError) as exc_info:
        manager.offset_surface(str(catpart_file), "A_Surface", 5, None)

    error = exc_info.value
    assert error.candidates == ["A_Surface", "B_Surface"]
    assert "A_Surface" in str(error)
    assert "B_Surface" in str(error)
    assert "create_offset_surface" not in fake_adapter.calls
    assert "save_document_as" not in fake_adapter.calls


def test_offset_surface_duplicate_names_is_ambiguous(fake_adapter, catpart_file):
    """同名曲面超过一个时返回歧义错误且不执行偏置。"""
    fake_adapter.named_surfaces["A_Surface"] = [object(), object()]
    manager = CatiaSessionManager(fake_adapter)

    with pytest.raises(CatiaSurfaceLookupError, match="同名曲面"):
        manager.offset_surface(str(catpart_file), "A_Surface", 5, None)

    assert fake_adapter.offset_calls == []


def test_offset_surface_validation_errors_do_not_touch_catia(fake_adapter, catpart_file):
    """参数校验失败时不得启动 CATIA 或调用任何 COM 方法。"""
    manager = CatiaSessionManager(fake_adapter)

    with pytest.raises(CatiaPartFileError):
        manager.offset_surface(str(catpart_file), "A_Surface", 0, None)
    with pytest.raises(CatiaPartFileError):
        manager.offset_surface(str(catpart_file), "A_Surface", 5, str(catpart_file))

    assert fake_adapter.calls == []


def test_close_catia_is_idempotent_and_resets_state(fake_adapter, catpart_file):
    """未运行时关闭幂等；关闭后再次打开会重新启动新实例。"""
    manager = CatiaSessionManager(fake_adapter)
    assert manager.close_catia().closed is False

    manager.start_catia(visible=True)
    assert manager.close_catia().closed is True
    assert manager.close_catia().closed is False
    assert fake_adapter.quit_calls == 1

    manager.open_part(str(catpart_file))
    assert len(fake_adapter.launched_visibility) == 2


def test_close_failure_still_clears_session_state(fake_adapter):
    """关闭 CATIA 失败时仍清空本地状态，后续关闭返回幂等结果。"""
    fake_adapter.quit_error = CatiaConnectionError("退出失败")
    manager = CatiaSessionManager(fake_adapter)
    manager.start_catia()

    with pytest.raises(CatiaConnectionError, match="退出失败"):
        manager.close_catia()

    assert fake_adapter.quit_calls == 1
    assert manager.close_catia().closed is False


def test_stale_instance_is_detected_and_rebuilt(fake_adapter, catpart_file):
    """CATIA 意外退出后，下一次打开调用自动重置会话并新建实例。"""
    manager = CatiaSessionManager(fake_adapter)
    manager.start_catia(visible=True)
    fake_adapter.simulate_crash()

    result = manager.open_part(str(catpart_file))

    assert result.reused is False
    assert len(fake_adapter.launched_visibility) == 2
    assert fake_adapter.launched_visibility[-1] is True


def test_launch_failure_propagates_and_keeps_session_idle(fake_adapter):
    """启动失败向上抛出领域异常，会话保持未启动状态。"""
    fake_adapter.launch_error = CatiaConnectionError("启动失败")
    manager = CatiaSessionManager(fake_adapter)

    with pytest.raises(CatiaConnectionError, match="启动失败"):
        manager.start_catia()

    assert manager.close_catia().closed is False


def test_close_on_shutdown_swallows_errors(fake_adapter):
    """退出清理遇到异常只记录告警，不向上抛出。"""
    fake_adapter.quit_error = CatiaConnectionError("退出失败")
    manager = CatiaSessionManager(fake_adapter)
    manager.start_catia()

    manager.close_on_shutdown()

    assert fake_adapter.quit_calls == 1
    assert manager.close_catia().closed is False
