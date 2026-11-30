"""Manager 构造与会话持久化单测（ch16 T4/F5/F31/G11/N5）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from git_fixtures import init_repo, run_git
from potatocode.worktree import Manager, WorktreeSession, load_session, save_session
from potatocode.worktree import manager as manager_module


def test_construct_rejects_non_git_dir(tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(ValueError, match="git 仓库"):
        Manager(str(plain))


def test_construct_rejects_subdirectory_of_repo(tmp_path: Path) -> None:
    """repo_root 必须是仓库根（show-toplevel 输出不一致即拒绝，F5）。"""
    repo = init_repo(tmp_path / "repo")
    sub = repo / "sub"
    sub.mkdir()
    with pytest.raises(ValueError):
        Manager(str(sub))


class _FakeProbe:
    """替身：只关心 returncode/stdout 的 subprocess 返回值（stdout 为 bytes）。"""

    def __init__(self, returncode: int, stdout: bytes) -> None:
        self.returncode = returncode
        self.stdout = stdout


def test_construct_decodes_bytes_stdout_from_git(tmp_path: Path, monkeypatch) -> None:
    """rev-parse 不做 text=True，stdout 是 bytes：必须手动解码后再比较路径（回归）。

    去掉 text=True 后若直接 `Path(probe.stdout)`，Windows/Linux 都会抛
    TypeError，导致 worktree 初始化被降级为 None（整个隔离能力静默失效）。
    """
    repo = init_repo(tmp_path / "repo")
    fake = _FakeProbe(0, f"{repo}\n".encode())
    monkeypatch.setattr(manager_module.subprocess, "run", lambda *a, **k: fake)
    manager = Manager(str(repo))
    assert manager.worktree_dir == repo / ".potatocode" / "worktrees"


def test_construct_rejects_when_decoded_root_differs(tmp_path: Path, monkeypatch) -> None:
    """解码后的仓库根与 repo_root 不一致时仍要拒绝（子目录场景）。"""
    repo = init_repo(tmp_path / "repo")
    other = tmp_path / "other"
    fake = _FakeProbe(0, f"{other}\n".encode())
    monkeypatch.setattr(manager_module.subprocess, "run", lambda *a, **k: fake)
    with pytest.raises(ValueError):
        Manager(str(repo))


def test_construct_creates_worktree_dir(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    manager = Manager(str(repo))
    assert manager.worktree_dir == repo / ".potatocode" / "worktrees"
    assert manager.worktree_dir.is_dir()
    assert manager.current_session is None
    assert manager.list() == []


def test_construct_loads_existing_session(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    wt_dir = repo / ".potatocode" / "worktrees" / "alice"
    wt_dir.mkdir(parents=True)  # session 指向的目录必须存在，否则启动时会被清空（F31）
    session = WorktreeSession(
        original_cwd=str(repo),
        worktree_path=str(repo / ".potatocode" / "worktrees" / "alice"),
        worktree_name="alice",
        original_branch="main",
        original_head_commit="abc",
        session_id="s1",
    )
    save_session(manager_session_file(repo), session)
    manager = Manager(str(repo))
    assert manager.current_session is not None
    assert manager.current_session.worktree_name == "alice"


def manager_session_file(repo: Path) -> Path:
    return repo / ".potatocode" / "worktree_session.json"


def test_construct_clears_session_with_missing_worktree(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """session 指向的 worktree 目录已被外部删除：启动时清空并警告（F31/AC20）。"""
    repo = init_repo(tmp_path / "repo")
    session = WorktreeSession(
        original_cwd=str(repo),
        worktree_path=str(tmp_path / "gone"),
        worktree_name="alice",
        original_branch="main",
        original_head_commit="abc",
        session_id="s1",
    )
    save_session(manager_session_file(repo), session)
    manager = Manager(str(repo))
    assert manager.current_session is None
    assert manager_session_file(repo).read_text(encoding="utf-8").strip() == "null"
    captured = capsys.readouterr()
    assert "session worktree gone" in captured.err


def test_construct_tolerates_corrupted_session(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    """session 文件被破坏（非法 JSON）：警告并清空，不阻断启动（N5）。"""
    repo = init_repo(tmp_path / "repo")
    session_file = manager_session_file(repo)
    session_file.parent.mkdir(parents=True, exist_ok=True)
    session_file.write_text("{not json", encoding="utf-8")
    manager = Manager(str(repo))
    assert manager.current_session is None
    assert session_file.read_text(encoding="utf-8").strip() == "null"
    captured = capsys.readouterr()
    assert "非法" in captured.err


def test_save_and_load_session_roundtrip(tmp_path: Path) -> None:
    session_file = tmp_path / "session.json"
    assert load_session(session_file) is None  # 文件不存在
    save_session(session_file, None)
    assert session_file.read_text(encoding="utf-8").strip() == "null"
    assert load_session(session_file) is None
    session = WorktreeSession(
        original_cwd="/a",
        worktree_path="/b",
        worktree_name="n",
        original_branch="main",
        original_head_commit="sha",
        session_id="sid",
    )
    save_session(session_file, session)
    loaded = load_session(session_file)
    assert loaded == session
    # 字段名为小写下划线（F30）
    data = json.loads(session_file.read_text(encoding="utf-8"))
    assert "original_cwd" in data and "worktree_path" in data


def test_construct_restores_active_from_fs(tmp_path: Path) -> None:
    """扫描 worktree_dir 还原 active 映射——纯文件系统读，head SHA 正确（F5/G5）。"""
    repo = init_repo(tmp_path / "repo")
    wt_dir = repo / ".potatocode" / "worktrees"
    run_git(repo, "worktree", "add", "-B", "worktree-alice", str(wt_dir / "alice"), "HEAD")
    head = run_git(repo, "rev-parse", "HEAD").stdout.strip()
    manager = Manager(str(repo))
    restored = manager.get("alice")
    assert restored is not None
    assert restored.branch == "worktree-alice"
    assert restored.head_commit == head
    assert [wt.name for wt in manager.list()] == ["alice"]


def test_list_sorted_by_name(tmp_path: Path) -> None:
    repo = init_repo(tmp_path / "repo")
    wt_dir = repo / ".potatocode" / "worktrees"
    run_git(repo, "worktree", "add", "-B", "worktree-zeta", str(wt_dir / "zeta"), "HEAD")
    run_git(repo, "worktree", "add", "-B", "worktree-alpha", str(wt_dir / "alpha"), "HEAD")
    manager = Manager(str(repo))
    assert [wt.name for wt in manager.list()] == ["alpha", "zeta"]
    assert manager.get("nope") is None
