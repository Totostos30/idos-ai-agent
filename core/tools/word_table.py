"""Word table operations."""
from __future__ import annotations

import json
from typing import Any

from . import A, B, I, S, Tool, ToolError, get_int, get_str
from .office import queue, word_session


def run_sync(action: str, args: dict, ctx: Any) -> str:
    word_session(ctx)
    table = get_str(args, "table") or "table:0"
    if action == "create":
        queue(ctx, {"op": "create_table", "rows": get_int(args, "rows", 2) or 2,
                    "cols": get_int(args, "cols", 2) or 2, "values": args.get("values"),
                    "style": get_str(args, "style")})
    elif action == "set_cell":
        queue(ctx, {"op": "table_set_cell", "table": table, "row": get_int(args, "row", 0) or 0,
                    "col": get_int(args, "col", 0) or 0, "text": get_str(args, "text")})
    elif action == "add_row":
        queue(ctx, {"op": "table_add_row", "table": table, "count": get_int(args, "count", 1) or 1,
                    "location": get_str(args, "location") or "End", "values": args.get("values")})
    elif action == "add_column":
        queue(ctx, {"op": "table_add_column", "table": table, "count": get_int(args, "count", 1) or 1,
                    "location": get_str(args, "location") or "End", "values": args.get("values")})
    elif action == "merge":
        queue(ctx, {"op": "table_merge", "table": table, "top": get_int(args, "top", 0) or 0,
                    "left": get_int(args, "left", 0) or 0, "bottom": get_int(args, "bottom", 0) or 0,
                    "right": get_int(args, "right", 0) or 0})
    elif action == "format":
        queue(ctx, {"op": "table_format", "table": table, "style": get_str(args, "style") or "",
                    "shading": get_str(args, "shading") or "", "alignment": get_str(args, "alignment") or ""})
    elif action == "delete":
        queue(ctx, {"op": "delete_table", "table": table})
    else:
        raise ToolError(f"неизвестное действие word_table: {action}")
    return "операция с таблицей добавлена"


async def handler(action: str, args: dict, ctx: Any) -> str:
    import asyncio

    return await asyncio.to_thread(run_sync, action, args, ctx)


def register(reg: Any, app: Any) -> None:
    def available() -> bool:
        bridge = getattr(app, "office_bridge", None)
        return bool(bridge is not None and bridge.current() is not None)

    reg.add(Tool(
        "word_table",
        "Работа с таблицами открытого Word. create — вставить таблицу (values — 2D-массив); set_cell — "
        "записать текст в ячейку table:N row/col (нумерация с нуля); add_row/add_column — добавить строки/"
        "столбцы; merge — объединить диапазон; format — стиль, заливка, выравнивание; delete — удалить "
        "таблицу. table:last адресует последнюю таблицу, только что созданную в этом же запросе.",
        {"create": A("Создаю таблицу Word"), "set_cell": A("Пишу ячейку таблицы Word"),
         "add_row": A("Добавляю строку таблицы"), "add_column": A("Добавляю столбец таблицы"),
         "merge": A("Объединяю ячейки"), "format": A("Форматирую таблицу"), "delete": A("Удаляю таблицу")},
        {"table": S("table:N или last_table"), "rows": I("строк"), "cols": I("столбцов"),
         "values": {"type": "array", "description": "2D-массив значений"},
         "row": I("строка"), "col": I("столбец"), "text": S("текст"), "count": I("сколько"),
         "location": S("Start/End"), "top": I("верхняя строка"), "left": I("левый столбец"),
         "bottom": I("нижняя строка"), "right": I("правый столбец"), "style": S("стиль таблицы"),
         "shading": S("цвет заливки"), "alignment": S("Left/Centered/Right")},
        handler, available=available, timeout=30))
