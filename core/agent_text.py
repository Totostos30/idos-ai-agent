"""Чистые функции агента: распознавание команд, очистка ответа и подготовка текста для голоса.

Вынесено из `agent.py`, чтобы цикл агента оставался читаемым. Модуль не зависит от App,
базы и сети — только регулярные выражения и строки.
"""
from __future__ import annotations

import re
from typing import Any

from .tools import META_TOOL
from .util import clip

TOOL_ALIASES = {
    # поиска, кроме Алисы, больше нет: «search», «найди» и т. п. ведут к alice
    "search": "alice", "web_search": "alice", "websearch": "alice", "internet": "alice",
    "browser_search": "alice", "search_web": "alice",
    # открыть/прочитать адрес — это браузер, а не поиск
    "open_url": "browser", "fetch": "browser",
    "python": "shell", "code_interpreter": "shell", "terminal": "shell", "powershell": "shell", "cmd": "shell",
    "window": "windows", "app": "apps", "file": "files", "remember": "memory",
}


def missing_tool_name(message: str, known: Any) -> str | None:
    """Name of a registered tool from a provider error like "attempted to call tool 'alice' which was not in
    request.tools". Handles aliases and namespaced names (browser.search, web_search, functions.alice)."""
    m = re.search(r"(?:call(?:ed)?|use[ds]?)\s+(?:the\s+)?(?:tool|function)\s+['\"`]([^'\"`]+)['\"`]", message or "", re.I)
    if not m:
        return None
    raw = m.group(1).strip().lower()
    if raw.startswith("functions."):
        raw = raw[len("functions."):]
    for cand in (raw, raw.split(".")[0], raw.split("_")[0], raw.split("__")[0]):
        cand = TOOL_ALIASES.get(cand, cand)
        if cand in known and cand != META_TOOL:
            return cand
    return None


ALICE_RE = re.compile(r"\bалис\w*|\bнейро\b|нейросет|яндекс", re.I)


def wants_alice(text: str) -> bool:
    """The user asked for Yandex Alice/Alisa AI by name, so the question goes to the alice tool."""
    return bool(ALICE_RE.search(text or ""))


STOP_RE = re.compile(r"^\s*(стоп|хватит|отмена|отмени|остановись|прекрати|stop|cancel)[\s.!]*$", re.I)
_NAMES = (r"(?:gemini|джемини|клод|claude|gpt|гпт|qwen|квен|deepseek|дипсик|mistral|мистрал|openai|чатгпт|"
          r"ollama|церебрас|cerebras|grok|грок)")
USER_MODEL_RE = re.compile(r"модел|нейросет|нейронк|" + _NAMES + r"|платн|\bllm\b", re.I)


def user_asked_model(text: str) -> bool:
    """Model changes are allowed only on the user's own initiative."""
    return bool(USER_MODEL_RE.search(text or ""))


MODEL_SWITCH_RE = re.compile(
    r"^\s*(?:(?:эйдос|айдос|идос|idos)[,\s]+)?(?:пожалуйста[,\s]+)?(?:"
    r"(?:переключи(?:сь)?|смени|поменяй)\b.{0,30}?(?:модел|" + _NAMES + r"|платн|быстр|стандарт|основн|локальн|умн)"
    r"|(?:включи|используй|выбери|поставь)\b.{0,30}?(?:модел|" + _NAMES + r"))", re.I)


# The model must not imitate the action journal: actions happen only through real tool calls.
FAKE_ACTIONS_RE = re.compile(r"\s*\[\s*(?:Действи[ея]|Actions?)\s*:[^\]\n]*\]?", re.I)
VERIFY_TOOLS = {"computer", "apps", "windows"}
FAKE_CALL_RE = re.compile(r"\b[a-z_]{2,20}\.[a-z_]{2,20}\b[^\n]{0,200}?→\s*(?:ok|ошибка)\b", re.I)
_LEAD = r"^\s*(?:(?:эйдос|айдос|идос|idos)[,\s]+)?(?:пожалуйста[,\s]+)?"
REMEMBER_RE = re.compile(_LEAD + r"(?:запомни|запиши в память|сохрани в память|заруби на носу)\b[,:\s]*(?:что\s+)?(.+)$", re.I | re.S)
COMMAND_RE = re.compile(_LEAD + r"(?:запомни|забудь|открой|запусти|включи|выключи|поставь|установи|удали|отправь|создай|"
                        r"закрой|нажми|скачай|сохрани|смени|поменяй|сделай|убавь|прибавь|сверни|разверни|напомни|"
                        r"вруби|выруби|переименуй|перемести|скопируй|вставь|напечатай|запиши)\b", re.I)
CLAIM_RE = re.compile(r"^\W*(?:запомнил|сохранил|записал|забыл|открыл|запустил|включил|выключил|поставил|установил|удалил|"
                      r"отправил|создал|переключил|сделал|выполнил|закрыл|нажал|напечатал|скачал|сменил|готово|сделано|"
                      r"включаю|открываю|запускаю|запоминаю)", re.I)


