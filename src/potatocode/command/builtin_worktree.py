"""/worktree 管理命令：create | list | enter | exit | remove（ch16 F24-F29）。

KindLocal：只操作 worktree 管理器与 TUI 状态（active_cwd），不进对话历史。
所有异常（slug 非法 / 变更保护拒绝等）向上抛出，由 dispatcher 统一按错误样式
展示——worktree 包的中文错误消息直接面向用户（N7）。
"""

from __future__ import annotations

from .ui import UI, WorktreeAccessor

# /worktree 无参数 / 未知子命令时的用法提示
WORKTREE_USAGE_TEXT = (
    "用法: /worktree create <slug> | list | enter <slug> | "
    "exit [--remove] [--discard] | remove <slug> [--discard]"
)


async def worktree_usage_fallback(ui: UI) -> None:
    """/worktree 零参数注册位（accepts_args 命令仍需一个 handler 字段）：输出用法。"""
    ui.println(WORKTREE_USAGE_TEXT)


async def handle_worktree(ui: UI, args: str) -> None:
    """/worktree 入口：解析子命令与参数并分发（F24-F28）。"""
    accessor = ui.worktree_accessor()
    if accessor is None:
        ui.error("worktree 功能未启用（当前目录不是 git 仓库根，或管理器初始化失败）")
        return
    pieces = args.split()
    subcommand = pieces[0].lower() if pieces else ""
    if not subcommand or subcommand == "help":
        ui.println(WORKTREE_USAGE_TEXT)
        return
    if subcommand == "create":
        if len(pieces) < 2:
            ui.error("用法: /worktree create <slug>")
            return
        path, branch = await accessor.create(pieces[1])
        ui.println(f"Worktree 已创建: {path} (分支 {branch})")
        return
    if subcommand == "list":
        _print_worktree_list(ui, accessor)
        return
    if subcommand == "enter":
        if len(pieces) < 2:
            ui.error("用法: /worktree enter <slug>")
            return
        slug = pieces[1]
        path = await accessor.enter(slug)
        ui.println(f"已进入 {slug}: {path}（后续工具调用以该目录为基准）")
        return
    if subcommand == "exit":
        remove = "--remove" in pieces
        discard = "--discard" in pieces
        removed = await accessor.exit("remove" if remove else "keep", discard)
        message = "已退出 worktree 会话"
        if removed:
            message += "，worktree 已删除"
        ui.println(message)
        return
    if subcommand == "remove":
        if len(pieces) < 2:
            ui.error("用法: /worktree remove <slug> [--discard]")
            return
        slug = pieces[1]
        discard = "--discard" in pieces
        await accessor.remove(slug, discard)
        ui.println(f"已删除 worktree: {slug}")
        return
    ui.error(
        f"未知子命令: {subcommand}（可用: create / list / enter / exit / remove）"
    )


def _print_worktree_list(ui: UI, accessor: WorktreeAccessor) -> None:
    """/worktree list：逐行 `<name>  <path>  <branch>  [标记]`（F25）。"""
    items = accessor.list()
    if not items:
        ui.println("没有活跃的 worktree（用 /worktree create <slug> 创建）")
        return
    lines = []
    for item in items:
        marks: list[str] = []
        if item.active:
            marks.append("active")
        if item.manual:
            marks.append("manual")
        suffix = f"  [{','.join(marks)}]" if marks else ""
        lines.append(f"  {item.name}  {item.path}  {item.branch}{suffix}")
    ui.println("\n".join(lines))


__all__ = ["WORKTREE_USAGE_TEXT", "handle_worktree"]
