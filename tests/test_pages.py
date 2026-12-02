"""Читалка HTML (core/tools/pages.py): заголовок, article/main, списки и описание.

Веб-поиска больше нет; этот модуль остался для browser.snapshot/read, поэтому тесты
проверяют только извлечение текста, без сети.
"""
from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import unittest

TMP = pathlib.Path(tempfile.mkdtemp(prefix="idos-pages-"))
os.environ.setdefault("IDOS_HOME", str(TMP))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from core.tools import pages  # noqa: E402

ARTICLE = "<p>" + "Это длинный абзац статьи о погоде в Москве. " * 12 + "</p>"
PAGE = ("<html><head><meta charset='windows-1251'><title>Погода — новости</title>"
        "<meta name='description' content='Краткое описание страницы'></head><body>"
        "<nav>Меню Главная Контакты</nav><article><h2>Прогноз</h2><ul><li>Понедельник: +3</li>"
        "<li>Вторник: дождь</li></ul>" + ARTICLE + "</article><script>var x = 1;</script>"
        "<footer>Подвал</footer></body></html>").encode("cp1251")


class PagesTest(unittest.TestCase):
    def test_extract_article(self):
        title, body = pages.extract(PAGE.decode("cp1251"))
        self.assertEqual(title, "Погода — новости")
        self.assertIn("## Прогноз", body)
        self.assertIn("• Понедельник: +3", body)
        self.assertTrue(body.startswith("Краткое описание страницы"))
        for junk in ("Меню", "var x", "Подвал"):
            self.assertNotIn(junk, body)

    def test_clean_collapses_junk(self):
        self.assertEqual(pages.clean("  a  \n\n\n\n b  "), "a\n\nb")
        self.assertEqual(pages.clean("•\n#\nтекст"), "текст")

    def test_first_line(self):
        self.assertEqual(pages.first_line(ValueError("первая строка\nвторая")), "первая строка")
        self.assertEqual(pages.first_line(ValueError("")), "ValueError")
        self.assertLessEqual(len(pages.first_line(ValueError("x" * 1000))), 300)


if __name__ == "__main__":
    unittest.main()
