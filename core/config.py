"""Paths, settings and runtime info for the IDOS core."""
from __future__ import annotations

import copy
import json
import os
import pathlib
import shutil
import tempfile
import threading
from typing import Any, Callable

VERSION = "2.5.6"
IS_WINDOWS = os.name == "nt"


def _root() -> pathlib.Path:
    env = os.environ.get("IDOS_HOME", "").strip()
    if env:
        return pathlib.Path(env).resolve()
    return pathlib.Path(__file__).resolve().parents[1]


ROOT = _root()
CODE_ROOT = pathlib.Path(__file__).resolve().parents[1]  # встроенные навыки живут рядом с кодом, не в IDOS_HOME
DATA = ROOT / "data"
TEMP = ROOT / "Temp"
LOGS = ROOT / "logs"
MODELS = ROOT / "models"
TOOLS_DIR = ROOT / "tools"
SKILLS_DIR = CODE_ROOT / "skills"
RUNTIME = DATA / "runtime"
BACKUPS = TEMP / "backups"
AGENT_WORKSPACE = ROOT / "agent-workspace"
LEGACY_WORKSPACE = DATA / "workspace"
OFFICE_DIR = ROOT / "office-addin"
OFFICE_PORT = 8765
OFFICE_CERT = OFFICE_DIR / "certs" / "localhost.crt"
OFFICE_KEY = OFFICE_DIR / "certs" / "localhost.key"
WORKSPACE = AGENT_WORKSPACE  # public alias used by tools and tests
WORKSPACE_DIRS = ("libs", "scripts", "projects", "notes", "cache", "graphify-out")
SETTINGS_FILE = DATA / "settings.json"
RUNTIME_FILE = RUNTIME / "core.json"
ENV_FILE = ROOT / ".env"


def ensure_dirs() -> None:
    for d in (DATA, TEMP, LOGS, MODELS, RUNTIME, BACKUPS, WORKSPACE, DATA / "clipboard", DATA / "captures", DATA / "skills", DATA / "notes"):
        d.mkdir(parents=True, exist_ok=True)
    for name in WORKSPACE_DIRS:
        (WORKSPACE / name).mkdir(parents=True, exist_ok=True)
    _ensure_workspace_docs()
    _migrate_legacy_workspace()


def _ensure_workspace_docs() -> None:
    """Give a fresh workspace one text file so the graph can be built immediately."""
    readme = WORKSPACE / "README.md"
    if readme.exists():
        return
    try:
        readme.write_text(
            "# Agent workspace\n\n"
            "- `libs/` — сторонние библиотеки и архивы;\n"
            "- `scripts/` — переиспользуемые скрипты;\n"
            "- `projects/` — файлы текущих задач;\n"
            "- `notes/` — заметки и выдержки;\n"
            "- `cache/` — временное, можно удалять;\n"
            "- `graphify-out/` — граф (`graph update` / `graph query`).\n",
            encoding="utf-8")
    except OSError:
        pass


def _migrate_legacy_workspace() -> None:
    """One-time copy of the old data/workspace into the new visible workspace."""
    marker = WORKSPACE / ".migrated-from-data-workspace"
    if marker.exists() or not LEGACY_WORKSPACE.is_dir():
        return
    try:
        shutil.copytree(LEGACY_WORKSPACE, WORKSPACE, dirs_exist_ok=True)
    except OSError:
        # A locked file must not prevent the core from starting; retry next time.
        return
    try:
        marker.write_text("migrated", encoding="utf-8")
    except OSError:
        pass


