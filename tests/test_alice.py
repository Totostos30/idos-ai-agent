"""Инструмент alice: вход, селекторы, капча и постоянный чат на поддельной странице.

Живой Яндекс не нужен: заглушка воспроизводит поле ввода, блоки ответа, кнопку
«Стоп» во время генерации и маркеры капчи.
"""
from __future__ import annotations

import asyncio
import os
import pathlib
import sys
import tempfile
import unittest
from urllib.parse import urlparse

TMP = pathlib.Path(tempfile.mkdtemp(prefix="idos-alice-"))
os.environ.setdefault("IDOS_HOME", str(TMP))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from core.tools import Context, FinalAnswer, ToolError, build_registry  # noqa: E402
from core.tools import alice  # noqa: E402
from unittest import mock  # noqa: E402


class FakeSettings:
    def __init__(self, values=None):
        self.values = values or {}

    def get(self, key, default=None):
        return self.values.get(key, default)


class App:
    def __init__(self, **settings):
        self.settings = FakeSettings(settings)


class FakeTTS:
    def __init__(self) -> None:
        self.said: list[str] = []

    async def say(self, text, interrupt=True):
        self.said.append(text)
        return True


class FakeNode:
    def __init__(self, text):
        self.text = text

    async def inner_text(self):
        return self.text


class FakeKeyboard:
    def __init__(self, page):
        self.page = page

    async def press(self, key):
        if key == "Enter":
            self.page.submitted = True
            if self.page.reply:
                self.page.messages.append(self.page.reply)

    async def type(self, text, **kwargs):
        self.page.typed = text


class FakeLocator:
    def __init__(self, page, selector):
        self.page = page
        self.selector = selector

    @property
    def first(self):
        return self

    async def count(self):
        low = self.selector.lower()
        if "stop" in low:
            self.page.stop_polls += 1
            return 1 if self.page.stop_polls <= 1 else 0
        if "captcha" in low:
            return self.page.captcha
        if self.selector == self.page.answer_selector:
            return len(self.page.messages)
        if ("textarea" in low or "contenteditable" in low or "textbox" in low
                or self.selector.startswith("input")):
            return 1 if self.page.has_field else 0
        return 0

    def nth(self, index):
        return FakeNode(self.page.messages[index])

    async def inner_text(self):
        return self.page.sample

    async def is_visible(self):
        return self.page.has_field

    async def wait_for(self, **kwargs):
        if not self.page.has_field:
            raise RuntimeError("нет поля ввода")

    async def fill(self, value, **kwargs):
        self.page.typed = value

    async def click(self, **kwargs):
        return None


class FakePage:
    answer_selector = alice.DEFAULT_ANSWER

    def __init__(self, messages=None):
        self.messages = list(messages or [])
        self.typed = ""
        self.submitted = False
        self.stop_polls = 0
        self.has_field = True
        self.closed = False
        self.url = alice.DEFAULT_URL
        self.reply = "Ответ Алисы."
        self.captcha = 0
        self.sample = "пример"
        self.body_text = ""
        self.keyboard = FakeKeyboard(self)

    def locator(self, selector):
        return FakeLocator(self, selector)

    async def evaluate(self, script, *args):
        if "host" in script:
            return urlparse(self.url).netloc
        return self.url

    async def inner_text(self, selector):
        return self.body_text

    async def wait_for_load_state(self, state, **kwargs):
        return None

    def is_closed(self):
        return self.closed

    async def goto(self, url, **kwargs):
        self.url = url
        return None


class FakeContext:
    def __init__(self, page):
        self.page = page

    async def new_page(self):
        return self.page


class FakeManager:
    def __init__(self, page, headless=True):
        self.page = page
        self.context = FakeContext(page)
        self.lock = asyncio.Lock()
        self.headless_mode = headless
        self.closed = 0

    def pages(self):
        return [self.page]

    async def ensure(self):
        return None

    async def close(self):
        self.closed += 1


def run(coro):
    return asyncio.run(coro)


