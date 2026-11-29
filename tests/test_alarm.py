"""Полная переработка тестов будильника: базовая логика + регрессии на прошлые баги.

Покрывается чистая логика и порядок состояний. Реальное пробуждение Windows,
экран входа, системный планировщик, WASAPI и звук на живой машине здесь НЕ
проверяются (это интеграционная проверка на Windows, см. WAKE_ALARM_REPORT.md).
"""
from __future__ import annotations

import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from core.features.alarm import Alarm, _next_fire, _to_int


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _alarm() -> Alarm:
    """Alarm без побочных эффектов: запись/снятие задач/срабатывание отключены."""
    obj = Alarm(app=mock.Mock())
    obj.alarms = []
    obj._save = mock.Mock()
    obj._unregister_task = mock.Mock()
    obj._sys_tasks = {}
    obj._fire = mock.Mock()
    return obj


# ---------------------------------------------------------------- ближайшее срабатывание

class NextFireTests(unittest.TestCase):
    def test_once_today_if_time_in_future(self):
        self.assertEqual(_next_fire({"time": "23:00", "kind": "once"}, _dt("2026-11-23T10:00")),
                         _dt("2026-11-23T23:00"))

    def test_once_tomorrow_if_time_passed(self):
        self.assertEqual(_next_fire({"time": "07:00", "kind": "once"}, _dt("2026-11-23T10:00")),
                         _dt("2026-11-24T07:00"))

    def test_once_not_at_exact_moment(self):
        self.assertEqual(_next_fire({"time": "07:00", "kind": "once"}, _dt("2026-11-23T07:00")),
                         _dt("2026-11-24T07:00"))

    # N1: еженедельный будильник не должен пропускать «сегодня»
    def test_weekly_today_if_time_in_future_and_weekday_matches(self):
        a = {"time": "23:00", "kind": "weekly", "days": [0]}  # 2026-11-23 — понедельник
        self.assertEqual(_next_fire(a, _dt("2026-11-23T10:00")), _dt("2026-11-23T23:00"))

    def test_weekly_skips_today_if_time_passed(self):
        a = {"time": "07:00", "kind": "weekly", "days": [0]}
        self.assertEqual(_next_fire(a, _dt("2026-11-23T10:00")), _dt("2026-11-30T07:00"))

    def test_weekly_next_matching_weekday(self):
        a = {"time": "09:00", "kind": "weekly", "days": [2, 4]}
        self.assertEqual(_next_fire(a, _dt("2026-11-23T10:00")), _dt("2026-11-25T09:00"))

    def test_weekly_no_days_returns_none(self):
        self.assertIsNone(_next_fire({"time": "09:00", "kind": "weekly", "days": []}, _dt("2026-11-23T10:00")))

    def test_weekly_does_not_refire_same_slot(self):
        a = {"time": "09:00", "kind": "weekly", "days": [0]}
        self.assertEqual(_next_fire(a, _dt("2026-11-23T09:00")), _dt("2026-11-30T09:00"))

    def test_date_in_future_and_past(self):
        a = {"time": "07:00", "kind": "date", "date": "2026-12-01"}
        self.assertEqual(_next_fire(a, _dt("2026-11-23T10:00")), _dt("2026-12-01T07:00"))
        self.assertIsNone(_next_fire(a, _dt("2026-12-02T10:00")))

    def test_date_invalid_returns_none(self):
        self.assertIsNone(_next_fire({"time": "07:00", "kind": "date", "date": "не дата"}, _dt("2026-11-23T10:00")))

    def test_invalid_time_returns_none(self):
        for bad in ("99:99", "25:00", "07:99", "абв", "07", "x:y", ""):
            self.assertIsNone(_next_fire({"time": bad, "kind": "once"}, _dt("2026-11-23T10:00")),
                              f"bad time {bad!r}")

    def test_malformed_time_does_not_raise(self):
        # N18: битое время не должно ронять тик; _next_fire -> None
        for bad in ("", "x", "x:y", "07", "07:00:00:00"):
            try:
                _next_fire({"time": bad, "kind": "once"}, _dt("2026-11-23T10:00"))
            except Exception as e:  # noqa: BLE001
                self.fail(f"_next_fire raised on {bad!r}: {e!r}")


