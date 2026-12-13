# IDOS (Эйдос) — Totostos30/idos-ai-agent

Desktop voice AI agent for Windows 10/11. Python 3.11 core (WebSocket server on 127.0.0.1:9877, SQLite/JSON storage), JavaScript/Vite frontend (island, chat, settings), Rust/Tauri 2 desktop shell (Windows-only). Docs are in Russian.

## Stack

| Layer | Tech | Notes |
|---|---|---|
| Core | Python 3.11, stdlib asyncio server | `core/` — agent, tools, providers, HTTP/WS server |
| Frontend | Vite 6, vanilla JS | `src/` — one build, three views (island / main / select) |
| Shell | Rust + Tauri 2 | `src-tauri/` — **Windows only**, not runnable in this Linux sandbox |
| Storage | SQLite (WAL) + JSON files | `data/` (gitignored), created at runtime |
| Office | JS add-in | `office-addin/` — Word/Excel/PowerPoint taskpane |

## Commands

```bash
# Python venv (sandbox uses Python 3.13; repo targets 3.11 — tests pass with minor Linux-only deltas)
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt --extra-index-url https://download.pytorch.org/whl/cpu

# Node deps (repo has both package-lock.json and bun.lock; npm ci works in sandbox)
npm ci

# Python unit tests (~400 tests, CI runs on Windows)
PYTHONUTF8=1 PYTHONIOENCODING=utf-8 .venv/bin/python -m unittest discover -s tests

# Frontend JS tests + build
node --test tests/frontend/
npm run build            # vite build → dist/

# Rust check (Windows/MSVC only — fails on Linux)
cd src-tauri && cargo check --locked

# Core selftest
.venv/bin/python -m core --selftest

# Run core headless (demo mode, no Windows API) — key for sandbox dev
.venv/bin/python -m core --demo          # HTTP+WS on 127.0.0.1:9877

# Frontend dev server
npm run dev                              # http://127.0.0.1:5173
```

## Running headless in a sandbox (verified)

The Tauri shell is Windows-only. In a Linux sandbox, run core + browser UI separately:

1. `.venv/bin/python -m core --demo` → serves `/health` (no auth) and `/ws` (token auth) on `127.0.0.1:9877`.
2. Core writes runtime info to `data/runtime/core.json`: `{port, token, pid, started, version}`. Read the token from there.
3. UI connects with `http://127.0.0.1:5173/?view=main&port=9877&token=<token>` (`view` = `main` | `island` | `select`; see `src/shell.js`). Without Tauri, port/token come from the URL query string.
4. WebSocket RPC: JSON `{"id": N, "method": "...", "params": {...}}` over `/ws?token=<token>`; method registry in `core/api.py` (`@method(...)`), e.g. `memory.save`, `memory.search`, `memory.list`.

## External services

None required. No Docker/Compose in the repo. Storage is local SQLite + JSON. Optional, off by default: LLM providers (bring-your-own key via UI, stored in `data/keys.json`), GigaSTT STT (`tools/gigastt/bin/gigastt.exe`), Silero TTS (downloads model), Playwright browser (install with `.venv/bin/playwright install chromium`). No `.env` file needed; `IDOS_PORT` env var optionally overrides the port.

## Codebase map

See [codebase-map.md](codebase-map.md).

## Local verification (sandbox-verified 2026-12-13)

- `python -m unittest discover -s tests`: 406 tests, 403 pass, 1 fail + 2 errors — all three are Windows/Linux deltas (`test_asyncio_noise` OSError winerror semantics, `test_system` sys.getwindowsversion, `test_alarm` import), 8 skipped. Clean on Windows CI.
- `node --test tests/frontend/`: 45/45 pass.
- `npm run build`: succeeds (Vite 6).
- `python -m core --selftest`: all tools OK; 1 expected failure (no API key configured) + 1 warning.
- End-to-end: core in demo mode → `/health` returns `{"ok": true, "version": "2.5.6"}` → WS RPC `memory.save`/`memory.search`/`memory.delete` round-trip → Chromium UI (Playwright) at `?view=main` sends a chat message, persisted to `data/idos.db` (chats + messages tables). Screenshots: `/tmp/idos-main-typed.png`, `/tmp/idos-main-sent.png`, `/tmp/idos-island.png`. No console errors.
- Known limits: voice (STT/TTS), window/OCR tools, and Tauri shell are Windows-only; LLM chat replies need a provider key ("Не выбрана модель" fallback is normal without one).

## Snapshot

- Snapshot ID: `wvmlgijy1w16mea5rhw1:default` (sandbox `iu1ihn9hpivrrolzaonqz`)
- Captured: 2026-12-13T15:27:36Z, at commit `089a04bdc2fed22c64e610586ae184fb2f437b18`
- State: venv with deps installed, node_modules, Playwright Chromium cached, core demo + Vite dev server running.

## Gotchas

- `bun.lock` is untracked locally; repo's lockfile of record is `package-lock.json` (CI uses `npm ci`). TODO(confirm) whether Bun is preferred.
- Sandbox has Python 3.13; repo targets 3.11. Minor test deltas observed (see Local verification). TODO(confirm) strict 3.11 requirement for local work.
- Core must be started before the UI; UI without `?port=&token=` shows "Укажите ?port=&token= для демо".
- `data/` is gitignored — DB and `core.json` token are local-only and recreated each start.
