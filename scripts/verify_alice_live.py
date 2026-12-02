"""Живая проверка Алисы — единственного поиска IDOS (без сети, кроме самой Алисы).

Запуск:  .venv\\Scripts\\python.exe scripts\\verify_alice_live.py

Что проверяется:
  1. headless-сессия с профилем из experimental.alice_profile;
  2. вход в Яндекс (cookie Session_id) — должен быть выполнен заранее (alice login);
  3. отсутствие капчи и рабочие селекторы;
  4. ответ на первый вопрос;
  5. уточнение в том же чате (страница не перезагружается);
  6. новый чат по просьбе (/chat/);
  7. закрытие браузера.

Код возврата: 0 — всё прошло, 1 — есть FAIL.
"""
from __future__ import annotations

import asyncio
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from core import config  # noqa: E402
from core.tools import alice  # noqa: E402


class Checks:
    def __init__(self) -> None:
        self.rows: list[tuple[str, bool, str]] = []

    def add(self, name: str, ok: bool, detail: str = "") -> None:
        self.rows.append((name, bool(ok), detail))
        mark = "PASS" if ok else "FAIL"
        print(f"[{mark}] {name}" + (f" | {detail}" if detail else ""))

    def summary(self) -> int:
        failed = [r for r in self.rows if not r[1]]
        print(f"\nИтог: {len(self.rows) - len(failed)}/{len(self.rows)} проверок прошло")
        for name, _ok, detail in failed:
            print(f"  FAIL: {name}" + (f" — {detail}" if detail else ""))
        return 1 if failed else 0


def clip(text: str, limit: int = 120) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


async def main() -> int:
    checks = Checks()
    settings = config.Settings(config.SETTINGS_FILE)
    state = alice.Alice(settings=settings)
    try:
        started = time.perf_counter()
        page = await state.current_page()
        url = str(getattr(page, "url", ""))
        checks.add("headless: страница Алисы открыта", url.startswith("https://alice.yandex.ru"), url)
        checks.add("headless: запуск быстрый (<30 с)", time.perf_counter() - started < 30,
                   f"{time.perf_counter() - started:.1f} с")

        logged = await state.logged_in(page)
        checks.add("вход: Яндекс-сессия найдена", logged, "" if logged else "выполните alice login")

        signs = await alice.captcha_signs(page)
        checks.add("капча: не обнаружена на старте", not signs, "; ".join(signs))

        report = await state.selectors_report()
        checks.add("селекторы: поле ввода найдено", "Поле ввода" in report and "textarea" in report)
        checks.add("селекторы: отчёт содержит статус входа", "Вход:" in report)
        checks.add("селекторы: упоминание капчи", "Капча:" in report)

        started = time.perf_counter()
        first = await state.ask("Сколько будет 2 плюс 2? Ответь одним числом.", timeout=120)
        checks.add("ответ: первый вопрос", bool(first.strip()),
                   f"{first[:60]!r}, {time.perf_counter() - started:.1f} с")
        checks.add("ответ: похож на число/краткий", "4" in (first or ""), clip(first))

        url_after_first = str(getattr(page, "url", ""))
        second = await state.ask("А если прибавить ещё 3?", timeout=120)
        url_after_second = str(getattr(page, "url", ""))
        checks.add("уточнение: ответ получен", bool(second.strip()), clip(second))
        checks.add("уточнение: тот же чат (без перехода)", url_after_first == url_after_second,
                   f"{url_after_first} -> {url_after_second}")

        report_after = await state.selectors_report()
        checks.add("селекторы: блоки ответа видны после ответа",
                   "Блоки ответа" in report_after and "пока пусто" not in report_after)

        signs = await alice.captcha_signs(page)
        checks.add("капча: не появилась после ответов", not signs, "; ".join(signs))

        message = await state.new_chat()
        url_new = str(getattr(page, "url", ""))
        checks.add("новый чат: открыт /chat/", "/chat/" in url_new, message)

        await state.close()
        checks.add("закрытие: менеджер освобождён", state.manager is None and state.page is None)
    except Exception as exc:  # noqa: BLE001 - проверка должна напечатать отчёт, а не трейсбек
        checks.add("исключение при проверке", False, f"{type(exc).__name__}: {exc}")
        try:
            await state.close()
        except Exception:  # noqa: BLE001
            pass
    return checks.summary()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
