"""Алиса (Яндекс) — единственный источник ответов из интернета.

Работает в скрытом (headless) браузере Playwright с отдельным persistent-профилем:
сессия Яндекса живёт между запросами, вкладка и чат не закрываются, поэтому
уточнения продолжают ту же беседу. Новый чат — только по явной просьбе
(action=new_chat → https://alice.yandex.ru/chat/).

Первый вход выполняется один раз в видимом окне (action=login): пользователь
логинится в Яндекс, профиль сохраняется в каталоге из experimental.alice_profile,
дальше Алиса открывается без окна.

При смене вёрстки селекторы правятся в настройках (alice.input_selector /
alice.answer_selector), а action=selectors показывает, какие кандидаты реально
работают. Капча пока только диагностируется (лог + отчёт), без обхода.
"""
from __future__ import annotations

import asyncio
import importlib.util
import logging
import re
from collections import Counter
from typing import Any, Callable

from .. import config
from ..util import clip
from . import A, S, FinalAnswer, Tool, ToolError, get_float, need
from .browser import BrowserManager, settle, snapshot

log = logging.getLogger("idos.alice")
DEFAULT_URL = "https://alice.yandex.ru/"
DEFAULT_INPUT = ("textarea, [contenteditable='true'], [role='textbox'], input[type='text'], "
                 "input[type='search'], input:not([type])")
DEFAULT_ANSWER = ("[data-testid='answer'], [class*='answer' i], [class*='response' i], "
                  "[class*='Markdown' i], [class*='markdown' i]")
# Кандидаты для отчёта action=selectors: по ним видно, что менять в настройках при смене вёрстки.
INPUT_CANDIDATES = ("textarea", "[contenteditable='true']", "[role='textbox']", "input[type='text']",
                    "input[type='search']", "input:not([type])")
ANSWER_CANDIDATES = ("[data-testid='answer']", "[class*='answer' i]", "[class*='response' i]",
                     "[class*='Markdown' i]", "[class*='markdown' i]")
STOP_BUTTON = "[data-testid*='stop' i], [class*='stop-button' i]"
# Гостевая страница Алисы тоже показывает поле ввода, поэтому вход проверяем по cookie
# сессии Яндекса; кнопка «Войти» — запасной признак, если cookie недоступны.
LOGIN_BUTTON = "button:has-text('Войти')"
# Отладочный детект капчи: показываем проблему в логе, но не пытаемся её решать.
CAPTCHA_SELECTORS = (".smart-captcha", "[class*='smart-captcha' i]", "iframe[src*='captcha' i]",
                     "#captcha", "[data-testid*='captcha' i]", "[class*='captcha' i]")
CAPTCHA_TEXTS = ("подтвердите, что запросы отправляли вы", "я не робот", "введите символы с картинки",
                 "введите код с картинки", "доступ ограничен")
MAX_QUERY = 1500
POLL_SECONDS = 1.2
LOGIN_POLL_SECONDS = 2.0
LOGIN_MIN_SECONDS = 30.0  # меньше ждать вход смысла нет; в тестах подменяется
IDLE_POLLS = 3  # столько подряд одинаковых опросов подряд считаем концом ответа
UI_NOISE = {"скопировать", "поделиться", "источники", "нравится", "не нравится", "ещё", "стоп", "остановить"}
# Пост-промпт для Алисы: ответ сразу читается вслух, поэтому — сплошной короткий текст
# без всего, что Silero не озвучит (списки, таблицы, markdown, код, ссылки, эмодзи).
ANSWER_RULES = (
    " Отвечай одним коротким абзацем сплошным текстом. Запрещены списки, нумерация, таблицы, "
    "заголовки, markdown, код, ссылки и эмодзи. Не используй вводные обороты и речевые штампы "
    "(«конечно», «итак», «давайте», «вот», «стоит отметить», «как известно»). Не повторяй вопрос "
    "и не задавай встречных вопросов. Пиши простыми короткими предложениями, только суть, чтобы "
    "ответ можно было прочитать вслух без потерь."
)


def _first(get: Callable[[str], Any], key: str, default: str) -> str:
    value = get(key)
    return str(value).strip() if value not in (None, "") else default


