"""Methods the island UI calls over the core WebSocket ({id, method, params} → {id, result | error}).

CoreServer.invoke passes params as keyword arguments (unknown keys are dropped); binary frames arrive as `_binary`
(recorded audio). Every handler is async so it runs on the event loop next to the agent; blocking work goes to
threads explicitly. Secrets never leave the core: key lists are masked.
"""
from __future__ import annotations

import asyncio
import json
import base64
import logging
import time
from typing import Any, Callable

from . import bus, config, stt
from . import providers as provider_mod
from .keystore import KeyStore
from .router import RouterError
from .tools import island

log = logging.getLogger("idos.api")

# Vocabulary hint for Whisper: names it would otherwise misspell.
STT_PROMPT = "Эйдос, IDOS, Groq, Telegram, Windows, YouTube, Chrome, Edge, Visual Studio Code, Discord, Steam."
PLAIN = (str, int, float, bool, type(None))


def public_key(entry: dict) -> dict:
    out = {k: v for k, v in entry.items() if k != "secret"}
    if "secret" in entry:
        out["masked"] = KeyStore.mask(str(entry["secret"]))
    return out


def plain(data: dict) -> dict:
    """Drop tasks/handles so the value is JSON-serialisable."""
    return {k: v for k, v in data.items() if isinstance(v, PLAIN) or isinstance(v, (list, dict))}


def tool_info(tool) -> dict:
    try:
        available = bool(tool.available())
    except Exception:  # noqa: BLE001
        available = False
    return {"name": tool.name, "description": tool.description, "available": available,
            "actions": {name: {"label": a.label, "kind": a.kind} for name, a in tool.actions.items()}}


