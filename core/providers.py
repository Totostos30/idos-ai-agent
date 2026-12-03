"""Provider catalogue, model aliases and rate-limit header parsing used by the router."""
from __future__ import annotations

import email.utils
import fnmatch
import json
import logging
import re
import time
from datetime import datetime
from typing import Any

log = logging.getLogger("idos.providers")

# Every provider speaks the OpenAI chat-completions protocol (Anthropic and Gemini via their compatibility endpoints).
PROVIDERS: dict[str, dict[str, Any]] = {
    "groq": {
        "name": "Groq", "base": "https://api.groq.com/openai/v1", "keys_url": "https://console.groq.com/keys",
        "free": True, "max_tokens_param": "max_completion_tokens", "input_budget": 6400,
        "models": ["openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"],
        "vision": ["qwen/qwen3.8-27b"], "stt": "whisper-large-v3-turbo",
    },
    # OpenAI-compatible gateway; the free models cost x0 but the balance must not be empty.
    "anymodel": {
        "name": "AnyModel", "base": "https://anymodel.org/v1", "keys_url": "https://anymodel.org/app",
        "free": True, "input_budget": 20000, "balance_path": "/balance",
        "models": ["am/nemotron-3-ultra-550b-a55b", "am/nemotron-3-nano-omni-30b-a3b-reasoning"],
        "vision": ["am/nemotron-3-nano-omni-30b-a3b-reasoning"],
        "note": ("Один аккаунт и один ключ: несколько аккаунтов для обхода лимитов запрещены правилами AnyModel. "
                 "Включите для ключа Ghost Mode, чтобы запросы и скриншоты не сохранялись в истории. "
                 "Бесплатные модели работают, только если на балансе есть хоть немного токенов."),
    },
    "cerebras": {
        "name": "Cerebras", "base": "https://api.cerebras.ai/v1", "keys_url": "https://cloud.cerebras.ai",
        "free": True, "max_tokens_param": "max_completion_tokens", "input_budget": 24000,
        "models": ["gpt-oss-120b", "qwen-3.8-27b"],
    },
    "openrouter": {
        "name": "OpenRouter", "base": "https://openrouter.ai/api/v1", "keys_url": "https://openrouter.ai/settings/keys",
        "free": True, "headers": {"HTTP-Referer": "https://localhost/idos", "X-Title": "IDOS"},
        "models": ["openai/gpt-oss-120b:free"],
    },
    "gemini": {
        "name": "Google Gemini", "base": "https://generativelanguage.googleapis.com/v1beta/openai",
        "keys_url": "https://aistudio.google.com/apikey", "free": True,
        "models": ["gemini-2.5-flash"], "vision": ["gemini-2.5-flash"],
    },
    "mistral": {
        "name": "Mistral", "base": "https://api.mistral.ai/v1", "keys_url": "https://console.mistral.ai/api-keys",
        "paid": True, "models": ["mistral-large-latest", "mistral-medium-latest"], "vision": ["mistral-medium-latest"],
    },
    "openai": {
        "name": "OpenAI", "base": "https://api.openai.com/v1", "keys_url": "https://platform.openai.com/api-keys",
        "paid": True, "max_tokens_param": "max_completion_tokens", "models": ["gpt-5.1", "gpt-5-mini"],
        "vision": ["gpt-5.1", "gpt-5-mini"],
    },
    "anthropic": {
        "name": "Anthropic", "base": "https://api.anthropic.com/v1",
        "keys_url": "https://console.anthropic.com/settings/keys", "paid": True,
        "models": ["claude-sonnet-4-5", "claude-haiku-4-5"], "vision": ["claude-sonnet-4-5", "claude-haiku-4-5"],
    },
    "deepseek": {
        "name": "DeepSeek", "base": "https://api.deepseek.com/v1", "keys_url": "https://platform.deepseek.com/api_keys",
        "paid": True, "models": ["deepseek-chat", "deepseek-reasoner"],
    },
    "xai": {
        "name": "xAI", "base": "https://api.x.ai/v1", "keys_url": "https://console.x.ai", "paid": True,
        "models": ["grok-4", "grok-4-fast"], "vision": ["grok-4"],
    },
    "ollama": {"name": "Ollama", "base": "http://127.0.0.1:11434/v1", "keys_url": "https://ollama.com/download",
               "no_key": True, "models": []},
    "lmstudio": {"name": "LM Studio", "base": "http://127.0.0.1:1234/v1", "keys_url": "https://lmstudio.ai",
                 "no_key": True, "models": []},
}

