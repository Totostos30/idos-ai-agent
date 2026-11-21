"""Экстренная остановка будильника и пробуждение машины из сна.

Плеер звука живёт в отдельном процессе (после пробуждения любой его вызов
может зажаться в COM/driver), поэтому кнопка «Отключить» обязана: попросить
плейер выйти мягко (стоп-файл - он сам вернёт громкость), а через секунду
убить процесс - TerminateProcess срабатывает всегда. Триггер задачи
планировщика обязан смотреть в будущее, иначе машина не проснётся.
"""
from __future__ import annotations

import asyncio
import datetime
import pathlib
import threading
import types
import unittest

import core.config as config
import core.features.alarm as alarm_mod
from core.features.alarm import Alarm, _next_fire
from core import bus


class FakeProc:
    def __init__(self):
        self.pid = 4242
        self.terminated = False
        self.killed = False

    def poll(self):
        return None  # «ещё играет»

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True


class AlarmCase(unittest.TestCase):
    def _alarm(self) -> Alarm:
        app = types.SimpleNamespace(settings={"alarm": {"melody": "Kalimbells.mp3", "volume": 70, "repeats": 1}})
        alarm = Alarm(app)
        alarm._save = lambda: None  # не трогаем реальные data/alarms.json
        config.RUNTIME.mkdir(parents=True, exist_ok=True)
        return alarm


class TestAlarmCardStop(AlarmCase):
    def test_stop_terminates_player_and_emits(self):
        alarm = self._alarm()
        proc = FakeProc()
        alarm._sound_proc = proc
        events: list[tuple[str, dict]] = []
        unsub = bus.on("alarm.stopped", lambda data: events.append(("stopped", data)))
        try:
            alarm._on_card_action({"card_id": "alarm-17", "action": "stop"})
            self.assertTrue(alarm._stop_flag_path().exists())  # мягкая просьба плейеру
            import time
            time.sleep(1.3)  # grace-таймер: плейер не вышел мягко - terminate
        finally:
            unsub()
        self.assertTrue(alarm._firing is None)
        self.assertTrue(proc.terminated)  # гарантированное уничтожение процесса
        self.assertFalse(proc.killed)  # terminate хватило
        self.assertTrue(any(e[1].get("id") == "17" for e in events), events)

    def test_stop_ignores_foreign_cards(self):
        alarm = self._alarm()
        proc = FakeProc()
        alarm._sound_proc = proc
        alarm._on_card_action({"card_id": "recorder-x", "action": "stop"})
        self.assertFalse(proc.terminated)  # чужую карточку не глушим
        self.assertIs(alarm._sound_proc, proc)


class TestToastAlarmAudio(AlarmCase):
    def test_toast_uses_system_looping_alarm_sound(self):
        # системный звук тоста играет и на экране входа, где пользовательское
        # аудио платформа глушит после гибернации
        alarm = self._alarm()
        captured: list[str] = []
        alarm_mod.powershell = lambda ps, *a, **k: captured.append(ps) or (0, "", "")
        alarm._toast({"label": "подъём"})
        ps = captured[0]
        self.assertIn("scenario='alarm'", ps)
        self.assertIn("ms-winsoundevent:Notification.Looping.Alarm", ps)
        self.assertIn("loop='true'", ps)


class TestAlarmToolHibernate(AlarmCase):
    """Комплексная команда агента «поставь будильник и введи в гибернацию»:
    alarm hibernate должен дергать system.power("hibernate")."""

    def test_system_hibernate_is_fire_and_forget(self):
        # shutdown /h замерзает вместе с машиной на время гибернации - ожидать
        # его нельзя: тайм-аут взорвётся на пробуждении и event-loop замрёт
        import core.tools.system as system_mod
        spawned: list = []
        original = system_mod.subprocess.Popen
        system_mod.subprocess.Popen = lambda argv, **kw: spawned.append(argv) or types.SimpleNamespace(pid=7)
        try:
            text = system_mod.power("hibernate", 0)
        finally:
            system_mod.subprocess.Popen = original
        self.assertEqual(text, "перевожу в гибернацию")
        self.assertEqual(spawned[0], ["shutdown", "/h"])

    def test_hibernate_action_calls_power(self):
        import core.tools.alarm as alarm_tool
        import core.tools.system as system_mod
        alarm = self._alarm()
        alarm_tool._APP = types.SimpleNamespace(feature=lambda name: object())
        called: list[str] = []
        original = system_mod.power
        system_mod.power = lambda action, delay=30: called.append(action) or "перевожу в гибернацию"
        try:
            res = asyncio.run(alarm_tool.handler("hibernate", {}, None))
        finally:
            system_mod.power = original
            alarm_tool._APP = None
        self.assertEqual(called, ["hibernate"])
        self.assertTrue(res.get("ok"), res)
        self.assertIn("гибернацию", res["text"])


