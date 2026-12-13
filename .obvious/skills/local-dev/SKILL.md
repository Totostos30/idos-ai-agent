---
name: local-dev
description: How to bring IDOS (idos-ai-agent) up for local development in a Linux sandbox
---

# Local Dev — IDOS

Recorded during onboarding, 2026-12-13, at commit `089a04b`. Verified end-to-end in the sandbox.

## Reality check

IDOS is a **Windows desktop app** (Tauri 2 shell). There is no Docker/Compose, no external DB. In a Linux sandbox you develop against two pieces:

1. **Python core** — runs headless with `--demo` (no Windows API needed).
2. **Vite frontend** — runs in any browser; talks to core over WebSocket.

The Rust shell (`src-tauri/`) cannot build/run here; `cargo check` is Windows CI only.

## Bring-up steps

```bash
# 1. Python deps (heavy: torch, opencv, playwright — ~1 min on warm cache)
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu

# 2. Node deps
npm ci        # if node_modules is root-owned: sudo chown -R user:user node_modules first

# 3. Start core (demo mode) — listens on 127.0.0.1:9877
.venv/bin/python -m core --demo &

# 4. Read runtime credentials written by core
cat data/runtime/core.json    # {"port": 9877, "token": "..."}

# 5. Start frontend
npm run dev &                 # http://127.0.0.1:5173

# 6. Open UI with port+token (browser demo mode)
#    http://127.0.0.1:5173/?view=main&port=9877&token=<token>
#    views: main (chat/settings), island, select
```

## Health & verification

- `curl http://127.0.0.1:9877/health` → `{"ok": true, "version": "2.5.6", ...}` (no auth).
- Everything else needs the token (`?token=` query or `x-idos-token` header).
- WS RPC: JSON `{"id": N, "method": "memory.save", "params": {"text": "..."}}`; registry in `core/api.py`.
- Chat flows persist to `data/idos.db` (tables `chats`, `messages`).
- Tests: `.venv/bin/python -m unittest discover -s tests` (see obvious.md for expected Windows/Linux deltas); `node --test tests/frontend/` (45 tests); `npm run build`.
- `.venv/bin/python -m core --selftest` — expect one failure about missing API keys without a configured provider.

## Gotchas

- No API keys are preconfigured — chat replies get the "Не выбрана модель" fallback. That is expected; add a provider via UI ("Ключи и модели") if you need real LLM responses.
- Token in `data/runtime/core.json` changes on each core restart; UI URL must be updated.
- Port 9877 in use → set `IDOS_PORT=<other>` and pass `?port=` accordingly.
- UI shows "Укажите ?port=&token= для демо" if query params are missing — it is a hint, not an error in the core.
- Python tests: 3 known failures on Linux (winerror semantics, `sys.getwindowsversion`, alarm ctypes) — pre-existing, not regressions.