class SlowTests(unittest.TestCase):
    """Опрос ответа/входа не должен ждать реальные секунды."""

    def setUp(self):
        self.saved_poll = alice.POLL_SECONDS
        self.saved_login = alice.LOGIN_POLL_SECONDS
        self.saved_min = alice.LOGIN_MIN_SECONDS
        alice.POLL_SECONDS = 0.01
        alice.LOGIN_POLL_SECONDS = 0.01
        alice.LOGIN_MIN_SECONDS = 0.5

    def tearDown(self):
        alice.POLL_SECONDS = self.saved_poll
        alice.LOGIN_POLL_SECONDS = self.saved_login
        alice.LOGIN_MIN_SECONDS = self.saved_min


class ComposeTest(unittest.TestCase):
    def test_home_address_is_used(self):
        question = "где ближайшая булочная?"
        plain = alice.build_query(App(), question)
        self.assertTrue(plain.startswith(question))
        self.assertIn("одним коротким абзацем", plain)
        self.assertIn("Запрещены списки", plain)
        composed = alice.build_query(App(**{"alice.home_address": "Москва, Тверская 1"}), question)
        self.assertIn("Москва, Тверская 1", composed)
        self.assertIn(question, composed)
        self.assertTrue(composed.endswith(alice.ANSWER_RULES))

    def test_brevity_suffix_is_always_appended(self):
        out = alice.build_query(App(), "погода")
        self.assertTrue(out.endswith(alice.ANSWER_RULES))
        self.assertFalse(out.startswith("Пользователь живёт"))

    def test_pick_answer_prefers_the_question_echo(self):
        texts = ["Привет! Чем помочь?", "Скопировать", "Ближайшая булочная на Тверской, 300 метров."]
        self.assertEqual(alice.pick_answer(texts, "где ближайшая булочная?"),
                         "Ближайшая булочная на Тверской, 300 метров.")
        self.assertEqual(alice.pick_answer(["Спросила: где булочная? Ответ ниже...", "коротко"], "где булочная?"),
                         "Спросила: где булочная? Ответ ниже...")

    def test_pick_answer_skips_noise_only(self):
        self.assertEqual(alice.pick_answer(["Скопировать", "Источники"], "вопрос"), "")
        self.assertEqual(alice.pick_answer([], "вопрос"), "")

    def test_pick_answer_accepts_short_answers(self):
        self.assertEqual(alice.pick_answer(["4"], "сколько будет 2 плюс 2?"), "4")
        self.assertEqual(alice.pick_answer(["да"], "подтверди"), "да")

    def test_clean_answer_drops_service_lines(self):
        self.assertEqual(alice.clean_answer("Ответ\n\nСкопировать\n\nИсточники\n\nЕщё"), "Ответ")

    def test_selectors_fall_back_to_defaults(self):
        state = alice.Alice(FakeSettings(), FakeManager(FakePage()))
        self.assertEqual(state.answer_selector(), alice.DEFAULT_ANSWER)
        self.assertEqual(state.input_selector(), alice.DEFAULT_INPUT)
        custom = alice.Alice(FakeSettings({"alice.answer_selector": ".reply"}), FakeManager(FakePage()))
        self.assertEqual(custom.answer_selector(), ".reply")

    def test_new_chat_url_is_built_from_base(self):
        self.assertEqual(alice.chat_url("https://alice.yandex.ru/"), "https://alice.yandex.ru/chat/")
        self.assertEqual(alice.chat_url("https://alice.yandex.ru/chat/old"), "https://alice.yandex.ru/chat/")
        self.assertEqual(alice.chat_url(""), "https://alice.yandex.ru/chat/")

    def test_profile_and_headless_settings(self):
        state = alice.Alice(FakeSettings(), FakeManager(FakePage()))
        self.assertTrue(state.profile_dir().endswith("alice-profile"))
        self.assertTrue(state.headless())
        custom = alice.Alice(FakeSettings({"experimental.alice_profile": "D:\\alice",
                                           "experimental.alice_headless": False}), FakeManager(FakePage()))
        self.assertEqual(custom.profile_dir(), "D:\\alice")
        self.assertFalse(custom.headless())


