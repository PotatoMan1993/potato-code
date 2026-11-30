"""anthropic 适配器单测：上下文超长错误被包装成哨兵异常投递到事件流。"""

from __future__ import annotations

from types import SimpleNamespace

import anthropic
import httpx
import pytest

from potatocode.config import ProviderConfig
from potatocode.llm import PromptTooLongError, Request, StreamEvent
from potatocode.llm.anthropic_provider import AnthropicProvider


def _bad_request(message: str) -> anthropic.BadRequestError:
    """构造真实的 anthropic 400 异常（带 httpx 响应，供 status_code 判定）。"""
    response = httpx.Response(400, request=httpx.Request("POST", "https://api.anthropic.com"))
    return anthropic.BadRequestError(message, response=response, body=None)


def _server_error() -> anthropic.InternalServerError:
    """构造真实的 anthropic 500 异常（非上下文超长）。"""
    response = httpx.Response(500, request=httpx.Request("POST", "https://api.anthropic.com"))
    return anthropic.InternalServerError("内部错误", response=response, body=None)


class _RaisingStream:
    """模拟 SDK 的流式上下文管理器：进入时抛出预置异常。"""

    def __init__(self, err: Exception) -> None:
        self._err = err

    async def __aenter__(self):
        raise self._err

    async def __aexit__(self, *exc_info) -> bool:
        return False


class _FakeMessages:
    """模拟 client.messages：stream() 返回一个立刻抛错的上下文管理器。"""

    def __init__(self, err: Exception) -> None:
        self._err = err

    def stream(self, **kwargs) -> _RaisingStream:
        return _RaisingStream(self._err)


class _FakeClient:
    """模拟 AsyncAnthropic 客户端，只提供 messages.stream。"""

    def __init__(self, err: Exception) -> None:
        self.messages = _FakeMessages(err)


def _provider(err: Exception) -> AnthropicProvider:
    """构造一个把 SDK 异常固定为 err 的适配器。"""
    cfg = ProviderConfig(name="t", protocol="anthropic", api_key="test", model="m")
    provider = AnthropicProvider(cfg)
    provider._client = _FakeClient(err)  # type: ignore[assignment]
    return provider


async def _collect(provider: AnthropicProvider) -> list[StreamEvent]:
    """消费一轮事件流（异常会走 err 事件，不向外抛）。"""
    return [ev async for ev in provider.stream(Request())]


async def test_anthropic_wraps_prompt_too_long():
    """400 + 'prompt is too long' → 包装成 PromptTooLongError，原异常留在 __cause__。"""
    original = _bad_request("prompt is too long: 300000 tokens > 200000 maximum")
    events = await _collect(_provider(original))

    err = events[-1].err
    assert isinstance(err, PromptTooLongError)
    assert err.__cause__ is original


async def test_anthropic_does_not_wrap_other_errors():
    """鉴权 / 服务端错误不被误判为上下文超长。"""
    original = _server_error()
    events = await _collect(_provider(original))

    err = events[-1].err
    assert err is original
    assert not isinstance(err, PromptTooLongError)


async def test_anthropic_400_without_marker_not_wrapped():
    """同为 400 但文案无关（参数非法）时不包装。"""
    original = _bad_request("invalid request: unknown model")
    events = await _collect(_provider(original))

    assert events[-1].err is original


@pytest.mark.parametrize("marker", ["prompt is too long", "context_length exceeded"])
async def test_anthropic_wraps_both_markers(marker: str):
    """两种常见文案都能识别。"""
    events = await _collect(_provider(_bad_request(marker)))
    assert isinstance(events[-1].err, PromptTooLongError)


async def test_anthropic_stream_yields_single_err_event():
    """出错时只投递一个 err 事件（不继续吐 done）。"""
    events: list[StreamEvent] = []
    async for ev in _provider(_bad_request("prompt is too long")).stream(Request()):
        events.append(ev)

    assert len(events) == 1
    assert events[0].err is not None


# ────────── tool_use 参数序列化（回归：中文被转成 \u 转义） ──────────


class _ToolUseStream:
    """模拟一次完整流：无文本增量，结束时给出带 tool_use 的 final_message。"""

    def __init__(self, final_message) -> None:
        self._final_message = final_message

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info) -> bool:
        return False

    def __aiter__(self):
        # 不吐任何 delta，直接走 final_message 分支
        return _EmptyAsyncIterator()

    async def get_final_message(self):
        return self._final_message


class _EmptyAsyncIterator:
    """空异步迭代器：`async for` 循环体一次都不执行。"""

    def __aiter__(self):
        return self

    async def __anext__(self):
        raise StopAsyncIteration


class _ToolUseMessages:
    """模拟 client.messages：stream() 返回预置 final_message 的流。"""

    def __init__(self, final_message) -> None:
        self._final_message = final_message

    def stream(self, **kwargs) -> _ToolUseStream:
        return _ToolUseStream(self._final_message)


class _ToolUseClient:
    def __init__(self, final_message) -> None:
        self.messages = _ToolUseMessages(final_message)


def _tool_use_final_message(tool_input: dict) -> SimpleNamespace:
    """构造 SDK 汇总消息的最小替身（只含 stream 读取的字段）。"""
    return SimpleNamespace(
        usage=SimpleNamespace(input_tokens=10, output_tokens=5),
        stop_reason="tool_use",
        content=[
            SimpleNamespace(type="tool_use", id="call-1", name="grep", input=tool_input),
        ],
    )


async def test_anthropic_tool_call_input_keeps_chinese_characters():
    """tool_use 参数序列化保留中文原字符，TUI 参数预览不显示 \\u 转义。"""
    cfg = ProviderConfig(name="t", protocol="anthropic", api_key="test", model="m")
    provider = AnthropicProvider(cfg)
    provider._client = _ToolUseClient(_tool_use_final_message({"pattern": "中文", "path": "src"}))  # type: ignore[assignment]

    calls = [ev.tool_calls[0] async for ev in provider.stream(Request()) if ev.tool_calls]

    assert calls[0].input == '{"pattern": "中文", "path": "src"}'
    assert "\\u" not in calls[0].input
