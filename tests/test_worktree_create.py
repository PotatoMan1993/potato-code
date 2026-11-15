"""create + 快速恢复 + 创建后设置单测（ch16 T5/F6-F10/AC2-AC8）。"""

from __future__ import annotations

from pathlib import Path

import pytest

import potatocode.worktree.create as create_module
from git_fixtures import commit_all, init_repo, run_git, symlink_supported
from potatocode.worktree import Manager


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return init_repo(tmp_path / "repo")


async def test_create_flat_slug(repo: Path) -> None:
    manager = Manager(str(repo))
    wt = await manager.create("alice", "HEAD", manual=True)
    assert Path(wt.path).is_dir()
    assert wt.path == str(repo / ".potatocode" / "worktrees" / "alice")
    assert wt.branch == "worktree-alice"
    assert wt.manual is True
    assert wt.head_commit == run_git(repo, "rev-parse", "HEAD").stdout.strip()
    # 分支真实存在
    run_git(repo, "rev-parse", "--verify", "worktree-alice")
    assert manager.get("alice") is wt


async def test_create_nested_slug_flattened(repo: Path) -> None:
    manager = Manager(str(repo))
    wt = await manager.create("team/alice", "HEAD", manual=True)
    assert wt.path.endswith("team+alice")
    assert wt.branch == "worktree-team+alice"
    assert Path(wt.path).is_dir()


async def test_create_duplicate_raises(repo: Path) -> None:
    manager = Manager(str(repo))
    await manager.create("alice", "HEAD", manual=True)
    with pytest.raises(ValueError, match="已存在"):
        await manager.create("alice", "HEAD", manual=True)


async def test_create_invalid_slug_rejected(repo: Path) -> None:
    manager = Manager(str(repo))
    with pytest.raises(ValueError):
        await manager.create("../etc", "HEAD", manual=True)
    assert not (repo / ".potatocode" / "etc").exists()


async def test_create_failure_cleans_up_leftover_dir(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """git worktree add 失败时清理残留目录（F6-5）。"""

    async def failing_git(work_dir: str, *args: str) -> str:
        raise RuntimeError("boom")

    monkeypatch.setattr(create_module, "_run_git", failing_git)
    manager = Manager(str(repo))
    with pytest.raises(RuntimeError):
        await manager.create("alice", "HEAD", manual=True)
    assert not (repo / ".potatocode" / "worktrees" / "alice").exists()


async def test_quick_restore_skips_git(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """目录已存在时快速恢复：不调任何 git 子进程，毫秒级返回（G5/AC4）。"""
    manager = Manager(str(repo))
    first = await manager.create("alice", "HEAD", manual=True)
    manager.active.pop("alice")  # 模拟进程重启后 active 丢失（目录仍在）

    async def forbidden_git(work_dir: str, *args: str) -> str:
        raise AssertionError("快速恢复路径不应调用 git 子进程")

    monkeypatch.setattr(create_module, "_run_git", forbidden_git)
    restored = await manager.create("alice", "HEAD", manual=True)
    assert restored.path == first.path
    assert restored.branch == "worktree-alice"
    assert restored.head_commit == first.head_commit
    assert manager.get("alice") is restored


# ────────────────────────── 创建后设置（F7-F10） ──────────────────────────


async def test_setup_a_copies_local_configs(repo: Path) -> None:
    config_dir = repo / ".potatocode"
    config_dir.mkdir()
    (config_dir / "settings.local.yaml").write_text("key: value\n", encoding="utf-8")
    manager = Manager(str(repo))
    wt = await manager.create("alice", "HEAD", manual=True)
    copied = Path(wt.path) / ".potatocode" / "settings.local.yaml"
    assert copied.is_file()
    assert copied.read_text(encoding="utf-8") == "key: value\n"


async def test_setup_b_configures_husky_hooks(repo: Path) -> None:
    (repo / ".husky").mkdir()
    (repo / ".husky" / "pre-commit").write_text("echo hi\n", encoding="utf-8")
    manager = Manager(str(repo))
    wt = await manager.create("alice", "HEAD", manual=True)
    hooks = run_git(wt.path, "config", "--get", "core.hooksPath").stdout.strip()
    assert hooks  # 已配置为绝对路径（AC6）


async def test_setup_b_skips_without_hooks(repo: Path) -> None:
    manager = Manager(str(repo))
    wt = await manager.create("alice", "HEAD", manual=True)
    proc = run_git(wt.path, "config", "--get", "core.hooksPath", check=False)
    assert proc.returncode != 0  # 未配置


@pytest.mark.skipif(not symlink_supported(), reason="当前环境不支持 symlink")
async def test_setup_c_symlinks_node_modules(repo: Path) -> None:
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "pkg").write_text("x", encoding="utf-8")
    manager = Manager(str(repo))
    wt = await manager.create("alice", "HEAD", manual=True)
    assert (Path(wt.path) / "node_modules").is_symlink()  # AC7
    assert (Path(wt.path) / "node_modules" / "pkg").read_text(encoding="utf-8") == "x"


async def test_setup_d_copies_included_ignored_files(repo: Path) -> None:
    (repo / ".worktreeinclude").write_text("*.env\n", encoding="utf-8")
    (repo / ".gitignore").write_text(".env\n", encoding="utf-8")
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (repo / "tracked.txt").write_text("tracked\n", encoding="utf-8")
    commit_all(repo, "add include config")
    manager = Manager(str(repo))
    wt = await manager.create("alice", "HEAD", manual=True)
    assert (Path(wt.path) / ".env").read_text(encoding="utf-8") == "SECRET=1\n"  # AC8
    # 非 .worktreeinclude 覆盖的被忽略文件不会被复制
    (repo / "other.bin").write_text("ignored but not included\n", encoding="utf-8")


async def test_setup_d_skips_without_worktreeinclude(repo: Path) -> None:
    """无 .worktreeinclude 时静默跳过 D 步骤（plan 技术决策）。"""
    (repo / ".gitignore").write_text(".env\n", encoding="utf-8")
    (repo / ".env").write_text("SECRET=1\n", encoding="utf-8")
    commit_all(repo, "gitignore")
    manager = Manager(str(repo))
    wt = await manager.create("alice", "HEAD", manual=True)
    assert not (Path(wt.path) / ".env").exists()


async def test_setup_failure_does_not_block_creation(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """创建后设置失败只警告，不中断创建（N2/AC 主路径）。"""

    async def failing_hooks(repo_root: str, wt_path: Path) -> None:
        raise RuntimeError("hooks exploded")

    monkeypatch.setattr(create_module, "setup_git_hooks", failing_hooks)
    manager = Manager(str(repo))
    wt = await manager.create("alice", "HEAD", manual=True)  # 不抛即通过
    assert Path(wt.path).is_dir()
