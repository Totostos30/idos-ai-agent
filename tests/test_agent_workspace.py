"""Agent workspace, document editing and the Graphify wrapper."""
from __future__ import annotations

import os
import pathlib
import tempfile
import unittest
from unittest import mock

TMP = tempfile.mkdtemp(prefix="idos-workspace-")
os.environ.setdefault("IDOS_HOME", TMP)

from core import config  # noqa: E402
from core.tools import document, files, graph  # noqa: E402


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        config.ensure_dirs()

    def test_workspace_is_visible_and_ignored(self):
        self.assertEqual(config.WORKSPACE, config.ROOT / "agent-workspace")
        for name in config.WORKSPACE_DIRS:
            self.assertTrue((config.WORKSPACE / name).is_dir(), name)
        ignore = (pathlib.Path(__file__).resolve().parents[1] / ".gitignore").read_text(encoding="utf-8")
        self.assertIn("/agent-workspace/", ignore)

    def test_relative_paths_and_aliases_use_the_new_workspace(self):
        for raw in ("workspace/notes/a.txt", "agent-workspace/notes/a.txt", "notes/a.txt"):
            self.assertEqual(files.resolve(raw), config.WORKSPACE / "notes" / "a.txt")


class DocumentEditTest(unittest.TestCase):
    def setUp(self):
        config.ensure_dirs()
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="idos-docs-"))

    def tearDown(self):
        import shutil

        shutil.rmtree(self.dir, ignore_errors=True)

    def test_docx_create_replace_append_and_read(self):
        path = self.dir / "sample.docx"
        document.run_sync("create", {"path": str(path), "title": "Договор", "text": "Старый текст\nСтрока"})
        result = document.run_sync("replace", {"path": str(path), "old": "Старый", "new": "Новый"})
        self.assertIn("1", result)
        document.run_sync("append", {"path": str(path), "text": "Дописано"})
        self.assertIn("Дописано", document.run_sync("read", {"path": str(path)}))
        import docx

        text = "\n".join(p.text for p in docx.Document(str(path)).paragraphs)
        self.assertIn("Новый текст", text)
        self.assertIn("Дописано", text)

    def test_xlsx_create_set_cell_and_add_row(self):
        path = self.dir / "sample.xlsx"
        document.run_sync("create", {"path": str(path), "title": "Данные", "text": "A;B\n1;2"})
        document.run_sync("set_cell", {"path": str(path), "sheet": "Данные", "cell": "C1", "value": "=A1+B1"})
        document.run_sync("add_row", {"path": str(path), "sheet": "Данные", "values": "[[3, 4]]"})
        from openpyxl import load_workbook

        sheet = load_workbook(str(path), data_only=False)["Данные"]
        self.assertEqual(sheet["C1"].value, "=A1+B1")
        self.assertEqual(sheet["A3"].value, 3)

    def test_pptx_create_replace_and_add_slide(self):
        path = self.dir / "sample.pptx"
        document.run_sync("create", {"path": str(path), "title": "Тема", "text": "Старый слайд"})
        document.run_sync("replace", {"path": str(path), "old": "Старый", "new": "Новый"})
        document.run_sync("add_slide", {"path": str(path), "title": "Второй", "text": "Текст"})
        from pptx import Presentation

        prs = Presentation(str(path))
        self.assertEqual(len(prs.slides), 2)
        texts = [shape.text for shape in prs.slides[0].shapes if getattr(shape, "has_text_frame", False)]
        self.assertTrue(any("Новый" in text for text in texts), texts)

    def test_odt_roundtrip(self):
        path = self.dir / "sample.odt"
        document.run_sync("create", {"path": str(path), "title": "Заголовок", "text": "Старый"})
        document.run_sync("replace", {"path": str(path), "old": "Старый", "new": "Новый"})
        document.run_sync("append", {"path": str(path), "text": "Ещё"})
        text = document.run_sync("read", {"path": str(path)})
        self.assertIn("Новый", text)
        self.assertIn("Ещё", text)

    def test_pdf_convert_roundtrip(self):
        docx_path = self.dir / "source.docx"
        pdf_path = self.dir / "source.pdf"
        back = self.dir / "back.docx"
        document.run_sync("create", {"path": str(docx_path), "title": "Отчёт", "text": "Текст отчёта"})
        document.run_sync("convert", {"path": str(docx_path), "to": "pdf", "out": str(pdf_path),
                                      "overwrite": True})
        self.assertTrue(pdf_path.is_file())
        document.run_sync("convert", {"path": str(pdf_path), "to": "docx", "out": str(back),
                                      "overwrite": True})
        self.assertTrue(back.is_file())
        self.assertIn("Текст", document.run_sync("read", {"path": str(back)}))

    def test_plain_write_cannot_corrupt_a_document(self):
        path = self.dir / "keep.docx"
        document.run_sync("create", {"path": str(path), "text": "Текст"})
        before = path.read_bytes()
        with self.assertRaises(Exception):
            files.write(path, "это не docx")
        self.assertEqual(path.read_bytes(), before)

    def test_legacy_office_is_not_supported(self):
        path = self.dir / "legacy.doc"
        path.write_bytes(b"\xd0\xcf\x11\xe0")
        with self.assertRaises(Exception):
            document.run_sync("read", {"path": str(path)})


class GraphToolTest(unittest.TestCase):
    def test_query_without_graph_explains_update(self):
        with mock.patch.object(graph, "graph_file", return_value=pathlib.Path("missing.json")):
            with self.assertRaises(Exception) as ctx:
                graph.run_sync("query", {"query": "test"})
            self.assertIn("update", str(ctx.exception))

    def test_update_and_query_delegate_to_cli(self):
        with mock.patch.object(graph, "_run", return_value="ok") as run:
            self.assertEqual(graph.run_sync("update", {}), "ok\nграф: " + str(graph.graph_file()))
            run.assert_called_once()
        with mock.patch.object(graph, "_need_graph", return_value=pathlib.Path("graph.json")), \
                mock.patch.object(graph, "_run", return_value="node") as run:
            self.assertEqual(graph.run_sync("node", {"name": "main"}), "node")
            self.assertIn("explain", run.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
