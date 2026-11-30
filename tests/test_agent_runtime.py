"""SessionRuntime 单测：跨轮长生命周期状态与 /clear 的新会话重置（ch12 T0c/ch14 T14）。"""

from __future__ import annotations

from potatocode.agent.runtime import new_runtime, new_sub_runtime, new_sub_runtime_fork
from potatocode.compact import new_session_context
from potatocode.compact.state import DECISION_REPLACED, MAX_CONSECUTIVE_AUTO_COMPACT_FAILURES
from potatocode.hook import Engine


def test_reset_for_new_session_resets_compact_state(tmp_path):
    """reset_for_new_session：compact 子状态换新、锚点/轮数清零、session 指向新上下文。"""
    runtime = new_runtime(workspace=str(tmp_path))
    runtime.context_window = 12345
    runtime.usage_anchor = 999
    runtime.anchor_msg_len = 7
    runtime.turn_count = 3
    runtime.recovery.record_file("a.py", "print(1)")
    runtime.auto_tracking.record_failure()
    runtime.replacement.decide_once("t1", "orig", lambda: (DECISION_REPLACED, "preview"))
    assert runtime.auto_tracking.tripped() is False  # 前置：单次失败尚未熔断

    new_ctx = new_session_context(str(tmp_path))
    runtime.reset_for_new_session(new_ctx)

    assert runtime.session is new_ctx
    assert runtime.usage_anchor == 0
    assert runtime.anchor_msg_len == 0
    assert runtime.turn_count == 0
    assert runtime.context_window == 12345  # 跟随 provider 的窗口保留
    assert runtime.recovery.snapshot() == []  # 文件追踪清空
    assert not runtime.replacement.seen("t1")  # 替换账本清空
    assert not runtime.auto_tracking.tripped()  # 熔断计数清零


def test_reset_for_new_session_keeps_old_context_untouched(tmp_path):
    """重置只换 runtime 的引用：旧会话上下文对象不被修改（供 /resume 等场景复用）。"""
    runtime = new_runtime(workspace=str(tmp_path))
    old_ctx = runtime.session
    new_ctx = new_session_context(str(tmp_path))
    runtime.reset_for_new_session(new_ctx)
    assert runtime.session is new_ctx
    assert old_ctx.session_id != new_ctx.session_id


def test_append_and_take_reminders_roundtrip():
    """pending_reminders：append 累加、take 取出并清空（ch14 F33/T14）。"""
    runtime = new_runtime(workspace=".")
    runtime.append_reminders(["用 zh-CN 回复", "注意缩进"])
    assert runtime.pending_reminders == ["用 zh-CN 回复", "注意缩进"]
    taken = runtime.take_reminders()
    assert taken == ["用 zh-CN 回复", "注意缩进"]
    assert runtime.pending_reminders == []  # 取出即清空
    assert runtime.take_reminders() == []  # 二次取为空


def test_reset_for_new_session_clears_reminders_and_hook_once(tmp_path):
    """会话重置：pending_reminders 清空、hook 引擎 only_once 集合同步重置（ch14 N5）。"""
    runtime = new_runtime(workspace=str(tmp_path))
    runtime.append_reminders(["stale"])
    hook_engine = Engine([], [])
    runtime.hook_engine = hook_engine
    hook_engine._once_fired.add("first-turn")  # 模拟已触发

    runtime.reset_for_new_session(new_session_context(str(tmp_path)))

    assert runtime.pending_reminders == []
    assert hook_engine._once_fired == set()


def test_reset_for_new_session_without_hook_engine(tmp_path):
    """未注入 hook 引擎时重置不抛（None 兜底）。"""
    runtime = new_runtime(workspace=str(tmp_path))
    runtime.append_reminders(["x"])
    runtime.reset_for_new_session(new_session_context(str(tmp_path)))
    assert runtime.pending_reminders == []


# ────────── 子 Agent 运行时派生（ch15 F11/N3） ──────────


def test_new_sub_runtime_isolates_compact_state(tmp_path):
    """非 fork 子 Agent：compact 三个子状态全新，与父互不影响，会话标识沿用父。"""
    parent = new_runtime(workspace=str(tmp_path))
    parent.recovery.record_file("a.py", "print(1)")
    parent.auto_tracking.record_failure()

    sub = new_sub_runtime(parent)

    assert sub.replacement is not parent.replacement
    assert sub.recovery is not parent.recovery
    assert sub.auto_tracking is not parent.auto_tracking
    assert sub.session is parent.session  # 不往会话目录塞空子会话
    assert sub.context_window == parent.context_window
    assert sub.workspace == parent.workspace


def test_new_sub_runtime_fork_shares_replacement_and_recovery(tmp_path):
    """fork 子 Agent：替换账本与文件追踪共享父实例，保证克隆历史在两侧一致。"""
    parent = new_runtime(workspace=str(tmp_path))
    parent.recovery.record_file("a.py", "print(1)")

    sub = new_sub_runtime_fork(parent)

    assert sub.replacement is parent.replacement
    assert sub.recovery is parent.recovery
    assert sub.session is parent.session


def test_new_sub_runtime_fork_has_own_circuit_breaker(tmp_path):
    """fork 子 Agent 的熔断器独立：子 Agent 的失败计数不会提前熔断父会话。"""
    parent = new_runtime(workspace=str(tmp_path))
    sub = new_sub_runtime_fork(parent)

    assert sub.auto_tracking is not parent.auto_tracking
    for _ in range(MAX_CONSECUTIVE_AUTO_COMPACT_FAILURES):
        sub.auto_tracking.record_failure()
    assert sub.auto_tracking.tripped() is True  # 子侧已熔断
    assert parent.auto_tracking.tripped() is False  # 父侧不受影响