PAID_ORDER = ["openai", "anthropic", "mistral", "deepseek", "xai"]
PAID_WORDS = ("платн", "paid", "премиум", "дорог", "самую умн", "самая умн", "мощн")

# Order matters: the first entry whose word occurs in the request wins ("120b" must precede "20b").
ALIASES: list[tuple[tuple[str, ...], str]] = [
    (("омни", "omni", "немотрон нано", "nemotron nano"), "anymodel:am/nemotron-3-nano-omni-30b-a3b-reasoning"),
    (("немотрон", "nemotron", "ультра", "ultra", "anymodel", "энимодел", "эни модел"), "anymodel:am/nemotron-3-ultra-550b-a55b"),
    (("120b",), "groq:openai/gpt-oss-120b"),
    (("20b", "быстр", "fast", "легк", "лайт"), "groq:openai/gpt-oss-20b"),
    (("квен", "qwen", "зрени", "vision"), "groq:qwen/qwen3.8-27b"),
    (("церебрас", "cerebras"), "cerebras:gpt-oss-120b"),
    (("джемини", "гемини", "gemini"), "gemini:gemini-2.5-flash"),
    (("клод", "claude", "anthropic", "антропик"), "anthropic:"),
    (("openai", "опенаи", "оупенаи", "чатгпт", "chatgpt", "gpt-5", "гпт-5", "гпт 5"), "openai:"),
    (("мистрал", "mistral"), "mistral:mistral-large-latest"),
    (("дипсик", "deepseek"), "deepseek:deepseek-chat"),
    (("грок", "grok", "xai"), "xai:"),
    (("lm studio", "lmstudio"), "lmstudio:"),
    (("локальн", "ollama", "оллам"), "ollama:"),
    (("gpt", "гпт", "стандарт", "основн", "обычн", "по умолчанию", "дефолт"), "groq:openai/gpt-oss-120b"),
]

_DURATION_RE = re.compile(r"(\d+(?:\.\d+)?)\s*(ms|h|m|s)")


def split_spec(spec: str) -> tuple[str, str]:
    provider, _, model = (spec or "").partition(":")
    return provider.strip().lower(), model.strip()


def alias_spec(query: str) -> str | None:
    low = (query or "").lower().replace("ё", "е")
    for words, spec in ALIASES:
        if any(word in low for word in words):
            return spec
    return None


def wants_paid(query: str) -> bool:
    low = (query or "").lower().replace("ё", "е")
    return any(word in low for word in PAID_WORDS)


def parse_duration(value: Any) -> float | None:
    """'2m59.56s' -> 179.56, '7.66s' -> 7.66, '120ms' -> 0.12, '15' -> 15.0."""
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    try:
        return max(0.0, float(text))
    except ValueError:
        pass
    found = _DURATION_RE.findall(text)
    if not found:
        return None
    scale = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}
    return sum(float(number) * scale[unit] for number, unit in found)


def parse_reset(value: Any, now: float | None = None) -> float | None:
    """Seconds until a limit resets. Accepts durations, plain seconds, epoch seconds/ms and ISO timestamps."""
    if value is None or not str(value).strip():
        return None
    now = time.time() if now is None else now
    text = str(value).strip()
    if "-" in text and ("t" in text.lower() or ":" in text):
        try:
            return max(0.0, datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp() - now)
        except ValueError:
            return None
    try:
        number = float(text)
    except ValueError:
        return parse_duration(text)
    if number > 1e12:
        return max(0.0, number / 1000.0 - now)
    if number > 1e9:
        return max(0.0, number - now)
    return max(0.0, number)


def parse_retry_after(headers: dict | None) -> float | None:
    value = (headers or {}).get("retry-after")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        return max(0.0, email.utils.parsedate_to_datetime(value).timestamp() - time.time())
    except (TypeError, ValueError):
        return None