DEFAULTS: dict[str, Any] = {
    "user_name": "",
    "scenarios": {"fast_path": True},
    "alarm": {
        "melody": "Kalimbells.mp3",  # файл из C:\Windows\Media или data\sounds
        "volume": 70,  # громкость будильника 0–100
        "repeats": 1,  # сколько раз проиграть мелодию (0 — пока не остановят)
    },
    "timer": {
        "melody": "Kalimbells.mp3",  # тот же каталог мелодий, что у будильника
        "volume": 70,
        "repeats": 1,  # 1–5: таймер не должен звонить бесконечно
    },
    "agent": {
        "autonomy": "full",  # full | danger | all
        "max_steps": 40,
        "max_minutes": 15,
        "tools_share": 0.4,  # share of the input budget for tool descriptions
        "auto_send_voice": True,
        "history_messages": 24,
        "tool_result_chars": 3500,
        "failsafe_corner": True,
        "auto_memory_context": True,
        "narrate_actions": True,
    },
    "models": {
        # Встроенных провайдеров нет: списки заполняет пользователь в «Ключи и модели».
        "active": "",
        "chain": [],
        "fast": "",
        "timeout": 45,  # таймаут одного запроса к модели, с (плохой VPN -> «провайдер не отвечает»)
        "force": "",  # "" = Auto (активная + резервные), иначе только эта модель, без переключений
        "vision": "",
        # Models matching these substrings are used only to read images (Qwen ignores tool-use rules).
        "vision_only": ["qwen", "nano-omni"],
        "vision_chain": [],
        "stt": "",
        "max_output_tokens": 1200,
        # Cap on the context sent per step. "economy" reuses this cap, "full" uses *_full.
        "max_input_tokens": 5000,
        "context_mode": "auto",  # auto = full budget; economy = cap by max_input_tokens
        "max_input_tokens_full": 24000,
        "temperature": 0.3,
        "switch_before": {"requests": 20, "tokens": 1500},
        "max_wait_seconds": 70,
        "params": {},
        "custom_providers": {},
        "paid_default": {},
    },
    "voice": {
        "tts_engine": "silero",  # silero | off
        "speak_replies": "always",  # always | voice (only after voice questions) | never
        "silero_model": "v5_ru",
        "silero_speaker": "xenia",  # xenia | baya | kseniya | aidar | eugene
        "sample_rate": 48000,
        "device": "cpu",
        "rate": 1.0,  # speech speed 0.5–2.0 (pitch-preserving)
        "volume": 0.9,
        "stt": "gigastt",  # gigastt | облачный провайдер (models.stt)
        "stt_url": "ws://127.0.0.1:9876/v1/ws",
        "silence_ms": 1100,
        "lexicon": {},
    },
    "island": {
        "theme": "dark",  # dark | light | system
        "scale": 1.0,
        "opacity_collapsed": 1.0,
        "opacity_open": 0.97,
        "character": "liquid",
        "auto_hide": True,  # если ничего не происходит — уезжает вверх, остаётся полоска
        "auto_hide_delay": 1,  # idle скрывается через 1 секунду; музыка управляется отдельным таймером 3 секунды
        "auto_hide_music": True,  # сохраняется для совместимости; музыка теперь скрывается всегда через 3 секунды
        "expand_delay_ms": 700,  # сколько держать курсор на островке, чтобы открылось большое окно
        "hide_for_apps": [],
        "hide_in_fullscreen": True,
        "through_mode": False,
        "show_in_capture": False,
        "monitor": 0,
        "offset_x": 0,
        "music_pill": "wide",  # normal | wide | mini
        "lyrics": True,
        "eq_edge": True,
        "no_activate": True,
        "open_on_hover": True,
        "hover_delay_ms": 280,
        "edge_open": True,
        "show_battery": True,
        "show_weather": True,
        "parts": {},  # части островка: {"clock": false, ...} — скрыть (список ключей — src/parts.js)
        "hidden_tabs": [],  # скрытые вкладки панели: now | tools | clip | agent
        "hidden_tools": [],  # скрытые кнопки на вкладке «Инструменты»
        "sounds": True,
        "waves": {
            "full_width_enabled": True,
            "full_width_duration_s": 3.0,
            "full_width_amplitude": 1.0,
            "full_width_density": 32,
            "full_width_offset_percent": -3,
            "full_width_front_width": 1.8,
            "full_width_pulse_hz": 1.0,
            "full_width_glow": 10,
            "color": "",
            "music_enabled": True,
            "music_gain": 1.0,
            "music_glow": 10,
            "music_peak_count": 32,
            "music_peak_width": 0.3,
            "music_attack": 0.55,
            "music_release": 0.18,
            "ambient_amplitude": 1.0,
            "ambient_speed": 1.0,
            "cursor_enabled": True,
            "cursor_strength": 11,
            "away_sag_enabled": True,
            "away_sag_strength": 7,
            "success_drop_size": 3.4,
            "lip_breath_enabled": True,
            "lip_breath_period_s": 2.4,
            "respect_reduced_motion": False,
        },
    },
    "hotkeys": {
        "toggle": "Ctrl+Alt+I",
        "voice": "PageUp",
        "command_bar": "Alt+Space",
        "chat": "Ctrl+Alt+A",
        "dictation": "Ctrl+Alt+D",
        "clipboard": "Ctrl+Alt+V",
        "shot_area": "Ctrl+Alt+S",
        "shot_screen": "Ctrl+Alt+Shift+S",
        "ocr": "Ctrl+Alt+O",
        "qr": "Ctrl+Alt+Q",
        "color": "Ctrl+Alt+C",
        "record": "Ctrl+Alt+R",
        "paste_plain": "Ctrl+Alt+Shift+V",
        "mic_mute": "Ctrl+Alt+M",
        "stop_agent": "Ctrl+Alt+X",
        "through_mode": "",
        "vpn": "",
    },
    "toggle_listens": True,
    "clipboard": {
        "enabled": True,
        "max_items": 400,
        "skip_apps": ["KeePass.exe", "KeePassXC.exe", "1Password.exe", "Bitwarden.exe"],
        "paste_on_click": True,
    },
    "weather": {"enabled": False, "city": "", "lat": None, "lon": None, "rain_warning": True, "provider": "auto",
                "yandex_key": ""},
    "capture": {
        "folder": "",
        "record_folder": "",
        "record_fps": 30,
        "record_quality": "normal",
        "record_format": "mp4",
        "record_mic": False,
        "imgbb_key": "",
    },
    "notifications": {"mirror": False, "skip_apps": []},
    "integrations": {
        "claude_code": False,
        "codex": False,
        "vpn_ip_lookup": True,
        "downloads": True,
    },
    # Экспериментальные функции: пока только «Алиса вместо поиска».
    # Профиль браузера Алисы отдельный от профиля инструмента browser: вход в аккаунт
    # не пересекается с вкладками пользователя, а сессия переживает перезапуски.
    "experimental": {
        "alice_profile": "",        # каталог профиля; пусто = data/alice-profile
        "alice_headless": True,     # скрытое окно (false — видимое, для отладки)
        "alice_login_timeout": 300,  # сколько ждать входа в Яндекс, с
        "alice_answer_timeout": 120,  # сколько ждать ответа Алисы, с
    },
    "browser": {"channel": "msedge", "cdp_url": "", "headless": False, "executable": "",
                "user_data_dir": "",  # каталог с профилями (для Яндекс.Браузера — ...\\User Data); пусто — профиль IDOS
                "profile_directory": "Default"},  # профиль при запуске браузера (логин и Алиса Про)
    # Алиса (Яндекс) в браузере: alice.yandex.ru в отдельной вкладке. Селекторы — в настройках, чтобы смену
    # вёрстки лечила правка без обновления кода.
    "alice": {"enabled": True, "url": "https://alice.yandex.ru/", "home_address": "",
              "input_selector": "", "answer_selector": ""},
    "dictation": {"type_into_window": True},
    "audio": {"output_device": "", "input_device": ""},
    "mcp": {"servers": {}},
}