def build_methods(app) -> dict[str, Callable[..., Any]]:
    agent, router, keys, settings = app.agent, app.router, app.keystore, app.settings
    methods: dict[str, Callable[..., Any]] = {}

    def method(name: str):
        def deco(fn):
            methods[name] = fn
            return fn
        return deco

    def keys_changed() -> dict:
        router.invalidate()
        state = router.status()
        bus.emit("router.status", state)
        return state

    def settings_changed(key: str, value: Any) -> None:
        bus.emit("settings.changed", {"key": key, "value": value})

    # ------------------------------------------------------------------ core
    @method("core.ping")
    async def ping() -> dict:
        return {"pong": True, "version": config.VERSION, "demo": app.demo, "windows": config.IS_WINDOWS}

    @method("core.shutdown")
    async def shutdown() -> dict:
        asyncio.get_running_loop().call_later(0.2, app.shutdown)
        return {"ok": True}

    @method("core.selftest")
    async def selftest(full: bool = False) -> dict:
        from .selftest import check_app

        return await check_app(app, full=bool(full))

    # ------------------------------------------------------------------ agent
    @method("agent.ask")
    async def ask(text: str = "", chat_id: str | None = None, source: str = "text",
                  images: list | None = None) -> dict:
        app.tts.stop_now()  # a new question interrupts the spoken answer
        return await agent.ask(text, chat_id=chat_id, source=source, images=images)

    @method("agent.stop")
    async def stop() -> dict:
        app.tts.stop_now()
        return {"stopped": agent.stop()}

    @method("agent.confirm")
    async def confirm(step_id: str, approve: bool = False) -> dict:
        return {"ok": agent.confirm(step_id, bool(approve))}

    @method("agent.status")
    async def agent_status() -> dict:
        return agent.status()

    @method("agent.chats")
    async def chats(limit: int = 60) -> list:
        return agent.chats(int(limit))

    @method("agent.messages")
    async def messages(chat_id: str | None = None, limit: int = 200) -> list:
        return agent.messages(chat_id, int(limit))

    @method("agent.new_chat")
    async def new_chat(title: str = "") -> dict:
        return {"chat_id": agent.new_chat(title)}

    @method("agent.select_chat")
    async def select_chat(chat_id: str) -> dict:
        return {"chat_id": agent.select_chat(chat_id)}

    @method("agent.delete_chat")
    async def delete_chat(chat_id: str) -> dict:
        agent.delete_chat(chat_id)
        return {"ok": True}

    @method("agent.rename_chat")
    async def rename_chat(chat_id: str, title: str) -> dict:
        agent.rename_chat(chat_id, title)
        return {"ok": True}

    # ------------------------------------------------------------------ keys and models
    @method("keys.list")
    async def keys_list(provider: str | None = None) -> list:
        return [public_key(e) for e in keys.entries(provider, extra=tuple(router.custom_ids()))]

    @method("keys.add")
    async def keys_add(provider: str, secret: str, label: str = "") -> dict:
        item = keys.add(provider, secret, label, extra=tuple(router.custom_ids()))
        keys_changed()
        return {**public_key(item), "masked": KeyStore.mask(str(secret).strip())}

    @method("keys.add_many")
    async def keys_add_many(provider: str, text: str) -> dict:
        result = keys.add_many(provider, text, extra=tuple(router.custom_ids()))
        keys_changed()
        return result

    @method("keys.remove")
    async def keys_remove(key_id: str) -> dict:
        ok = keys.remove(key_id)
        keys_changed()
        if not ok:
            return {"ok": False, "error": "ключ не найден — обновите список"}
        return {"ok": True, "env": KeyStore.local_id(key_id).startswith("env-")}

    @method("keys.enable")
    async def keys_enable(key_id: str, enabled: bool = True) -> dict:
        ok = keys.set_enabled(key_id, bool(enabled))
        keys_changed()
        return {"ok": ok}

    @method("keys.label")
    async def keys_label(key_id: str, label: str = "") -> dict:
        ok = keys.set_label(key_id, label)
        keys_changed()
        return {"ok": ok}

    @method("scenarios.list")
    async def scenarios_list() -> list:
        return app.scenarios.store.list()

    @method("scenarios.blocks")
    async def scenarios_blocks() -> dict:
        return app.scenarios.blocks()

    @method("scenarios.get")
    async def scenarios_get(sid: str) -> dict:
        found = app.scenarios.store.get(sid)
        if not found:
            raise ValueError("сценарий не найден")
        return found

    @method("scenarios.save")
    async def scenarios_save(data: dict) -> dict:
        saved = app.scenarios.store.save(data)
        bus.emit("scenario.saved", {"id": saved["id"]})
        return saved

    @method("scenarios.delete")
    async def scenarios_delete(sid: str) -> dict:
        return {"ok": app.scenarios.store.delete(sid)}

    @method("scenarios.run")
    async def scenarios_run(sid: str = "", data: dict | None = None, arg: str = "", start_at: str = "",
                            request: str = "", variables: dict | None = None) -> dict:
        ref = app.scenarios.store.save(data) if data else sid
        run_variables = {"arg": arg, "1": arg}
        if isinstance(variables, dict):
            run_variables.update(variables)
        return await app.scenarios.run(ref, run_variables, source="ui", start_at=start_at, request=request)

    @method("scenarios.answer")
    async def scenarios_answer(text: str = "", skip: bool = False) -> dict:
        ok = app.scenarios.engine.answer(text, skip=bool(skip))
        if ok:
            bus.emit("scenario.answer", {"text": text, "skip": bool(skip), "source": "ui"})
        return {"ok": ok}

    @method("scenarios.question")
    async def scenarios_question() -> dict:
        return {"question": app.scenarios.engine.question()}

    @method("scenarios.stop")
    async def scenarios_stop() -> dict:
        return {"ok": app.scenarios.engine.stop()}

    @method("scenarios.match")
    async def scenarios_match(text: str) -> dict:
        found = app.scenarios.match(text)
        return {"id": found[0]["id"], "name": found[0]["name"], "vars": found[1]} if found else {"id": None}

    @method("scenarios.pick")
    async def scenarios_pick(timeout: float = 60.0) -> dict:
        target = await app.scenarios.driver.pick(float(timeout))
        return {"target": target}

    @method("scenarios.probe")
    async def scenarios_probe(target: dict) -> dict:
        return await app.scenarios.driver.probe(target)

    @method("router.status")
    async def router_status() -> dict:
        return router.status()

    @method("router.providers")
    async def providers() -> dict:
        return router.providers()

    @method("router.enable")
    async def router_enable(account_id: str, enabled: bool = True) -> dict:
        router.enable(account_id, bool(enabled))
        return router.status()

    @method("router.test")
    async def router_test(account_id: str) -> dict:
        return await router.test_account(account_id)

    @method("router.balance")
    async def router_balance(account_id: str) -> dict:
        try:
            account = router.account(account_id)
            value = await router.balance(account)
        except RouterError as exc:
            return {"ok": False, "error": str(exc)}
        if value is None:
            return {"ok": False, "error": "провайдер не сообщает баланс (не задан balance_path)"}
        return {"ok": True, "balance": value,
                "message": f"баланс {value:,} токенов".replace(",", " ")}

    @method("router.selftest")
    async def router_selftest(spec: str) -> dict:
        return await router.selftest_model(spec)

    @method("router.set_active")
    async def set_active(spec: str) -> dict:
        chosen = router.set_active(spec)
        bus.emit("router.status", router.status())
        return {"active": settings.get("models.active"), "vision": settings.get("models.vision"),
                "vision_only": router.vision_only(chosen)}

    @method("router.choices")
    async def router_choices() -> dict:
        return {"force": router.forced(), "active": settings.get("models.active"), "choices": router.choices()}

    @method("router.catalog")
    async def router_catalog() -> dict:
        return {"force": router.forced(), "active": settings.get("models.active"), "models": router.catalog()}

    @method("router.force")
    async def router_force(spec: str = "") -> dict:
        try:
            chosen = router.set_force(spec)
        except Exception as exc:  # noqa: BLE001 - shown as a toast
            return {"ok": False, "error": str(exc), "force": router.forced()}
        return {"ok": True, "force": chosen}

    @method("router.models")
    async def models(provider: str) -> list:
        return await router.list_models(provider)

    def _stored_provider(provider_id: str, raw: dict) -> dict:
        """Validate one provider description and keep only what belongs in settings."""
        data = dict(raw or {})
        data.pop("id", None)
        info = provider_mod.custom_provider(provider_id, data)
        stored = {key: info[key] for key in ("name", "kind", "base", "chat_path", "models_path", "headers",
                                            "auth", "params", "input_budget", "no_key", "note",
                                            "model_cache", "models_updated_at", "price_in", "price_out",
                                            "proxy", "timeout_s", "retry", "retry_delay_s",
                                            "image_max_side", "image_max_mb", "balance_path")}
        stored["models"] = info["model_entries"]
        return stored

    def _custom_config(data: dict) -> tuple[str, dict]:
        raw = dict(data or {})
        provider_id = str(raw.pop("id", "") or "").strip().lower()
        return provider_id, _stored_provider(provider_id, raw)

    def _copy_id(provider_id: str, table: dict, suffix: str = "-copy") -> str:
        base = provider_id[:max(1, 32 - len(suffix))].rstrip("-_")
        candidate, number = f"{base}{suffix}", 1
        while candidate in table:
            number += 1
            tail = f"{suffix}-{number}"
            candidate = f"{base[:max(1, 32 - len(tail))].rstrip('-_')}{tail}"
        return candidate

    @method("router.custom_probe")
    async def custom_probe(data: dict, secret: str = "") -> dict:
        """Fetch models for an unsaved provider description (used before saving the form)."""
        try:
            provider_id, _ = _custom_config(data)
            raw = dict(data or {})
            raw.pop("id", None)
            info = provider_mod.custom_provider(provider_id, raw)
            stored = [e for e in keys.entries(extra=(provider_id,)) if e["provider"] == provider_id]
            token = str(secret or "").strip() or (stored[0]["secret"] if stored else "")
            if not token and not info.get("no_key"):
                return {"ok": False, "error": "укажите ключ API, чтобы получить список моделей"}
            details = await router.probe_provider_details(info, token)
            names = [item["id"] for item in details]
            return {"ok": True, "models": names, "details": details, "count": len(names)}
        except (ValueError, RouterError) as exc:  # noqa: BLE001 - shown as a toast
            return {"ok": False, "error": str(exc)}

    @method("router.custom_refresh")
    async def custom_refresh(provider_id: str) -> dict:
        """Refresh the saved model cache and show what appeared/disappeared."""
        try:
            result = await router.refresh_models(str(provider_id or "").strip().lower())
        except RouterError as exc:
            return {"ok": False, "error": str(exc)}
        bus.emit("router.status", router.status())
        return {"ok": True, **result}

    @method("router.custom_save")
    async def custom_save(data: dict) -> dict:
        try:
            raw = dict(data or {})
            provider_id = str(raw.get("id") or "").strip().lower()
            existing = (settings.get("models.custom_providers") or {}).get(provider_id) or {}
            for key in ("model_cache", "models_updated_at"):
                if key not in raw and key in existing:
                    raw[key] = existing[key]
            provider_id, stored = _custom_config(raw)
            settings.set(f"models.custom_providers.{provider_id}", stored)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        state = keys_changed()
        return {"ok": True, "id": provider_id, "provider": (state.get("providers") or {}).get(provider_id)}

    @method("router.custom_delete")
    async def custom_delete(provider_id: str) -> dict:
        provider_id = str(provider_id or "").strip().lower()
        table = dict(settings.get("models.custom_providers") or {})
        if provider_id not in table:
            return {"ok": False, "error": "свой провайдер не найден"}
        table.pop(provider_id, None)
        settings.set("models.custom_providers", table)
        prefix = provider_id + ":"
        for key in ("models.active", "models.fast", "models.vision", "models.force"):
            if str(settings.get(key) or "").startswith(prefix):
                settings.set(key, config.DEFAULTS["models"]["active"] if key in ("models.active", "models.fast") else "")
        for key in ("models.chain", "models.vision_chain"):
            values = [item for item in (settings.get(key) or []) if not str(item).startswith(prefix)]
            settings.set(key, values)
        keys_changed()
        return {"ok": True, "id": provider_id}

    @method("router.custom_export")
    async def custom_export(ids: list[str] | None = None, save: bool = True) -> dict:
        """Provider configs without secrets; by default they are written to data/exports/*.json."""
        table = settings.get("models.custom_providers") or {}
        wanted = [str(item).strip().lower() for item in (ids or []) if str(item).strip()]
        chosen = wanted or list(table)
        providers = {pid: table[pid] for pid in chosen if isinstance(table.get(pid), dict)}
        payload = {"version": 1, "exported_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                   "providers": providers}
        if not save:
            return {"ok": True, "count": len(providers), **payload}
        folder = config.DATA / "exports"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / ("idos-providers-" + time.strftime("%Y%m%d-%H%M%S") + ".json")
            config.atomic_write(path, json.dumps(payload, ensure_ascii=False, indent=2))
        except OSError as exc:
            return {"ok": False, "error": f"не удалось сохранить файл: {exc}"}
        return {"ok": True, "path": str(path), "count": len(providers)}

    @method("router.custom_duplicate")
    async def custom_duplicate(provider_id: str) -> dict:
        provider_id = str(provider_id or "").strip().lower()
        table = dict(settings.get("models.custom_providers") or {})
        raw = table.get(provider_id)
        if not isinstance(raw, dict):
            return {"ok": False, "error": "свой провайдер не найден"}
        new_id = _copy_id(provider_id, table)
        try:
            stored = _stored_provider(new_id, raw)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        name = str(stored.get("name") or new_id)
        stored["name"] = (name[:52] + " (копия)") if len(name) <= 52 else name[:59] + "…"
        table[new_id] = stored
        settings.set("models.custom_providers", table)
        keys_changed()
        return {"ok": True, "id": new_id, "name": stored["name"], "provider": router.providers().get(new_id)}

    @method("router.custom_import")
    async def custom_import(data: dict, mode: str = "copy") -> dict:
        """Import configs from an export file; keys are never present and never created."""
        source = data if isinstance(data, dict) else {}
        items = source.get("providers") if isinstance(source.get("providers"), dict) else source
        if not isinstance(items, dict):
            return {"ok": False, "error": "ожидается объект providers или словарь провайдеров"}
        mode = str(mode or "copy").strip().lower()
        if mode not in ("copy", "replace", "skip"):
            return {"ok": False, "error": "режим импорта: copy, replace или skip"}
        table = dict(settings.get("models.custom_providers") or {})
        result = {"ok": True, "added": [], "replaced": [], "skipped": [], "errors": []}
        for raw_id, raw in list(items.items())[:100]:
            provider_id = str(raw_id or "").strip().lower()
            try:
                stored = _stored_provider(provider_id, raw if isinstance(raw, dict) else {})
            except ValueError as exc:
                result["errors"].append({"id": provider_id, "error": str(exc)})
                continue
            if provider_id in table:
                if mode == "skip":
                    result["skipped"].append(provider_id)
                    continue
                if mode == "replace":
                    table[provider_id] = stored
                    result["replaced"].append(provider_id)
                    continue
                provider_id = _copy_id(provider_id, table)
            table[provider_id] = stored
            result["added"].append(provider_id)
        if result["added"] or result["replaced"]:
            settings.set("models.custom_providers", table)
            keys_changed()
        return result

    @method("router.resolve")
    async def resolve(query: str) -> dict:
        return {"spec": await router.resolve_model(query)}

    # ------------------------------------------------------------------ settings
    @method("settings.get")
    async def settings_get(key: str = "") -> Any:
        return settings.get(key) if key else settings.snapshot()

    @method("settings.set")
    async def settings_set(key: str, value: Any = None) -> dict:
        settings.set(key, value)
        settings_changed(key, value)
        if str(key).startswith("models."):
            keys_changed()
        return {"ok": True}

    @method("settings.update")
    async def settings_update(values: dict) -> dict:
        settings.update(values)
        for key, value in values.items():
            settings_changed(key, value)
        if any(str(key).startswith("models.") for key in values):
            keys_changed()
        return {"ok": True}

    @method("settings.reset")
    async def settings_reset(key: str) -> dict:
        settings.reset(key)
        value = settings.get(key)
        settings_changed(key, value)
        return {"value": value}

    # ------------------------------------------------------------------ memory, skills, tools, MCP
    @method("memory.list")
    async def memory_list(limit: int = 100, offset: int = 0) -> dict:
        return {"items": app.memory.list(int(limit), int(offset)), "count": app.memory.count()}

    @method("memory.search")
    async def memory_search(query: str, limit: int = 10) -> list:
        return app.memory.search(query, int(limit))

    @method("memory.save")
    async def memory_save(text: str, tags: str = "") -> dict:
        return app.memory.save(text, tags, source="user")

    @method("memory.update")
    async def memory_update(mid: int, text: str | None = None, tags: str | None = None) -> dict:
        return {"ok": app.memory.update(int(mid), text, tags)}

    @method("memory.delete")
    async def memory_delete(mid: int) -> dict:
        return {"ok": app.memory.delete(int(mid))}

    @method("skills.list")
    async def skills_list() -> list:
        return app.skills.list()

    @method("skills.load")
    async def skills_load(name: str) -> dict:
        return {"name": name, "body": app.skills.load(name)}

    @method("skills.save")
    async def skills_save(name: str, description: str, body: str, title: str = "") -> dict:
        return {"path": str(app.skills.save(name, description, body, title))}

    @method("skills.delete")
    async def skills_delete(name: str) -> dict:
        return {"ok": app.skills.delete(name)}

    @method("tools.list")
    async def tools_list() -> list:
        return [tool_info(t) for t in app.tools.tools.values()]

    @method("mcp.servers")
    async def mcp_servers() -> list:
        hidden = ("env", "headers")
        return [{"name": name, "running": app.mcp.running(name), **{k: v for k, v in cfg.items() if k not in hidden}}
                for name, cfg in app.mcp.configs().items()]

    @method("mcp.tools")
    async def mcp_tools(name: str | None = None) -> list:
        return [{"server": server, "name": t.get("name"), "description": t.get("description", "")}
                for server, t in await app.mcp.list_tools(name)]

    # ------------------------------------------------------------------ voice and dictation
    @method("voice.status")
    async def voice_status(probe: bool = True) -> dict:
        info = {"tts": app.tts.status(), "stt_engine": settings.get("voice.stt", "gigastt")}
        if probe:
            info["stt"] = await app.stt.probe()
        return info

    @method("voice.say")
    async def voice_say(text: str, interrupt: bool = True) -> dict:
        return {"ok": await app.tts.say(text, interrupt=bool(interrupt))}

    @method("voice.stop")
    async def voice_stop() -> dict:
        await app.tts.stop()
        return {"ok": True}

    @method("voice.voices")
    async def voice_voices() -> dict:
        from .tts.engines import SETTING_FOR, catalog

        items = await asyncio.to_thread(catalog, settings)
        current = dict((key, settings.get("voice." + key, "")) for key in SETTING_FOR.values())
        return dict(engine=settings.get("voice.tts_engine", "silero"), rate=settings.get("voice.rate", 1.0),
                    speak_replies=settings.get("voice.speak_replies", "always"), current=current, engines=items,
                    lexicon=settings.get("voice.lexicon") or {})

    @method("voice.preview")
    async def voice_preview(text: str = "") -> dict:
        from .tts.normalize import normalize

        return dict(text=normalize(text, 10_000, full=True, lexicon=settings.get("voice.lexicon") or None))

    @method("voice.apply")
    async def voice_apply(engine: str = "", voice: str = "", rate: float | None = None, sample: bool = True,
                          text: str = "") -> dict:
        try:
            return await app.tts.apply(engine, voice, rate, bool(sample), text)
        except ValueError as exc:
            return dict(ok=False, error=str(exc))

    @method("voice.install")
    async def voice_install(engine: str) -> dict:
        return await app.tts.install(engine)

    @method("voice.stt_start")
    async def stt_start() -> dict:
        status = await app.stt.ensure()
        bus.emit("voice.stt", status)
        return status

    # ------------------------------------------------------------------ themes (кастомные, THEMES.md §3)
    # Пользовательские темы: data/themes/<slug>.json. Сохранение проходит контраст-гейт:
    # пары текст/поверхность ниже 4.5:1 не сохраняются — тема не может стать нечитаемой.
    @method("themes.list")
    async def themes_list() -> list:
        out = []
        d = config.DATA / "themes"
        for f in sorted(d.glob("*.json")) if d.is_dir() else []:
            try:
                item = json.loads(f.read_text(encoding="utf-8"))
                out.append({"slug": f.stem, "name": item.get("name", f.stem),
                            "base": item.get("base", "dark"), "vars": item.get("vars", {})})
            except (OSError, ValueError):
                continue
        return out

    @method("themes.save")
    async def themes_save(name: str, base: str = "dark", vars: dict | None = None) -> dict:
        import re as _re

        slug = _re.sub(r"[^\w\-]+", "-", (name or "").strip().lower(), flags=_re.UNICODE).strip("-_")[:40] or "theme"
        clean = {}
        for k, v in (vars or {}).items():
            k = str(k)
            if k.startswith("--") and isinstance(v, str) and v.strip():
                clean[k] = v.strip()
        base = base if base in ("dark", "light") else "dark"

        def lum(hexc: str):
            h = hexc.strip().lstrip("#")
            if len(h) == 3:
                h = "".join(ch * 2 for ch in h)
            if len(h) != 6 or not all(ch in "0123456789abcdefABCDEF" for ch in h):
                return None
            def lin(c: str):
                x = int(c, 16) / 255
                return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
            r, g, b = (lin(h[i:i + 2]) for i in (0, 2, 4))
            return 0.2126 * r + 0.7152 * g + 0.0722 * b

        def contrast(a: str, b: str):
            la, lb = lum(a), lum(b)
            if la is None or lb is None:
                return None
            hi, lo = max(la, lb), min(la, lb)
            return (hi + 0.05) / (lo + 0.05)

        pairs = [("text-1", "surface-0"), ("text-1", "surface-1"), ("text-1", "surface-2"), ("text-1", "surface-3"),
                 ("text-2", "surface-0"), ("text-2", "surface-1"), ("text-2", "surface-2"), ("text-2", "surface-3")]
        failed = []
        for ta, sa in pairs:
            t, srf = clean.get("--" + ta), clean.get("--" + sa)
            if not t or not srf:
                continue
            cr = contrast(t, srf)
            if cr is not None and cr < 4.5:
                failed.append(f"--{ta} на --{sa}: {cr:.2f}")
        acc_t, acc = clean.get("--accent-contrast"), clean.get("--accent")
        if acc_t and acc:
            cr = contrast(acc_t, acc)
            if cr is not None and cr < 3:
                failed.append(f"--accent-contrast на --accent: {cr:.2f}")
        if failed:
            raise ValueError("Контраст ниже 4.5:1 — тема не сохранена. Провалены пары: " + "; ".join(failed))

        d = config.DATA / "themes"
        d.mkdir(parents=True, exist_ok=True)
        (d / (slug + ".json")).write_text(
            json.dumps({"name": name.strip() or slug, "base": base, "vars": clean}, ensure_ascii=False), encoding="utf-8")
        return {"slug": slug, "saved": True}

    @method("themes.delete")
    async def themes_delete(name: str) -> dict:
        import re as _re

        slug = _re.sub(r"[^\w\-]+", "-", (name or "").strip().lower(), flags=_re.UNICODE).strip("-_")[:40]
        f = config.DATA / "themes" / (slug + ".json")
        if f.is_file():
            f.unlink()
            return {"deleted": True}
        return {"deleted": False}

    @method("voice.stt_probe")
    async def stt_probe(full: bool = True) -> dict:
        return await app.stt.probe(full=bool(full))

    @method("voice.transcribe")
    async def transcribe(sample_rate: int = 16000, language: str = "ru", audio_b64: str = "",
                         _binary: bytes | None = None) -> dict:
        audio = _binary if _binary is not None else base64.b64decode(audio_b64 or "")
        return {"text": await stt.transcribe(router, audio, int(sample_rate), language, STT_PROMPT)}

    @method("dictation.type")
    async def dictation_type(text: str, enter: bool = False) -> dict:
        text = (text or "").strip()
        if not text:
            return {"ok": False, "reason": "пустой текст"}
        if not config.IS_WINDOWS:
            return {"ok": False, "reason": "ввод текста в окна есть только в Windows"}
        from . import win

        if settings.get("dictation.type_into_window", True):
            await asyncio.to_thread(win.type_text, text + " ")
            if enter:
                await asyncio.to_thread(win.hotkey, "enter")
            return {"ok": True, "typed": len(text)}
        await asyncio.to_thread(win.set_clipboard, text)
        return {"ok": True, "copied": True}

    # ------------------------------------------------------------------ island
    @method("island.timers")
    async def timers() -> list:
        return [plain(t) for t in island.TIMERS.values()]

    @method("island.timer")
    async def timer(seconds: float = 0, duration: str = "", label: str = "") -> dict:
        secs = float(seconds or 0) or float(island.parse_duration(duration) or 0)
        if secs <= 0:
            raise ValueError("не понял длительность таймера")
        return plain(island.start_timer(secs, label or "Таймер", app))

    @method("island.cancel_timer")
    async def cancel_timer(timer_id: str) -> dict:
        return {"ok": island.cancel_timer(timer_id)}

    @method("island.action")
    async def island_action(card_id: str = "", action: str = "", data: Any = None) -> dict:
        bus.emit("island.action", {"card_id": card_id, "action": action, "data": data})
        return {"ok": True}

    # ------------------------------------------------------------------ demo and features
    if app.demo:
        @method("demo.play")
        async def demo_play(scene: str = "all") -> dict:
            from .demo import play

            app.background(play(app, scene), "demo")
            return {"ok": True}

    for feature in app.features:
        extra = getattr(feature, "methods", None)
        if callable(extra):
            methods.update(extra())
    return methods
