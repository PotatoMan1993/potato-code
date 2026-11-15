"""tool ctx 单测（ch16 T8/T9/F16-F17/AC13-AC14）：resolve_path 与 6 个工具的 cwd 注入。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from potatocode.tool.bash import BashTool
from potatocode.tool.ctx import cwd_from_ctx, resolve_path, with_cwd
from potatocode.tool.edit_file import EditFileTool
from potatocode.tool.glob_tool import GlobTool
from potatocode.tool.grep_tool import GrepTool
from potatocode.tool.read_file import ReadFileTool
from potatocode.tool.write_file import WriteFileTool

# ────────────────────────── resolve_path（F16） ──────────────────────────


def test_resolve_path_absolute_untouched(tmp_path: Path) -> None:
    target = tmp_path / "a.txt"
    assert resolve_path(str(target)) == str(target)


def test_resolve_path_relative_uses_process_cwd(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert resolve_path("a.txt") == str(tmp_path / "a.txt")


def test_resolve_path_relative_uses_ctx_cwd(tmp_path: Path) -> None:
    with with_cwd(str(tmp_path)):
        assert resolve_path("a.txt") == str(tmp_path / "a.txt")
        assert cwd_from_ctx() == str(tmp_path)
    assert cwd_from_ctx() is None  # 出上下文即还原


def test_resolve_path_empty_returns_base(tmp_path: Path) -> None:
    assert resolve_path("") == str(Path.cwd())
    with with_cwd(str(tmp_path)):
        assert resolve_path("") == str(tmp_path)


def test_with_cwd_empty_is_noop(tmp_path: Path) -> None:
    with with_cwd(""):
        assert cwd_from_ctx() is None


def _args(**kwargs: object) -> str:
    return json.dumps(kwargs, ensure_ascii=False)


# ────────────────────────── 6 个工具 + ctx cwd（F17/AC13） ──────────────────────────


@pytest.fixture
def workdir(tmp_path: Path) -> Path:
    (tmp_path / "a.txt").write_text("MAIN content\n", encoding="utf-8")
    (tmp_path / "b.txt").write_text("MAIN second\n", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    return tmp_path


async def test_read_file_with_ctx_cwd(workdir: Path) -> None:
    with with_cwd(str(workdir)):
        result = await ReadFileTool().execute(_args(path="a.txt"))
    assert not result.is_error
    assert "MAIN content" in result.content


async def test_read_file_absolute_path_ignores_ctx(workdir: Path) -> None:
    with with_cwd(str(workdir)):
        result = await ReadFileTool().execute(_args(path=str(workdir / "a.txt")))
    assert not result.is_error


async def test_write_file_with_ctx_cwd(tmp_path: Path) -> None:
    with with_cwd(str(tmp_path)):
        result = await WriteFileTool().execute(_args(path="out/new.txt", content="written"))
    assert not result.is_error
    assert (tmp_path / "out" / "new.txt").read_text(encoding="utf-8") == "written"


async def test_edit_file_with_ctx_cwd(workdir: Path) -> None:
    with with_cwd(str(workdir)):
        result = await EditFileTool().execute(
            _args(path="a.txt", old_string="MAIN", new_string="EDITED")
        )
    assert not result.is_error
    assert "EDITED" in (workdir / "a.txt").read_text(encoding="utf-8")


async def test_glob_with_ctx_cwd(workdir: Path) -> None:
    (workdir / "sub" / "c.txt").write_text("nested\n", encoding="utf-8")
    with with_cwd(str(workdir)):
        result = await GlobTool().execute(_args(pattern="**/*.txt"))
    assert not result.is_error
    assert "a.txt" in result.content
    assert "c.txt" in result.content


async def test_grep_with_ctx_cwd(workdir: Path) -> None:
    with with_cwd(str(workdir)):
        result = await GrepTool().execute(_args(pattern="second"))
    assert not result.is_error
    assert "b.txt" in result.content
    assert "MAIN second" in result.content


@pytest.mark.skipif(
    sys.platform == "win32", reason="bash 工具在 Windows 走 cmd.exe，pwd 断言单独测"
)
async def test_bash_with_ctx_cwd_posix(workdir: Path) -> None:
    with with_cwd(str(workdir)):
        result = await BashTool().execute(_args(command="pwd", purpose="验证 cwd 注入"))
    assert not result.is_error
    assert str(workdir) in result.content  # AC14


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 下 shell 为 cmd.exe，用 cd 验证")
async def test_bash_with_ctx_cwd_windows(workdir: Path) -> None:
    with with_cwd(str(workdir)):
        result = await BashTool().execute(_args(command="cd", purpose="验证 cwd 注入"))
    assert not result.is_error
    assert str(workdir) in result.content  # AC14


async def test_bash_without_ctx_uses_process_cwd(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    if sys.platform == "win32":
        result = await BashTool().execute(_args(command="cd", purpose="验证默认 cwd"))
    else:
        result = await BashTool().execute(_args(command="pwd", purpose="验证默认 cwd"))
    assert str(tmp_path) in result.content


def test_tool_schema_unchanged() -> None:
    """ctx 注入不改工具 Schema（F19/N1）：parameters 不含 cwd 字段。"""
    for tool in (ReadFileTool(), WriteFileTool(), EditFileTool(), GlobTool(), GrepTool()):
        assert "cwd" not in json.dumps(tool.parameters())