# Paths the RPC layer may not write through settings.set / settings.update.
# Secrets live in keys.json (DPAPI-protected); integrations hold plaintext credentials.
PROTECTED_KEYS = ("integrations", "keys", "keys_file")
# Settings the agent may change while running, but only after the user asks for it directly.
AUTONOMY_VALUES = ("full", "danger", "all")


def _type_name(value: Any) -> str:
    return type(value).__name__


def _matches_default(default: Any, value: Any) -> bool:
    """A value is acceptable when it is shaped like the default it overrides."""
    if default is None:
        return value is None or isinstance(value, (str, int, float, bool, dict, list))
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, (int, float)):
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if isinstance(default, str):
        return isinstance(value, str)
    if isinstance(default, list):
        return isinstance(value, list)
    if isinstance(default, dict):
        return isinstance(value, dict)
    return True


# Settings the UI owns and writes directly. Kept out of DEFAULTS on purpose: they are
# presentation state, and every read site already has its own fallback.
UI_KEYS: dict[str, Any] = {
    "theme": {"preset": "dark", "accent": ""},
}


# Subtrees with user-defined keys. Each maps a dotted prefix to (container type, leaf type or None
# when the value is itself a free-form object such as models.params["x:y"]).
OPEN_SUBTREES: dict[str, tuple[type, type | None]] = {
    "hotkeys": (dict, str),
    "models.params": (dict, dict),
    "models.custom_providers": (dict, dict),
    "models.paid_default": (dict, str),
    "mcp.servers": (dict, dict),
    "island.parts": (dict, bool),
    "island.visual_layout": (dict, dict),
    "island.panel_size": (dict, dict),
}
OPEN_LISTS = ("island.hidden_tabs", "island.hidden_tools", "models.chain", "models.vision_chain",
              "models.vision_only", "clipboard.skip_apps", "notifications.skip_apps",
              "island.hide_for_apps")