class AskFlowTest(SlowTests):
    def make(self, **settings):
        page = FakePage()
        state = alice.Alice(FakeSettings(settings), FakeManager(page))
        return state, page

    def test_ask_types_and_returns_answer(self):
        state, page = self.make()
        page.reply = "Ближайшая булочная на Тверской, 300 метров."
        answer = run(state.ask("где ближайшая булочная?", timeout=15))
        self.assertEqual(answer, "Ближайшая булочная на Тверской, 300 метров.")
        self.assertEqual(page.typed, "где ближайшая булочная?")
        self.assertTrue(page.submitted)

    def test_ask_keeps_the_same_page_and_chat(self):
        state, page = self.make()
        page.reply = "Первый ответ."
        run(state.ask("первый вопрос", timeout=10))
        page.reply = "Уточнение по тому же чату."
        answer = run(state.ask("а если точнее?", timeout=10))
        self.assertIn("Уточнение", answer)
        self.assertIs(state.page, page)
        self.assertEqual(state.manager.closed, 0)
        self.assertFalse(page.url.endswith("/chat/"))

    def test_ask_without_field_raises(self):
        state, page = self.make()
        page.has_field = False
        with self.assertRaises(ToolError) as ctx:
            run(state.ask("вопрос", timeout=5))
        self.assertIn("alice login", str(ctx.exception))

    def test_ask_returns_empty_when_nothing_appears(self):
        state, page = self.make()
        page.reply = ""
        self.assertEqual(run(state.ask("вопрос", timeout=6)), "")

    def test_wait_stops_when_the_browser_was_closed(self):
        page = FakePage()
        state = alice.Alice(FakeSettings(), FakeManager(page))
        page.closed = True
        self.assertEqual(run(state._wait_answer(page, "вопрос", [], 30)), "")

    def test_pick_answer_prefers_the_last_block(self):
        # после перерисовки страницы в выдаче есть старые ответы: новый — последний
        texts = ["Старый ответ про JAS 1126, довольно длинный.", "4"]
        self.assertEqual(alice.pick_answer(texts, "сколько будет 2 плюс 2?", prefer_last=True), "4")
        self.assertEqual(alice.pick_answer(texts, "сколько будет 2 плюс 2?"),
                         "Старый ответ про JAS 1126, довольно длинный.")

    def test_new_chat_navigates_to_chat_url(self):
        page = FakePage()
        state = alice.Alice(FakeSettings(), FakeManager(page))
        run(state.new_chat())
        self.assertEqual(page.url, "https://alice.yandex.ru/chat/")


class LoginTest(SlowTests):
    def test_login_opens_visible_window_and_closes_after_success(self):
        page = FakePage()
        visible = FakeManager(page, headless=False)

        def factory(*args, **kwargs):
            self.assertEqual(kwargs.get("headless"), False)
            return visible

        state = alice.Alice(FakeSettings(), None)
        calls = {"n": 0}

        async def logged_in(self, _page):
            calls["n"] += 1
            return calls["n"] > 1  # первый опрос — ещё нет, второй — вошли

        with mock.patch.object(alice, "BrowserManager", factory), \
                mock.patch.object(alice.Alice, "logged_in", logged_in):
            message = run(state.login(timeout=60))
        self.assertIn("Вход выполнен", message)
        self.assertEqual(visible.closed, 1)
        self.assertIsNone(state.manager)

    def test_login_times_out_cleanly(self):
        page = FakePage()
        visible = FakeManager(page, headless=False)
        state = alice.Alice(FakeSettings(), None)

        async def never(self, _page):
            return False

        with mock.patch.object(alice, "BrowserManager", lambda *a, **k: visible), \
                mock.patch.object(alice.Alice, "logged_in", never):
            message = run(state.login(timeout=0.5))
        self.assertIn("Не дождались", message)
        self.assertEqual(visible.closed, 1)


class SelectorsTest(unittest.TestCase):
    def test_report_lists_working_candidates(self):
        page = FakePage(messages=["Ответ"])
        page.sample = "Напишите сообщение"
        state = alice.Alice(FakeSettings(), FakeManager(page))

        async def logged(self, _page):
            return True

        with mock.patch.object(alice.Alice, "logged_in", logged):
            report = run(state.selectors_report())
        self.assertIn("Вход: да", report)
        self.assertIn("textarea", report)
        self.assertIn("Капча: не видно", report)

    def test_report_explains_empty_chat(self):
        state = alice.Alice(FakeSettings(), FakeManager(FakePage()))

        async def logged(self, _page):
            return True

        with mock.patch.object(alice.Alice, "logged_in", logged):
            report = run(state.selectors_report())
        self.assertIn("пока пусто", report)
        self.assertIn("не обязательно смена вёрстки", report)

    def test_report_shows_not_logged_in(self):
        state = alice.Alice(FakeSettings(), FakeManager(FakePage()))

        async def not_logged(self, _page):
            return False

        with mock.patch.object(alice.Alice, "logged_in", not_logged):
            report = run(state.selectors_report())
        self.assertIn("Вход: нет", report)
        self.assertIn("alice login", report)