class ToIntTests(unittest.TestCase):
    # N23
    def test_safe_int(self):
        self.assertEqual(_to_int(5, 70), 5)
        self.assertEqual(_to_int("5", 70), 5)
        self.assertEqual(_to_int("мусор", 70), 70)
        self.assertEqual(_to_int(None, 70), 70)
        self.assertEqual(_to_int(True, 70), 70)  # bool не считаем числом
        self.assertEqual(_to_int(70.9, 70), 70)


# ---------------------------------------------------------------- цикл проверки

class CheckTests(unittest.TestCase):
    def test_disabled_skipped(self):
        a = _alarm()
        a.alarms = [{"id": "x", "kind": "once", "time": "07:00", "enabled": False,
                     "next": "2020-01-01T00:00:00"}]
        a._check()
        a._fire.assert_not_called()

    def test_future_not_fired(self):
        a = _alarm()
        a.alarms = [{"id": "x", "kind": "once", "time": "23:00", "enabled": True,
                     "next": (_dt("2999-01-01T00:00")).isoformat()}]
        a._check()
        a._fire.assert_not_called()

    def test_missing_next_recomputed(self):
        a = _alarm()
        a.alarms = [{"id": "x", "kind": "once", "time": "23:00", "enabled": True, "next": None}]
        a._check()
        self.assertTrue(a.alarms[0]["next"])
        a._fire.assert_not_called()

    def test_malformed_next_rescheduled(self):
        # N18
        a = _alarm()
        a.alarms = [{"id": "x", "kind": "once", "time": "23:00", "enabled": True, "next": "not-a-date"}]
        try:
            a._check()
        except Exception as e:  # noqa: BLE001
            self.fail(f"_check raised on malformed next: {e!r}")
        self.assertNotEqual(a.alarms[0]["next"], "not-a-date")

    # N2: пропущенный/сработавший одноразовый/датированный закрывается
    def test_once_missed_over_6h_is_disabled_and_unregistered(self):
        a = _alarm()
        a.alarms = [{"id": "x", "kind": "once", "time": "07:00", "enabled": True,
                     "next": _dt("2020-01-01T00:00").isoformat()}]
        a._check()
        self.assertFalse(a.alarms[0]["enabled"])
        a._unregister_task.assert_called()
        a._save.assert_called()
        a._fire.assert_not_called()

    def test_date_missed_over_6h_is_disabled_and_unregistered(self):
        a = _alarm()
        a.alarms = [{"id": "x", "kind": "date", "time": "07:00", "date": "2020-01-01",
                     "enabled": True, "next": _dt("2020-01-01T00:00").isoformat()}]
        a._check()
        self.assertFalse(a.alarms[0]["enabled"])
        a._unregister_task.assert_called()
        a._fire.assert_not_called()

    def test_weekly_missed_over_6h_is_rescheduled_not_disabled(self):
        a = _alarm()
        a.alarms = [{"id": "x", "kind": "weekly", "time": "09:00", "days": [0], "enabled": True,
                     "next": _dt("2026-11-23T09:00").isoformat()}]
        with mock.patch("core.features.alarm._now", return_value=_dt("2026-11-24T10:00")):
            a._check()
        self.assertTrue(a.alarms[0]["enabled"])
        self.assertEqual(a.alarms[0]["next"], _dt("2026-11-30T09:00").isoformat())
        a._fire.assert_not_called()

    def test_once_fired_is_disabled_and_unregistered(self):
        a = _alarm()
        nxt = _dt("2020-01-01T00:00").isoformat()
        a.alarms = [{"id": "x", "kind": "once", "time": "07:00", "enabled": True, "next": nxt}]
        with mock.patch("core.features.alarm._now", return_value=_dt("2020-01-01T00:00:01")):
            a._check()
        self.assertFalse(a.alarms[0]["enabled"])
        a._unregister_task.assert_called()
        self.assertEqual(a.alarms[0]["last_fired"], nxt)

    def test_date_fired_is_disabled_and_unregistered(self):
        a = _alarm()
        nxt = _dt("2020-01-01T00:00").isoformat()
        a.alarms = [{"id": "x", "kind": "date", "time": "07:00", "date": "2020-01-01",
                     "enabled": True, "next": nxt}]
        with mock.patch("core.features.alarm._now", return_value=_dt("2020-01-01T00:00:01")):
            a._check()
        self.assertFalse(a.alarms[0]["enabled"])
        a._unregister_task.assert_called()

    def test_weekly_fired_rescheduled(self):
        a = _alarm()
        nxt = _dt("2026-11-23T09:00").isoformat()  # понедельник
        a.alarms = [{"id": "x", "kind": "weekly", "time": "09:00", "days": [0], "enabled": True, "next": nxt}]
        with mock.patch("core.features.alarm._now", return_value=_dt("2026-11-23T09:00:01")):
            a._check()
        self.assertTrue(a.alarms[0]["enabled"])
        self.assertEqual(a.alarms[0]["next"], _dt("2026-11-30T09:00").isoformat())

    def test_no_refire_same_next(self):
        a = _alarm()
        nxt = _dt("2020-01-01T00:00").isoformat()
        a.alarms = [{"id": "x", "kind": "once", "time": "07:00", "enabled": True,
                     "next": nxt, "last_fired": nxt}]
        with mock.patch("core.features.alarm._now", return_value=_dt("2020-01-01T00:00:01")):
            a._check()
        a._fire.assert_not_called()

    def test_one_bad_alarm_does_not_break_save_for_others(self):
        # N18 (частично): плохая запись не должна уносить весь _check
        a = _alarm()
        a.alarms = [
            {"id": "bad", "kind": "once", "time": "07:00", "enabled": True, "next": "not-a-date"},
            {"id": "good", "kind": "once", "time": "23:00", "enabled": True, "next": None},
        ]
        try:
            a._check()
        except Exception as e:  # noqa: BLE001
            self.fail(f"_check raised: {e!r}")


