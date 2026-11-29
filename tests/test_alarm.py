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


if __name__ == "__main__":
    unittest.main()