# Будильник: ответ может утверждать «установлен», только если это подтвердил инструмент.
# Проверка нужна потому, что модель любит писать «будильник поставлен» после таймера,
# списка или вообще без вызова — а машина в итоге не просыпается.
_ALARM_NOUN = r"(?:будильник\w*|будильнич\w*)"
ALARM_CLAIM_RE = re.compile(
    r"(?:(?:поставил|поставила|установил|установила|завёл|завел|создал|создала|включил|включила|настроил|"
    r"настроила|добавил|добавила|активировал|активировала|запрограммировал)\s+(?:[а-яё]+\s+){0,3}?" + _ALARM_NOUN +
    r"|" + _ALARM_NOUN + r"\s+(?:[а-яё0-9:.,]+\s+){0,6}?(?:установлен\w*|поставлен\w*|заведён\w*|заведен\w*|"
    r"создан\w*|включён\w*|включен\w*|настроен\w*|активирован\w*|готов\w*|сработает|прозвенит|разбудит)"
    r"|(?:разбужу|разбудит|разбудим|проснёшься|проснешься|проснётесь|проснетесь))", re.I)
# отрицание рядом: «будильник не установлен», «не удалось поставить» — это не ложное утверждение
ALARM_NEG_RE = re.compile(
    r"\bне\s+(?:установлен\w*|поставлен\w*|заведён\w*|заведен\w*|создан\w*|включён\w*|включен\w*|настроен\w*|"
    r"активирован\w*|удалось|получилось|смог\w*|разбуд\w*|просн\w*|сработает|прозвенит)", re.I)
ALARM_SELF_CLAIM_RE = re.compile(
    r"(?:поставил|установил|завёл|завел|создал|включил|настроил|активировал|запрограммировал)\w*\s+"
    r"(?:[а-яё]+\s+){0,3}?" + _ALARM_NOUN, re.I)
_ALARM_SET_VERB_RE = re.compile(
    r"(?:постав|установ|созда|завед|включ|настро|активир|помен|смен|измен|добав|запрограмм)", re.I)


def claims_alarm(text: str) -> bool:
    """Ответ утверждает, что будильник установлен/сработает (а не спрашивает и не отрицает)."""
    text = text or ""
    if not ALARM_CLAIM_RE.search(text):
        return False
    return not ALARM_NEG_RE.search(text)


def alarm_set_request(text: str) -> bool:
    """Пользователь просит поставить/изменить будильник или разбудить в конкретное время."""
    low = (text or "").lower().replace("ё", "е")
    if not low:
        return False
    if re.search(r"разбуд|подъем|просн", low):
        return True
    return ("будильник" in low or "будильнич" in low) and bool(_ALARM_SET_VERB_RE.search(low))


def clean_reply(text: str) -> str:
    """Remove action journals the model may have written into its answer by itself."""
    text = FAKE_ACTIONS_RE.sub("", text or "")
    return "\n".join(line for line in text.splitlines() if not FAKE_CALL_RE.search(line) or len(line) > 300).strip()


def real_actions(run: Any) -> list[str]:
    return [a for a in run.actions if not a.startswith("tools ")]


def _speech_block(block: str) -> str:
    """Один абзац в вид для озвучки: без markdown, картинок и URL."""
    text = " ".join(line.strip() for line in block.splitlines() if line.strip())
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)       # картинки целиком
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)    # ссылки → текст
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"[*_`#>|]+", "", text)
    text = re.sub(r"^[-•\d.)\s]+", "", text)
    return " ".join(text.split())


_DETAILS_RE = re.compile(
    r"^\s*(?:[-*+•]\s|\d{1,2}[.)]\s|#{1,6}\s|```|~~~|\||>\s|"
    r"(?:источник\w*|ссылк\w*|подробност\w*|подробнее|детал\w*|примечан\w*)\s*:)", re.I)


def speech_part(text: str, limit: int | None = None) -> str:
    """Озвучиваемые абзацы: обычный текст до первого списка/таблицы/кода.

    Раньше брался ровно первый абзац, и ответ, разбитый пустой строкой на два
    обычных абзаца, терял половину. Теперь читаем все обычные абзацы подряд, а на
    «подробностях» (список, таблица, код, цитата, блок источников) останавливаемся.
    limit=None — без обрезки по количеству символов (озвучка целиком).
    """
    blocks = [b.strip() for b in re.split(r"\n\s*\n", (text or "").strip()) if b.strip()]
    if not blocks:
        return ""
    spoken: list[str] = []
    for block in blocks:
        if _DETAILS_RE.match(block):
            break
        chunk = _speech_block(block)
        if re.search(r"[0-9A-Za-zА-Яа-яЁё]", chunk):
            spoken.append(chunk)
    if not spoken:
        spoken = [_speech_block(blocks[0])]  # ответ целиком из списка — читаем хотя бы начало
    speech = " ".join(spoken)
    if limit and len(speech) > limit:
        cut = speech[:limit]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        speech = cut[:end + 1] if end > limit * 0.4 else cut.rsplit(" ", 1)[0] + "…"
    return speech


def short_args(args: dict, limit: int = 90) -> str:
    parts = [f"{k}={clip(' '.join(str(v).split()), 32)}" for k, v in args.items() if k != "action" and v not in (None, "")]
    return clip(", ".join(parts), limit)


def public_args(args: dict) -> dict:
    return {k: (clip(str(v), 200) if isinstance(v, str) else v) for k, v in args.items()}
