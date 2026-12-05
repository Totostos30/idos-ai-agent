"""Word images, charts (as pictures) and text boxes."""
from __future__ import annotations

import base64
import pathlib
from typing import Any

from . import A, I, S, Tool, ToolError, get_str
from .office import queue, word_session


def _image(path: str) -> str:
    from .files import resolve
    from .. import config

    file = resolve(path)
    if not file.is_file():
        raise ToolError(f"файл не найден: {file}")
    if not (file.resolve().is_relative_to(config.WORKSPACE.resolve())):
        raise ToolError("изображение берите из agent-workspace")
    if file.stat().st_size > 8 * 1024 * 1024:
        raise ToolError("изображение больше 8 МБ")
    return base64.b64encode(file.read_bytes()).decode()


def _json(value: Any, default: Any) -> Any:
    if isinstance(value, (list, dict)):
        return value
    try:
        import json

        return json.loads(value) if value else default
    except (TypeError, ValueError):
        return default


def run_sync(action: str, args: dict, ctx: Any) -> str:
    word_session(ctx)
    # «В конец документа» is the normal request. Only an explicit target
    # (selection/paragraph) puts media at the current cursor.
    target = get_str(args, "target") or "document"
    if action == "image":
        path = get_str(args, "path")
        data = get_str(args, "data")
        if path:
            data = _image(path)
        if not data:
            raise ToolError("нужен path (в agent-workspace) или data base64")
        queue(ctx, {"op": "insert_image", "target": target, "data": data,
                    "location": get_str(args, "location") or "End"})
    elif action == "chart":
        queue(ctx, {"op": "insert_chart", "target": target, "type": get_str(args, "type") or "bar",
                    "title": get_str(args, "title"), "labels": _json(args.get("labels"), []),
                    "values": _json(args.get("values"), []),
                    "location": get_str(args, "location") or "End"})
    elif action == "textbox":
        queue(ctx, {"op": "insert_textbox", "target": target, "text": get_str(args, "text")})
    else:
        raise ToolError(f"неизвестное действие word_media: {action}")
    return "медиа-операция Word добавлена"


async def handler(action: str, args: dict, ctx: Any) -> str:
    import asyncio

    return await asyncio.to_thread(run_sync, action, args, ctx)


def register(reg: Any, app: Any) -> None:
    def available() -> bool:
        bridge = getattr(app, "office_bridge", None)
        return bool(bridge is not None and bridge.current() is not None)

    reg.add(Tool(
        "word_media",
        "Медиа в открытом Word. image — вставить PNG/JPG из agent-workspace (path) или base64; "
        "chart — диаграмма-картинка bar/line/pie по labels/values (это изображение, не нативный объект "
        "Word); textbox — плавающий текстовый блок (desktop Word). По умолчанию image/chart вставляются "
        "В КОНЕЦ ДОКУМЕНТА (target=document); укажи target=selection только если нужно у курсора. "
        "Для обычного абзаца с подписью используй word paragraph.",
        {"image": A("Вставляю изображение в Word"), "chart": A("Вставляю диаграмму в Word"),
         "textbox": A("Вставляю текстовый блок Word")},
        {"path": S("путь в agent-workspace"), "data": S("base64"), "target": S("locator"),
         "location": S("Start/End"), "type": S("bar/line/pie"), "title": S("заголовок"),
         "labels": S("JSON-массив подписей"), "values": S("JSON-массив чисел"), "text": S("текст")},
        handler, available=available, timeout=30))