def _open_kind(dotted: str) -> tuple[type, type | None] | None:
    """(container, leaf type) when `dotted` names an open subtree or lives directly inside one."""
    for prefix in OPEN_LISTS:
        if dotted == prefix:
            return list, None
        if dotted.startswith(prefix + "."):
            return None, None  # list elements are validated as a whole
    for prefix, (container, leaf) in OPEN_SUBTREES.items():
        if dotted == prefix:
            return container, leaf
        if dotted.startswith(prefix + "."):
            return None, leaf
    return None


def _default_for(dotted: str) -> tuple[Any, bool]:
    """(default value to compare against, dotted path is a user-defined entry under an open subtree)."""
    parts = dotted.split(".")
    head = parts[0]
    known_roots = dict(DEFAULTS)
    known_roots.update(UI_KEYS)
    if head not in known_roots:
        raise ValueError(f"Неизвестная группа настроек «{head}». Доступны: {', '.join(sorted(known_roots))}")
    node: Any = known_roots[head]
    walked = head
    for part in parts[1:]:
        walked = f"{walked}.{part}"
        if not isinstance(node, dict) or part not in node:
            raise ValueError(f"Неизвестная настройка «{walked}». В этой группе: "
                             f"{', '.join(sorted(node)) if isinstance(node, dict) else '—'}")
        node = node[part]
    return node, False


def validate_setting(dotted: str, value: Any) -> None:
    """Reject writes to unknown or wrongly typed settings before they reach settings.json.

    Raises ValueError with a message safe to show to the user.
    """
    if not isinstance(dotted, str) or not dotted.strip():
        raise ValueError("Пустой ключ настройки")
    parts = dotted.split(".")
    if any(not p or p.startswith("_") for p in parts):
        raise ValueError(f"Недопустимый ключ настройки: {dotted}")
    if parts[0] in PROTECTED_KEYS:
        raise ValueError(f"Настройка «{dotted}» не изменяется через RPC")
    if dotted == "agent.autonomy" and value not in AUTONOMY_VALUES:
        raise ValueError("agent.autonomy: допустимо full, danger или all")
    open_kind = _open_kind(dotted)
    if open_kind is not None:
        container, leaf = open_kind
        if container is not None:
            if not isinstance(value, container):
                raise ValueError(f"Настройка «{dotted}» ожидает "
                                 f"{'список' if container is list else 'объект'}, получено {_type_name(value)}")
            if container is dict and leaf is not None:
                # A whole-map write must still satisfy the declared leaf type
                # (island.parts maps a name to a bool, hotkeys maps a name to a string).
                for name, item in value.items():
                    if not _matches_default(leaf(), item):
                        raise ValueError(f"Настройка «{dotted}.{name}» ожидает {_type_name(leaf())}, "
                                         f"получено {_type_name(item)}")
        elif leaf is not None and not _matches_default(leaf(), value):
            raise ValueError(f"Настройка «{dotted}» ожидает {_type_name(leaf())}, получено {_type_name(value)}")
        return
    sample, _ = _default_for(dotted)
    if not _matches_default(sample, value):
        raise ValueError(f"Настройка «{dotted}» ожидает {_type_name(sample)}, получено {_type_name(value)}")


