"""Word text and formatting operations (queued for the task pane)."""
from __future__ import annotations

import json
from typing import Any

from . import A, B, I, S, Tool, ToolError, get_str
from .office import queue, word_session


def run_sync(action: str, args: dict, ctx: Any) -> str:
    word_session(ctx)
    if action == "replace":
        queue(ctx, {"op": "replace_selection", "text": get_str(args, "text")})
    elif action == "insert":
        queue(ctx, {"op": "insert_after", "text": get_str(args, "text")})
    elif action == "paragraph":
        queue(ctx, {"op": "insert_paragraph", "text": get_str(args, "text"),
                    "location": get_str(args, "location") or "End"})
    elif action in ("delete", "clear"):
        queue(ctx, {"op": "delete_selection" if action == "delete" else "clear",
                    "target": get_str(args, "target") or "selection"})
    elif action == "format_text":
        attrs = {}
        for key in ("name", "size", "bold", "italic", "underline", "color", "highlight",
                    "strike", "superscript", "subscript"):
            if args.get(key) is not None:
                attrs[key] = args[key]
        if not attrs:
            raise ToolError("нужен хотя бы один параметр форматирования")
        queue(ctx, {"op": "format_text", "target": get_str(args, "target") or "selection", "attrs": attrs})
    elif action == "format_paragraph":
        attrs = {}
        for key in ("alignment", "leftIndent", "rightIndent", "firstLineIndent", "spaceBefore",
                    "spaceAfter", "lineSpacing", "outlineLevel", "keepWithNext", "keepTogether",
                    "pageBreakBefore", "widowControl"):
            if args.get(key) is not None:
                attrs[key] = args[key]
        if not attrs:
            raise ToolError("нужен хотя бы один параметр абзаца")
        queue(ctx, {"op": "format_paragraph", "target": get_str(args, "target") or "selection", "attrs": attrs})
    elif action == "style":
        queue(ctx, {"op": "apply_style", "target": get_str(args, "target") or "selection",
                    "style": get_str(args, "style")})
    elif action in ("search_select", "search_highlight"):
        queue(ctx, {"op": action, "text": get_str(args, "text"),
                    "options": args.get("options") or {}, "index": args.get("index") or 0,
                    "duration_ms": args.get("duration_ms") or 3000})
        if action == "search_highlight":
            return "временная подсветка добавлена: Word сам снимет её через несколько секунд"
    elif action == "ooxml":
        fragment = get_str(args, "ooxml")
        if not fragment:
            raise ToolError("нужен ooxml")
        queue(ctx, {"op": "insert_ooxml", "target": get_str(args, "target") or "selection",
                    "ooxml": fragment, "location": get_str(args, "location") or "End"})
    else:
        raise ToolError(f"неизвестное действие word: {action}")
    return "операция Word добавлена: применится в открытом документе"


async def handler(action: str, args: dict, ctx: Any) -> str:
    import asyncio

    return await asyncio.to_thread(run_sync, action, args, ctx)


def register(reg: Any, app: Any) -> None:
    def available() -> bool:
        bridge = getattr(app, "office_bridge", None)
        return bool(bridge is not None and bridge.current() is not None)

    reg.add(Tool(
        "word",
        "Изменение текста и оформления открытого Word. replace/insert/paragraph/delete/clear — текст; "
        "format_text — шрифт, размер, цвет, bold/italic/underline, highlight; format_paragraph — "
        "выравнивание, отступы, интервалы, keepTogether; style — встроенный стиль; search_select — "
        "найти и выделить; search_highlight — временная подсветка, сама снимется; не используй "
        "format_text.highlight для временной; ooxml — только fallback для того, чего нет в Word API "
        "(сложные поля, границы, фигуры). Для таблиц используй word_table, для картинок — word_media.",
        {"replace": A("Заменяю текст Word"), "insert": A("Вставляю текст Word"),
         "paragraph": A("Вставляю абзац Word"), "delete": A("Удаляю выделение Word"),
         "clear": A("Очищаю выделение Word"), "format_text": A("Форматирую текст Word"),
         "format_paragraph": A("Форматирую абзац Word"), "style": A("Применяю стиль Word"),
         "search_select": A("Ищу и выделяю в Word"), "search_highlight": A("Временно подсвечиваю в Word"),
         "ooxml": A("Вставляю OOXML в Word")},
        {"text": S("текст"), "target": S("locator"), "location": S("Start/End"), "style": S("стиль"),
         "duration_ms": I("временная подсветка, мс (по умолчанию 3000)"),
         "name": S("шрифт"), "size": {"type": "number"}, "bold": B("жирный"),
         "italic": B("курсив"), "underline": S("подчёркивание"), "color": S("цвет #RRGGBB"),
         "highlight": S("цвет выделения"), "strike": B("зачёркивание"),
         "superscript": B("надстрочный"), "subscript": B("подстрочный"),
         "alignment": S("Left/Centered/Right/Justified"), "leftIndent": {"type": "number"},
         "rightIndent": {"type": "number"}, "firstLineIndent": {"type": "number"},
         "spaceBefore": {"type": "number"}, "spaceAfter": {"type": "number"},
         "lineSpacing": {"type": "number"}, "outlineLevel": {"type": "number"},
         "keepWithNext": B("не отрывать от следующего"), "keepTogether": B("не разрывать"),
         "pageBreakBefore": B("с новой страницы"), "widowControl": B("контроль висячих строк"),
         "options": {"type": "object", "description": "параметры Word search"},
         "index": {"type": "number"}, "ooxml": S("OOXML-фрагмент")},
        handler, available=available, timeout=30))
