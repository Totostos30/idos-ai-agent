"""Self-description tool: ask for the full action/parameter list of one tool.

The model must not invent operation names or arguments. When it is unsure, it
calls ``tool_help describe name=word_media`` and gets the exact schema that the
host will accept.
"""
from __future__ import annotations

import json
from typing import Any

from . import A, S, SUMMARY, Tool, ToolError, get_str


def _registry(ctx: Any):
    registry = getattr(getattr(ctx, "app", None), "tools", None)
    if registry is None:
        raise ToolError("реестр инструментов недоступен")
    return registry


def run_sync(action: str, args: dict, ctx: Any) -> str:
    registry = _registry(ctx)
    available = registry._available()
    if action == "list":
        lines = []
        for name in sorted(available):
            lines.append(f"{name} — {SUMMARY.get(name) or available[name].description[:100]}")
        return "\n".join(lines) or "инструментов нет"
    if action == "describe":
        name = get_str(args, "name").strip()
        tool = available.get(name)
        if tool is None:
            raise ToolError(f"инструмент «{name}» недоступен; вызови tool_help list")
        actions = {key: {"label": value.label, "kind": value.kind} for key, value in tool.actions.items()}
        schema = tool.schema()
        return (f"instrument: {name}\n"
                f"description: {tool.description}\n"
                f"actions:\n{json.dumps(actions, ensure_ascii=False, indent=2)}\n"
                f"parameters:\n{json.dumps(schema['function']['parameters'], ensure_ascii=False, indent=2)}")
    raise ToolError(f"неизвестное действие tool_help: {action}")


async def handler(action: str, args: dict, ctx: Any) -> str:
    import asyncio

    return await asyncio.to_thread(run_sync, action, args, ctx)


def register(reg: Any, app: Any) -> None:
    reg.add(Tool(
        "tool_help",
        "Справка по инструментам. Если не знаешь точное действие или аргумент — НЕ придумывай: "
        "вызови tool_help describe name=word_media (или другой инструмент) и используй только "
        "перечисленные actions/parameters. tool_help list покажет доступные инструменты.",
        {"list": A("Смотрю список инструментов", "read"),
         "describe": A("Читаю справку по {name}", "read")},
        {"name": S("имя инструмента, например word_media")},
        handler, timeout=10))