LIMIT_NAMES = {"TPD": "дневной лимит токенов", "RPD": "дневной лимит запросов",
               "TPM": "лимит токенов в минуту", "RPM": "лимит запросов в минуту"}
_KIND_RE = re.compile(r"\((RPM|RPD|TPM|TPD)\)", re.I)
_KIND_WORDS = (("tokens per day", "TPD"), ("requests per day", "RPD"),
               ("tokens per minute", "TPM"), ("requests per minute", "RPM"))
_AGAIN_RE = re.compile(r"try again in\s+([0-9hms.]+)", re.I)


def _limit_number(word: str, text: str) -> int | None:
    match = re.search(word + r"\s*:?\s*(\d[\d,]*)", text, re.I)
    return int(match.group(1).replace(",", "")) if match else None


def parse_rate_limit(message: str) -> dict:
    """Groq 429: 'on tokens per day (TPD): Limit 200000, Used 196543, Requested 7012. Please try again in 9m36.48s'."""
    text = message or ""
    kind = ""
    match = _KIND_RE.search(text)
    if match:
        kind = match.group(1).upper()
    else:
        low = text.lower()
        kind = next((code for words, code in _KIND_WORDS if words in low), "")
    again = _AGAIN_RE.search(text)
    return {"kind": kind, "limit": _limit_number("limit", text), "used": _limit_number("used", text),
            "requested": _limit_number("requested", text),
            "wait": parse_duration(again.group(1).rstrip(".")) if again else None}


def _thousands(value: int) -> str:
    return f"{int(value):,}".replace(",", " ")


def describe_rate_limit(info: dict) -> str:
    parts = [LIMIT_NAMES.get(info.get("kind") or "", "лимит запросов") + " (429)"]
    if info.get("used") is not None and info.get("limit"):
        parts.append(f"израсходовано {_thousands(info['used'])} из {_thousands(info['limit'])}")
    if info.get("requested"):
        parts.append(f"запрос {_thousands(info['requested'])}")
    return ", ".join(parts)


def human_seconds(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    if seconds < 60:
        return f"{seconds} с"
    minutes, rest = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes} мин" + (f" {rest} с" if rest and minutes < 10 else "")
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours} ч" + (f" {minutes} мин" if minutes else "")
    return f"{hours // 24} дн"


def estimate_tokens(messages: list[dict] | None, tools: list[dict] | None = None) -> int:
    """Cheap estimate: characters / 3, +20 tokens per message; an image counts as ~2048 tokens."""
    chars = 0
    for message in messages or []:
        chars += 60
        content = message.get("content")
        if isinstance(content, str):
            chars += len(content)
        elif isinstance(content, list):
            for part in content:
                if not isinstance(part, dict):
                    continue
                chars += 2048 * 3 if part.get("type") == "image_url" else len(str(part.get("text", "")))
        for call in message.get("tool_calls") or []:
            chars += len(json.dumps(call, ensure_ascii=False))
    if tools:
        chars += len(json.dumps(tools, ensure_ascii=False))
    return chars // 3 + 20


def params_for(table: dict | None, spec: str) -> dict:
    """Merge every params entry matching ``spec``: glob keys ("groq:qwen/*") or plain prefixes; longer keys win."""
    merged: dict = {}
    for key in sorted(table or {}, key=len):
        value = table[key]
        if not isinstance(value, dict):
            continue
        if (any(ch in key for ch in "*?[") and fnmatch.fnmatchcase(spec, key)) or spec.startswith(key.rstrip("*")):
            merged.update(value)
    return merged


# ------------------------------------------------------------------ user-defined providers
# Stored in models.custom_providers: {"<id>": {...}}. The router merges them with PROVIDERS
# so every existing code path (keys, chains, limits, UI) sees one provider dictionary.
KIND_ALIASES = {"openai": "openai", "openai-completions": "openai", "openai-chat": "openai",
                "anthropic": "anthropic", "anthropic-messages": "anthropic"}
CUSTOM_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
CUSTOM_MODEL_RE = re.compile(r"^[^\s]{1,200}$")


