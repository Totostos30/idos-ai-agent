"""Anthropic Messages API for user-defined providers: request conversion, SSE streaming and parsing.

The agent speaks the OpenAI chat-completions shape (system/user/assistant/tool messages, function
tools). This module translates that shape to Anthropic's Messages API and back, so a custom
provider of kind "anthropic" behaves like any other model for the router and the agent.
"""
from __future__ import annotations

import asyncio
import json
import logging
import socket
import uuid
from typing import Any, Callable

from . import llm

log = logging.getLogger("idos.anthropic")

FINISH = {"end_turn": "stop", "stop_sequence": "stop", "tool_use": "tool_calls",
          "max_tokens": "length", "refusal": "content_filter"}
ERROR_STATUS = {"authentication_error": 401, "permission_error": 403, "not_found_error": 404,
                "rate_limit_error": 429, "overloaded_error": 429, "invalid_request_error": 400,
                "api_error": 500}


def _text(content: Any) -> str:
    """Plain text out of an OpenAI content string or a list of text parts."""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") in (None, "text", "input_text"):
                parts.append(str(item.get("text") or ""))
        return "\n".join(part for part in parts if part)
    return str(content)


def _image_block(part: dict) -> dict | None:
    raw = part.get("image_url")
    url = raw.get("url") if isinstance(raw, dict) else raw
    url = str(url or "").strip()
    if url.startswith("data:"):
        header, _, data = url.partition(",")
        media = header[5:].split(";", 1)[0] or "image/png"
        if ";base64" not in header or not data:
            return None
        return {"type": "image", "source": {"type": "base64", "media_type": media, "data": data}}
    if url.startswith(("http://", "https://")):
        return {"type": "image", "source": {"type": "url", "url": url}}
    return None


def _user_blocks(content: Any) -> list[dict]:
    if not isinstance(content, list):
        text = _text(content)
        return [{"type": "text", "text": text}] if text else []
    blocks: list[dict] = []
    for part in content:
        if isinstance(part, str):
            if part:
                blocks.append({"type": "text", "text": part})
            continue
        if not isinstance(part, dict):
            continue
        kind = part.get("type")
        if kind in (None, "text", "input_text"):
            text = str(part.get("text") or "")
            if text:
                blocks.append({"type": "text", "text": text})
        elif kind == "image_url":
            block = _image_block(part)
            if block:
                blocks.append(block)
    return blocks


def _tool_use_id(call: dict, used: set[str]) -> str:
    call_id = str(call.get("id") or "").strip()
    if not call_id or call_id in used:
        call_id = "call_" + uuid.uuid4().hex[:12]
    used.add(call_id)
    return call_id


def _tool_choice(value: Any) -> Any:
    if value in (None, "", "auto"):
        return {"type": "auto"} if value == "auto" else None
    if value in ("required", "any"):
        return {"type": "any"}
    if value == "none":
        return None
    if isinstance(value, dict):
        if value.get("type") == "function":
            name = (value.get("function") or {}).get("name")
            return {"type": "tool", "name": str(name)} if name else None
        if value.get("type") == "tool" and value.get("name"):
            return {"type": "tool", "name": str(value["name"])}
    return None


def _merge(messages: list[dict], role: str, blocks: list[dict]) -> None:
    """Append blocks to the last message when roles match (Anthropic wants alternating turns)."""
    if not blocks:
        return
    if messages and messages[-1]["role"] == role:
        messages[-1]["content"].extend(blocks)
    else:
        messages.append({"role": role, "content": list(blocks)})


