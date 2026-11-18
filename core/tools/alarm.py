"""Будильники и сон для агента: установка по голосу («установи будильник на 7 утра»),
список, отмена, стоп звонка, мелодии и переход ноутбука в сон (отдельное действие,
чтобы команда «усыпить ноутбук» в сценарии с будильником была однозначной)."""
from __future__ import annotations

import asyncio
from typing import Any

from . import A, B, I, S, Tool, ToolError

_APP: Any = None

DAYS_RU = {"пн": 0, "понедель": 0, "вт": 1, "вторник": 1, "втор": 1, "ср": 2, "сред": 2, "среду": 2,
           "чт": 3, "четверг": 3, "чет": 3, "пт": 4, "пятниц": 4, "пят": 4, "сб": 5, "суббот": 5,
           "суб": 5, "вс": 6, "воскресен": 6, "воскр": 6}
ACTIONS = {
    "set": A("Ставлю будильник"),
    "cancel": A("Отменяю будильник"),
    "list": A("Смотрю будильники", "read"),
    "stop": A("Останавливаю звонок будильника"),
    "melodies": A("Смотрю доступные мелодии", "read"),
    "sleep": A("Перевожу ноутбук в сон", "danger"),
}
PARAMS = {
    "time": S("set: время ЧЧ:ММ, например 07:00"),
    "kind": S("set: once — ближайшее время, weekly — повтор по дням недели, date — на конкретный день"),
    "days": S("set: days=weekly — дни недели через запятую: 0=Пн … 6=Вс, например 0,1,2,3,4"),
    "date": S("set: kind=date — дата ГГГГ-ММ-ДД"),
    "label": S("set: подпись будильника, например «подъём»"),
    "id": S("cancel: ID будильника (пусто — отменить все)"),
}


def _alarm_feature() -> Any:
    feature = _APP.feature("alarm")
    if feature is None:
        raise ToolError("фича будильника недоступна")
    return feature


def _method(feature: Any, name: str) -> Any:
    """Методы фичи — замыкания внутри methods(), у класса их как атрибутов нет."""
    fn = feature.methods().get(name)
    if fn is None:
        raise ToolError(f"у фичи будильника нет метода {name}")
    return fn


def _parse_days(raw: str) -> list[int]:
    out: list[int] = []
    for chunk in str(raw or "").replace(" ", "").lower().split(","):
        if not chunk:
            continue
        if chunk.isdigit():
            day = int(chunk)
            if 0 <= day <= 6:
                out.append(day)
            continue
        for ru, num in DAYS_RU.items():
            if chunk.startswith(ru):
                out.append(num)
                break
    return sorted(set(out))


async def handler(action: str, args: dict, ctx: Any) -> Any:
    feature = _alarm_feature()
    if action == "set":
        kind = str(args.get("kind") or "once")
        days_raw = str(args.get("days") or "")
        days = _parse_days(days_raw)
        return await _method(feature, "alarm.set")(time=str(args.get("time") or "07:00"), kind=kind,
                                                   days=days or None, date=str(args.get("date") or ""),
                                                   label=str(args.get("label") or ""))
    if action == "cancel":
        return await _method(feature, "alarm.cancel")(id=str(args.get("id") or ""))
    if action == "list":
        return await _method(feature, "alarm.list")()
    if action == "stop":
        return await _method(feature, "alarm.stop")()
    if action == "melodies":
        return await _method(feature, "alarm.melodies")()
    if action == "sleep":
        from .system import power as run_power
        return {"ok": True, "text": await run_power("sleep", 0)}
    return {"error": "неизвестное действие"}


def register(reg: Any, app: Any) -> None:
    global _APP
    _APP = app
    reg.add(Tool(
        "alarm",
        "Будильники с пробуждением компьютера: set (kind=once — ближайшее время; kind=weekly — "
        "повтор по дням недели, days=0..6 через запятую; kind=date — на конкретный день date), "
        "list, cancel (id, пусто — все), stop (остановить звонок), melodies (доступные мелодии), "
        "sleep (перевести ноутбук в сон — использовать после установки будильника по просьбе "
        "пользователя).",
        ACTIONS, PARAMS, handler, timeout=30))
