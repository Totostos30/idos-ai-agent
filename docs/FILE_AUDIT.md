# Аудит файлов проекта IDOS

Полный разбор **205 отслеживаемых git-файлов** (плюс локальные каталоги, которые в git не входят).
Дата: 2026-12-03, ветка `main`, версия 2.5.6. Отчёт составлен до очистки: затем файлы раздела 4
удалены, `src-tauri/gen/` добавлен в `.gitignore`, а агентские каталоги вычищены — в git осталось **203 файла**
(добавлена инструкция `docs/PROVIDERS_CHECK.md`, удалены OBS и курс валют).

## Как считали

- инвентарь: `git ls-files`; для каждого файла — размер, строки, дата последнего коммита;
- связи: импорты в Python/JS, списки `MODULES` (инструменты), `FEATURES` (фичи островка),
  ссылки на файлы в документации, батниках и коде;
- тесты: полный Python-прогон (459 OK) и `node --test tests/frontend/*.test.js` (45 OK);
- для «мёртвых» файлов вручную проверено, что нет ни одной ссылки в репозитории.

Внутри каждой группы файлы идут по алфавиту; группы — по важности для текущей версии.

## Главное

| Категория | Файлов |
|---|---:|
| 1. Критично — работает в текущей версии | 109 |
| 2. Важно — тесты, инфраструктура, документация, лаунчеры | 78 |
| 3. Опционально — локальные инструменты и исторические материалы | 14 |
| 4. Не используются текущей версией (кандидаты на удаление/архив) | 9 |

**Не имеют смысла для текущей версии:** `IDOS.ico`,
`design/island-concepts.html`, `scenario-bats/yandex-default.bat`, `docs/redesign/AUDIT.md`,
`docs/redesign/REVIEW.md`, а также `src-tauri/gen/schemas/*` (генерируется Tauri и зря лежит в git).
Это ~9 файлов, ни на что не влияющих; ничего из этого не удалено.

## 1. Критично — работает в текущей версии

