"""Worktree 名称 (slug) 安全校验（ch16 F1/G2）。

slug 是 LLM / 用户输入，直接拼进文件系统路径与分支名，必须严格校验防路径遍历：
限字符集、限长度、显式拒绝 `.` / `..` 段、拒绝连续与首末 `/`。
"""

from __future__ import annotations

import re

# slug 总长度上限（G2）
SLUG_MAX_LENGTH = 64

# 单段合法字符：字母 / 数字 / 点 / 下划线 / 连字符（G2）
SEGMENT_REGEX = re.compile(r"^[a-zA-Z0-9._-]+$")


def validate_slug(name: str) -> None:
    """校验 worktree 名称；失败抛 ValueError 并携带具体原因（F1/AC1）。

    规则：非空、总长 ≤ 64、按 `/` 切段后每段匹配 `^[a-zA-Z0-9._-]+$` 且不是
    `.` / `..`、无连续 `//`、无首末 `/`。
    """
    if not name:
        raise ValueError("worktree 名称非法（拒绝创建）: 名称不能为空")
    if len(name) > SLUG_MAX_LENGTH:
        raise ValueError(
            f"worktree 名称非法（拒绝创建）: 长度 {len(name)} 超过上限 {SLUG_MAX_LENGTH}"
        )
    if name.startswith("/") or name.endswith("/"):
        raise ValueError(f"worktree 名称非法（拒绝创建）: 不允许以 / 开头或结尾: {name!r}")
    if "//" in name:
        raise ValueError(f"worktree 名称非法（拒绝创建）: 不允许连续 //: {name!r}")
    for segment in name.split("/"):
        if segment in (".", ".."):
            raise ValueError(
                f"worktree 名称非法（拒绝创建）: 不允许使用 . 或 .. 段（防路径遍历）: {name!r}"
            )
        if not SEGMENT_REGEX.fullmatch(segment):
            raise ValueError(
                f"worktree 名称非法（拒绝创建）: 段 {segment!r} 只允许字母/数字/./_/-: {name!r}"
            )


def flat_slug(name: str) -> str:
    """把 slug 压平成文件系统/分支名安全的形式：`/` 替换为 `+`（F3/G3）。

    Git 分支的 `/` 是命名空间分隔符，`worktree-team/alice` 与 `worktree-team`
    会产生 D/F 冲突，因此嵌套 slug 在落盘时统一压平。
    """
    return name.replace("/", "+")


__all__ = ["SLUG_MAX_LENGTH", "SEGMENT_REGEX", "flat_slug", "validate_slug"]
