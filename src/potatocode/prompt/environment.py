"""环境信息：采集运行环境并渲染为系统提示的独立第二段（F2/N4/N5）。

环境信息不进缓存、不读任何环境变量；git 状态外调带短超时，失败降级留空。
"""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import date

# git 状态外调的超时上限（N4：快速且有界，不阻塞请求发起）
_GIT_TIMEOUT: float = 2.0

# git 状态只区分「干净 / 有改动」两档，不报具体文件数：会话过程中数量随时会变，
# 写死数字会让环境块在 prompt cache 里逐轮失效，也容易误导模型
GIT_STATUS_CLEAN = "干净"
GIT_STATUS_DIRTY = "'git status --porcelain' 显示有文件改动"


@dataclass
class Environment:
    """一次会话启动时采集的运行环境快照（F2）。"""

    working_dir: str = ""  # 工作目录（os.getcwd()）
    platform: str = ""  # 平台（sys.platform）
    date: str = ""  # 当前日期（ISO 格式）
    git_status: str = ""  # git 状态摘要；非 git 目录/取不到则留空
    version: str = ""  # 应用版本（从 agent 透传）
    model: str = ""  # 当前模型（provider.model）

    def render(self) -> str:
        """渲染为「环境信息」段：逐行 `Key: Value`，空值项省略。"""
        lines: list[str] = []
        if self.working_dir:
            lines.append(f"Working directory: {self.working_dir}")
        if self.platform:
            lines.append(f"Platform: {self.platform}")
        if self.date:
            lines.append(f"Date: {self.date}")
        if self.git_status:
            lines.append(f"Git status: {self.git_status}")
        if self.version:
            lines.append(f"Version: {self.version}")
        if self.model:
            lines.append(f"Model: {self.model}")
        return "\n".join(lines)


def _collect_git_status() -> str:
    """用一条 `git status --porcelain` 获取摘要；失败/非 git 目录返回空串。

    返回码非零、命令不存在、超时、OSError 一律降级为空串（N4）；不读环境变量（N5）。

    刻意不传 `text=True`：Windows 上本地编码多为 GBK，而 git 输出的是 UTF-8，
    解码失败会让 subprocess 的读取线程抛异常、`proc.stdout` 直接变成 None，
    随后 `.strip()` 触发 `AttributeError`（整轮对话被打断）。这里改为自己按
    UTF-8 容错解码，并显式判空，做到「拿不到就留空」而不影响主流程。
    """
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain"],
            capture_output=True,
            timeout=_GIT_TIMEOUT,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return ""
    if proc.returncode != 0 or not proc.stdout:  # stdout 为 None/empty：无可用输出
        return ""
    out = proc.stdout.decode("utf-8", errors="replace").strip()
    if not out:
        return GIT_STATUS_CLEAN
    return GIT_STATUS_DIRTY


def gather_environment(version: str, model: str) -> Environment:
    """采集运行环境（工作目录/平台/日期/git 状态/版本/模型），单项失败降级留空。"""
    try:
        working_dir = os.getcwd()
    except OSError:
        working_dir = ""

    return Environment(
        working_dir=working_dir,
        platform=sys.platform,
        date=date.today().isoformat(),  # TODO 在单会话过程中可能会变
        git_status=_collect_git_status(),  # TODO 在单会话过程中很可能会变
        version=version,
        model=model,
    )