def _as_bool(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower() if value is not None else ""
    if not text:
        return default
    return text not in ("0", "false", "no", "off", "нет", "выкл")


def build_query(app: Any, question: str) -> str:
    """Дописать адрес пользователя и правила ответа: коротко, сплошным текстом, без списков."""
    settings = getattr(app, "settings", None)
    place = str(settings.get("alice.home_address", "") or "").strip() if settings is not None else ""
    question = " ".join(question.split())
    prefix = f"Пользователь живёт по адресу: {place}. " if place else ""
    return prefix + question + ANSWER_RULES


def clean_answer(text: str) -> str:
    """Убрать служебные кнопки под ответом и схлопнуть пустые строки."""
    lines = []
    for raw in (text or "").splitlines():
        line = " ".join(raw.split())
        if line and line.lower() not in UI_NOISE:
            lines.append(line)
    return "\n".join(lines).strip()


def pick_answer(texts: list[str], query: str, prefer_last: bool = False) -> str:
    """Блок, где повторяется вопрос, — это и есть ответ; иначе самый длинный непустой текст не-эхо.

    prefer_last=True — брать последний блок: в чате новый ответ всегда ниже старых,
    а после перерисовки страницы в выдаче могут оказаться ответы прошлых вопросов.
    """
    cleaned = [clean_answer(t) for t in texts if isinstance(t, str)]
    cleaned = [t for t in cleaned if t]
    if not cleaned:
        return ""
    head = query[:40].lower()
    for text in cleaned:
        if head and head in text.lower():
            return text
    candidates = [t for t in cleaned if t != query]
    if prefer_last:
        return candidates[-1] if candidates else cleaned[-1]
    return max(candidates or cleaned, key=len)


def chat_url(base: str = DEFAULT_URL) -> str:
    """Новый чат по просьбе пользователя: тот же домен, путь /chat/."""
    match = re.match(r"^(https?://[^/]+)", str(base or DEFAULT_URL).strip(), re.I)
    origin = match.group(1) if match else "https://alice.yandex.ru"
    return origin.rstrip("/") + "/chat/"


async def read_messages(page: Any, selector: str) -> list[str]:
    """Тексты блоков ответа; пусто, если разметка изменилась или вкладку закрыли."""
    out: list[str] = []
    try:
        roots = page.locator(selector)
        for index in range(await roots.count()):
            text = await roots.nth(index).inner_text()
            if text and text.strip():
                out.append(text)
    except Exception as exc:  # noqa: BLE001 - вкладку закрыли или страница ещё грузится
        log.debug("alice: cannot read messages: %s", exc)
    return out


async def captcha_signs(page: Any) -> list[str]:
    """Признаки капчи на странице. Только диагностика: ничего не обходим и не решаем."""
    signs: list[str] = []
    for selector in CAPTCHA_SELECTORS:
        try:
            count = await page.locator(selector).count()
        except Exception:  # noqa: BLE001 - страница закрыта/меняется
            continue
        if count:
            signs.append(f"селектор {selector} ×{count}")
    try:
        body = await page.inner_text("body")
    except Exception:  # noqa: BLE001
        body = ""
    low = " ".join((body or "").lower().split())[:6000]
    for text in CAPTCHA_TEXTS:
        if text in low:
            signs.append(f"текст «{text}»")
    return signs


def report_captcha(signs: list[str], where: str = "") -> str:
    """Сообщение в консоль/лог. Отладочная функция: проблема видна, но не обрабатывается."""
    if not signs:
        return ""
    message = "alice: похоже на капчу" + (f" ({where})" if where else "") + ": " + "; ".join(signs)
    log.warning(message)
    return message


class Alice:
    """Одна сессия Алисы на процесс: свой профиль, одна вкладка, один чат."""

    def __init__(self, settings: Any = None, manager: Any = None, app: Any = None) -> None:
        self.app = app
        self.settings = settings if settings is not None else getattr(app, "settings", None)
        self.manager = manager
        self.page: Any = None
        self.lock = asyncio.Lock()

    def get(self, key: str, default: Any = None) -> Any:
        value = self.settings.get(key, default) if self.settings is not None else default
        return default if value is None else value

    # --- настройки сессии ---------------------------------------------------------------------------

    def profile_dir(self) -> str:
        raw = str(self.get("experimental.alice_profile", "") or "").strip()
        return raw or str(config.DATA / "alice-profile")

    def headless(self) -> bool:
        return _as_bool(self.get("experimental.alice_headless", True), True)

    def login_timeout(self) -> float:
        return max(LOGIN_MIN_SECONDS, float(self.get("experimental.alice_login_timeout", 300) or 300))

    def answer_timeout(self) -> float:
        return max(10.0, float(self.get("experimental.alice_answer_timeout", 120) or 120))

    def base_url(self) -> str:
        return _first(self.get, "alice.url", DEFAULT_URL)

    def input_selector(self) -> str:
        return _first(self.get, "alice.input_selector", DEFAULT_INPUT)

    def answer_selector(self) -> str:
        return _first(self.get, "alice.answer_selector", DEFAULT_ANSWER)

    # --- браузер и страница -------------------------------------------------------------------------

    async def _manager(self, headless: bool) -> Any:
        """Свой BrowserManager: режим окна сравниваем, чтобы login мог открыть видимое окно."""
        manager = self.manager
        mode = getattr(manager, "headless_mode", headless) if manager is not None else headless
        if manager is not None and mode == headless:
            await manager.ensure()
            return manager
        if manager is not None:
            await self.close()
        manager = BrowserManager(self.settings, profile_dir=self.profile_dir(), headless=headless)
        self.manager = manager
        self.page = None
        await manager.ensure()
        return manager

    async def current_page(self, new_chat: bool = False) -> Any:
        """Та же вкладка и тот же чат; new_chat=True — только по просьбе пользователя."""
        manager = await self._manager(self.headless())
        page = self.page if self.page is not None and not self.page.is_closed() else None
        if page is None:
            page = getattr(manager, "page", None)
        if page is None or page.is_closed():
            page = await manager.context.new_page()
        self.page = page
        url = str(getattr(page, "url", "") or "")
        if new_chat or "alice.yandex" not in url:
            await page.goto(chat_url(self.base_url()) if new_chat else self.base_url(),
                            wait_until="domcontentloaded")
            await settle(page)
        return page

    async def logged_in(self, page: Any) -> bool:
        """Вход в Яндекс: страница Алисы (не passport) и сессия Яндекса.

        Гостевая Алиса тоже даёт поле ввода, поэтому одного него мало: сначала смотрим
        cookie Session_id, затем — видимую кнопку «Войти» (она есть только у гостя)."""
        try:
            host = str(await page.evaluate("location.host") or "").lower()
        except Exception:  # noqa: BLE001
            return False
        if "passport" in host or "alice.yandex" not in host:
            return False
        try:
            cookies = await page.context.cookies()
            if "Session_id" in {str(c.get("name")) for c in cookies or []}:
                return True
        except Exception:  # noqa: BLE001 - контекст недоступен в тестах/при закрытии
            pass
        try:
            button = page.locator(LOGIN_BUTTON)
            if await button.count() and await button.first.is_visible():
                return False
        except Exception:  # noqa: BLE001
            pass
        try:
            return bool(await page.locator(self.input_selector()).first.is_visible())
        except Exception:  # noqa: BLE001
            return False

    # --- действия -----------------------------------------------------------------------------------

    async def open(self) -> str:
        page = await self.current_page()
        await settle(page)
        return await snapshot(page, 20, 900)

    async def login(self, timeout: float | None = None) -> str:
        """Первый вход: видимое окно с профилем Алисы, ждём авторизацию, сохраняем профиль."""
        timeout = timeout or self.login_timeout()
        await self.close()
        manager = await self._manager(headless=False)
        page = getattr(manager, "page", None)
        if page is None or page.is_closed():
            page = await manager.context.new_page()
        self.page = page
        try:
            if "alice.yandex" not in str(getattr(page, "url", "") or ""):
                await page.goto(self.base_url(), wait_until="domcontentloaded")
                await settle(page)
            report_captcha(await captcha_signs(page), "вход")
            loop = asyncio.get_running_loop()
            deadline = loop.time() + max(LOGIN_MIN_SECONDS, timeout)
            while loop.time() < deadline:
                if page.is_closed():
                    await self.close()
                    return "Окно закрыто до входа: профиль не сохранён."
                if await self.logged_in(page):
                    await self.close()
                    return ("Вход выполнен, профиль сохранён. Дальше Алиса открывается без окна "
                            f"(профиль: {self.profile_dir()}).")
                await asyncio.sleep(LOGIN_POLL_SECONDS)
            await self.close()
            return "Не дождались входа в Яндекс — попробуйте ещё раз (alice login)."
        except BaseException:
            await self.close()
            raise

    async def selectors_report(self) -> str:
        """Отчёт по селекторам: что реально работает на текущей вёрстке."""
        page = await self.current_page()
        try:
            url = str(await page.evaluate("location.href") or "")
        except Exception:  # noqa: BLE001
            url = ""
        captcha = report_captcha(await captcha_signs(page), "selectors")
        lines = [f"Алиса: {url or '—'}", f"Вход: {'да' if await self.logged_in(page) else 'нет (нужен alice login)'}",
                 "Капча: " + (f"да — {captcha}" if captcha else "не видно")]
        for title, candidates in (("Поле ввода", INPUT_CANDIDATES), ("Блоки ответа", ANSWER_CANDIDATES)):
            rows = []
            for selector in candidates:
                try:
                    locator = page.locator(selector)
                    count = await locator.count()
                except Exception:  # noqa: BLE001
                    count = 0
                if not count:
                    continue
                visible = False
                try:
                    visible = bool(await locator.first.is_visible())
                except Exception:  # noqa: BLE001
                    pass
                sample = ""
                try:
                    sample = clip(" ".join((await locator.first.inner_text()).split()), 60)
                except Exception:  # noqa: BLE001
                    pass
                rows.append(f"    {selector} ×{count}" + (" (видим)" if visible else " (скрыт)")
                            + (f" — «{sample}»" if sample else ""))
            lines.append(f"  {title}:")
            if rows:
                lines.extend(rows)
            elif title == "Блоки ответа":
                # пустой новый чат — норма, а не смена вёрстки: селектор проверится после первого ответа
                lines.append("    пока пусто — в новом чате ещё нет ответов (это не обязательно смена вёрстки)")
            else:
                lines.append("    ничего не найдено")
        lines.append("Если вёрстка изменилась — подставьте рабочий селектор в alice.input_selector / "
                     "alice.answer_selector (Настройки → Расширенные).")
        return "\n".join(lines)

    async def new_chat(self) -> str:
        page = await self.current_page(new_chat=True)
        report_captcha(await captcha_signs(page), "новый чат")
        return f"Новый чат Алисы открыт: {getattr(page, 'url', '') or chat_url(self.base_url())}"

    async def close(self) -> str:
        manager, self.manager, self.page = self.manager, None, None
        if manager is not None:
            try:
                await manager.close()
            except Exception:  # noqa: BLE001
                log.debug("alice: browser close failed", exc_info=True)
        return "браузер Алисы закрыт"

    async def ask(self, question: str, timeout: float | None = None) -> str:
        """Вопрос в тот же чат; новый чат — отдельным действием, не здесь."""
        page = await self.current_page()
        report_captcha(await captcha_signs(page), "перед вопросом")
        field = page.locator(self.input_selector()).first
        try:
            await field.wait_for(state="visible", timeout=20000)
        except Exception:  # noqa: BLE001
            raise ToolError("поле ввода Алисы не найдено — выполните alice login или обновите "
                            "селекторы (alice selectors)") from None
        try:
            await field.fill(question, timeout=10000)
        except Exception:  # noqa: BLE001 - не обычное поле: пишем посимвольно
            await field.click(timeout=10000)
            await page.keyboard.type(question, delay=8)
        before = await read_messages(page, self.answer_selector())
        await page.keyboard.press("Enter")
        answer = await self._wait_answer(page, question, before, timeout or self.answer_timeout())
        report_captcha(await captcha_signs(page), "после вопроса")
        return answer or ""

    async def _wait_answer(self, page: Any, query: str, before: list[str], timeout: float) -> str:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(5.0, timeout)
        seen = Counter(before)
        last, stable = "", 0
        while loop.time() < deadline:
            if page.is_closed():
                return last
            await asyncio.sleep(POLL_SECONDS)
            texts = await read_messages(page, self.answer_selector())
            # Отбрасываем блоки, которые были до вопроса: после перерисовки страницы
            # в списке снова оказываются ответы прошлых вопросов.
            left, fresh = Counter(seen), []
            for text in texts:
                if left[text] > 0:
                    left[text] -= 1
                else:
                    fresh.append(text)
            answer = pick_answer(fresh, query, prefer_last=True)
            if answer and answer == last and not await self._generating(page):
                stable += 1
                if stable >= IDLE_POLLS:
                    return answer
            else:
                last, stable = answer, 0
        return last

    async def _generating(self, page: Any) -> bool:
        """Идёт ли ещё генерация: кнопка «Стоп» ещё видна. Не нашли — считаем, что ответ готов."""
        try:
            return await page.locator(STOP_BUTTON).count() > 0
        except Exception:  # noqa: BLE001
            return False


async def handler(action: str, args: dict, ctx: Any) -> Any:
    app = getattr(ctx, "app", None)
    settings = getattr(app, "settings", None)
    state = getattr(app, "alice", None)
    if not isinstance(state, Alice):
        state = Alice(settings=settings, app=app)
        if app is not None:
            try:
                app.alice = state
            except AttributeError:  # noqa: BLE001
                pass
    async with state.lock:
        ctx.check()
        if action == "close":
            return await state.close()
        if action == "login":
            return await state.login(get_float(args, "timeout", state.login_timeout()))
        if action == "selectors":
            return await state.selectors_report()
        if action == "new_chat":
            return await state.new_chat()
        if action == "open":
            return await state.open()
        if action != "ask":
            raise ToolError(f"неизвестное действие {action}")
        question = build_query(app, need(args, "question", "что спросить у Алисы"))[:MAX_QUERY]
        answer = await state.ask(question, get_float(args, "timeout", state.answer_timeout()))
        text = " ".join((answer or "").split())
        if not text:
            raise ToolError("Алиса не дала ответа")
        # Ответ сразу уходит в озвучку и становится ответом пользователю; модель его
        # не получает — иначе пришлось бы платить вторым запросом и пересказывать.
        spoken = False
        tts = getattr(app, "tts", None)
        settings = getattr(app, "settings", None)
        speak_mode = str(settings.get("voice.speak_replies", "always") or "always") if settings is not None else "always"
        if tts is not None and speak_mode != "never":
            try:
                spoken = bool(await tts.say(text, interrupt=True))
            except Exception:  # noqa: BLE001 - озвучка не должна терять ответ
                log.warning("alice: tts failed", exc_info=True)
        raise FinalAnswer(text, spoken=spoken)


def _available(settings: Any) -> bool:
    if settings is not None and not settings.get("alice.enabled", True):
        return False
    return importlib.util.find_spec("playwright") is not None


def register(reg: Any, app: Any) -> None:
    settings = getattr(app, "settings", None)
    reg.add(Tool(
        "alice",
        "Алиса (Яндекс) — единственный поиск. ask: переформулируй запрос точнее (город, дата, детали "
        "из диалога) и задай Алисе; её ответ сразу озвучивается и становится ответом пользователю — "
        "модель текста не видит, он останется в истории чата. Сессия и чат сохраняются, уточнения "
        "продолжают ту же беседу. new_chat — начать новый чат (только по просьбе пользователя). "
        "login — первый вход в Яндекс в видимом окне (один раз). selectors — отчёт по рабочим "
        "селекторам при смене вёрстки. close — закрыть браузер Алисы.",
        {"ask": A("Спрашиваю Алису: {question}", "read"), "new_chat": A("Начинаю новый чат Алисы", "read"),
         "open": A("Открываю Алису", "read"), "login": A("Вхожу в Алису (видимое окно)"),
         "selectors": A("Проверяю селекторы Алисы", "read"), "close": A("Закрываю Алису")},
        {"question": S("вопрос для Алисы"), "timeout": S("сколько ждать, секунд")},
        handler, available=lambda: _available(settings), timeout=420))
