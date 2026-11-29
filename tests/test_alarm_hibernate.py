"""Гибернация из связки «будильник + гибернация» + отмена хода.

hibernate без подтверждения (осознанно); отложенное усыпление уходит только
после произнесения ответа; отмена хода снимает отложенную гибернацию.
Реальный shutdown /h здесь не вызывается."""
from __future__ import annotations

import unittest
from unittest import mock

from core.agent import Agent


def _agent() -> Agent:
    a = Agent.__new__(Agent)
    a.pending_hibernate = False
    a.confirms = {}
    a.run = None
    a.state = "idle"
    a.label = ""
    return a


class FlushHibernateTests(unittest.TestCase):
    def test_flush_runs_power_when_pending_and_clears(self):
        a = _agent()
        a.pending_hibernate = True
        with mock.patch("core.tools.system.power", return_value="перевожу в гибернацию") as p:
            a._flush_hibernate()
        p.assert_called_once_with("hibernate", 0)
        self.assertFalse(a.pending_hibernate)

    def test_flush_noop_when_not_pending(self):
        a = _agent()
        with mock.patch("core.tools.system.power") as p:
            a._flush_hibernate()
        p.assert_not_called()

    def test_flush_swallows_errors(self):
        a = _agent()
        a.pending_hibernate = True
        with mock.patch("core.tools.system.power", side_effect=RuntimeError("boom")), \
                mock.patch("core.agent.log"):  # _flush_hibernate логирует сбой, не пробрасывает
            try:
                a._flush_hibernate()
            except Exception as e:  # noqa: BLE001
                self.fail(f"_flush_hibernate raised: {e!r}")
        self.assertFalse(a.pending_hibernate)


class StopCancelsHibernateTests(unittest.TestCase):
    def test_stop_clears_pending_hibernate(self):
        a = _agent()
        a.pending_hibernate = True
        with mock.patch("core.bus.bus.emit"), mock.patch("core.tools.shell.kill_background", return_value=0):
            a.stop()
        self.assertFalse(a.pending_hibernate)


if __name__ == "__main__":
    unittest.main()