class CaptchaTest(SlowTests):
    def test_signs_find_marked_page(self):
        page = FakePage()
        page.captcha = 2
        page.body_text = "Подтвердите, что запросы отправляли вы"
        signs = run(alice.captcha_signs(page))
        self.assertTrue(any("captcha" in s.lower() for s in signs))
        self.assertTrue(any("запросы отправляли" in s for s in signs))

    def test_report_logs_a_warning(self):
        with self.assertLogs("idos.alice", level="WARNING") as logs:
            message = alice.report_captcha(["селектор .smart-captcha ×1"], "вход")
        self.assertIn("похоже на капчу", message)
        self.assertTrue(any("похоже на капчу" in line for line in logs.output))
        self.assertEqual(alice.report_captcha([]), "")


class HandlerTest(unittest.TestCase):
    def test_ask_speaks_and_raises_final_answer(self):
        page = FakePage()
        manager = FakeManager(page)
        state = alice.Alice(FakeSettings(), manager)
        app = App()
        app.alice = state
        app.tts = FakeTTS()

        async def fake_ask(self, question, timeout=None):
            return "Алиса: ответ."

        async def call():
            with mock.patch.object(alice.Alice, "ask", fake_ask):
                with self.assertRaises(FinalAnswer) as caught:
                    await alice.handler("ask", {"question": "где булочная?"},
                                        Context(app=app, cancel=asyncio.Event()))
                return caught.exception

        final = run(call())
        self.assertEqual(final.text, "Алиса: ответ.")
        self.assertTrue(final.spoken)
        self.assertEqual(app.tts.said, ["Алиса: ответ."])
        self.assertEqual(manager.closed, 0)

    def test_speak_never_suppresses_voice(self):
        app = App(**{"voice.speak_replies": "never"})
        app.alice = alice.Alice(app.settings, FakeManager(FakePage()))
        app.tts = FakeTTS()

        async def fake_ask(self, question, timeout=None):
            return "Ответ."

        async def call():
            with mock.patch.object(alice.Alice, "ask", fake_ask):
                with self.assertRaises(FinalAnswer) as caught:
                    await alice.handler("ask", {"question": "вопрос"}, Context(app=app, cancel=asyncio.Event()))
                return caught.exception

        final = run(call())
        self.assertEqual(final.text, "Ответ.")
        self.assertFalse(final.spoken)
        self.assertEqual(app.tts.said, [])

    def test_empty_question_is_rejected(self):
        async def call():
            return await alice.handler("ask", {"question": "  "}, Context(app=App(), cancel=asyncio.Event()))

        with self.assertRaises(ToolError):
            run(call())

    def test_actions_are_registered(self):
        reg = build_registry(App(), ["alice"])
        for action in ("ask", "new_chat", "login", "selectors", "close"):
            self.assertIn(action, reg.tools["alice"].actions)


class RegistryTest(unittest.TestCase):
    def test_registered_and_read_only(self):
        reg = build_registry(App(), ["alice"])
        self.assertIn("alice", reg.names())
        self.assertEqual(reg.kind("alice", "ask"), "read")
        self.assertFalse(reg.needs_confirm("alice", "ask", "danger"))

    def test_disabled_tool_is_hidden(self):
        reg = build_registry(App(**{"alice.enabled": False}), ["alice"])
        self.assertNotIn("alice", reg._available())

    def test_hint_pulls_the_tool_into_the_step(self):
        reg = build_registry(App(), ["alice"])
        names = {schema["function"]["name"] for schema in reg.select("спроси у алисы, где булочная")}
        self.assertIn("alice", names)

    def test_alice_by_name_is_sticky(self):
        from core.agent_text import wants_alice

        self.assertTrue(wants_alice("Алиса, где ближайшая булочная?"))
        self.assertTrue(wants_alice("спроси у нейро про пробки"))
        self.assertFalse(wants_alice("найди погоду в интернете"))


if __name__ == "__main__":
    unittest.main()
