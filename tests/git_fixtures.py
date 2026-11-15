"""worktree 测试共享夹具：临时 git 仓库构建辅助（ch16）。

与 tests/agent/fakes.py 同思路——放在 tests/ 目录下供各测试文件直接导入。
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path


def run_git(cwd: Path | str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    """在 cwd 下同步执行一条 git 命令（测试夹具专用，不走 worktree.git helper）。"""
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=check,
    )


def commit_all(repo: Path, message: str) -> None:
    """把 repo 工作区全部变更提交为一个 commit。"""
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-q", "-m", message)


def init_repo(path: Path) -> Path:
    """构建一个带初始 commit 的临时 git 仓库（已配置本地身份，避免全局配置依赖）。"""
    path.mkdir(parents=True, exist_ok=True)
    run_git(path.parent, "init", "-q", path.name)
    run_git(path, "config", "user.email", "test@example.com")
    run_git(path, "config", "user.name", "test")
    (path / "README.md").write_text("hello worktree", encoding="utf-8")
    commit_all(path, "init")
    return path


def make_repo_with_remote(path: Path) -> tuple[Path, Path]:
    """构建「仓库 + bare 远端（已推送）」组合，供未推送 commit 检测测试使用。"""
    init_repo(path)
    remote = path.parent / f"{path.name}-remote.git"
    run_git(path.parent, "clone", "-q", "--bare", str(path), str(remote))
    run_git(path, "remote", "add", "origin", str(remote))
    branch = run_git(path, "branch", "--show-current").stdout.strip()
    run_git(path, "push", "-q", "-u", "origin", branch)
    return path, remote


def age_directory(path: Path, hours: float = 48.0) -> None:
    """把目录 mtime 拨回 hours 小时前（过期清理测试用）。"""
    stamp = os.path.getmtime(path) - hours * 3600
    os.utime(path, (stamp, stamp))


def symlink_supported() -> bool:
    """当前环境是否允许创建目录 symlink（Windows 无开发者模式时为 False）。"""
    try:
        probe = Path(tempfile.mkdtemp(prefix="potatocode-symlink-probe-"))
        target = probe / "target"
        target.mkdir()
        link = probe / "link"
        link.symlink_to(target, target_is_directory=True)
        return link.is_symlink()
    except (OSError, NotImplementedError):
        return False
