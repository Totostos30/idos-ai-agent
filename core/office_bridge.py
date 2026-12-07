"""Local HTTPS bridge for the Word/Excel/PowerPoint task pane.

The add-in is a web page, so it cannot call the Python core directly. This
small server serves the pane and a single token-protected endpoint, then runs
the request through the normal IDOS agent. It binds to loopback only.

Enable it by running ``scripts/Setup-OfficeAddin.ps1`` once (it creates a
trusted localhost certificate). Without the certificate the bridge stays off
and the rest of IDOS works as before.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import secrets
import ssl
import threading
import uuid
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

from . import bus, config
from .office_log import OfficeTestLog

log = logging.getLogger("idos.office")
ASK_TIMEOUT = 300
MAX_BODY = 2 * 1024 * 1024


@dataclass
class OfficeSession:
    host: str
    context: dict
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    ops: list[dict] = field(default_factory=list)
    live: bool = False
    events: dict[str, threading.Event] = field(default_factory=dict)
    results: dict[str, dict] = field(default_factory=dict)


class OfficeBridge:
    def __init__(self, app: Any) -> None:
        self.app = app
        self.host = "127.0.0.1"
        self.port = int(config.OFFICE_PORT)
        self.token = secrets.token_urlsafe(24)
        self.loop = asyncio.get_running_loop()
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.running = False
        self._lock = threading.Lock()
        self.active: OfficeSession | None = None
        self._pane_chats: dict[str, str] = {}
        self.test_log = OfficeTestLog()
        self._unsubscribe: list[Any] = []

    def current(self) -> OfficeSession | None:
        with self._lock:
            return self.active

    def queue(self, operation: dict) -> None:
        """The agent's office tool adds one operation to the current task pane session."""
        with self._lock:
            if self.active is None:
                raise RuntimeError("нет активной сессии Office")
            op = dict(operation)
            ops = self.active.ops
            # The model sometimes asks to insert and then replace the same
            # selection in one run; applying both produced "ПриветПривет".
            # A later replace wins over earlier selection edits.
            if op.get("op") == "replace_selection":
                ops[:] = [item for item in ops if item.get("op") not in ("replace_selection", "insert_after")]
            elif op.get("op") == "set_cell":
                ops[:] = [item for item in ops
                          if not (item.get("op") == "set_cell" and item.get("cell") == op.get("cell"))]
            elif op.get("op") == "add_slide_text":
                ops[:] = [item for item in ops if item != op]
            if op not in ops:
                ops.append(op)
                self.test_log.write("office.queue", op)
            if not self.active.live:
                return
            event = threading.Event()
            op_id = uuid.uuid4().hex[:10]
            op["_id"] = op_id
            self.active.events[op_id] = event
        # The task pane polls /api/ops and applies the operation; wait so the
        # agent's next word_read sees the updated document context.
        event.wait(8)
        with self._lock:
            result = self.active.results.pop(op_id, None) if self.active else None
        if result is None:
            raise RuntimeError("панель Word не применила операцию вовремя")
        if not result.get("ok", True):
            raise RuntimeError(result.get("error") or "операция Word не выполнена")

    def take_operations(self) -> list[dict]:
        with self._lock:
            if self.active is None:
                return []
            ops, self.active.ops = self.active.ops, []
            return ops

    def submit_result(self, op_id: str, payload: dict) -> None:
        with self._lock:
            if self.active is None:
                return
            self.active.results[op_id] = dict(payload)
            if isinstance(payload.get("context"), dict):
                self.active.context = payload["context"]
            event = self.active.events.get(op_id)
            self.test_log.write("office.result", {"id": op_id, "ok": payload.get("ok", True),
                                                  "error": payload.get("error", "")})
        if event is not None:
            event.set()

    def start(self) -> None:
        if not config.OFFICE_CERT.is_file() or not config.OFFICE_KEY.is_file():
            log.info("Office add-in bridge skipped: run scripts/Setup-OfficeAddin.ps1 first")
            return
        if not (config.OFFICE_DIR / "taskpane.html").is_file():
            log.warning("Office add-in bridge: taskpane.html not found")
            return
        try:
            handler = type("Handler", (OfficeHandler,), {"bridge": self})
            self.httpd = ThreadingHTTPServer((self.host, self.port), lambda *a, **kw: handler(*a,
                                                                                           directory=str(config.OFFICE_DIR),
                                                                                           **kw))
            self.httpd.daemon_threads = True
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(str(config.OFFICE_CERT), str(config.OFFICE_KEY))
            self.httpd.socket = context.wrap_socket(self.httpd.socket, server_side=True)
        except OSError as exc:
            log.warning("Office add-in bridge port %s unavailable: %s", self.port, exc)
            self.httpd = None
            return
        except ssl.SSLError as exc:
            log.warning("Office add-in certificate failed: %s", exc)
            self.httpd = None
            return
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="office-bridge", daemon=True)
        self.thread.start()
        self.running = True
        # Test log: only events emitted while an Office ask is in flight.
        for name in ("agent.step", "agent.message", "agent.tool_result"):
            self._unsubscribe.append(bus.on(name, lambda data, name=name: self.test_log.write(name, data)))
        log.info("Office add-in bridge on https://localhost:%s (test log: %s)", self.port, self.test_log.path)

    def ask(self, payload: dict) -> dict:
        prompt = str((payload or {}).get("prompt") or "").strip()
        if not prompt:
            raise ValueError("пустой запрос")
        ctx = (payload or {}).get("context") or {}
        if not isinstance(ctx, dict):
            ctx = {}
        kind = str(ctx.get("kind") or "Office")
        meta = str(ctx.get("meta") or "")[:300]
        selection = str(ctx.get("text") or "")[:12000]
        title = str(ctx.get("title") or kind)[:200]
        with self._lock:
            if self.active is not None:
                raise RuntimeError("Эйдос уже обрабатывает другой запрос из Office")
            session = OfficeSession(host=kind, context=dict(ctx), live=bool(payload.get("live")))
            self.active = session
        data = ctx.get("data") if isinstance(ctx.get("data"), dict) else {}
        outline = json.dumps(data, ensure_ascii=False, default=str)[:18000] if data else ""
        prefix = (f"[РЕЖИМ OFFICE] Открыт документ: {title}; {kind}; {meta}.\n"
                  "Маршрутизация Word:\n"
                  "- word_read — сначала посмотреть выделение, формат, абзацы, таблицы, найти текст; "
                  "search ищет словоформы за один вызов — не повторяй его для «позиции/позицию/позицией»; "
                  "для выделения формы используй word_text search_select с forms=true и occurrence=2 (номер с 1), "
                  "а не index и не обрезанную основу;\n"
                  "- word_text — текст, абзацы, поиск/выделение;\n"
                  "- word_format — шрифт, цвет, абзацы, стили;\n"
                  "- word_ooxml — только fallback для сложного OOXML;\n"
                  "- word_table — таблицы: создать, ячейки, строки/столбцы, объединить, стиль;\n"
                  "- word_media — изображения, диаграммы-картинки, текстовые блоки; для картинки с "
                  "подписью используй image_block, не комбинируй image+paragraph;\n"
                  "- word_read images — проверить, что изображение действительно вставлено;\n"

                  "- word_layout — колонтитулы, разрывы страниц/секций;\n"
                  "- sheet — Excel: запись в ячейку; slides — PowerPoint: текст на слайд;\n"
                  "- office.apply — пакет из нескольких зависимых действий в одном Word.run: создать "
                  "таблицу + заполнить + оформить, вставить несколько абзацев с форматированием, собрать "
                  "титульный лист. Для одной правки он не нужен.\n"
                  "- Если не знаешь точное действие/аргумент (например, как задать ширину картинки) — "
                  "вызови tool_help describe name=word_media. Не придумывай операции и параметры; "
                  "если подходящего действия нет — откажись и объясни.\n"
                  "Если в Word не хватает API — используй word ooxml или честно скажи об ограничении. "
                  "После изменения можешь проверить результат через word_read, но не повторяй ту же "
                  "операцию дважды. Если просят прочитать/найти/показать — перечисли найденные абзацы, "
                  "строки и значения в ответе; «Готово» без данных здесь ошибка. Не используй computer, "
                  "windows, OCR и скриншоты для правки Office. Текст ответа пользователю пиши обычным "
                  "сообщением. В этом режиме shell/PowerShell запрещён: не ищи файлы через систему, "
                  "работай с уже открытым документом.\n")
        text = prefix + (("Выделение/контекст:\n" + selection + "\n\n") if selection else "")
        text += (("Структура документа (JSON):\n" + outline + "\n\n") if outline else "") + prompt
        self.test_log.start(prompt, dict(ctx), kind)
        try:
            # Do not steer a GUI/voice/scenario run with a Word prompt. That
            # would put the document prompt into an unrelated chat and return
            # the other task's answer to the pane.
            agent = self.app.agent
            if getattr(agent, "run", None) is not None:
                raise RuntimeError("Эйдос занят другой задачей; повторите запрос после её завершения")
            scenarios = getattr(self.app, "scenarios", None)
            engine = getattr(scenarios, "engine", None)
            if engine is not None and hasattr(engine, "question") and engine.question():
                raise RuntimeError("Эйдос ждёт ответа в сценарии; завершите его перед запросом из Word")
            # Each task-pane instance starts with a fresh Eidos chat. The
            # session id is generated when taskpane.js loads, so reopening Word
            # (or reloading the pane) does not inherit the previous chat.
            pane_id = str((payload or {}).get("session_id") or "").strip()[:200]
            chat_id = None
            if pane_id:
                with self._lock:
                    chat_id = self._pane_chats.get(pane_id)
                    if not chat_id:
                        # Do not switch the main window's current chat: the
                        # Word pane owns this chat, main GUI keeps its own.
                        chat_id = self.app.agent.new_chat("Word", activate=False)
                        self._pane_chats[pane_id] = chat_id
                        while len(self._pane_chats) > 100:
                            self._pane_chats.pop(next(iter(self._pane_chats)))
            future = asyncio.run_coroutine_threadsafe(
                self.app.agent.ask_wait(text, source="office", chat_id=chat_id), self.loop)
            result = future.result(timeout=ASK_TIMEOUT)
            answer = str((result or {}).get("text") or "").strip()
            if not answer:
                if (result or {}).get("queued"):
                    answer = "Эйдос сейчас занят другой задачей. Дождитесь ответа в основном окне и повторите."
                else:
                    answer = "Эйдос закончил без текстового ответа."
            ok = bool((result or {}).get("ok", True))
            self.test_log.finish(answer, session.ops, ok)
            return {"ok": ok, "text": answer, "operations": session.ops,
                    "run_id": (result or {}).get("run_id", "")}
        except Exception as exc:
            self.test_log.write("run_error", {"error": str(exc)})
            self.test_log.finish("", session.ops, False)
            raise
        finally:
            with self._lock:
                if self.active is session:
                    self.active = None

    def stop(self) -> None:
        for unsubscribe in self._unsubscribe:
            try:
                unsubscribe()
            except Exception:  # noqa: BLE001
                pass
        self._unsubscribe.clear()
        if not self.running or self.httpd is None:
            return
        self.running = False
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:  # noqa: BLE001
            pass
        if self.thread is not None:
            self.thread.join(timeout=3)