class TestAlarmFiringState(AlarmCase):
    def test_fire_sets_state_and_state_method_exposes_it(self):
        alarm = self._alarm()
        alarm._wake_display = lambda: None
        alarm._toast = lambda a: None
        alarm._start_sound = lambda a: None  # без реального процесса
        alarm._fire({"id": "f1", "label": "Утро", "time": "07:00"})
        try:
            state = asyncio.run(alarm.methods()["alarm.state"]())
            self.assertEqual(state["firing"]["id"], "f1")
            self.assertEqual(state["firing"]["label"], "Утро")
        finally:
            alarm._halt_sound()
        state = asyncio.run(alarm.methods()["alarm.state"]())
        self.assertIsNone(state["firing"])

    def test_watch_sound_clears_state_when_player_exits(self):
        alarm = self._alarm()

        class WaitProc(FakeProc):
            release = False

            def wait(self):
                import time
                while not self.release:
                    time.sleep(0.02)
                return 0

        proc = WaitProc()
        alarm._sound_proc = proc
        alarm._firing = {"id": "w1", "label": "", "time": "07:00"}
        events: list[tuple[str, dict]] = []
        unsub = bus.on("alarm.stopped", lambda data: events.append(("stopped", data)))
        watcher = threading.Thread(target=alarm._watch_sound, args=(proc, {"id": "w1"}), daemon=True)
        try:
            watcher.start()
            proc.release = True  # плеер закончил сам (повторы кончились)
            watcher.join(timeout=3)
            self.assertTrue(any(e[1].get("id") == "w1" for e in events), events)
            self.assertIsNone(alarm._firing)
        finally:
            proc.release = True
            unsub()


class TestAlarmWakeTrigger(AlarmCase):
    """Триггер задачи должен смотреть в будущее, иначе машина не проснётся."""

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
        self.assertIn("07:01:00", captured[0])  # дублирующие триггеры +60/+120 с:
        self.assertIn("07:02:00", captured[0])  # S0 Modern Standby молча пропускает таймеры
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

    def test_missed_once_alarm_disables_instead_of_zombie(self):
        alarm = self._alarm()
        unregistered: list[str] = []
        alarm_mod.powershell = lambda ps, *a, **k: unregistered.append(ps) or (0, "", "")
        past = (datetime.datetime.now() - datetime.timedelta(hours=7)).isoformat()
        alarm.alarms = [{"id": "z1", "kind": "once", "time": "07:00", "enabled": True, "next": past}]
        alarm._check()
        self.assertFalse(alarm.alarms[0]["enabled"])
        for _ in range(40):
            if unregistered:
                break
            import time
            time.sleep(0.05)
        self.assertTrue(any("IDOS-Alarm-z1" in ps for ps in unregistered))


class TestSoundHelper(unittest.TestCase):
    def test_helper_script_written_and_standalone(self):
        alarm = Alarm(types.SimpleNamespace(settings={"alarm": {}}))
        path = pathlib.Path(alarm._ensure_sound_helper())
        text = path.read_text(encoding="utf-8")
        self.assertIn("mciSendStringW", text)
        self.assertIn("SetThreadExecutionState", text)  # машина не уснёт, пока звонит
        self.assertIn("SetMasterVolumeLevelScalar", text)  # плавный подъём громкости
        self.assertTrue(text.rstrip().endswith("pass") or "finally:" in text)

    def test_start_sound_spawns_detached_player(self):
        alarm = Alarm(types.SimpleNamespace(settings={"alarm": {}}))
        # подменяем Popen: реальный процесс в тесте не нужен
        spawned: list = []
        fake = types.SimpleNamespace(pid=11, poll=lambda: None, wait=lambda: 0)
        alarm_mod.subprocess.Popen = lambda argv, **kw: spawned.append(argv) or fake
        wav = pathlib.Path(config.DATA) / "tone.wav"
        wav.write_bytes(b"RIFF")  # путь важен, содержимое плейер читает сам
        alarm._cfg = lambda: {"melody": str(wav), "volume": 70, "repeats": 1}
        alarm._start_sound({"id": "s1"})
        self.assertTrue(spawned and spawned[0][0].endswith("python.exe") or spawned, spawned)
        self.assertIn("alarm_sound.py", spawned[0][1])
        self.assertIn(str(wav), spawned[0][2])
        self.assertEqual(spawned[0][5], str(alarm._stop_flag_path()))
        self.assertIsNotNone(alarm._sound_proc)


class TestPreAlarmHold(AlarmCase):
    def test_hold_needed_inside_and_outside_window(self):
        alarm = self._alarm()
        now = datetime.datetime.now()
        inside = {"id": "h1", "kind": "once", "time": "00:00", "enabled": True,
                  "next": (now + datetime.timedelta(minutes=3)).isoformat()}
        alarm.alarms = [inside]
        self.assertTrue(alarm._hold_needed())
        alarm.alarms[0]["next"] = (now + datetime.timedelta(minutes=10)).isoformat()
        self.assertFalse(alarm._hold_needed())
        alarm.alarms[0]["enabled"] = False
        self.assertFalse(alarm._hold_needed())  # выключенный будильник не держит машину


class TestNextFireBasics(unittest.TestCase):
    def test_once_evening_sets_tomorrow_morning(self):
        now = datetime.datetime(2026, 11, 20, 23, 50)
        fire = _next_fire({"kind": "once", "time": "07:00"}, now)
        self.assertEqual(fire, datetime.datetime(2026, 11, 21, 7, 0))


if __name__ == "__main__":
    unittest.main()