def _secret_leaf(key: str) -> bool:
    """Leaf names whose values are credentials and must not be echoed back over RPC."""
    low = key.lower()
    return low.endswith("_key") or low.endswith("_secret") or low.endswith("_token") or low in ("password", "secret", "token")


def redact(value: Any) -> Any:
    """Copy of a settings subtree with credential-valued leaves masked."""
    if isinstance(value, dict):
        return {k: ("•••" if _secret_leaf(str(k)) and isinstance(v, str) and v else redact(v))
                for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def redact_value(dotted: str, value: Any) -> Any:
    """Mask a single settings value when its own key or any parent key names a credential."""
    if any(_secret_leaf(part) for part in str(dotted).split(".")) and isinstance(value, str) and value:
        return "•••"
    return redact(value)


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict) and key not in ("params", "custom_providers", "servers"):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def atomic_write(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=path.suffix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _rev(models: dict) -> int:
    """A user-edited settings.json may hold junk: treat it as revision 0 instead of failing startup."""
    try:
        return int(models.get("defaults_rev") or 0)
    except (TypeError, ValueError):
        return 0


class Settings:
    """JSON settings with defaults, dotted access and change listeners."""

    def __init__(self, path: pathlib.Path = SETTINGS_FILE):
        self.path = path
        self._lock = threading.RLock()
        self._listeners: list[Callable[[str, Any], None]] = []
        self._user: dict = {}
        self.data: dict = copy.deepcopy(DEFAULTS)
        self.load()

    def load(self) -> None:
        with self._lock:
            try:
                self._user = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
                if not isinstance(self._user, dict):
                    self._user = {}
            except (OSError, ValueError):
                broken = self.path.with_suffix(".broken.json")
                try:
                    if self.path.exists():
                        os.replace(self.path, broken)
                except OSError:
                    pass
                self._user = {}
            self._drop_removed_features()
            self._migrate()
            self.data = deep_merge(DEFAULTS, self._user)

    def _drop_removed_features(self) -> None:
        """Remove settings of deleted island features and integrations."""
        removed = {"focus", "w_health", "caps", "sleep", "ticker", "obs", "battery_percent", "p_eq"}
        island = self._user.get("island")
        changed = False
        if isinstance(island, dict):
            changed = "health" in island
            island.pop("health", None)
            parts = island.get("parts")
            if isinstance(parts, dict):
                for key in removed:
                    if key in parts:
                        parts.pop(key, None)
                        changed = True
            for name in ("panel_layout", "visual_layout"):
                layout = island.get(name)
                if isinstance(layout, dict):
                    for region in layout.values():
                        if isinstance(region, dict):
                            for key in removed:
                                if key in region:
                                    region.pop(key, None)
                                    changed = True
            layout = island.get("layout")
            if isinstance(layout, dict):
                for key in ("left", "right"):
                    values = layout.get(key)
                    if isinstance(values, list):
                        cleaned = [item for item in values if item not in removed]
                        if cleaned != values:
                            layout[key] = cleaned
                            changed = True
        integrations = self._user.get("integrations")
        if isinstance(integrations, dict) and "obs" in integrations:
            integrations.pop("obs", None)
            changed = True
        if changed:
            try:
                self.save()
            except OSError:
                pass

    def _migrate(self) -> None:
        """Drop obsolete automatic chains, then remove references to the deleted built-in providers."""
        models = self._user.get("models")
        if not isinstance(models, dict):
            return
        rev = _rev(models)
        if rev >= 6:
            return
        if rev < 3:
            models.pop("chain", None)
            if models.get("fast") == "groq:openai/gpt-oss-20b":
                models.pop("fast", None)
        models["defaults_rev"] = max(rev, 4)
        if rev < 5:
            self._migrate_v5(models)
        self._migrate_v6(models)

    def _migrate_v5(self, models: dict) -> None:
        """v2.5.4: gpt-oss on Groq does not accept reasoning_format — drop it from saved params."""
        params = models.get("params")
        if isinstance(params, dict):
            for key, value in params.items():
                if isinstance(value, dict) and "gpt-oss" in key and key.startswith("groq"):
                    if value.pop("reasoning_format", None) is not None:
                        value.setdefault("include_reasoning", False)
        models["defaults_rev"] = 5
        try:
            self.save()
        except OSError:
            pass

    def _migrate_v6(self, models: dict) -> None:
        """v2.5.6+: built-in providers are gone — drop their stale ids, keeping user-defined ones."""
        legacy = {"groq", "anymodel", "cerebras", "openrouter", "gemini", "mistral", "openai",
                  "anthropic", "deepseek", "xai", "ollama", "lmstudio"}
        custom = {str(item).strip().lower() for item in (models.get("custom_providers") or {})
                  if str(item).strip()}

        def obsolete(spec) -> bool:
            provider = str(spec or "").partition(":")[0].strip().lower()
            return provider in legacy and provider not in custom

        for key in ("active", "fast", "vision", "force", "stt"):
            if obsolete(models.get(key)):
                models[key] = ""
        for key in ("chain", "vision_chain"):
            values = models.get(key)
            if isinstance(values, list):
                models[key] = [item for item in values if not obsolete(item)]
        params = models.get("params")
        if isinstance(params, dict):
            models["params"] = {key: value for key, value in params.items() if not obsolete(key)}
        paid = models.get("paid_default")
        if isinstance(paid, dict):
            cleaned = {key: value for key, value in paid.items()
                       if not obsolete(key) and not (key == "spec" and obsolete(value))}
            models["paid_default"] = cleaned
        models["defaults_rev"] = 6
        try:
            self.save()
        except OSError:
            pass

    def save(self) -> None:
        with self._lock:
            atomic_write(self.path, json.dumps(self._user, ensure_ascii=False, indent=2))

    def get(self, dotted: str, default: Any = None) -> Any:
        with self._lock:
            node: Any = self.data
            for part in dotted.split("."):
                if not isinstance(node, dict) or part not in node:
                    return default
                node = node[part]
            return copy.deepcopy(node)

    def set(self, dotted: str, value: Any, save: bool = True) -> None:
        validate_setting(dotted, value)
        with self._lock:
            parts = dotted.split(".")
            node = self._user
            for part in parts[:-1]:
                if not isinstance(node.get(part), dict):
                    node[part] = {}
                node = node[part]
            node[parts[-1]] = copy.deepcopy(value)
            self.data = deep_merge(DEFAULTS, self._user)
            if save:
                self.save()
        for fn in list(self._listeners):
            try:
                fn(dotted, value)
            except Exception:  # noqa: BLE001 - listeners must not break settings
                pass

    def update(self, values: dict[str, Any]) -> None:
        # Validate the whole batch first: a bad key halfway through must not leave
        # the earlier keys applied in memory while the caller sees an exception.
        for key, value in values.items():
            validate_setting(key, value)
        for key, value in values.items():
            self.set(key, value, save=False)
        self.save()

    def reset(self, dotted: str) -> None:
        with self._lock:
            parts = dotted.split(".")
            node = self._user
            for part in parts[:-1]:
                node = node.get(part, {})
                if not isinstance(node, dict):
                    return
            node.pop(parts[-1], None)
            self.data = deep_merge(DEFAULTS, self._user)
            self.save()
        for fn in list(self._listeners):
            fn(dotted, self.get(dotted))

    def on_change(self, fn: Callable[[str, Any], None]) -> None:
        self._listeners.append(fn)

    def snapshot(self) -> dict:
        with self._lock:
            return copy.deepcopy(self.data)

    def public_snapshot(self) -> dict:
        """Snapshot for the UI: credential-valued settings are masked."""
        return redact(self.snapshot())


_settings: Settings | None = None


def settings() -> Settings:
    global _settings
    if _settings is None:
        ensure_dirs()
        _settings = Settings()
    return _settings


def write_runtime(info: dict) -> None:
    atomic_write(RUNTIME_FILE, json.dumps(info, ensure_ascii=False, indent=2))


def read_runtime() -> dict:
    try:
        return json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def clear_runtime(pid: int) -> None:
    info = read_runtime()
    if info.get("pid") == pid:
        try:
            RUNTIME_FILE.unlink()
        except OSError:
            pass