def _custom_models(value: Any, what: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = value.split()
    if not isinstance(value, list):
        raise ValueError(f"{what}: нужен список моделей")
    out: list[str] = []
    for item in value:
        text = str(item or "").strip()
        if not text:
            continue
        if not CUSTOM_MODEL_RE.fullmatch(text):
            raise ValueError(f"{what}: некорректный id модели «{text[:60]}»")
        if text not in out:
            out.append(text)
    if len(out) > 500:
        raise ValueError(f"{what}: слишком много моделей (максимум 500)")
    return out


def _json_object(value: Any, what: str, max_keys: int = 100) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{what}: нужен объект JSON")
    if len(value) > max_keys:
        raise ValueError(f"{what}: слишком много полей (максимум {max_keys})")
    try:
        json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        raise ValueError(f"{what}: значения должны быть JSON-совместимыми") from None
    return value


def _reasoning_level(value: Any) -> str:
    text = str(value or "").strip().lower()
    aliases = {"": "", "off": "none", "none": "none", "minimal": "low", "low": "low",
               "medium": "medium", "high": "high", "max": "high"}
    if text not in aliases:
        raise ValueError("глубина размышлений: none, low, medium или high")
    return aliases[text]


def _capacity(value: Any, what: str, limit: int) -> int | None:
    if value is None or value == "":
        return None
    try:
        tokens = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{what}: целое число токенов") from None
    if tokens <= 0:
        raise ValueError(f"{what}: должно быть больше нуля")
    return min(tokens, limit)


def _model_entries(raw: Any, vision_legacy: list[str], context_legacy: dict[str, int],
                   params_legacy: dict[str, Any]) -> list[dict[str, Any]]:
    """models: ["id"] | [{"id", "context", "max_output", "vision", "reasoning"}] → normalized rows."""
    if raw is None:
        raw = []
    if isinstance(raw, str):
        raw = raw.split()
    if not isinstance(raw, list):
        raise ValueError("модели: нужен список")
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if isinstance(item, str):
            item = {"id": item}
        if not isinstance(item, dict):
            raise ValueError("модели: каждая запись — строка или объект")
        model = str(item.get("id") or "").strip()
        if not model or not CUSTOM_MODEL_RE.fullmatch(model):
            raise ValueError(f"модели: некорректный id «{model[:60]}»")
        if model in seen:
            raise ValueError(f"модели: повтор «{model[:60]}»")
        seen.add(model)
        entry: dict[str, Any] = {"id": model}
        name = str(item.get("name") or "").strip()
        if name:
            entry["name"] = name[:120]
        context = _capacity(item.get("context"), f"контекст модели «{model[:60]}»", 2_000_000)
        if context is None and model in context_legacy:
            context = context_legacy[model]
        if context is not None:
            entry["context"] = context
        max_output = _capacity(item.get("max_output"), f"выход модели «{model[:60]}»", 1_000_000)
        if max_output is not None:
            entry["max_output"] = max_output
        if item.get("vision") is True or model in vision_legacy:
            entry["vision"] = True
        reasoning = _reasoning_level(item.get("reasoning", ""))
        if not reasoning and isinstance(params_legacy.get(model), dict):
            reasoning = _reasoning_level(params_legacy[model].get("reasoning_effort", ""))
        if reasoning:
            entry["reasoning"] = reasoning
        entries.append(entry)
    for model in vision_legacy:
        if model not in seen:
            entries.append({"id": model, "vision": True})
    return entries


def custom_provider(provider_id: str, config: Any) -> dict[str, Any]:
    """Validate a user-defined provider and return its runtime info.

    Raises ValueError with a Russian message; the router skips invalid entries so a broken
    provider never takes the whole model system down.
    """
    pid = str(provider_id or "").strip().lower()
    if not CUSTOM_ID_RE.fullmatch(pid):
        raise ValueError("id провайдера: латиница/цифры/-/_, до 32 символов")
    if not isinstance(config, dict):
        raise ValueError("описание провайдера должно быть объектом")
    name = str(config.get("name") or pid).strip()
    if not name or len(name) > 60:
        raise ValueError("название: от 1 до 60 символов")
    kind = KIND_ALIASES.get(str(config.get("kind") or "openai").strip().lower(), "")
    if not kind:
        raise ValueError("тип: openai (Chat Completions) или anthropic (Messages)")
    base = str(config.get("base") or "").strip().rstrip("/")
    if not re.match(r"^https?://[^\s/]+", base) or " " in base:
        raise ValueError("базовый URL: http:// или https://, без пробелов")

    def path(key: str, default: str) -> str:
        text = str(config.get(key) or default).strip()
        if not text:
            return default
        if not text.startswith("/") or " " in text:
            raise ValueError(f"{key}: путь должен начинаться с / и не содержать пробелов")
        return text

    chat_path = path("chat_path", "/messages" if kind == "anthropic" else "/chat/completions")
    models_path = path("models_path", "/models")
    headers = {str(k).strip(): str(v).strip() for k, v in _json_object(config.get("headers"), "заголовки", 20).items()}
    if any(not k or any(ch in k + v for ch in "\r\n") for k, v in headers.items()):
        raise ValueError("заголовки: некорректное имя или значение")
    auth = _json_object(config.get("auth"), "авторизация", 4)
    default_header = "x-api-key" if kind == "anthropic" else "Authorization"
    default_prefix = "" if kind == "anthropic" else "Bearer "
    header = str(auth.get("header") or default_header).strip()
    raw_prefix = auth.get("prefix")
    if raw_prefix is not None and str(raw_prefix) != "":
        prefix = str(raw_prefix)
    elif auth.get("header"):
        # Свой заголовок без префикса: ключевые заголовки (x-api-key, api-key) идут без "Bearer".
        prefix = "" if header.lower() in ("x-api-key", "api-key", "x-goog-api-key") else default_prefix
    else:
        prefix = default_prefix
    if not header or any(ch in header for ch in "\r\n:"):
        raise ValueError("авторизация: некорректный заголовок")
    try:
        budget = int(config.get("input_budget") or 24000)
    except (TypeError, ValueError):
        raise ValueError("бюджет ввода: целое число токенов") from None
    budget = max(1000, min(2_000_000, budget))
    vision_legacy = _custom_models(config.get("vision"), "модели зрения")
    model_params = _json_object(config.get("model_params"), "параметры моделей", 200)
    for key, value in model_params.items():
        if value is not None and not isinstance(value, dict):
            raise ValueError(f"параметры модели «{str(key)[:60]}»: нужен объект JSON")
    model_context: dict[str, int] = {}
    for key, value in _json_object(config.get("model_context"), "контекст моделей", 200).items():
        try:
            tokens = int(value)
        except (TypeError, ValueError):
            raise ValueError(f"контекст модели «{str(key)[:60]}»: целое число токенов") from None
        if tokens <= 0:
            raise ValueError(f"контекст модели «{str(key)[:60]}»: должно быть больше нуля")
        model_context[str(key)] = min(tokens, 2_000_000)
    entries = _model_entries(config.get("models"), vision_legacy, model_context, model_params)
    models = [entry["id"] for entry in entries]
    vision = [entry["id"] for entry in entries if entry.get("vision")]
    return {
        "id": pid, "name": name, "kind": kind, "base": base, "chat_path": chat_path,
        "models_path": models_path, "headers": headers, "auth": {"header": header, "prefix": prefix},
        "models": models, "vision": vision, "model_entries": entries,
        "model_info": {entry["id"]: entry for entry in entries},
        "params": _json_object(config.get("params"), "параметры провайдера", 100),
        "model_params": model_params, "model_context": model_context, "input_budget": budget,
        "max_tokens_param": "max_tokens",
        "no_key": bool(config.get("no_key")), "free": False, "paid": False, "keys_url": "",
        "note": str(config.get("note") or "")[:500], "custom": True,
    }


def custom_providers(table: Any) -> dict[str, dict[str, Any]]:
    """All valid user-defined providers; invalid ones are logged and skipped."""
    if not isinstance(table, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for provider_id, config in table.items():
        try:
            info = custom_provider(str(provider_id), config)
        except ValueError as exc:
            log.warning("custom provider %r ignored: %s", provider_id, exc)
            continue
        out[info["id"]] = info
    return out