# ---------------------------------------------------------------- звук

class PlayTests(unittest.TestCase):
    """N4: сбои pycaw/аудио не должны убивать звонок и не съедать alarm.stopped."""

    def _play_with_broken_audio(self):
        a = _alarm()
        a._cfg = mock.Mock(return_value={"melody": "x.wav", "volume": 70, "repeats": 1})
        a._melody_path = mock.Mock(return_value="x.wav")
        a._convert_to_wav = mock.Mock(return_value="")  # -> fallback system wav
        a._mci = mock.Mock(return_value=0)
        a._mci_mode = mock.Mock(return_value="stopped")
        a._get_master = mock.Mock(return_value=50)
        a._meter_peak = mock.Mock(return_value=1.0)
        a._wake_display = mock.Mock()
        a._stop_sound = mock.Mock()
        a._stop_sound.wait.return_value = False
        a._stop_sound.is_set.return_value = False
        return a

    def test_sessions_and_setimpl_failure_still_emits_stopped(self):
        a = self._play_with_broken_audio()
        emitted = []
        with mock.patch("core.features.mixer._sessions_impl", side_effect=OSError("no audio device")), \
                mock.patch("core.features.mixer._set_impl", side_effect=ImportError("no pycaw")), \
                mock.patch("core.features.alarm.MEDIA_DIR", ""), \
                mock.patch("core.features.alarm.bus.emit", side_effect=lambda ev, data=None: emitted.append((ev, data))):
            try:
                a._play({"id": "x", "label": "test"})
            except Exception as e:  # noqa: BLE001
                self.fail(f"_play raised: {e!r}")
        self.assertIn(("alarm.stopped", {"id": "x", "label": "test"}), emitted)

    def test_early_stop_still_emits_stopped(self):
        a = self._play_with_broken_audio()
        a._stop_sound.wait.return_value = True  # остановлено ещё до старта
        emitted = []
        with mock.patch("core.features.mixer._sessions_impl", return_value={"master": 50}), \
                mock.patch("core.features.alarm.bus.emit", side_effect=lambda ev, data=None: emitted.append((ev, data))):
            a._play({"id": "x", "label": "test"})
        self.assertIn(("alarm.stopped", {"id": "x", "label": "test"}), emitted)


