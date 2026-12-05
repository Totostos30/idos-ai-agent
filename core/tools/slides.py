"""PowerPoint operations through the Office task pane."""
from __future__ import annotations

from typing import Any

from . import A, S, Tool, ToolError, get_str
from .office import queue, _session


def run_sync(action: str, args: dict, ctx: Any) -> str:
    _bridge, session = _session(ctx)
    if str(getattr(session, "host", "")).lower() != "powerpoint":
        raise ToolError("slides доступен только в PowerPoint")
    if action == "add_text":
        queue(ctx, {"op": "add_slide_text", "text": get_str(args, "text")})
        return "текст на слайд добавлен"
    raise ToolError(f"неизвестное действие slides: {action}")


async def handler(action: str, args: dict, ctx: Any) -> str:
    import asyncio

    return await asyncio.to_thread(run_sync, action, args, ctx)


def register(reg: Any, app: Any) -> None:
    def available() -> bool:
        bridge = getattr(app, "office_bridge", None)
        return bool(bridge is not None and bridge.current() is not None)

    reg.add(Tool(
        "slides",
        "PowerPoint: добавить текстовый блок на выбранный слайд. Для Word — word_*, "
        "для Excel — sheet.",
        {"add_text": A("Добавляю текст на слайд")},
        {"text": S("текст")},
        handler, available=available, timeout=30))
