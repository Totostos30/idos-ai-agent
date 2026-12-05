"""Excel operations through the Office task pane."""
from __future__ import annotations

from typing import Any

from . import A, S, Tool, ToolError, get_str
from .office import queue, _session


def run_sync(action: str, args: dict, ctx: Any) -> str:
    _bridge, session = _session(ctx)
    if str(getattr(session, "host", "")).lower() not in ("excel", "workbook"):
        raise ToolError("sheet доступен только в Excel")
    if action == "set_cell":
        cell = get_str(args, "cell").strip()
        if not cell:
            raise ToolError("нужна ячейка, например A1")
        queue(ctx, {"op": "set_cell", "cell": cell, "value": get_str(args, "value")})
        return f"запись {cell} добавлена"
    raise ToolError(f"неизвестное действие sheet: {action}")


async def handler(action: str, args: dict, ctx: Any) -> str:
    import asyncio

    return await asyncio.to_thread(run_sync, action, args, ctx)


def register(reg: Any, app: Any) -> None:
    def available() -> bool:
        bridge = getattr(app, "office_bridge", None)
        return bool(bridge is not None and bridge.current() is not None)

    reg.add(Tool(
        "sheet",
        "Excel: записать значение в ячейку открытого листа. Для чтения используй office read; "
        "для Word — word_*, для PowerPoint — slides. Аргументы: cell (например A1), value.",
        {"set_cell": A("Пишу в ячейку {cell}")},
        {"cell": S("ячейка, например A1"), "value": S("значение")},
        handler, available=available, timeout=30))
