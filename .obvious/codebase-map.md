# Codebase Map

| Path | What it is |
|---|---|
| `core/` | Python agent core: `app.py` (App/entry, demo mode), `server.py` (HTTP+WS on 9877), `api.py` (RPC method registry via `@method`), `agent.py` (task loop), `llm.py`/`providers.py` (bring-your-own LLM providers), `db.py` (SQLite WAL: chats, memory, notes, reminders), `config.py` (paths, version), `memory.py`, `mcp.py` (MCP clients) |
| `core/tools/` | Tool implementations: `shell.py`, `files.py`, `browser.py` (Playwright), `alice.py`, `apps.py` (Windows apps), `document.py`/`sheet.py`, `memory_tool.py`, `alarm.py`, `island.py`, `mcp_tool.py` |
| `core/win/` | Windows-only: UI Automation, windows, OCR, screen, SMTC media |
| `core/tts/` | Local Silero TTS engine |
| `core/features/` | Optional island feature modules (alarm, weather, media, system) |
| `src/` | Vite frontend (one bundle, three views): `main.js` (entry), `shell.js` (Tauri bridge + demo `?port=&token=` bootstrap), `app.js` (main window/chat/settings), `island.js` (+ `island-*.js` blocks), `select.js` (area selection), `rpc.js` (WS client), `theme.js` |
| `src-tauri/` | Rust/Tauri 2 shell — windows, tray, hotkeys; Windows-only build |
| `tests/` | Python unittest suite (`tests/*.py`) + frontend `node --test` (`tests/frontend/`) |
| `office-addin/` | Office JS add-in (Word/Excel/PowerPoint manifests + taskpane) |
| `scripts/` | PowerShell setup/build/start scripts (`Setup.ps1`, `Start-IDOS.ps1`, `Build-Release.ps1`) |
| `commit-tree/` | Static commit-tree viewer (git log → JSON → HTML) |
| `skills/` | Markdown playbooks for the agent (windows-apps, web-research, files-cleanup) |
| `docs/` | Feature docs and redesign guidebook (Russian) |
| `.github/workflows/` | CI: Python tests (Windows), Vite build, cargo check |