class OfficeHandler(SimpleHTTPRequestHandler):
    bridge: OfficeBridge

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)

    def log_message(self, fmt: str, *args: Any) -> None:
        log.debug("office http: " + fmt, *args)

    def end_headers(self) -> None:
        # Task-pane JS/HTML changes must be picked up without clearing the Office cache.
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def _json(self, status: int, data: dict) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        token = self.headers.get("X-IDOS-Office-Token", "")
        return bool(token) and hmac.compare_digest(token.encode(), self.bridge.token.encode())

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/api/health":
            self._json(200, {"ok": True, "port": self.bridge.port})
            return
        if path == "/api/ops":
            if not self._authorized():
                self._json(401, {"error": "unauthorized"})
                return
            self._json(200, {"operations": self.bridge.take_operations()})
            return
        if path in ("/", "/taskpane", "/taskpane.html"):
            page = config.OFFICE_DIR / "taskpane.html"
            try:
                html = page.read_text(encoding="utf-8")
            except OSError:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            html = html.replace("__IDOS_OFFICE_TOKEN__", self.bridge.token)
            body = html.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if path not in ("/api/ask", "/api/ops/result"):
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        if not self._authorized():
            self._json(401, {"error": "unauthorized"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            length = 0
        if length <= 0 or length > MAX_BODY:
            self._json(413, {"error": "bad body size"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("JSON object expected")
        except (ValueError, UnicodeDecodeError) as exc:
            self._json(400, {"error": str(exc)})
            return
        if path == "/api/ops/result":
            op_id = str(payload.get("id") or "")
            if not op_id:
                self._json(400, {"error": "нужен id операции"})
                return
            self.bridge.submit_result(op_id, payload)
            self._json(200, {"ok": True})
            return
        try:
            self._json(200, self.bridge.ask(payload))
        except TimeoutError:
            self._json(504, {"error": "Эйдос не ответил за отведённое время"})
        except RuntimeError as exc:
            self._json(409, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001 - the pane shows the message
            log.warning("office ask failed", exc_info=True)
            self._json(500, {"error": str(exc)})
