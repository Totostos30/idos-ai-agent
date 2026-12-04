"""Word layout operations: headers/footers and breaks."""
from __future__ import annotations

from typing import Any

from . import A, S, Tool, ToolError, get_str
from .office import queue, word_session


def run_sync(action: str, args: dict, ctx: Any) -> str:
    word_session(ctx)
    if action == "header_footer":
        queue(ctx, {"op": "header_footer", "part": get_str(args, "part") or "header",
                    "type": get_str(args, "type") or "Primary", "text": get_str(args, "text")})
    elif action == "page_break":
        queue(ctx, {"op": "page_break", "target": get_str(args, "target") or "selection"})
    elif action == "section_break":
        queue(ctx, {"op": "section_break", "target": get_str(args, "target") or "selection"})
    else:
        raise ToolError(f"неизвестное действие word_layout: {action}")
    return "layout-операция Word добавлена"


async def handler(action: str, args: dict, ctx: Any) -> str:
    import asyncio

    return await asyncio.to_thread(run_sync, action, args, ctx)


def register(reg: Any, app: Any) -> None:
    def available() -> bool:
        bridge = getattr(app, "office_bridge", None)
        return bool(bridge is not None and bridge.current() is not None)

    reg.add(Tool(
        "word_layout",
        "Структура страницы Word. header_footer — заменить текст основного/первого/чётного колонтитула; "
        "page_break — начать новую страницу; section_break — новый раздел (для разных колонтитулов/полей). "
        "Не используй для простого абзаца — это word paragraph.",
        {"header_footer": A("Меняю колонтитул Word"), "page_break": A("Вставляю разрыв страницы"),
         "section_break": A("Вставляю разрыв секции")},
        {"part": S("header/footer"), "type": S("Primary/FirstPage/EvenPages"), "text": S("текст"),
         "target": S("locator")},
        handler, available=available, timeout=30))