def build_payload(model: str, messages: list[dict], *, tools: list[dict] | None = None,
                  max_tokens: int = 1200, temperature: float | None = None,
                  params: dict | None = None, tool_choice: Any = None,
                  stream: bool = False) -> dict[str, Any]:
    """OpenAI-shaped messages → Anthropic Messages API payload."""
    system_parts: list[str] = []
    converted: list[dict] = []
    used_ids: set[str] = set()
    for message in messages or []:
        if not isinstance(message, dict):
            continue
        role = str(message.get("role") or "user")
        content = message.get("content")
        if role in ("system", "developer"):
            text = _text(content)
            if text:
                system_parts.append(text)
            continue
        if role == "tool":
            block = {"type": "tool_result",
                     "tool_use_id": str(message.get("tool_call_id") or message.get("tool_use_id") or ""),
                     "content": _text(content)}
            _merge(converted, "user", [block])
            continue
        if role == "assistant":
            blocks: list[dict] = []
            text = _text(content)
            if text:
                blocks.append({"type": "text", "text": text})
            for call in message.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                function = call.get("function") or {}
                name = str(function.get("name") or "")
                if not name:
                    continue
                arguments = function.get("arguments")
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments or "{}")
                    except ValueError:
                        arguments = {}
                blocks.append({"type": "tool_use", "id": _tool_use_id(call, used_ids), "name": name,
                               "input": arguments if isinstance(arguments, dict) else {}})
            _merge(converted, "assistant", blocks)
            continue
        _merge(converted, "user", _user_blocks(content))

    if not converted:
        converted = [{"role": "user", "content": [{"type": "text", "text": _text(messages)}]}]
    payload: dict[str, Any] = {}
    payload.update(params or {})
    payload.update({"model": model, "max_tokens": max(int(max_tokens or 1200), 1), "messages": converted})
    if system_parts:
        payload["system"] = "\n\n".join(system_parts)
    if temperature is not None:
        payload["temperature"] = temperature
    if tools:
        payload["tools"] = []
        for tool in tools:
            function = tool.get("function") if isinstance(tool, dict) else None
            if not isinstance(function, dict) or not function.get("name"):
                continue
            payload["tools"].append({
                "name": str(function["name"]),
                "description": str(function.get("description") or ""),
                "input_schema": function.get("parameters") or {"type": "object", "properties": {}},
            })
        choice = _tool_choice(tool_choice)
        if choice:
            payload["tool_choice"] = choice
    if stream:
        payload["stream"] = True
    return payload


def stream_error(event: dict) -> llm.HTTPError:
    err = event.get("error") if isinstance(event.get("error"), dict) else event
    kind = str(err.get("type") or "")
    message = str(err.get("message") or kind or "ошибка Anthropic")
    return llm.HTTPError(ERROR_STATUS.get(kind, 400), message, {}, json.dumps(event, ensure_ascii=False)[:4000])


def _usage(data: dict) -> dict:
    source = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    prompt = int(source.get("input_tokens") or source.get("prompt_tokens") or 0)
    completion = int(source.get("output_tokens") or source.get("completion_tokens") or 0)
    usage = dict(source)
    if prompt or completion:
        usage.setdefault("prompt_tokens", prompt)
        usage.setdefault("completion_tokens", completion)
        usage["total_tokens"] = prompt + completion
    return usage


class StreamAccumulator:
    """Anthropic SSE events → llm.Completion (text deltas are returned as they arrive)."""

    def __init__(self) -> None:
        self.parts: list[str] = []
        self.calls: dict[int, dict[str, str]] = {}
        self.finish = ""
        self.usage: dict = {}
        self.model = ""

    def feed(self, event: dict) -> str:
        kind = event.get("type")
        if kind == "message_start":
            message = event.get("message") or {}
            self.model = str(message.get("model") or self.model)
            self.usage.update(_usage(message))
            return ""
        if kind == "content_block_start":
            index = int(event.get("index") or 0)
            block = event.get("content_block") or {}
            if block.get("type") == "tool_use":
                self.calls[index] = {"id": str(block.get("id") or ""), "name": str(block.get("name") or ""),
                                     "arguments": ""}
            return ""
        if kind == "content_block_delta":
            index = int(event.get("index") or 0)
            delta = event.get("delta") or {}
            if delta.get("type") == "text_delta":
                text = str(delta.get("text") or "")
                if text:
                    self.parts.append(text)
                    return text
            elif delta.get("type") == "input_json_delta":
                slot = self.calls.setdefault(index, {"id": "", "name": "", "arguments": ""})
                slot["arguments"] += str(delta.get("partial_json") or "")
            return ""
        if kind == "message_delta":
            delta = event.get("delta") or {}
            reason = delta.get("stop_reason")
            if reason:
                self.finish = FINISH.get(str(reason), str(reason))
            self.usage.update(_usage(event))
            return ""
        if kind == "error":
            raise stream_error(event)
        return ""

    def result(self) -> llm.Completion:
        calls = [{"id": slot["id"] or "call_" + uuid.uuid4().hex[:12], "name": slot["name"],
                  "arguments": slot["arguments"] or "{}"}
                 for _, slot in sorted(self.calls.items()) if slot["name"]]
        usage = dict(self.usage)
        prompt = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
        completion = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
        if prompt or completion:
            usage["prompt_tokens"] = prompt
            usage["completion_tokens"] = completion
            usage["total_tokens"] = prompt + completion
        return llm.Completion(text="".join(self.parts), tool_calls=calls, finish_reason=self.finish,
                              usage=usage, model=self.model)