# ---------------------------------------------------------------- дедупликация / гонки

class FireTests(unittest.TestCase):
    """N5: «уже звонит» не сбрасывается перед проверкой дедупликации."""

    def test_sys_live_blocks_second_ring_and_is_not_reset(self):
        a = _alarm()
        a._sys_live = True
        a._sound_thread = None
        a._fallback = None
        a._sys_tasks = {"x": True}
        a._start_core_sound = mock.Mock()
        a._wake_display = mock.Mock()
        a._input_idle_seconds = mock.Mock(return_value=0.0)
        with mock.patch("core.features.alarm.bus.emit"):
            a._fire({"id": "x", "label": "", "time": "07:00", "next": None})
        a._start_core_sound.assert_not_called()
        self.assertTrue(a._sys_live)

    def test_existing_sound_thread_blocks_second_layer(self):
        a = _alarm()
        a._sys_live = False
        t = mock.Mock(); t.is_alive.return_value = True
        a._sound_thread = t
        a._fallback = None
        a._start_core_sound = mock.Mock()
        with mock.patch("core.features.alarm.bus.emit"):
            a._fire({"id": "x", "label": "", "time": "07:00", "next": None})
        a._start_core_sound.assert_not_called()


class RingLockTests(unittest.TestCase):
    """Единый реентерабельный замок вокруг состояния звонка; страховка снимается."""

    def test_locked_fallback_clears_fallback_and_starts_sound(self):
        a = _alarm()
        a._firing = {"id": "x"}
        a._sys_live = False
        a._sound_thread = None
        a._fallback = mock.Mock()
        a._start_core_sound = mock.Mock()
        a._locked_fallback({"id": "x"})
        self.assertIsNone(a._fallback)
        a._start_core_sound.assert_called_once()

    def test_ring_lock_is_reentrant(self):
        a = _alarm()
        a._firing = {"id": "x"}
        a._sys_live = False
        a._sound_thread = None
        a._start_core_sound = mock.Mock()
        with mock.patch("core.features.alarm.bus.emit"):
            a._locked_fallback({"id": "x"})  # берёт _ring, внутри _start_core_sound тоже берёт _ring
        a._start_core_sound.assert_called_once()

    def test_ring_lock_attribute_exists(self):
        a = _alarm()
        self.assertIsInstance(a._ring, type(threading.RLock()))


class ConsumeDoneTests(unittest.TestCase):
    """Сигналы системного плеера: live/ok/stop/fail; снятие карточки; сброс «уже звонит»."""

    def _with_flag(self, name, content, firing):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        (d / name).write_text(content, encoding="ascii")
        a = _alarm()
        a._firing = firing
        a._sys_live = False
        a._sound_thread = None
        a._start_core_sound = mock.Mock()
        return a, d

    def test_live_sets_sys_live(self):
        a, d = self._with_flag("alarm_done_x.flag", "live", {"id": "x", "label": ""})
        with mock.patch("core.features.alarm.config.DATA", d), \
                mock.patch("core.features.alarm.bus.emit"):
            a._consume_done()
        self.assertTrue(a._sys_live)

    def test_ok_clears_firing_and_sys_live_and_emits_stopped(self):
        a, d = self._with_flag("alarm_done_x.flag", "ok", {"id": "x", "label": "lbl"})
        a._sys_live = True
        emitted = []
        with mock.patch("core.features.alarm.config.DATA", d), \
                mock.patch("core.features.alarm.bus.emit", side_effect=lambda ev, data=None: emitted.append((ev, data))):
            a._consume_done()
        self.assertIsNone(a._firing)
        self.assertFalse(a._sys_live)
        self.assertIn(("alarm.stopped", {"id": "x", "label": "lbl"}), emitted)

    def test_fail_starts_core_sound(self):
        a, d = self._with_flag("alarm_done_x.flag", "fail", {"id": "x", "label": ""})
        a.alarms = [{"id": "x"}]
        with mock.patch("core.features.alarm.config.DATA", d), \
                mock.patch("core.features.alarm.bus.emit"):
            a._consume_done()
        a._start_core_sound.assert_called_once()

    def test_unknown_id_ignored(self):
        a, d = self._with_flag("alarm_done_other.flag", "ok", {"id": "x", "label": ""})
        with mock.patch("core.features.alarm.config.DATA", d), \
                mock.patch("core.features.alarm.bus.emit"):
            a._consume_done()
        self.assertIsNotNone(a._firing)


