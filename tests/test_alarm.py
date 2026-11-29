"""Юнит-тесты будильника: вычисление ближайшего срабатывания, разбор дней, закрытие
пропущенных/сработавших будильников, дедупликация звонка, защита звука.

Реальное пробуждение Windows, экран входа, SYSTEM-задача и WASAPI здесь не
проверяются — только чистая логика и порядок состояний."""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta
from unittest import mock

from core.features.alarm import Alarm, _next_fire


def _dt(s: str) -> datetime:
    return datetime.fromisoformat(s)


class NextFireTests(unittest.TestCase):
    def test_once_today_if_time_in_future(self):
        a = {"time": "23:00", "kind": "once"}
        self.assertEqual(_next_fire(a, _dt("2026-11-23T10:00")), _dt("2026-11-23T23:00"))

    def test_once_tomorrow_if_time_passed(self):
        a = {"time": "07:00", "kind": "once"}
        self.assertEqual(_next_fire(a, _dt("2026-11-23T10:00")), _dt("2026-11-24T07:00"))

    def test_weekly_today_if_time_in_future_and_weekday_matches(self):
        # 2026-11-23 — понедельник (weekday 0)
        a = {"time": "23:00", "kind": "weekly", "days": [0]}
        self.assertEqual(_next_fire(a, _dt("2026-11-23T10:00")), _dt("2026-11-23T23:00"))

    def test_weekly_skips_today_if_time_passed(self):
        a = {"time": "07:00", "kind": "weekly", "days": [0]}
        self.assertEqual(_next_fire(a, _dt("2026-11-23T10:00")), _dt("2026-11-30T07:00"))

    def test_weekly_next_matching_weekday(self):
        a = {"time": "09:00", "kind": "weekly", "days": [2, 4]}  # ср, пт
        # понедельник 10:00 -> среда
        self.assertEqual(_next_fire(a, _dt("2026-11-23T10:00")), _dt("2026-11-25T09:00"))

    def test_weekly_no_days_returns_none(self):
        self.assertIsNone(_next_fire({"time": "09:00", "kind": "weekly", "days": []}, _dt("2026-11-23T10:00")))

    def test_weekly_does_not_refire_same_slot(self):
        a = {"time": "09:00", "kind": "weekly", "days": [0]}
        # ровно в момент срабатывания — следующая неделя, не тот же слот
        self.assertEqual(_next_fire(a, _dt("2026-11-23T09:00")), _dt("2026-11-30T09:00"))

    def test_date_in_future_and_past(self):
        a = {"time": "07:00", "kind": "date", "date": "2026-12-01"}
        self.assertEqual(_next_fire(a, _dt("2026-11-23T10:00")), _dt("2026-12-01T07:00"))
        self.assertIsNone(_next_fire(a, _dt("2026-12-02T10:00")))

    def test_date_invalid_returns_none(self):
        self.assertIsNone(_next_fire({"time": "07:00", "kind": "date", "date": "не дата"}, _dt("2026-11-23T10:00")))


def _alarm() -> Alarm:
    """Alarm без побочных эффектов: _save/_unregister_task отключены."""
    obj = Alarm(app=mock.Mock())
    obj.alarms = []
    obj._save = mock.Mock()
    obj._unregister_task = mock.Mock()
    obj._sys_tasks = {}
    obj._fire = mock.Mock()
    return obj


class CheckTests(unittest.TestCase):
    def test_once_missed_over_6h_is_disabled_and_unregistered(self):
        a = _alarm()
        past = (_dt("2020-01-01T00:00")).isoformat()
        a.alarms = [{"id": "x", "kind": "once", "time": "07:00", "enabled": True, "next": past}]
        a._check()
        self.assertFalse(a.alarms[0]["enabled"])
        a._unregister_task.assert_called()
        a._save.assert_called()
        a._fire.assert_not_called()

    def test_date_missed_over_6h_is_disabled_and_unregistered(self):
        a = _alarm()
        past = (_dt("2020-01-01T00:00")).isoformat()
        a.alarms = [{"id": "x", "kind": "date", "time": "07:00", "date": "2020-01-01",
                     "enabled": True, "next": past}]
        a._check()
        self.assertFalse(a.alarms[0]["enabled"])
        a._unregister_task.assert_called()
        a._fire.assert_not_called()

    def test_weekly_missed_over_6h_is_rescheduled_not_disabled(self):
        a = _alarm()
        # понедельник 09:00 в прошлом, сейчас вторник
        past = (_dt("2026-11-23T09:00")).isoformat()
        a.alarms = [{"id": "x", "kind": "weekly", "time": "09:00", "days": [0],
                     "enabled": True, "next": past}]
        with mock.patch("core.features.alarm._now", return_value=_dt("2026-11-24T10:00")):
            a._check()
        self.assertTrue(a.alarms[0]["enabled"])
        self.assertEqual(a.alarms[0]["next"], _dt("2026-11-30T09:00").isoformat())
        a._fire.assert_not_called()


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


class FireTests(unittest.TestCase):
    """N5: _sys_live не сбрасывается перед проверкой дедупликации."""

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
        self.assertTrue(a._sys_live, "_sys_live не должен сбрасываться до проверки")


class ValidationTests(unittest.TestCase):
    """N8: kind=weekly days вне 0..6 / не int отвергаются, _trigger_ps не падает."""

    def test_trigger_ps_weekly_drops_out_of_range(self):
        a = _alarm()
        trig = a._trigger_ps({"time": "09:00", "kind": "weekly", "days": [0, 7, -1, 99, 2]})
        self.assertIn("Monday", trig)
        self.assertIn("Wednesday", trig)
        self.assertNotIn("Sunday", trig.split("-At")[0].replace("Monday", ""))  # 7 не даёт Sunday от d=7
        # нет валидных дней -> понедельник
        trig2 = a._trigger_ps({"time": "09:00", "kind": "weekly", "days": [7, 99]})
        self.assertIn("Monday", trig2)


class RingLockTests(unittest.TestCase):
    """Гонки: единый замок вокруг состояния звонка; страховка снимается."""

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
        a._firing = None
        a._sys_live = False
        a._sound_thread = None
        a._start_core_sound = mock.Mock()
        with mock.patch("core.features.alarm.bus.emit"):
            # _locked_fallback берёт _ring, внутри зовёт _start_core_sound, который тоже берёт _ring
            a._firing = {"id": "x"}
            a._locked_fallback({"id": "x"})
        a._start_core_sound.assert_called_once()


if __name__ == "__main__":
    unittest.main()
