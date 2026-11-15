"""worktree 包的 git 子进程封装与文件系统级 HEAD 解析（ch16 F15/G5）。

统一约定：git 子进程注入 `GIT_TERMINAL_PROMPT=0` 与 `GIT_ASKPASS=""`、
stdin 关闭——任何交互式提示立即失败而非挂死事件循环。
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path


async def _run_git(work_dir: str, *args: str) -> str:
    """在 work_dir 下执行一条 git 命令，返回 stdout（去尾换行）（T3）。

    失败（非零退出 / 进程启动失败）抛 RuntimeError 携带 stderr。
    """
    env = dict(os.environ)
    env["GIT_TERMINAL_PROMPT"] = "0"  # 禁止交互式凭据提示（挂死事件循环）
    env["GIT_ASKPASS"] = ""  # 禁用 askpass 助手
    try:
        proc = await asyncio.create_subprocess_exec(
            "git",
            *args,
            cwd=work_dir,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as os_error:
        raise RuntimeError(f"git {' '.join(args)} 启动失败: {os_error}") from os_error
    stdout_b, stderr_b = await proc.communicate()
    if proc.returncode != 0:
        stderr = stderr_b.decode("utf-8", errors="replace").strip()
        raise RuntimeError(f"git {' '.join(args)} 失败 (exit {proc.returncode}): {stderr}")
    return stdout_b.decode("utf-8", errors="replace").rstrip("\n")


async def _has_worktree_changes(wt_path: str, base_commit: str) -> bool:
    """检测 worktree 是否有「未提交修改」或「本地多于 base 的 commit」（F15/G8）。

    任一 git 命令本身出错一律 fail-closed 返回 True（宁可保留，不可误删）。
    """
    try:
        status = await _run_git(wt_path, "status", "--porcelain")
        if status.strip():
            return True
        count = await _run_git(wt_path, "rev-list", "--count", f"{base_commit}..HEAD")
        return int(count.strip() or "0") > 0
    except (RuntimeError, ValueError):
        return True  # fail-closed（F15）


def _resolve_head_sha_from_fs(wt_path: str) -> str | None:
    """纯文件系统读解析 worktree 的 HEAD commit SHA，不调任何 git 子进程（G5/AC4）。

    worktree 目录下的 `.git` 是指针文件（`gitdir: <path>`），顺着指针读
    `HEAD` 与对应 ref 文件即得 SHA。任何一步失败返回 None。
    """
    try:
        dot_git = Path(wt_path) / ".git"
        if dot_git.is_dir():
            # 主工作目录形态：.git 是目录
            git_dir = dot_git
        else:
            pointer = dot_git.read_text(encoding="utf-8").strip()
            if not pointer.startswith("gitdir:"):
                return None
            git_dir_raw = pointer[len("gitdir:") :].strip()
            git_dir = Path(git_dir_raw)
            if not git_dir.is_absolute():
                git_dir = Path(wt_path) / git_dir
        head_text = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        if head_text.startswith("ref:"):
            ref_path = head_text[len("ref:") :].strip()
            sha = _read_ref_from_git_dir(git_dir, ref_path)
            if sha:
                return sha
            # worktree 的分支 ref 是跨工作树共享的，落在 commondir（主 .git）里；
            # worktree 私有目录（.git/worktrees/<name>/）只有 HEAD 等本 tree 的状态
            common_dir = _resolve_common_dir(git_dir, wt_path)
            if common_dir is not None:
                return _read_ref_from_git_dir(common_dir, ref_path)
            return None
        # detached HEAD：HEAD 直接就是 SHA
        return head_text or None
    except OSError:
        return None


def _read_ref_from_git_dir(git_dir: Path, ref_path: str) -> str | None:
    """在给定 git 目录里读一个 loose ref，失败再查 packed-refs；读不到返回 None。"""
    ref_file = git_dir / ref_path
    if ref_file.exists():
        text = ref_file.read_text(encoding="utf-8").strip()
        if text.startswith("ref:"):  # 符号引用（极少见于分支 ref）：递归一层
            return _read_ref_from_git_dir(git_dir, text[len("ref:") :].strip())
        return text or None
    return _lookup_packed_ref(git_dir, ref_path)


def _resolve_common_dir(git_dir: Path, wt_path: str) -> Path | None:
    """顺着 `commondir` 指针找到共享 git 目录；无指针（主 .git）返回 None。"""
    pointer_file = git_dir / "commondir"
    if not pointer_file.exists():
        return None
    raw = pointer_file.read_text(encoding="utf-8").strip()
    common = Path(raw)
    if not common.is_absolute():
        common = git_dir / common
    return common.resolve()


def _lookup_packed_ref(git_dir: Path, ref_path: str) -> str | None:
    """从 packed-refs 里查一个 ref 的 SHA（ref 文件尚未落盘时的兜底）。"""
    packed = git_dir / "packed-refs"
    if not packed.exists():
        return None
    for line in packed.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("^"):
            continue
        sha, _, name = line.partition(" ")
        if name.strip() == ref_path:
            return sha or None
    return None


def warn_stderr(message: str) -> None:
    """worktree 包统一的 stderr 警告出口（best-effort 步骤失败只警告不中断，N2）。"""
    print(f"worktree: {message}", file=sys.stderr)


__all__ = ["_has_worktree_changes", "_resolve_head_sha_from_fs", "_run_git", "warn_stderr"]
