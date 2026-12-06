"""Advanced Word OOXML insertion, kept separate from normal text/format tools."""
from __future__ import annotations

from typing import Any

from . import A, S, Tool, ToolError, get_str
from .office import queue, word_session


def run_sync(action: str, args: dict, ctx: Any) -> str:
    word_session(ctx)
    if action != "insert":
        raise ToolError(f"неизвестное действие word_ooxml: {action}")
    fragment = get_str(args, "ooxml")
    if not fragment:
        raise ToolError("нужен ooxml")
    location = get_str(args, "location") or "End"
    queue(ctx, {"op": "insert_ooxml", "target": get_str(args, "target") or "selection",
                "ooxml": fragment, "location": location})
    return "OOXML-фрагмент добавлен (Word может отклонить сложный пакет)"


async def handler(action: str, args: dict, ctx: Any) -> str:
    import asyncio

    return await asyncio.to_thread(run_sync, action, args, ctx)


def register(reg: Any, app: Any) -> None:
    def available() -> bool:
        bridge = getattr(app, "office_bridge", None)
        return bool(bridge is not None and bridge.current() is not None)

    reg.add(Tool(
        "word_ooxml",
        "Вставка OOXML в Word. Принимает полный flat OPC-пакет (pkg:package) или "
        "WordprocessingML-фрагмент w:p/w:tbl/w:r; фрагмент упаковывается в пакет текущего "
        "документа. Обычный текст/формат/таблицы — через word_text, word_format, word_table.",
        {"insert": A("Вставляю OOXML в Word")},
        {"ooxml": S("WordprocessingML-фрагмент"), "target": S("locator"),
         "location": S("Start/End")},
        handler, available=available, timeout=30))