| Файл | Строк | Назначение / вердикт |
|---|---:|---|
| `Start-IDOS.bat` | 7 | лаунчер: PowerShell → scripts/Start-IDOS.ps1 (Tauri + ядро) |
| `core/__init__.py` | 2 | IDOS core: agent, model router, voice, island features and Windows automation. |
| `core/__main__.py` | 78 | Entry point: `python -m core` (started by the Tauri shell, or manually for debugging). |
| `core/agent.py` | 789 | The agent loop: think -> call tools -> check -> answer (text + voice). |
| `core/agent_text.py` | 178 | Чистые функции агента: распознавание команд, очистка ответа и подготовка текста для голо |
| `core/anthropic.py` | 358 | Anthropic Messages API: перевод запросов агента (system, картинки, tool_use/tool_result), SSE и разбор ответов. |
| `core/api.py` | 727 | Methods the island UI calls over the core WebSocket ({id, method, params} → {id, result  |
| `core/app.py` | 220 | Wires the IDOS core together and runs it. |
| `core/bus.py` | 109 | In-process event bus. Core modules emit events; the WebSocket server forwards them to th |
| `core/config.py` | 683 | Paths, settings and runtime info for the IDOS core. |
| `core/db.py` | 143 | SQLite storage (WAL) for chats, memory, clipboard history, notes, reminders and the acti |
| `core/demo.py` | 79 | Демо-сцены для проверки интерфейса без Windows и ключей: музыка, текст песни, агент, кар |
| `core/features/__init__.py` | 70 | Island features in the core: clipboard history, notes and reminders, media with lyrics,  |
| `core/features/alarm.py` | 2360 | Будильники с пробуждением компьютера: хранение (data/alarms.json), задачи |
| `core/features/calendar.py` | 149 | Google Calendar on the island: reads the calendar's secret iCal (ICS) URL — no OAuth nee |
| `core/features/capture.py` | 365 | Capture: screenshots (screen, area, active window), OCR of an area, QR codes, colour pic |
| `core/features/clipboard.py` | 192 | Clipboard history: watches the Windows clipboard, skips password managers and excluded a |
| `core/features/commandbar.py` | 311 | Command bar (Alt+Space): one line that launches apps, counts, converts, starts timers, o |
| `core/features/downloads.py` | 177 | Downloads: watches the Downloads folder and shows a card on the island when a file has f |
| `core/features/hooks.py` | 171 | Hooks for coding agents (Claude Code, Codex CLI): they report "waiting for permission" a |
| `core/features/media.py` | 613 | Now playing for the island: Windows media sessions (GSMTC) with cover art, accent colour |
| `core/features/mixer.py` | 145 | Per-app volume mixer for the island panel (in the spirit of EarTrumpet): pycaw audio ses |
| `core/features/notes.py` | 343 | Notes and reminders: quick notes in the island, reminders from Russian time phrases, rep |
| `core/features/recorder.py` | 181 | Screen recorder: ffmpeg with gdigrab (whole desktop, a monitor, an area or a window), op |
| `core/features/status.py` | 373 | Status for the island: battery (warnings, charging animation), network (online, Wi-Fi na |
| `core/features/sysmon.py` | 84 | System monitor for the island: CPU / RAM / disk percentages, once every couple of second |
| `core/features/weather.py` | 458 | Weather for the island with services that work in Russia: Open-Meteo (default, no key),  |
| `core/hook.py` | 46 | Entry point for coding-agent hooks: `python -m core.hook <source> <event> [--home DIR]`. |
| `core/keystore.py` | 341 | API keys: data/keys.json (managed from the UI, encrypted at rest with Windows DPAPI) plu |
| `core/llm.py` | 361 | HTTP plumbing for OpenAI-compatible APIs: urllib requests, SSE streaming and completion  |
| `core/mcp.py` | 402 | Minimal MCP client: stdio servers (newline-delimited JSON-RPC 2.0) and Streamable HTTP s |
| `core/memory.py` | 117 | Long-term memory about the user (SQLite FTS5 with a Python fallback). |
| `core/prompts.py` | 103 | System prompt and per-turn context. |
| `core/providers.py` | 444 | Валидация своих провайдеров, модели, reasoning и разбор лимитов (встроенного каталога нет). |
| `core/router.py` | 1219 | Model router: many keys per provider, live rate-limit tracking, proactive key switching  |
| `core/scenario_driver.py` | 629 | Драйвер сценариев: UIA-элементы, окна, пипетка, подсветка и выполнение действий. |
| `core/scenarios.py` | 1037 | Сценарии: блок-схемы действий, которые Эйдос выполняет сам; обычные шаги не требуют язык |
| `core/selftest.py` | 167 | Self-test: `python -m core --selftest` prints a report (exit code 1 on errors); the UI c |
| `core/server.py` | 347 | HTTP + WebSocket server connecting the UI (and local hooks) to the core. |
| `core/skills.py` | 137 | Skills: markdown playbooks the agent loads on demand. |
| `core/stt.py` | 218 | Speech recognition in the core. |
| `core/tools/__init__.py` | 399 | Tool registry: schemas for the model, dispatch, confirmation policy and pill labels. |
| `core/tools/alarm.py` | 157 | Будильники и сон для агента: установка по голосу («установи будильник на 7 утра»), |
| `core/tools/alice.py` | 487 | Алиса (Яндекс) — единственный источник ответов из интернета. |
| `core/tools/apps.py` | 305 | Apps: find and launch anything from the Start menu (classic shortcuts and Store apps) by |
| `core/tools/browser.py` | 537 | Agent browser on Playwright: open pages or searches, a numbered snapshot of clickable el |
| `core/tools/computer.py` | 221 | Mouse, keyboard and screen of the whole Windows desktop: screenshots described by the vi |
| `core/tools/document.py` | 726 | Documents: read and edit DOCX/XLSX/PPTX/ODF, PDF merge/metadata/conversion; backups before writes. |
| `core/tools/files.py` | 420 | Files and folders, with automatic backups before anything destructive. |
| `core/tools/graph.py` | 140 | Graphify-граф рабочей папки агента: update/query/node/path/affected через CLI. |
| `core/tools/island.py` | 215 | Island cards and timers: the agent shows information and countdowns on the Dynamic Islan |
| `core/tools/mcp_tool.py` | 78 | Bridge to external MCP servers configured in settings (mcp.servers). |
| `core/tools/memory_tool.py` | 49 | Long-term memory tool (facts about the user, preferences, agreements). |
| `core/tools/model.py` | 74 | Model management by voice or text: current model, list, switch, remaining limits. |
| `core/tools/pages.py` | 112 | Чтение HTML-страниц для инструмента browser: текст без скриптов, меню и подвалов. |
| `core/tools/scenario.py` | 77 | Инструмент scenario: готовые сценарии пользователя (блок-схемы). Один вызов вместо многи |
| `core/tools/shell.py` | 144 | PowerShell / cmd / Python with timeouts and kill-switch support. |
| `core/tools/skill.py` | 38 | Skills: step-by-step instructions the agent loads on demand and can write itself. |
| `core/tools/system.py` | 439 | System: sound and media keys, brightness, power, clipboard, computer state, processes, W |
| `core/tools/voice_tool.py` | 139 | Голос Эйдоса: какие есть голоса, смена голоса и скорости речи по просьбе пользователя. |
| `core/tools/windows.py` | 183 | Windows of any app: list, focus, minimize/maximize/restore, close, move or snap to part  |
| `core/tts/__init__.py` | 260 | Speech output with Silero, caches phrases, plays them sentence by sentence |
| `core/tts/engines.py` | 225 | TTS: only Silero (local neural Russian). Speech speed is applied with a pitch-preserving |
| `core/tts/lexicon.py` | 488 | Словарь речи для Silero: единицы с согласованием по числу («760 мм рт. ст.» → «семьсот ш |
| `core/tts/normalize.py` | 395 | Text → speakable Russian for TTS: drops markdown, links, code and emoji; reads numbers,  |
| `core/tts/player.py` | 114 | Audio for TTS: a WAV/MP3 container, a loudness envelope for the island and a stoppable W |
| `core/util.py` | 212 | Small shared helpers: logging, text clipping, hidden subprocesses, single-thread workers |
| `core/vision.py` | 119 | Ask the vision model about an image (screenshots, photos, image files). |
| `core/win/__init__.py` | 598 | Thin ctypes layer over the Win32 API: input, windows, folders, clipboard, layout, power. |
| `core/win/ocr.py` | 149 | Text recognition on screenshots: Windows.Media.Ocr (built into Windows 10/11, offline) t |
| `core/win/uia.py` | 337 | UI Automation for any Windows app: a numbered snapshot of the interactive elements of a  |
| `core/wsproto.py` | 206 | Minimal RFC 6455 WebSocket implementation on top of asyncio streams. |
| `index.html` | 29 | HTML-каркас Vite для трёх окон: island / main / select |
| `package-lock.json` | 1404 | lock-файл npm-зависимостей |
| `package.json` | 17 | npm-манифест и скрипты dev / build / tauri |
| `requirements.txt` | 34 | Python-зависимости ядра |
| `src-tauri/Cargo.lock` | 4937 | lock-файл Rust-зависимостей |
| `src-tauri/Cargo.toml` | 24 | манифест Rust-зависимостей оболочки |
| `src-tauri/build.rs` | 2 | fn main() { tauri_build::build() } |
| `src-tauri/capabilities/idos.json` | 17 | capabilities Tauri 2 (разрешения оболочки) |
| `src-tauri/icons/icon.ico` | 0 | иконка приложения для бандла |
| `src-tauri/icons/tray.ico` | 0 | иконка системного трея (вшита в main.rs) |
| `src-tauri/icons/idoshortcut.ico` | 0 | иконка ярлыка IDOS.lnk на рабочем столе (путь задан в самом ярлыке) |
| `src-tauri/src/main.rs` | 899 | Эйдос (IDOS) — оболочка Tauri 2. |
| `src-tauri/tauri.conf.json` | 29 | конфиг Tauri: окна, devUrl, CSP, бандл |
| `src/app.css` | 748 | Главное окно: тот же визуальный язык, что и у острова: чёрный фон, скругления, мягкие пр |
| `src/app.js` | 1863 | Главное окно Эйдоса: диалоги, память, ключи и модели, инструменты/скиллы/MCP, настройки. |
| `src/fluid.js` | 312 | Жидкий край острова в духе Island: капсула «из феррожидкости». |
| `src/icons.js` | 90 | Monoline SVG-иконки (гайдбук §3): сетка 24, stroke 1.7, currentColor, без эмодзи. |
| `src/island-actions.js` | 37 | Small state transitions shared by the island and regression tests. |
| `src/island-design.js` | 37 | Only presentation settings travel with a shared design. |
| `src/island-editor.js` | 365 | визуальный редактор островка (сетка, перетаскивание блоков) |
| `src/island-layout.js` | 118 | Общая сетка редактора и настоящего островка. Координаты — целые ячейки, зазор всегда 8px |
| `src/island-motion.js` | 7 | Timer events use epoch milliseconds; persisted snapshots use epoch seconds. |
| `src/island-panel.js` | 31 | размеры и ресайз раскрытой панели островка |
| `src/island.css` | 724 | Остров Эйдоса: чёрная «жидкая» капсула в стиле Dynamic Island с пружинными переходами. |
| `src/island.js` | 2080 | Остров Эйдоса: «живая» капсула сверху экрана, которая перетекает между состояниями: |
| `src/main.js` | 16 | Точка входа: один фронтенд на три окна — остров (island), главное окно (main / app) и вы |
| `src/nous.js` | 247 | Знак Νοῦς (гайдбук §12): морфинг-движок состояний агента. |
| `src/parts.js` | 118 | Каталог настраиваемых частей островка. Общий для островка (режим «✎ Настроить») и окна н |
| `src/rpc.js` | 176 | WebSocket-клиент ядра Эйдоса: запросы {id, method, params}, ответы {id, result|error}, с |
| `src/scenarios.js` | 919 | Конструктор сценариев: блок-схема действий и таблицы входных/runtime-переменных. |
| `src/select.css` | 6 | body.view-select { margin: 0; height: 100vh; overflow: hidden; background: transparent;  |
| `src/select.js` | 74 | Выбор области экрана для скриншота, OCR, QR и записи. Окно растянуто на весь монитор. |
| `src/shell.js` | 110 | Мост к оболочке Tauri. В обычном браузере (демо-режим) команды оболочки заменены заглушк |
| `src/theme.js` | 104 | Тема Эйдоса (THEMES.md §4): единственная точка применения. |
| `src/tokens.css` | 83 | Токены Эйдоса (гайдбук §2): примитивы → семантика. |
| `src/voice.js` | 103 | Микрофон: запись PCM16, автоостановка по тишине, распознавание через ядро (GigaSTT → Gro |
| `vite.config.js` | 21 | конфиг сборки Vite (игнор тестов и служебных каталогов) |

## 2. Важно — тесты, инфраструктура, документация, лаунчеры

| Файл | Строк | Назначение / вердикт |
|---|---:|---|
| `.github/workflows/ci.yml` | 104 | CI: Python-тесты, cargo check, сборка графа кода |
| `.gitignore` | 55 | правила игнорирования локальных данных |
| `ARCHITECTURE.md` | 97 | Архитектура IDOS |
| `CONTRIBUTING.md` | 36 | Участие в разработке IDOS |
| `INSTALL.md` | 194 | Установка и настройка Эйдоса (IDOS) 2.5.6 |
| `LICENSE` | 22 | MIT License |
| `README.md` | 100 | Эйдос (IDOS) 2.5.6 |
| `SECURITY.md` | 85 | Безопасность и приватность IDOS |
| `Selftest-IDOS.bat` | 6 | запускает самопроверку ядра |
| `WAKE_ALARM_REPORT.md` | 120 | Будильник с пробуждением ноутбука (IDOS) |
| `docs/AGENT_WORKSPACE.md` | 50 | Рабочая папка агента: структура, graphify-граф и инструмент document. |
| `docs/ALICE_SEARCH.md` | 136 | Поиск в интернете: только Алиса |
| `docs/CUSTOM_PROVIDERS.md` | 288 | Свои провайдеры моделей: OpenAI- и Anthropic-совместимые конечные точки, модели, параметры. |
| `docs/PROVIDERS_CHECK.md` | 207 | Инструкция по ручной проверке провайдеров: сценарии, визуальный/UX-чеклист, ограничения. |
| `docs/ISLAND_APPEARANCE.md` | 283 | Появление островка: код, тайминги, замеры, дефекты |
| `docs/LONG_TERM_PLANS.md` | 165 | IDOS — долгосрочные планы и улучшения |
| `scripts/Build-Release.ps1` | 76 | сборка переносимого релиза: тесты → Vite → exe → zip |
| `scripts/Setup.ps1` | 38 | установка окружения: venv, pip, npm, Playwright, ffmpeg |
| `scripts/Start-IDOS.ps1` | 22 | запуск локального STT и оболочки Tauri |
| `scripts/Start-STT.ps1` | 10 | запуск локального GigaSTT на 127.0.0.1:9876 |
| `scripts/Update-IDOS.ps1` | 59 | обновление из скачанного архива без ручной распаковки |
| `scripts/verify_alice_live.py` | 111 | Живая проверка Алисы — единственного поиска IDOS (без сети, кроме самой Алисы). |
| `skills/README.md` | 30 | Навыки IDOS |
| `skills/files-cleanup.md` | 29 | --- |
| `skills/web-research.md` | 49 | --- |
| `skills/windows-apps.md` | 26 | --- |
| `tests/__init__.py` | 6 | All test modules share one throw-away IDOS_HOME, set before core is imported. |
| `tests/fake_mcp_server.py` | 51 | Tiny stdio MCP server used by tests/test_mcp.py. |
| `tests/frontend/fluid.test.js` | 27 | JS-тест фронтенда (node --test) |
| `tests/frontend/island-actions.test.js` | 101 | JS-тест фронтенда (node --test) |
| `tests/frontend/island-design.test.js` | 15 | JS-тест фронтенда (node --test) |
| `tests/frontend/island-layout.test.js` | 82 | JS-тест фронтенда (node --test) |
| `tests/frontend/island-motion.test.js` | 11 | JS-тест фронтенда (node --test) |
| `tests/frontend/island-panel.test.js` | 196 | JS-тест фронтенда (node --test) |
| `tests/frontend/island-regressions.test.js` | 36 | JS-тест фронтенда (node --test) |
| `tests/frontend/weather-navigation.test.js` | 11 | JS-тест фронтенда (node --test) |
| `tests/test_agent.py` | 446 | Agent loop tests with a scripted fake router (no network). |
| `tests/test_agent_workspace.py` | 134 | Workspace paths/migration, document editing and graph tool tests. |
| `tests/test_alarm.py` | 653 | Полная переработка тестов будильника: базовая логика + регрессии на прошлые баги. |
| `tests/test_alarm_hibernate.py` | 62 | Гибернация из связки «будильник + гибернация» + отмена хода. |
| `tests/test_alice.py` | 488 | Инструмент alice: вход, селекторы, капча и постоянный чат на поддельной странице. |
| `tests/test_app.py` | 161 | The whole core over its real WebSocket: App(demo) + CoreServer + api methods, including  |
| `tests/test_asyncio_noise.py` | 44 | Шум сброшенных соединений: Proactor на Windows не должен засорять лог трассировками. |
| `tests/test_browser.py` | 215 | Browser tool: helper unit tests plus a full flow in headless Chromium against local page |
| `tests/test_color_pick.py` | 60 | — |
| `tests/test_desktop.py` | 390 | Desktop layer without Windows: a fake `uiautomation` module, patched core.win input/wind |
| `tests/test_fake_actions.py` | 70 | Модель не должна «изображать» вызов инструмента текстом «[Действия: …]». |
| `tests/test_features.py` | 212 | Island features in the core: clipboard history, notes and reminders, the island tool's r |
| `tests/test_features_extra.py` | 274 | Command bar, capture helpers, recorder command line, downloads watcher, coding-agent hoo |
| `tests/test_fixes_254.py` | 73 | Regression tests for the 2.5.4 fixes. |
| `tests/test_force_model.py` | 98 | — |
| `tests/test_island_extra.py` | 46 | — |
| `tests/test_island_info.py` | 171 | Island features: now playing — media sessions, covers and accent colour, lyrics, the age |
| `tests/test_island_parts.py` | 43 | — |
| `tests/test_island_status.py` | 126 | Island features: weather (MET Norway format via provider=met, rain warning, the «weather |
| `tests/test_keys_remove.py` | 55 | Удаление ключей: по id хранилища, по id роутера (provider:id) и ключей из .env. |
| `tests/test_keystore_encrypt.py` | 78 | Шифрование API-ключей на диске: DPAPI Windows, обратимость и отсутствие открытого текста |
| `tests/test_mcp.py` | 151 | MCP client: stdio fake server, Streamable HTTP fake server, the mcp tool. |
| `tests/test_media_target.py` | 77 | Media commands go to the player the user named, never to whatever Windows considers curr |
| `tests/test_pages.py` | 50 | Читалка HTML (core/tools/pages.py): заголовок, article/main, списки и описание. |
| `tests/test_custom_providers.py` | 517 | Свои провайдеры: валидация, Anthropic-адаптер, реестр и ключи (локальный фейк, без сети). |
| `tests/test_router.py` | 562 | Router tests against a local fake OpenAI-compatible server (no network needed). |
| `tests/test_scenario_ask.py` | 181 | Блоки «Спросить пользователя» и «Свернуть / закрыть программу», роутинг ответа через аге |
| `tests/test_scenario_json.py` | 67 | Извлечение JSON из ответа модели для переменных сценария: пояснения и ```-блоки не ломаю |
| `tests/test_scenario_ref.py` | 114 | Пипетка: одинаковые кнопки различаются по ref (RuntimeId, путь, №N из одинаковых). |
| `tests/test_scenarios.py` | 384 | Сценарии: хранилище, движок блок-схем, триггеры, быстрый путь агента без модели. |
| `tests/test_selftest.py` | 75 | Self-test report: environment, keys, voices, GigaSTT and tools — without network. |
| `tests/test_server_auth.py` | 159 | Authentication and hardening of the local HTTP/WebSocket server. |
| `tests/test_settings_validation.py` | 184 | Settings write validation and redaction. |
| `tests/test_silero_speed.py` | 70 | — |
| `tests/test_speech_lexicon.py` | 110 | Произношение Silero: единицы, сокращения, аббревиатуры, английские слова, порядковые, сл |
| `tests/test_stt.py` | 193 | Speech recognition: GigaSTT probe/start (fake server), foreign port detection and the Gr |
| `tests/test_system.py` | 300 | apps, system and island tools without Windows: launching, window waiting, sound, power,  |
| `tests/test_tool_missing.py` | 40 | — |
| `tests/test_tools.py` | 265 | Tool registry + platform-independent tools (files, shell, document, memory, skill, model |
| `tests/test_tts.py` | 177 | Speech output: text preparation, WAV helpers, engine chain, fallback, cache and interrup |
| `tests/test_version.py` | 61 | Единая версия: core/config.py — источник истины, остальные файлы должны совпадать. |
| `tests/test_voice_picker.py` | 64 | — |
| `tests/test_weather_ru.py` | 152 | Weather providers that work in Russia: Open-Meteo (default), wttr.in (fallback), Yandex  |

## 3. Опционально — локальные инструменты и исторические материалы

| Файл | Строк | Назначение / вердикт |
|---|---:|---|
| `Start-CommitTree.bat` | 18 | запускает локальный просмотрщик истории коммитов |
| `commit-tree/app.js` | 286 | клиент локального просмотрщика истории коммитов |
| `commit-tree/index.html` | 34 | страница локального просмотрщика истории |
| `commit-tree/serve.py` | 119 | сервер локального просмотрщика истории |
| `commit-tree/styles.css` | 45 | стили локального просмотрщика истории |
| `commit-tree/translations.json` | 144 | переводы тем коммитов для просмотрщика |
| `design/bg-preview.html` | 222 | превью фона, упоминается в комментариях CSS/JS |
| `docs/redesign/GUIDEBOOK.md` | 266 | гайдбук редизайна, ссылка из README (исторический контекст) |
| `docs/redesign/THEMES.md` | 136 | план тем и пользовательских тем (частично реализован) |
| `docs/redesign/logos.html` | 399 | демонстрационные концепты знака (исторический эталон) |
| `docs/redesign/nous.html` | 865 | демонстрационный эталон знака Νοῦς (исторический) |
| `scripts/Update-CommitTree.ps1` | 57 | пересобирает данные для commit-tree |
| `scripts/alarm_infinite_probe.py` | 505 | ручная аудио-диагностика бесконечной мелодии |
| `tools/mock_core.py` | 466 | мок-ядро для превью интерфейса без Windows и ключей |

## 4. Удалены после отчёта (не использовались текущей версией)

Все пункты проверены: ссылок нет либо файл генерируется заново.

| Файл | Строк | Назначение / вердикт |
|---|---:|---|
| `IDOS.ico` | 0 | никак не используется: Tauri берёт icons/icon.ico и tray.ico, ссылок в репозитории нет |
| `design/island-concepts.html` | 239 | старый концепт-макет островка; ссылок из кода и документации нет |
| `docs/redesign/AUDIT.md` | 150 | исторический аудит редизайна; заменён GUIDEBOOK и текущим кодом, ссылок нет |
| `docs/redesign/REVIEW.md` | 107 | историческое дизайн-ревью; ссылок нет, выводы уже учтены |
| `scenario-bats/yandex-default.bat` | 3 | разовый запуск Яндекс.Браузера с профилем; ссылок нет |
| `src-tauri/gen/schemas/acl-manifests.json` | 1 | генерируется Tauri; в git лежит устаревший снимок |
| `src-tauri/gen/schemas/capabilities.json` | 1 | генерируется Tauri; снимок не нужен в git |
| `src-tauri/gen/schemas/desktop-schema.json` | 2382 | генерируется Tauri; 2382 строки снимка схемы |
| `src-tauri/gen/schemas/windows-schema.json` | 2382 | генерируется Tauri; 2382 строки снимка схемы |

## Локальные и генерируемые каталоги (не в git)

_Таблица показывает состояние до очистки. Агентские каталоги `.work`, `.zcode`, `acl-recovery`,
`data-gym-cache`, `graphify-out` и содержимое `Temp` удалены; `data`, `backups`, `logs`, `dist`
и зависимости оставлены._

| Каталог | Размер | Что это |
|---|---:|---|
| `.git` | 88 МБ | история репозитория; нужна |
| `.venv` | 1,19 ГБ | Python-окружение; пересоздаётся `scripts/Setup.ps1` |
| `node_modules` | 39 МБ | npm-зависимости; пересоздаются `npm install` |
| `src-tauri/target` (внутри 5,35 ГБ) | — | кэш сборки Rust; в `.gitignore` |
| `data` | 202 МБ | рабочие данные пользователя (чаты, ключи, будильники, звуки) |
| `models` | 664 МБ | локальная модель Silero; скачивается заново |
| `tools/gigastt` (внутри 359 МБ) | — | локальный STT-сервер; опционален |
| `graphify-out` | 15 МБ | граф кода Graphify; генерируется |
| `Temp` | 25 МБ | временные файлы и отчёты прогонов; можно чистить |
| `backups` | 19 МБ | бэкапы файлов перед опасными действиями |
| `.work`, `.zcode` | 80 МБ / ~0 | служебные каталоги агентских сессий |
| `data-gym-cache` | 1,6 МБ | кэш gym-прогонов; в `.gitignore` |
| `logs` | 0,6 МБ | логи ядра и TTS |
| `dist` | 0,3 МБ | собранный фронтенд; пересоздаётся `npm run build` |
| `.firecrawl` | 0,5 МБ | кэш Firecrawl CLI ИИ-агента (см. README внутри) |
| `acl-recovery` | 0,1 МБ | разовый отчёт о починке ACL Windows |

## Рекомендации (без удаления)

1. **Иконки:** удалить из индекса `IDOS.ico` — ссылок нет; рабочие иконки — `icons/icon.ico` (бандл),
   `icons/tray.ico` (трей) и `icons/idoshortcut.ico` (ярлык на рабочем столе).
2. **`src-tauri/gen/`:** добавить в `.gitignore` и убрать из индекса — Tauri генерирует схемы при сборке.
3. **Исторические документы:** `docs/redesign/AUDIT.md` и `REVIEW.md` перенести в `docs/redesign/archive/`
   или оставить как историю; актуальная точка входа — `GUIDEBOOK.md` (на неё ссылается README).
4. **`design/island-concepts.html`:** либо перенести в `docs/redesign/` как исторический макет, либо удалить.
5. **`scenario-bats/yandex-default.bat`:** удалить — это разовый запуск браузера, не часть сценариев.
6. **Dev-инструменты** (`commit-tree/`, `tools/mock_core.py`, `scripts/alarm_infinite_probe.py`) полезны,
   но не нужны в релизе; можно вынести в `tools/dev/` и упомянуть в CONTRIBUTING.

_Отчёт сгенерирован автоматически по инвентарю файлов; никакие файлы не изменялись._
