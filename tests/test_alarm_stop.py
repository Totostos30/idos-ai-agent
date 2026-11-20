"""Экстренная остановка будильника из карточки островка.

После выхода ноутбука из сна поток-плейер может стоять в блокирующем COM-вызове
микшера и не увидеть событие остановки, поэтому кнопка «Отключить» обязана
глушить MCI-алиас сама, не полагаясь на поток.
"""
from __future__ import annotations

import threading
import types
import unittest

from core.features.alarm import Alarm
from core import bus


class TestAlarmCardStop(unittest.TestCase):
    def _alarm(self) -> Alarm:
        app = types.SimpleNamespace(settings={"alarm": {"melody": "Kalimbells.mp3", "volume": 70, "repeats": 1}})
        return Alarm(app)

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


if __name__ == "__main__":
    unittest.main()
