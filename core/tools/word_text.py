"""Word text operations: insert, replace, delete, paragraphs, search/select."""
from __future__ import annotations

from typing import Any

from . import A, B, I, S, Tool, ToolError, get_bool, get_str
from .office import queue, word_session


def run_sync(action: str, args: dict, ctx: Any) -> str:
    word_session(ctx)
    if action == "replace":
        queue(ctx, {"op": "replace_selection", "target": get_str(args, "target") or "selection",
                    "text": get_str(args, "text")})
    elif action == "insert":
        queue(ctx, {"op": "insert_after", "target": get_str(args, "target") or "selection",
                    "text": get_str(args, "text")})
    elif action == "paragraph":
        queue(ctx, {"op": "insert_paragraph", "text": get_str(args, "text"),
                    "target": get_str(args, "target") or "document",
                    "location": get_str(args, "location") or "End"})
    elif action in ("delete", "clear"):
        queue(ctx, {"op": "delete_selection" if action == "delete" else "clear",
                    "target": get_str(args, "target") or "selection"})
    elif action == "search_select":
        queue(ctx, {"op": "search_select", "text": get_str(args, "text"),
                    "options": args.get("options") or {}, "index": args.get("index") or 0,
                    "forms": bool(args.get("forms", True)), "occurrence": args.get("occurrence")})
    else:
        raise ToolError(f"неизвестное действие word_text: {action}")
    return "операция текста Word добавлена"


async def handler(action: str, args: dict, ctx: Any) -> str:
    import asyncio

    return await asyncio.to_thread(run_sync, action, args, ctx)


def register(reg: Any, app: Any) -> None:
    def available() -> bool:
        bridge = getattr(app, "office_bridge", None)
        return bool(bridge is not None and bridge.current() is not None)

    reg.add(Tool(
        "word_text",
        "Текст открытого Word: replace/insert/paragraph/delete/clear, поиск и выделение. "
        "paragraph без target пишет в конец документа; insert/replace работают с target или выделением. "
        "search_select: для падежей передай forms=true и occurrence=N (с 1); он выделяет слово целиком. "
        "Для шрифта/цвета используй word_format, для OOXML — word_ooxml.",
        {"replace": A("Заменяю текст Word"), "insert": A("Вставляю текст Word"),
         "paragraph": A("Добавляю абзац Word"), "delete": A("Удаляю выделение Word"),
         "clear": A("Очищаю выделение Word"), "search_select": A("Ищу и выделяю в Word")},
        {"text": S("текст"), "target": S("locator: selection, document, paragraph:N"),
         "location": S("Start/End"), "index": I("номер вхождения, с 1; для «второго» — 2"),
         "occurrence": I("номер вхождения, с 1; для «второго» — 2"),
         "forms": {"type": "boolean", "description": "искать словоформы по основе (по умолчанию true)"},
         "options": {"type": "object", "description": "параметры Word search"}},
        handler, available=available, timeout=30))
