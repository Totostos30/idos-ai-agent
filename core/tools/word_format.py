"""Word formatting: character formatting, paragraph formatting and styles."""
from __future__ import annotations

from typing import Any

from . import A, B, S, Tool, ToolError, get_str
from .office import queue, word_session


def run_sync(action: str, args: dict, ctx: Any) -> str:
    word_session(ctx)
    target = get_str(args, "target") or "selection"
    if action == "text":
        attrs = {}
        for key in ("name", "size", "bold", "italic", "underline", "color",
                    "strike", "superscript", "subscript"):
            if args.get(key) is not None:
                attrs[key] = args[key]
        if not attrs:
            raise ToolError("нужен хотя бы один параметр шрифта")
        queue(ctx, {"op": "format_text", "target": target, "attrs": attrs})
    elif action == "paragraph":
        attrs = {}
        for key in ("alignment", "leftIndent", "rightIndent", "firstLineIndent", "spaceBefore",
                    "spaceAfter", "lineSpacing", "outlineLevel", "keepWithNext", "keepTogether",
                    "pageBreakBefore", "widowControl"):
            if args.get(key) is not None:
                attrs[key] = args[key]
        if not attrs:
            raise ToolError("нужен хотя бы один параметр абзаца")
        queue(ctx, {"op": "format_paragraph", "target": target, "attrs": attrs})
    elif action == "style":
        queue(ctx, {"op": "apply_style", "target": target, "style": get_str(args, "style")})
    else:
        raise ToolError(f"неизвестное действие word_format: {action}")
    return "операция форматирования Word добавлена"


async def handler(action: str, args: dict, ctx: Any) -> str:
    import asyncio

    return await asyncio.to_thread(run_sync, action, args, ctx)


def register(reg: Any, app: Any) -> None:
    def available() -> bool:
        bridge = getattr(app, "office_bridge", None)
        return bool(bridge is not None and bridge.current() is not None)

    reg.add(Tool(
        "word_format",
        "Формат открытого Word. text — шрифт, размер, цвет, bold/italic/underline; paragraph — "
        "выравнивание, отступы, интервалы, keepTogether; style — встроенный стиль (Заголовок 1/Heading1). "
        "target по умолчанию selection; для абзаца можно target=paragraph:N.",
        {"text": A("Форматирую текст Word"), "paragraph": A("Форматирую абзац Word"),
         "style": A("Применяю стиль Word")},
        {"target": S("locator"), "style": S("стиль"),
         "name": S("шрифт"), "size": {"type": "number"}, "bold": B("жирный"),
         "italic": B("курсив"), "underline": S("подчёркивание"), "color": S("цвет #RRGGBB"),
         "strike": B("зачёркивание"), "superscript": B("надстрочный"), "subscript": B("подстрочный"),
         "alignment": S("Left/Centered/Right/Justified"), "leftIndent": {"type": "number"},
         "rightIndent": {"type": "number"}, "firstLineIndent": {"type": "number"},
         "spaceBefore": {"type": "number"}, "spaceAfter": {"type": "number"},
         "lineSpacing": {"type": "number"}, "outlineLevel": {"type": "number"},
         "keepWithNext": B("не отрывать от следующего"), "keepTogether": B("не разрывать"),
         "pageBreakBefore": B("с новой страницы"), "widowControl": B("контроль висячих строк")},
        handler, available=available, timeout=30))
