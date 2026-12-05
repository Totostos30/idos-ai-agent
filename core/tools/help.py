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


RECIPES = {
    "image_with_caption": (
        "word_media action=image_block path=agent-workspace/projects/logo.png width_cm=5 "
        "caption=\"Подпись\". Один вызов; не комбинируй image + paragraph."
    ),
    "table_with_header": (
        "word_table action=create rows=3 cols=4 values=[[\"Товар\",\"Кол-во\",\"Цена\",\"Сумма\"],"
        "[\"Ноутбук\",\"2\",\"75000\",\"150000\"]] style=\"GridTable4_Accent1\"."
    ),
    "paragraph_at_end": (
        "word_text action=paragraph text=\"Текст\" target=document location=End. "
        "Не используй insert/selection для подписи под картинкой."
    ),
    "format_selected": (
        "word_format action=text target=selection bold=true color=\"#00008B\"; "
        "для абзаца — action=paragraph target=paragraph:N."
    ),
}


def run_sync(action: str, args: dict, ctx: Any) -> str:
    registry = _registry(ctx)
    available = registry._available()
    if action == "recipe":
        name = get_str(args, "name").strip()
        if not name:
            return "\n".join(f"{key}: {value}" for key, value in RECIPES.items())
        if name not in RECIPES:
            raise ToolError(f"нет рецепта «{name}»; доступны: {', '.join(RECIPES)}")
        return RECIPES[name]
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
        "перечисленные actions/parameters. tool_help recipe даёт готовые сценарии; list — список.",
        {"list": A("Смотрю список инструментов", "read"),
         "describe": A("Читаю справку по {name}", "read"),
         "recipe": A("Смотрю рецепт {name}", "read")},
        {"name": S("имя инструмента или рецепта, например word_media/image_with_caption")},
        handler, timeout=10))
