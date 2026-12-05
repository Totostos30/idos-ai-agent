"""Edit the Word/Excel/PowerPoint document that is currently open in the Office task pane.

Operations are queued in the active OfficeBridge session and returned to the
task pane after the agent finishes; Office.js applies them inside the live
document. This is deliberately separate from ``computer``/``windows``: the
agent must not drive Office through screenshots and clicks.
"""
from __future__ import annotations

import json
from typing import Any

from . import A, S, Tool, ToolError, get_str, need

SUPPORTED_OPS = {
    "replace_selection", "insert_after", "set_cell", "add_slide_text", "insert_paragraph",
    "delete_selection", "clear", "select", "format_text", "format_paragraph", "apply_style",
    "search_select", "create_table", "table_set_cell", "table_add_row", "table_add_column",
    "table_merge", "table_format", "delete_table", "insert_image", "resize_image", "insert_chart",
    "insert_textbox", "insert_ooxml", "page_break", "section_break", "header_footer", "comment",
    "track_changes", "style", "insert", "replace", "paragraph",
}


def _session(ctx: Any):
    bridge = getattr(getattr(ctx, "app", None), "office_bridge", None)
    if bridge is None:
        raise ToolError("надстройка Office не подключена: откройте панель Эйдоса в Word/Excel/PowerPoint")
    session = bridge.current()
    if session is None:
        raise ToolError("нет активного запроса из Office: действие доступно только из боковой панели Эйдоса")
    return bridge, session


def _host(session: Any) -> str:
    return str(getattr(session, "host", "") or "").lower()


def queue(ctx: Any, operation: dict) -> None:
    bridge, _session_obj = _session(ctx)
    bridge.queue(operation)


def word_session(ctx: Any):
    bridge, session = _session(ctx)
    if _host(session) != "word":
        raise ToolError("эта операция доступна только для Word")
    return bridge, session


def run_sync(action: str, args: dict, ctx: Any) -> str:
    bridge, session = _session(ctx)
    host = _host(session)
    if action == "apply":
        raw = get_str(args, "ops").strip()
        try:
            ops = json.loads(raw) if raw else []
        except ValueError as exc:
            raise ToolError("ops должен быть JSON-массивом операций") from exc
        if not isinstance(ops, list):
            raise ToolError("ops должен быть массивом")
        for op in ops:
            if not isinstance(op, dict) or not op.get("op"):
                raise ToolError("каждая операция должна быть объектом с op")
            if op["op"] not in SUPPORTED_OPS:
                raise ToolError(
                    f"неизвестная операция «{op['op']}». Не придумывай её. Доступны: "
                    + ", ".join(sorted(SUPPORTED_OPS))
                    + ". Для точного описания вызови tool_help describe name=word_media или другой инструмент.")
            bridge.queue(op)
        return f"добавлено операций: {len(ops)}"
    if action == "read":
        context = getattr(session, "context", {}) or {}
        return (f"host: {getattr(session, 'host', '')}\n"
                f"meta: {context.get('meta', '')}\n"
                f"text:\n{context.get('text', '')}")
    if action == "replace_selection":
        text = get_str(args, "text")
        if not text:
            raise ToolError("нужен text")
        if host == "powerpoint":
            op = {"op": "add_slide_text", "text": text}
        else:
            op = {"op": "replace_selection", "text": text}
        bridge.queue(op)
        return "операция замены выделения добавлена: применится в открытом документе"
    if action == "insert":
        text = get_str(args, "text")
        if not text:
            raise ToolError("нужен text")
        if host == "powerpoint":
            op = {"op": "add_slide_text", "text": text}
        else:
            op = {"op": "insert_after", "text": text}
        bridge.queue(op)
        return "операция вставки добавлена: применится в открытом документе"
    if action == "set_cell":
        if host not in ("excel", "workbook"):
            raise ToolError("set_cell доступен только в Excel")
        cell = get_str(args, "cell").strip()
        if not cell:
            raise ToolError("нужна ячейка, например A1")
        bridge.queue({"op": "set_cell", "cell": cell, "value": get_str(args, "value")})
        return f"операция записи {cell} добавлена: применится в открытом файле Excel"
    if action == "add_slide_text":
        if host != "powerpoint":
            raise ToolError("add_slide_text доступен только в PowerPoint")
        text = get_str(args, "text")
        if not text:
            raise ToolError("нужен text")
        bridge.queue({"op": "add_slide_text", "text": text})
        return "операция добавления текста на слайд добавлена"
    raise ToolError(f"неизвестное действие office: {action}")


async def handler(action: str, args: dict, ctx: Any) -> str:
    import asyncio

    return await asyncio.to_thread(run_sync, action, args, ctx)


def register(reg: Any, app: Any) -> None:
    def available() -> bool:
        bridge = getattr(app, "office_bridge", None)
        return bool(bridge is not None and bridge.current() is not None)

    reg.add(Tool(
        "office",
        "Открытый документ Office через боковую панель. read — вернуть контекст панели; "
        "apply — выполнить пакет операций (нужен для нескольких зависимых действий: создать таблицу, "
        "заполнить её и оформить в одном Word.run; для одной правки используй word/word_table); "
        "replace_selection/insert — текст, set_cell — Excel, add_slide_text — PowerPoint. "
        "Не используй computer, windows, OCR или скриншоты для правки Office.",
        {"read": A("Читаю контекст Office", "read"), "apply": A("Применяю пакет операций Office"),
         "replace_selection": A("Заменяю выделение в Office"),
         "insert": A("Вставляю текст в Office"),
         "set_cell": A("Пишу в ячейку {cell}"),
         "add_slide_text": A("Добавляю текст на слайд")},
        {"text": S("текст"), "cell": S("ячейка Excel, напр. A1"), "value": S("значение ячейки"),
         "ops": S("JSON-массив операций. Пример: [{\"op\":\"create_table\",\"rows\":2,\"cols\":2},"
                 "{\"op\":\"table_set_cell\",\"table\":\"last_table\",\"row\":0,\"col\":0,\"text\":\"A\"}]. "
                 "Порядок операций сохраняется.")},
        handler, available=available, timeout=30))
