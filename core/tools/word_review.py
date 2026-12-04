"""Word review operations: comments and track changes."""
from __future__ import annotations

from typing import Any

from . import A, S, Tool, ToolError, get_str
from .office import queue, word_session


def run_sync(action: str, args: dict, ctx: Any) -> str:
    word_session(ctx)
    if action == "comment":
        queue(ctx, {"op": "comment", "target": get_str(args, "target") or "selection",
                    "text": get_str(args, "text")})
    elif action == "track_changes":
        queue(ctx, {"op": "track_changes", "mode": get_str(args, "mode") or "TrackAll"})
    else:
        raise ToolError(f"неизвестное действие word_review: {action}")
    return "review-операция Word добавлена"


async def handler(action: str, args: dict, ctx: Any) -> str:
    import asyncio

    return await asyncio.to_thread(run_sync, action, args, ctx)


def register(reg: Any, app: Any) -> None:
    def available() -> bool:
        bridge = getattr(app, "office_bridge", None)
        return bool(bridge is not None and bridge.current() is not None)

    reg.add(Tool(
        "word_review",
        "Рецензирование Word. comment — добавить комментарий к выделению (текст комментария в text); "
        "track_changes — включить/выключить режим правок (mode=TrackAll/Off). Это не изменение текста: "
        "для текста используй word.",
        {"comment": A("Добавляю комментарий Word"), "track_changes": A("Меняю режим правок Word")},
        {"text": S("текст комментария"), "target": S("locator"), "mode": S("TrackAll/Off")},
        handler, available=available, timeout=30))
