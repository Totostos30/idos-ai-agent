"""Office task-pane tool: operations are queued for the add-in, not screen automation."""
from __future__ import annotations

import os
import pathlib
import tempfile
import unittest
from types import SimpleNamespace

TMP = tempfile.mkdtemp(prefix="idos-office-tool-")
os.environ.setdefault("IDOS_HOME", TMP)

import asyncio  # noqa: E402

from core.office_bridge import OfficeBridge  # noqa: E402
from core.tools import office, sheet, slides, word_format, word_read, word_text  # noqa: E402


class FakeBridge:
    def __init__(self, host="word"):
        self.active = SimpleNamespace(host=host, context={"meta": "selection", "text": "старый"})
        self.ops = []

    def current(self):
        return self.active

    def queue(self, op):
        self.ops.append(op)


class OfficeToolTest(unittest.TestCase):
    def ctx(self, bridge):
        return SimpleNamespace(app=SimpleNamespace(office_bridge=bridge))

    def test_word_replace_and_insert_queue_operations(self):
        bridge = FakeBridge("word")
        ctx = self.ctx(bridge)
        word_text.run_sync("replace", {"text": "Привет"}, ctx)
        word_text.run_sync("insert", {"text": "после"}, ctx)
        self.assertEqual(bridge.ops, [
            {"op": "replace_selection", "target": "selection", "text": "Привет"},
            {"op": "insert_after", "target": "selection", "text": "после"},
        ])
        self.assertIn("старый", office.run_sync("read", {}, ctx))

    def test_excel_cell_and_powerpoint_slide(self):
        excel = FakeBridge("excel")
        sheet.run_sync("set_cell", {"cell": "B2", "value": "42"}, self.ctx(excel))
        self.assertEqual(excel.ops, [{"op": "set_cell", "cell": "B2", "value": "42"}])
        ppt = FakeBridge("powerpoint")
        slides.run_sync("add_text", {"text": "Итог"}, self.ctx(ppt))
        self.assertEqual(ppt.ops, [{"op": "add_slide_text", "text": "Итог"}])

    def test_without_a_live_session_it_fails(self):
        with self.assertRaises(Exception):
            word_text.run_sync("replace", {"text": "x"},
                              SimpleNamespace(app=SimpleNamespace(office_bridge=None)))
        with self.assertRaises(Exception):
            sheet.run_sync("set_cell", {"cell": "A1", "value": "x"}, self.ctx(FakeBridge("word")))


class WordToolsTest(unittest.TestCase):
    def bridge(self):
        bridge = FakeBridge("word")
        bridge.active.context["data"] = {
            "paragraphs": [
                {"index": 0, "text": "Первый абзац", "style": "Normal"},
                {"index": 1, "text": "Привет мир. Позиция и позиция.", "style": "Normal"},
            ],
            "tables": [{"index": 0, "values": [["A", "Позиция A"], ["1", "2"]], "rows": 2}],
            "headerFooters": {"headers": [], "footers": [{"section": 0, "text": "Эйдос · черновик"}]},
            "selection": {"font": {"name": "Arial"}, "paragraph": {"alignment": "Left"}},
        }
        return bridge

    def test_read_search_and_table_row(self):
        ctx = SimpleNamespace(app=SimpleNamespace(office_bridge=self.bridge()))
        self.assertIn("Привет", word_read.run_sync("search", {"text": "привет"}, ctx))
        table = word_read.run_sync("search", {"text": "позиция"}, ctx)
        self.assertIn("Позиция", table)
        self.assertIn("таблица", table)
        self.assertEqual(table.count("[абзац 1]"), 2)
        footer = word_read.run_sync("search", {"text": "черновик"}, ctx)
        self.assertIn("нижний колонтитул", footer)
        self.assertIn("1", word_read.run_sync("table_row", {"index": 0, "row": 1}, ctx))
        self.assertIn("Arial", word_read.run_sync("formatting", {}, ctx))

    def test_word_format_queues_operation(self):
        bridge = self.bridge()
        ctx = SimpleNamespace(app=SimpleNamespace(office_bridge=bridge))
        word_format.run_sync("text", {"bold": True, "color": "#FF0000"}, ctx)
        self.assertEqual(bridge.ops[0]["op"], "format_text")
        self.assertTrue(bridge.ops[0]["attrs"]["bold"])


