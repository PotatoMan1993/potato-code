"""Worktree 会话记录与 JSON 持久化（ch16 F3/F30/F31）。

WorktreeSession 记录「进入 worktree 前的原状态」，持久化到
`.potatocode/worktree_session.json`，进程重启后据此恢复 explicit cwd。
写入一律原子写（先写 tmp 再 os.replace），失败不破坏既有文件（F30）。
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass
class WorktreeSession:
    """一次「进入 worktree」的会话快照（F3）。"""

    original_cwd: str  # 进入前的进程 cwd（退出时兜底切回）
    worktree_path: str  # worktree 绝对路径（explicit cwd 注入源）
    worktree_name: str  # worktree 原始 slug
    original_branch: str  # 进入前主仓库所在分支
    original_head_commit: str  # 进入前主仓库 HEAD commit
    session_id: str  # 会话唯一标识
    hook_based: bool = False  # 预留字段（spec F3）


def load_session(path: Path | str) -> WorktreeSession | None:
    """从磁盘读取会话；文件不存在 / 内容为 `null` / 空返回 None（F31）。

    JSON 解析失败或字段不匹配时抛异常——由 Manager 捕获后警告并清空（N5），
    本函数不做降级决策。
    """
    file_path = Path(path)
    if not file_path.exists():
        return None
    raw = file_path.read_text(encoding="utf-8")
    text = raw.strip()
    if not text or text == "null":
        return None
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError(f"worktree session 文件内容不是 JSON 对象: {file_path}")
    return WorktreeSession(**data)


def save_session(path: Path | str, session: WorktreeSession | None) -> None:
    """原子写会话文件；session=None 时写入字面量 `null`（F30/G11）。

    先写 `<path>.tmp` 再 os.replace，中途失败不破坏既有文件。
    """
    file_path = Path(path)
    tmp_path = file_path.with_suffix(file_path.suffix + ".tmp")
    text = "null" if session is None else json.dumps(asdict(session), ensure_ascii=False)
    tmp_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path.write_text(text, encoding="utf-8")
    os.replace(tmp_path, file_path)


def clear_session(path: Path | str) -> None:
    """清空会话（等同写入 `null`，保留文件本身，G11）。"""
    save_session(path, None)


def load_session_or_clear(path: Path | str) -> WorktreeSession | None:
    """读取会话；文件缺失返回 None；内容非法时警告、清空并返回 None（N5/F31）。

    Manager 启动路径专用：任何解析失败都不阻断启动。
    """
    file_path = Path(path)
    if not file_path.exists():
        return None
    try:
        return load_session(file_path)
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        print(f"worktree: session 文件非法，已清空: {exc}", file=sys.stderr)
        clear_session(file_path)
        return None


__all__ = [
    "WorktreeSession",
    "clear_session",
    "load_session",
    "load_session_or_clear",
    "save_session",
]
