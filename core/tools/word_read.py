"""Inspect the open Word document: selection, paragraphs, formatting, tables."""
from __future__ import annotations

import json
from typing import Any

from . import A, I, S, Tool, ToolError, get_int, get_str
from .office import queue, _session


def _data(ctx: Any) -> dict:
    _bridge, session = _session(ctx)
    data = (getattr(session, "context", {}) or {}).get("data")
    if not isinstance(data, dict):
        raise ToolError("контекст Word ещё не пришёл из панели; обновите её")
    return data


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def _locator_index(args: dict) -> int:
    target = get_str(args, "target").lower()
    for prefix in ("paragraph:", "table:"):
        if target.startswith(prefix):
            try:
                return int(target.split(":", 1)[1])
            except ValueError:
                pass
    return get_int(args, "index", 0) or 0


def run_sync(action: str, args: dict, ctx: Any) -> str:
    data = _data(ctx)
    if action == "selection":
        return _dump(data.get("selection") or {})
    if action == "outline":
        lines = [f"[{p.get('index')}] {p.get('text') or '(пусто)'}" for p in (data.get("paragraphs") or [])]
        for table in data.get("tables") or []:
            lines.append(f"[таблица {table.get('index')}] {table.get('rows')}×{table.get('cols')}")
        for image in data.get("images") or []:
            lines.append(f"[изображение {image.get('index')}] {round(image.get('width') or 0, 1)}×"
                         f"{round(image.get('height') or 0, 1)} pt")
        header_footer = data.get("headerFooters") or {}
        for item in header_footer.get("headers", []) or []:
            lines.append(f"[верхний колонтитул {item.get('section')}] {item.get('text') or '(пусто)'}")
        for item in header_footer.get("footers", []) or []:
            lines.append(f"[нижний колонтитул {item.get('section')}] {item.get('text') or '(пусто)'}")
        return "\n".join(lines) or "документ пуст"
    if action == "paragraphs":
        items = data.get("paragraphs") or []
        start = max(0, get_int(args, "start", 0) or 0)
        end = max(start + 1, get_int(args, "end", start + 20) or start + 20)
        return _dump(items[start:end])
    if action == "paragraph":
        index = _locator_index(args)
        items = data.get("paragraphs") or []
        if index < 0 or index >= len(items):
            raise ToolError(f"абзаца {index} нет (всего {len(items)})")
        return _dump(items[index])
    if action == "formatting":
        selection = data.get("selection") or {}
        return _dump({"font": selection.get("font") or {}, "paragraph": selection.get("paragraph") or {}})
    if action == "tables":
        return _dump(data.get("tables") or [])
    if action == "images":
        return _dump(data.get("images") or [])
    if action == "table":
        index = _locator_index(args)
        tables = data.get("tables") or []
        if index < 0 or index >= len(tables):
            raise ToolError(f"таблицы {index} нет (всего {len(tables)})")
        return _dump(tables[index])
    if action in ("table_row", "table_column"):
        index = _locator_index(args)
        tables = data.get("tables") or []
        if index < 0 or index >= len(tables):
            raise ToolError(f"таблицы {index} нет")
        values = (tables[index].get("values") or [])
        if action == "table_row":
            row = get_int(args, "row", 0) or 0
            if row < 0 or row >= len(values):
                raise ToolError(f"строки {row} нет")
            return _dump(values[row])
        col = get_int(args, "column", 0) or 0
        return _dump([row[col] if col < len(row) else "" for row in values])
    if action == "search":
        needle = get_str(args, "text").lower()
        if not needle:
            raise ToolError("нужен text")
        # Russian cases: a query like «позиция» must also find «позиции»,
        # «позицию», «позицией». Exact match first, then a safe stem fallback.
        candidates = [needle]
        stem = needle[:max(4, len(needle) - 2)]
        if stem != needle:
            candidates.append(stem)
        context = max(10, min(int(args.get("context") or 40), 100))
        hits = []
        seen = set()

        def add_hit(kind, index, original, pos, candidate, label=None):
            before = label if label is not None else original[max(0, pos - context):pos]
            after = original if label is not None else original[
                pos + len(candidate):pos + len(candidate) + context]
            key = (kind, index, before, after, candidate)
            if key in seen:
                return
            seen.add(key)
            hits.append((kind, index, before, after, original[pos:pos + len(candidate)]))

        for para in data.get("paragraphs") or []:
            original = str(para.get("text") or "")
            low = original.lower()
            for candidate in candidates:
                pos = low.find(candidate)
                if pos >= 0:
                    add_hit("paragraph", para.get("index"), original, pos, candidate)
                    break
        for table in data.get("tables") or []:
            for r, row in enumerate(table.get("values") or []):
                for c, cell in enumerate(row):
                    original = str(cell)
                    for candidate in candidates:
                        if candidate in original.lower():
                            add_hit("table", table.get("index"), original, 0, candidate,
                                    f"строка {r + 1}, столбец {c + 1}")
                            break
        header_footer = data.get("headerFooters") or {}
        for group in ("headers", "footers"):
            for item in header_footer.get(group, []) or []:
                original = str(item.get("text") or "")
                low = original.lower()
                for candidate in candidates:
                    pos = low.find(candidate)
                    if pos >= 0:
                        add_hit(group, item.get("section"), original, pos, candidate)
                        break
        if not hits:
            return "ничего не найдено"
        lines = []
        for kind, index, before, after, match in hits[:get_int(args, "limit", 20) or 20]:
            if kind == "paragraph":
                lines.append(f"[абзац {index}] …{before}🔎 {match} {after}…")
            elif kind == "headers":
                lines.append(f"[верхний колонтитул {index}] …{before}🔎 {match} {after}…")
            elif kind == "footers":
                lines.append(f"[нижний колонтитул {index}] …{before}🔎 {match} {after}…")
            else:
                lines.append(f"[таблица {index}, {before}] {after}")
        return "\n".join(lines)
    if action == "neighbors":
        index = _locator_index(args)
        items = data.get("paragraphs") or []
        return _dump({"before": items[index - 1] if 0 < index <= len(items) else None,
                      "current": items[index] if 0 <= index < len(items) else None,
                      "after": items[index + 1] if 0 <= index + 1 < len(items) else None})
    if action == "select":
        target = get_str(args, "target") or "selection"
        queue(ctx, {"op": "select", "target": target})
        return f"выделяю: {target}"
    raise ToolError(f"неизвестное действие word_read: {action}")


