"""Будильники и сон для агента: установка по голосу («установи будильник на 7 утра»),
список, отмена, стоп звонка, мелодии, гибернация и сон (отдельные действия, чтобы
команда «поставь будильник на 7:00 и введи в гибернацию» была однозначной; из
гибернации S4 задача пробуждения будит ноутбук надёжнее, чем после простого сна)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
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
    "hibernate": A("Перевожу в гибернацию"),  # без подтверждения: часть связки «будильник + гибернация»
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


DAYS_SHORT = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")


def _human_next(iso: str) -> str:
    """Ближайшее срабатывание по-человечески: «сегодня в 23:50», «завтра в 07:00», «20.11 в 07:00»."""
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return iso
    hm = dt.strftime("%H:%M")
    today = datetime.now().date()
    if dt.date() == today:
        return f"сегодня в {hm}"
    if dt.date() == today + timedelta(days=1):
        return f"завтра в {hm}"
    return f"{dt.strftime('%d.%m')} в {hm}"


def _check(res: Any) -> dict:
    """Ошибка фичи → ToolError (карточка шага честно краснеет), иначе словарь."""
    if isinstance(res, dict) and res.get("error"):
        raise ToolError(str(res["error"]))
    return res or {}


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
        res = _check(await _method(feature, "alarm.set")(
            time=str(args.get("time") or "07:00"), kind=kind,
            days=days or None, date=str(args.get("date") or ""),
            label=str(args.get("label") or ""), defer=False))
        # короткий человеческий итог вместо JSON-простыни в карточке островка
        when = _human_next(str(res.get("next") or ""))
        detail = f"на {args.get('time')}"
        if kind == "weekly" and days:
            detail += " (" + ", ".join(DAYS_SHORT[int(d)] for d in days) + ")"
        return f"Будильник {detail} установлен, сработает {when}"
    if action == "cancel":
        res = _check(await _method(feature, "alarm.cancel")(id=str(args.get("id") or "")))
        n = int(res.get("cancelled") or 0)
        return "Будильник отменён" if n <= 1 else f"Будильников отменено: {n}"
    if action == "list":
        return await _method(feature, "alarm.list")()
    if action == "stop":
        await _method(feature, "alarm.stop")()
        return "Звонок будильника остановлен"
    if action == "melodies":
        return await _method(feature, "alarm.melodies")()
    if action == "hibernate":
        from .system import power as run_power
        # в связке «разбуди в X и уведи в гибернацию» уходить в гибернацию можно
        # только после того, как ответ произнесён: иначе фраза доигрывается уже
        # после пробуждения. Внутри хода агента - откладываем, агент погасит
        # машину сразу после _speak; прямой вызов без агента (RPC) - сразу
        agent = getattr(getattr(ctx, "app", None), "agent", None)
        if agent is not None and getattr(agent, "run", None) is not None:
            agent.pending_hibernate = True
            return {"ok": True, "text": "Переведу в гибернацию после ответа"}
        return {"ok": True, "text": run_power("hibernate", 0)}
    if action == "sleep":
        from .system import power as run_power
        # SetSuspendState может жить до выхода машины из сна - не блокируем event-loop
        text = await asyncio.to_thread(run_power, "sleep", 0)
        return {"ok": True, "text": text}
    return {"error": "неизвестное действие"}


def register(reg: Any, app: Any) -> None:
    global _APP
    _APP = app
    reg.add(Tool(
        "alarm",
        "Будильник с пробуждением компьютера. Чтобы поставить будильник, ОБЯЗАТЕЛЬНО вызвать action=set "
        "(не просто сказать «готово», не использовать таймер/island timer/shell/system). "
        "action=set: time=ЧЧ:ММ 24-часа (07:00); kind=once — ближайшее время (сегодня, если впереди, иначе завтра); "
        "kind=weekly — повтор по дням недели, ОБЯЗАТЕЛЕН days=0..6 через запятую (0=понедельник…6=воскресенье; "
        "сегодняшний день с временем впереди звонит сегодня); kind=date — конкретный день, ОБЯЗАТЕЛЬНА date=ГГГГ-ММ-ДД; "
        "label=подпись. Успех только при результате ok и подтверждённом next: система добавляет "
        "строку-флаг `[флаг] alarm.set=ok` — без неё нельзя писать «установлен», с `[флаг] alarm.set=error` "
        "будильник не поставлен. "
        "Действия: set, list, cancel (id, пусто — все), stop (остановить звонок), melodies, "
        "hibernate (после set, без подтверждения, после произнесения ответа; из S4 надёжнее, чем после сна), "
        "sleep (обычный сон — только по явной просьбе). Обычный отсчёт N минут без пробуждения — island timer, не alarm.",
        ACTIONS, PARAMS, handler, timeout=30))