class OfficeBridgeTest(unittest.IsolatedAsyncioTestCase):
    async def test_new_chat_once_per_word_pane_session(self):
        class Agent:
            def __init__(self):
                self.created = []
                self.calls = []

            def new_chat(self, title="", activate=True):
                self.created.append((title, activate))
                return f"word-{len(self.created)}"

            async def ask_wait(self, text, **kwargs):
                self.calls.append(kwargs)
                return {"ok": True, "text": "ok", "run_id": "r"}

        agent = Agent()
        bridge = OfficeBridge(SimpleNamespace(agent=agent))
        payload = {"prompt": "Первый", "session_id": "pane-1",
                   "context": {"kind": "Word", "text": ""}}
        await asyncio.to_thread(bridge.ask, payload)
        payload["prompt"] = "Второй"
        await asyncio.to_thread(bridge.ask, payload)
        self.assertEqual(agent.created, [("Word", False)])
        self.assertEqual([c["chat_id"] for c in agent.calls], ["word-1", "word-1"])
        self.assertEqual(bridge._pane_chats, {"pane-1": "word-1"})

    async def test_different_panes_get_different_chats_and_missing_id_is_legacy(self):
        class Agent:
            def __init__(self):
                self.created = []
                self.calls = []

            def new_chat(self, title="", activate=True):
                self.created.append(title)
                return f"word-{len(self.created)}"

            async def ask_wait(self, text, **kwargs):
                self.calls.append(kwargs)
                return {"ok": True, "text": "ok", "run_id": "r"}

        agent = Agent()
        bridge = OfficeBridge(SimpleNamespace(agent=agent))
        await asyncio.to_thread(bridge.ask, {"prompt": "a", "session_id": "pane-a",
                                             "context": {"kind": "Word", "text": ""}})
        await asyncio.to_thread(bridge.ask, {"prompt": "b", "session_id": "pane-b",
                                             "context": {"kind": "Word", "text": ""}})
        await asyncio.to_thread(bridge.ask, {"prompt": "legacy",
                                             "context": {"kind": "Word", "text": ""}})
        self.assertEqual(agent.created, ["Word", "Word"])
        self.assertEqual([c["chat_id"] for c in agent.calls], ["word-1", "word-2", None])

    async def test_busy_agent_does_not_receive_word_prompt(self):
        class Agent:
            run = SimpleNamespace(task=None)

            async def ask_wait(self, text, **kwargs):
                raise AssertionError("busy agent must not be called")

        bridge = OfficeBridge(SimpleNamespace(agent=Agent()))
        with self.assertRaises(RuntimeError):
            await asyncio.to_thread(bridge.ask, {
                "prompt": "Word prompt", "session_id": "pane-busy",
                "context": {"kind": "Word", "text": ""},
            })

    async def test_ask_collects_operations_for_the_pane(self):
        class Agent:
            async def ask_wait(self, text, **kwargs):
                bridge.queue({"op": "replace_selection", "text": "Привет"})
                return {"ok": True, "text": "Готово", "run_id": "r1"}

        app = SimpleNamespace(agent=Agent())
        bridge = OfficeBridge(app)
        app.office_bridge = bridge
        result = await asyncio.to_thread(bridge.ask, {
            "prompt": "Напиши Привет",
            "context": {"kind": "Word", "text": "старый"},
        })
        self.assertEqual(result["text"], "Готово")
        self.assertEqual(result["operations"], [{"op": "replace_selection", "text": "Привет"}])
        self.assertIsNone(bridge.current())

    async def test_insert_then_replace_does_not_duplicate_text(self):
        class Agent:
            async def ask_wait(self, text, **kwargs):
                bridge.queue({"op": "insert_after", "text": "Привет"})
                bridge.queue({"op": "replace_selection", "text": "Привет"})
                return {"ok": True, "text": "Готово", "run_id": "r2"}

        app = SimpleNamespace(agent=Agent())
        bridge = OfficeBridge(app)
        app.office_bridge = bridge
        result = await asyncio.to_thread(bridge.ask, {
            "prompt": "Напиши Привет",
            "context": {"kind": "Word", "text": ""},
        })
        self.assertEqual(result["operations"], [{"op": "replace_selection", "text": "Привет"}])


if __name__ == "__main__":
    unittest.main()