async def handler(action: str, args: dict, ctx: Any) -> str:
    import asyncio

    return await asyncio.to_thread(run_sync, action, args, ctx)


def register(reg: Any, app: Any) -> None:
    def available() -> bool:
        bridge = getattr(app, "office_bridge", None)
        return bool(bridge is not None and bridge.current() is not None)

    reg.add(Tool(
        "word_read",
        "Только чтение открытого Word, без изменения документа. Используй ПЕРЕД правкой, если нужно "
        "понять выделение, формат, структуру или таблицу: selection — текст/шрифт/абзац; formatting — "
        "цвет, размер, bold/italic, отступы; outline/paragraphs — абзацы и стили; tables/table/table_row/"
        "table_column — значения таблиц; search — найти текст; один вызов по основе уже ищет падежи, "
        "не повторяй его для каждой словоформы, а в ответе дай краткий список без копирования всего вывода; "
        "neighbors — соседние абзацы; "
        "select — перейти к диапазону. Для правки используй word, word_table, word_media, "
        "word_layout или word_review.",
        {"selection": A("Читаю выделение Word", "read"), "formatting": A("Читаю форматирование Word", "read"),
         "outline": A("Смотрю структуру Word", "read"), "paragraphs": A("Читаю абзацы Word", "read"),
         "paragraph": A("Читаю абзац {index}", "read"), "tables": A("Читаю таблицы Word", "read"),
         "table": A("Читаю таблицу {index}", "read"), "images": A("Читаю изображения Word", "read"),
         "table_row": A("Читаю строку таблицы", "read"),
         "table_column": A("Читаю столбец таблицы", "read"), "search": A("Ищу в Word: {text}", "read"),
         "neighbors": A("Смотрю соседние абзацы", "read"), "select": A("Выделяю в Word")},
        {"index": I("абзац/таблица"), "start": I("начало абзацев"), "end": I("конец абзацев"),
         "row": I("строка"), "column": I("столбец"), "text": S("что искать"),
         "limit": I("сколько результатов"), "context": I("символов до/после, по умолчанию 40"),
         "target": S("locator: paragraph:3, selection")},
        handler, available=available, timeout=30))
