"""Экстренная остановка будильника и пробуждение машины из сна.

После выхода ноутбука из сна поток-плейер может стоять в блокирующем COM-вызове
микшера и не увидеть событие остановки, поэтому кнопка «Отключить» обязана
глушить MCI-алиас сама, не полагаясь на поток. Задача планировщика обязана
регистрироваться на реальный момент срабатывания (завтра, если будильник на
утро): триггер «сегодня» в прошлом делает машину непробуждаемой.
"""
from __future__ import annotations

import asyncio
import datetime
import types
import unittest

import core.features.alarm as alarm_mod
from core.features.alarm import Alarm, _next_fire
from core import bus


class TestAlarmCardStop(unittest.TestCase):
    def _alarm(self) -> Alarm:
        app = types.SimpleNamespace(settings={"alarm": {"melody": "Kalimbells.mp3", "volume": 70, "repeats": 1}})
        alarm = Alarm(app)
        alarm._save = lambda: None  # не трогаем реальные data/alarms.json
        return alarm

    def test_stop_gives_mci_commands_and_event(self):
        alarm = self._alarm()
        commands: list[str] = []
        alarm._mci = commands.append  # type: ignore[method-assign]
        events: list[tuple[str, dict]] = []
        unsub = bus.on("alarm.stopped", lambda data: events.append(("stopped", data)))
        try:
            alarm._on_card_action({"card_id": "alarm-17", "action": "stop"})
        finally:
            unsub()
        self.assertTrue(alarm._stop_sound.is_set())
        self.assertIn("stop idalarm", commands)
        self.assertIn("close idalarm", commands)
        self.assertTrue(any(e[1].get("id") == "17" for e in events), events)

    def test_stop_ignores_foreign_cards(self):
        alarm = self._alarm()
        commands: list[str] = []
        alarm._mci = commands.append  # type: ignore[method-assign]
        alarm._on_card_action({"card_id": "recorder-x", "action": "stop"})
        self.assertFalse(alarm._stop_sound.is_set())
        self.assertEqual(commands, [])


class TestAlarmWakeTrigger(unittest.TestCase):
    """Триггер задачи должен смотреть в будущее, иначе машина не проснётся."""

    def _alarm(self) -> Alarm:
        app = types.SimpleNamespace(settings={"alarm": {}})
        alarm = Alarm(app)
        alarm._save = lambda: None
        return alarm

    def test_once_tomorrow_uses_next_not_today(self):
        alarm = self._alarm()
        captured: list[str] = []
        alarm_mod.powershell = lambda ps, *a, **k: captured.append(ps) or (0, "", "")
        tomorrow = (datetime.datetime.now() + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        a = {"id": "t1", "kind": "once", "time": "07:00", "enabled": True,
             "next": (datetime.datetime.now().replace(hour=7, minute=0, second=0,
                       microsecond=0) + datetime.timedelta(days=1)).isoformat()}
        result = alarm._register_task(a)
        self.assertTrue(result["ok"], result)
        self.assertIn(tomorrow, captured[0], captured)
        self.assertIn("07:00:00", captured[0])
        self.assertIn("WakeToRun", captured[0])

    def test_once_past_next_recomputes_forward(self):
        alarm = self._alarm()
        captured: list[str] = []
        alarm_mod.powershell = lambda ps, *a, **k: captured.append(ps) or (0, "", "")
        soon = datetime.datetime.now() - datetime.timedelta(minutes=1)  # время уже прошло
        a = {"id": "t2", "kind": "once", "time": soon.strftime("%H:%M"), "enabled": True,
             "next": soon.isoformat()}
        result = alarm._register_task(a)
        tomorrow = (datetime.datetime.now() + datetime.timedelta(days=1)).strftime("%Y-%m-%d")
        self.assertTrue(result["ok"], result)
        self.assertIn(tomorrow, captured[0], captured)


class TestAlarmFiringState(unittest.TestCase):
    def _alarm(self) -> Alarm:
        app = types.SimpleNamespace(settings={"alarm": {}})
        alarm = Alarm(app)
        alarm._save = lambda: None
        return alarm

    def test_fire_sets_state_and_state_method_exposes_it(self):
        alarm = self._alarm()
        alarm._wake_display = lambda: None
        alarm._toast = lambda a: None
        alarm._play = lambda a: None  # без звука
        alarm._fire({"id": "f1", "label": "Утро", "time": "07:00"})
        try:
            state = asyncio.run(alarm.methods()["alarm.state"]())
            self.assertEqual(state["firing"]["id"], "f1")
            self.assertEqual(state["firing"]["label"], "Утро")
        finally:
            alarm._halt_sound()
        state = asyncio.run(alarm.methods()["alarm.state"]())
        self.assertIsNone(state["firing"])

    def test_missed_once_alarm_disables_instead_of_zombie(self):
        alarm = self._alarm()
        unregistered: list[str] = []
        alarm_mod.powershell = lambda ps, *a, **k: unregistered.append(ps) or (0, "", "")
        past = (datetime.datetime.now() - datetime.timedelta(hours=7)).isoformat()
        alarm.alarms = [{"id": "z1", "kind": "once", "time": "07:00", "enabled": True, "next": past}]
        alarm._check()
        self.assertFalse(alarm.alarms[0]["enabled"])
        # снятие задачи идёт в фоновом потоке — ждём недолго
        for _ in range(20):
            if unregistered:
                break
            import time
            time.sleep(0.05)
        self.assertTrue(any("IDOS-Alarm-z1" in ps for ps in unregistered))


class TestNextFireBasics(unittest.TestCase):
    def test_once_evening_sets_tomorrow_morning(self):
        now = datetime.datetime(2026, 11, 20, 23, 50)
        fire = _next_fire({"kind": "once", "time": "07:00"}, now)
        self.assertEqual(fire, datetime.datetime(2026, 11, 21, 7, 0))


if __name__ == "__main__":
    unittest.main()
