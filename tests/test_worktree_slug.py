"""slug 校验单测（ch16 T1/F1/AC1）。"""

from __future__ import annotations

import pytest

from potatocode.worktree import flat_slug, validate_slug


@pytest.mark.parametrize(
    "name",
    ["alice", "team/alice", "v1.0", "a_b", "a-b", "A9", "x" * 64],
)
def test_valid_slugs(name: str) -> None:
    validate_slug(name)  # 不抛即通过


@pytest.mark.parametrize(
    "name",
    [
        "",  # 空
        "x" * 65,  # 超长
        "..",  # 父目录段
        ".",  # 当前目录段
        "./x",  # 段为 .
        "../etc",  # 路径遍历
        "a//b",  # 连续斜杠
        "/x",  # 首斜杠
        "a/",  # 末斜杠
        "a b",  # 空格
        "a;b",  # 特殊字符
        "a/b ",  # 末段尾空格
    ],
)
def test_invalid_slugs(name: str) -> None:
    with pytest.raises(ValueError):
        validate_slug(name)


def test_error_message_is_specific() -> None:
    """错误消息携带具体原因与原值（N7 中文友好）。"""
    with pytest.raises(ValueError, match="路径遍历"):
        validate_slug("../etc")
    with pytest.raises(ValueError, match="上限"):
        validate_slug("x" * 65)


def test_flat_slug_replaces_slash() -> None:
    assert flat_slug("team/alice") == "team+alice"
    assert flat_slug("a/b/c") == "a+b+c"
    assert flat_slug("alice") == "alice"