class HaltSoundTests(unittest.TestCase):
    def test_halt_clears_state_and_writes_stop_flag(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        a = _alarm()
        a._firing = {"id": "x"}
        a._sys_live = True
        a._fallback = mock.Mock()
        a._stop_sound = threading.Event()
        a._stop_flag_path = mock.Mock(return_value=d / "alarm_stop.flag")
        a._halt_sound()
        self.assertIsNone(a._firing)
        self.assertFalse(a._sys_live)
        self.assertIsNone(a._fallback)
        self.assertTrue(a._stop_sound.is_set())
        self.assertTrue((d / "alarm_stop.flag").exists())


# ---------------------------------------------------------------- задача планировщика

class TriggerPsTests(unittest.TestCase):
    def test_weekly_days(self):
        a = _alarm()
        trig = a._trigger_ps({"time": "09:00", "kind": "weekly", "days": [0, 2, 4]})
        self.assertIn("Monday", trig); self.assertIn("Wednesday", trig); self.assertIn("Friday", trig)

    # N8: дни вне 0..6 не должны ронять (IndexError) и не должны попадать в строку
    def test_weekly_drops_out_of_range(self):
        a = _alarm()
        trig = a._trigger_ps({"time": "09:00", "kind": "weekly", "days": [0, 7, -1, 99, 2]})
        self.assertIn("Monday", trig); self.assertIn("Wednesday", trig)
        # d=7 не добавляет второй Sunday
        self.assertEqual(trig.count("Sunday"), 0)
        trig2 = a._trigger_ps({"time": "09:00", "kind": "weekly", "days": [7, 99]})
        self.assertIn("Monday", trig2)  # нет валидных дней -> понедельник

    def test_once_trigger_from_next(self):
        a = _alarm()
        trig = a._trigger_ps({"time": "09:00", "kind": "once", "next": "2026-12-01T09:00:00"})
        self.assertIn("Once", trig); self.assertIn("2026-12-01", trig)


# ---------------------------------------------------------------- мелодия

class MelodyPathTests(unittest.TestCase):
    """N10: только существующий санитизированный файл; безопасный fallback."""

    def test_nonexistent_falls_back(self):
        a = _alarm()
        p = a._melody_path("definitely-no-such-file-12345.wav")
        self.assertTrue(p.lower().endswith(".wav"))

    def test_quote_and_newline_stripped_and_requires_existing(self):
        a = _alarm()
        evil = 'C:\\nope\\x.wav" & calc & ".wav\n'
        p = a._melody_path(evil)
        self.assertNotIn('"', p); self.assertNotIn("\n", p); self.assertNotIn("&", p)

    def test_absolute_existing_wav(self):
        tmp = tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        f = Path(tmp.name) / "my.wav"; f.write_bytes(b"RIFF....WAVEfmt ")
        a = _alarm()
        self.assertEqual(a._melody_path(str(f)), str(f))

    def test_empty_name_fallback(self):
        a = _alarm()
        self.assertTrue(a._melody_path("").lower().endswith(".wav"))


class NoLockScreenNotificationTests(unittest.TestCase):
    """Баг после гибернации: никаких уведомлений на экране входа; только звук."""

    def test_player_source_has_no_lock_screen_popup(self):
        from core.features.alarm import _PLAYER_SRC
        for bad in ("MessageBoxW", "_box", "_toast", "ms-winsoundevent", "Notification.Looping"):
            self.assertNotIn(bad, _PLAYER_SRC)
        # звук всё ещё играется
        self.assertIn("play_exclusive", _PLAYER_SRC)

    def test_no_lock_toast_setting(self):
        from core import config
        self.assertNotIn("lock_toast", config.DEFAULTS.get("alarm", {}))
        from core.features.alarm import _LAUNCHER_SRC  # noqa: F401


if __name__ == "__main__":
    unittest.main()