def parse_response(data: Any) -> llm.Completion:
    if not isinstance(data, dict):
        raise llm.HTTPError(502, "пустой ответ модели")
    if data.get("error"):
        raise stream_error(data)
    accumulator = StreamAccumulator()
    accumulator.model = str(data.get("model") or "")
    accumulator.usage = _usage(data)
    accumulator.finish = FINISH.get(str(data.get("stop_reason") or ""), str(data.get("stop_reason") or ""))
    for block in data.get("content") or []:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text":
            accumulator.parts.append(str(block.get("text") or ""))
        elif block.get("type") == "tool_use":
            call_id = str(block.get("id") or "call_" + uuid.uuid4().hex[:12])
            accumulator.calls[len(accumulator.calls)] = {
                "id": call_id, "name": str(block.get("name") or ""),
                "arguments": json.dumps(block.get("input") or {}, ensure_ascii=False)}
    return accumulator.result()


async def stream_chat(url: str, headers: dict, payload: dict, timeout: float = 120.0,
                      on_text: Callable[[str], Any] | None = None, cancel: Any = None,
                      proxy: str = "") -> tuple[llm.Completion, dict]:
    """POST stream=true; text deltas are delivered on the event loop; mirrors llm.stream_chat."""
    loop = asyncio.get_running_loop()
    holder: dict[str, Any] = {}

    def deliver(text: str) -> None:
        if on_text is not None:
            try:
                on_text(text)
            except Exception:  # noqa: BLE001
                log.exception("on_text failed")

    def work() -> tuple[llm.Completion, dict]:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        response = llm.open_request(url, body, {**headers, "Accept": "text/event-stream"}, "POST", timeout, proxy=proxy)
        holder["response"] = response
        response_headers = llm.headers_dict(response.headers)
        accumulator = StreamAccumulator()
        try:
            with response:
                if "text/event-stream" not in response_headers.get("content-type", ""):
                    completion = parse_response(json.loads(response.read().decode("utf-8") or "{}"))
                    if completion.text:
                        loop.call_soon_threadsafe(deliver, completion.text)
                    return completion, response_headers
                for data in llm.iter_sse(response):
                    if cancel is not None and cancel.is_set():
                        raise llm.Cancelled()
                    try:
                        event = json.loads(data)
                    except ValueError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    text = accumulator.feed(event)
                    if text:
                        loop.call_soon_threadsafe(deliver, text)
        except (llm.Cancelled, llm.HTTPError):
            raise
        except ValueError as exc:
            raise llm.HTTPError(502, f"неверный ответ: {exc}", response_headers) from None
        except (socket.timeout, TimeoutError, ConnectionError, OSError) as exc:
            if cancel is not None and cancel.is_set():
                raise llm.Cancelled() from None
            raise llm.NetworkError(f"поток прерван: {exc}") from None
        return accumulator.result(), response_headers

    task = asyncio.ensure_future(asyncio.to_thread(work))
    while True:
        done, _ = await asyncio.wait({task}, timeout=0.2)
        if done:
            return task.result()
        if cancel is not None and cancel.is_set():
            response = holder.get("response")
            if response is not None:
                try:
                    response.close()
                except Exception:  # noqa: BLE001
                    pass
            task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
            raise llm.Cancelled()
