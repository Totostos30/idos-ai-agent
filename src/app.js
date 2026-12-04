// Главное окно Эйдоса: диалоги, память, ключи и модели, инструменты/скиллы/MCP, настройки.
import { core } from "./rpc.js";
import { invoke, listen, el, toast, win, inTauri, micIcon, setMicState } from "./shell.js";
import { Mic } from "./voice.js";
import { icon, iconNode } from "./icons.js";
import { createNous } from "./nous.js";
import { applyTheme, ACCENTS, BASE_VARS, normalizeTheme } from "./theme.js";
import { renderScenarios, scenarioEvent } from "./scenarios.js";
import { islandEditor } from "./island-editor.js";

// Названия вкладок — русские строки.
const TABS = [
  { id: "chat", name: "Диалог", icon: "chat", gr: "Λόγος", myth: "Логос у Гераклита — слово и разум" },
  { id: "memory", name: "Память", icon: "memory", gr: "Μνήμη", myth: "Мнемозина — титанида памяти" },
  { id: "models", name: "Ключи и модели", icon: "key", gr: "Δύναμις", myth: "Аристотель — сила и возможность" },
  { id: "tools", name: "Инструменты", icon: "tools", gr: "Ὄργανον", myth: "«Органон» Аристотеля" },
  { id: "scenarios", name: "Сценарии", icon: "scenario", gr: "Μίμησις", myth: "Мимесис — воспроизведение" },
  { id: "settings", name: "Настройки", icon: "settings", gr: "Θέμις", myth: "Фемида — богиня порядка" },
];
// Греческий eyebrow страницы (Γλῶтта, гайдбук §11): один на область, с расшифровкой в title.
const grEyebrow = (meta) => el("p", { class: "gr-eyebrow", title: (meta.myth) }, meta.gr + " · " + (meta.name).toLowerCase());

// Русские подписи всех ключей настроек (по конфигу ядра).
const SETTING_LABELS = {
  "scenarios.fast_path": "Быстрый запуск сценариев",
  "agent.autonomy": "Автономность", "agent.max_steps": "Максимум шагов", "agent.max_minutes": "Максимум минут, мин",
  "agent.tools_share": "Доля текста инструментов", "agent.auto_send_voice": "Отправлять голос автоматически",
  "agent.history_messages": "Сообщений в истории", "agent.tool_result_chars": "Символов в ответе инструмента",
  "agent.failsafe_corner": "Стоп в углу экрана", "agent.auto_memory_context": "Память в контексте",
  "agent.narrate_actions": "Озвучивать действия",
  "models.active": "Активная модель", "models.chain": "Цепочка резерва", "models.fast": "Быстрая модель",
  "models.force": "Закреплённая модель", "models.vision": "Модель зрения", "models.vision_only": "Только для зрения",
  "models.vision_chain": "Цепочка зрения", "models.stt": "Модель распознавания речи",
  "models.max_output_tokens": "Максимум токенов ответа", "models.max_input_tokens": "Максимум токенов ввода",
  "models.context_mode": "Режим контекста", "models.max_input_tokens_full": "Максимум токенов (полный)",
  "models.temperature": "Температура", "models.switch_before": "Переключаться заранее",
  "models.max_wait_seconds": "Максимум ожидания, с", "models.params": "Параметры моделей",
  "voice.tts_engine": "Движок озвучки", "voice.speak_replies": "Когда говорить", "voice.silero_model": "Модель Silero",
  "voice.silero_speaker": "Голос Silero", "voice.sample_rate": "Частота сэмплов", "voice.device": "Устройство (cpu/gpu)",
  "voice.rate": "Скорость речи", "voice.volume": "Громкость речи", "voice.stt": "Распознавание речи",
  "voice.stt_url": "Адрес STT-сервера", "voice.silence_ms": "Пауза конца речи, мс",
  "voice.lexicon": "Словарь произношения",
  "island.theme": "Тема островка", "island.scale": "Масштаб", "island.opacity_collapsed": "Прозрачность в покое",
  "island.opacity_open": "Прозрачность раскрытым", "island.character": "Характер жидкости",
  "island.auto_hide": "Скрываться в покое", "island.auto_hide_delay": "Задержка скрытия, с",
  "island.auto_hide_music": "Скрывать музыку (устарело)",
  "island.expand_delay_ms": "Задержка раскрытия, мс", "island.hide_for_apps": "Прятать над приложениями",
  "island.hide_in_fullscreen": "Прятать в полноэкранном", "island.through_mode": "Сквозной режим",
  "island.show_in_capture": "Показываться в скриншотах", "island.monitor": "Монитор", "island.offset_x": "Смещение по X",
  "island.music_pill": "Вид музыкальной капсулы", "island.lyrics": "Строка песни", "island.eq_edge": "Эквалайзер на краю",
  "alarm.melody": "Мелодия будильника", "alarm.volume": "Громкость будильника",
  "alarm.repeats": "Повторов мелодии",
  "timer.melody": "Мелодия таймера", "timer.volume": "Громкость таймера",
  "timer.repeats": "Повторов мелодии таймера",
  "island.no_activate": "Не перехватывать фокус", "island.open_on_hover": "Раскрывать при наведении",
  "island.hover_delay_ms": "Задержка наведения, мс", "island.edge_open": "Открывать у края",
  "island.show_battery": "Батарея в капсуле", "island.show_weather": "Погода в капсуле", "island.sounds": "Звуки островка",
  "hotkeys.toggle": "Показать/скрыть островок", "hotkeys.voice": "Голосовой вопрос", "hotkeys.command_bar": "Командная строка",
  "hotkeys.chat": "Открыть диалог", "hotkeys.dictation": "Диктовка", "hotkeys.clipboard": "Буфер обмена",
  "hotkeys.shot_area": "Скриншот области", "hotkeys.shot_screen": "Скриншот экрана", "hotkeys.ocr": "Текст (OCR)",
  "hotkeys.qr": "QR-код", "hotkeys.color": "Пипетка цвета", "hotkeys.record": "Запись экрана",
  "hotkeys.paste_plain": "Вставить без форматирования", "hotkeys.mic_mute": "Заглушить микрофон",
  "hotkeys.stop_agent": "Остановить агента", "hotkeys.through_mode": "Сквозной режим (клавиша)", "hotkeys.vpn": "VPN (клавиша)",
  "clipboard.enabled": "История буфера включена", "clipboard.max_items": "Максимум записей",
  "clipboard.skip_apps": "Не следить в приложениях", "clipboard.paste_on_click": "Вставлять по клику",
  "weather.enabled": "Погода включена", "weather.city": "Город", "weather.lat": "Широта", "weather.lon": "Долгота",
  "weather.rain_warning": "Предупреждать о дожде", "weather.provider": "Источник погоды", "weather.yandex_key": "Ключ Яндекса",
  "capture.folder": "Папка скриншотов", "capture.record_folder": "Папка записей", "capture.record_fps": "Кадров в секунду",
  "capture.record_quality": "Качество записи", "capture.record_format": "Формат записи",
  "capture.record_mic": "Записывать микрофон", "capture.imgbb_key": "Ключ imgbb",
  "notifications.mirror": "Зеркалить уведомления", "notifications.skip_apps": "Пропускать приложения",
  "integrations.claude_code": "Claude Code", "integrations.codex": "Codex",
  "integrations.vpn_ip_lookup": "Показывать IP VPN", "integrations.downloads": "Следить за загрузками",
  "integrations.calendar_url": "Адрес iCal (Google Календарь)", "integrations.downloads_folder": "Папка загрузок",
  "experimental.alice_profile": "Профиль браузера Алисы", "experimental.alice_headless": "Алиса без окна",
  "experimental.alice_login_timeout": "Ожидание входа в Алису, с",
  "experimental.alice_answer_timeout": "Ожидание ответа Алисы, с",
  "browser.channel": "Канал браузера", "browser.cdp_url": "Адрес CDP", "browser.headless": "Без окна",
  "browser.executable": "Путь к браузеру",
  "browser.user_data_dir": "Каталог профилей", "browser.profile_directory": "Каталог профиля",
  "alice.enabled": "Алиса включена", "alice.url": "Адрес Алисы", "alice.home_address": "Домашний адрес",
  "alice.input_selector": "Селектор поля ввода", "alice.answer_selector": "Селектор ответа",
  "dictation.type_into_window": "Печатать в окно",
  "audio.output_device": "Устройство вывода", "audio.input_device": "Устройство ввода",
  "mcp.servers": "MCP-серверы",
  "theme.preset": "Пресет темы", "theme.accent": "Акцент",
};

const A = { tab: "chat", chats: [], chat: null, messages: [], live: "", steps: [], state: "idle", label: "", online: false, cfg: {} };
let main, nav, statusEl;
// Знак Νοῦς для титлбара и hello-экрана (гайдбук §12.1)
const titleMark = createNous({ size: 20 });
titleMark.set("idle");
const helloMark = createNous({ size: 76 });
helloMark.set("idle");
const mic = new Mic((st) => {
  const b = document.querySelector(".composer .mic");
  setMicState(b, st);
  if (st.state === "error") toast(st.text, "error");
});

const UI_TIMEOUT = 10000;

function setTab(tab) {
  const pages = { chat: renderChat, memory: renderMemory, models: renderModels, tools: renderTools, scenarios: () => renderScenarios(main, () => A.tab === "scenarios"), settings: renderSettings };
  const islandSettings = tab === "island-settings";
  if (islandSettings) { tab = "settings"; settingsMode = "basic"; }
  if (!pages[tab]) tab = "chat";
  const changed = A.tab !== tab || !main.firstChild;
  A.tab = tab;
  const tok = (A.tok = (A.tok || 0) + 1);
  document.body.dataset.tab = tab; // фон-слова анимируются только на «Диалоге» (см. app.css)
  nav.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.tab === tab));
  // Сразу показываем, что вкладка переключилась, даже если ядро отвечает долго.
  if (changed) main.replaceChildren(el("div", { class: "page" }, el("div", { class: "empty" }, ("Загрузка…"))));
  Promise.resolve().then(() => pages[tab]()).then(() => { if (islandSettings) document.getElementById("island-editor")?.scrollIntoView({ block: "start" }); }).catch((e) => {
    console.error("tab", tab, e);
    if (A.tok === tok && A.tab === tab)
      main.replaceChildren(el("div", { class: "page" }, el("div", { class: "empty" }, ("Не удалось открыть вкладку: ") + (e && e.message ? e.message : e)),
        el("button", { class: "btn", onclick: () => setTab(tab) }, ("Повторить"))));
  });
}

function titlebar() {
  const bar = el("div", { class: "titlebar", "data-tauri-drag-region": true },
    el("span", { class: "brand", "data-tauri-drag-region": true }, el("span", { class: "logo nous-logo", title: ("Νοῦς — двигатель состояний") }, titleMark.el), ("Эйдос")),
    statusEl = el("span", { class: "state", "data-tauri-drag-region": true }, ("подключение…")),
    el("span", { class: "grow", "data-tauri-drag-region": true }),
    el("button", { class: "wbtn danger-h", title: ("Экстренная остановка (Ctrl+Alt+X)"), onclick: stopAgent }, iconNode("stop", 17)),
    el("button", { class: "wbtn", title: ("Свернуть"), onclick: () => win && win.minimize() }, iconNode("minus", 14)),
    el("button", { class: "wbtn", title: ("Развернуть"), onclick: () => win && win.toggleMaximize() }, iconNode("expand", 13)),
    el("button", { class: "wbtn close", title: ("Скрыть в трей"), onclick: () => win && win.hide() }, "✕"));
  return bar;
}

function stopAgent() { core.try("agent.stop"); core.try("voice.stop"); mic.cancel(); }

function updateStatus() {
  if (!statusEl) return;
  statusEl.className = "state " + (A.online ? A.state : "offline");
  statusEl.textContent = !A.online ? ("ядро не подключено") : A.state === "idle" ? ("готов") : (A.label || A.state);
  // статус без чтения: знак в титлбаре краснеет и дышит, пока ядро недоступно (ревью U4)
  titleMark.set(A.online ? "idle" : "error");
}

// ------------------------------------------------------------------ chat

async function loadChats() {
  const chats = await core.try("agent.chats", {}, UI_TIMEOUT);
  if (Array.isArray(chats)) A.chats = chats;
  if (!A.chat && A.chats.length) A.chat = A.chats[0].id;
  if (A.chat) {
    const msgs = await core.try("agent.messages", { chat_id: A.chat }, UI_TIMEOUT);
    if (Array.isArray(msgs)) A.messages = msgs;
  } else A.messages = [];
}

function msgView(m) {
  const meta = m.meta || {};
  return el("div", { class: "msg " + m.role + (m.ok === false ? " fail" : "") },
    el("div", { class: "bubble" }, m.text || m.content || "",
      meta.model ? el("div", { class: "meta" }, meta.model + (meta.ms ? " · " + fmtMs(meta.ms) : "")) : null,
      meta.retry_at ? el("div", { class: "meta retry-live", "data-at": String(meta.retry_at * 1000) }, retryText(meta.retry_at * 1000)) : null));
}

// 0.4 → "<1 мс", 37 → "37 мс", 1234 → "1.2 с", 75000 → "1 мин 15 с"
export function fmtMs(ms) {
  ms = Number(ms);
  if (!isFinite(ms) || ms < 0) return "";
  if (ms < 1) return ("<1 мс");
  if (ms < 1000) return Math.round(ms) + (" мс");
  if (ms < 10000) return (ms / 1000).toFixed(1) + (" с");
  if (ms < 60000) return Math.round(ms / 1000) + (" с");
  return Math.floor(ms / 60000) + (" мин ") + Math.round((ms % 60000) / 1000) + (" с");
}

// Live countdown under «limits exhausted» replies.
export function retryText(at) {
  const left = Number(at) - Date.now();
  if (!isFinite(left)) return "";
  return left > 0 ? ("⏳ ближайший ключ освободится через ") + fmtMs(Math.ceil(left / 1000) * 1000)
    : ("✓ ключ уже должен был освободиться — можно повторить запрос");
}
if (typeof document !== "undefined") {
  setInterval(() => document.querySelectorAll(".retry-live").forEach((n) => { n.textContent = retryText(n.dataset.at); }), 1000);
}

function stepView(s) {
  const stIcon = s.status === "running" ? iconNode("spinner", 13)
    : s.status === "ok" ? iconNode("check", 13)
    : s.status === "denied" ? iconNode("close", 13)
    : s.status === "error" ? iconNode("alert", 13)
    : iconNode("minus", 13);
  return el("div", { class: "stepline " + (s.status || "") },
    el("span", { class: "st" }, stIcon),
    el("span", { class: "tool" }, s.tool + (s.action ? "." + s.action : "")),
    el("span", { class: "t" }, s.label || ""),
    s.status === "running" ? el("span", { class: "ms live", "data-t0": String(s.t0 || Date.now()) }, fmtMs(Date.now() - (s.t0 || Date.now())))
      : s.ms != null ? el("span", { class: "ms" }, fmtMs(s.ms)) : null,
    s.image ? el("img", { src: s.image }) : null,
    s.preview ? el("details", {}, el("summary", {}, ("результат")), el("pre", {}, s.preview)) : null);
}

async function renderChat() {
  await loadChats();
  if (A.tab !== "chat") return;
  const list = el("div", { class: "chatlist" },
    el("button", { class: "btn primary wide", onclick: async () => { const c = await core.try("agent.new_chat"); if (c && c.chat_id) { A.chat = c.chat_id; A.messages = []; } renderChat(); } }, ("+ Новый диалог")),
    A.chats.map((c) => el("div", { class: "chatitem" + (c.id === A.chat ? " on" : ""), onclick: async () => { A.chat = c.id; await core.try("agent.select_chat", { chat_id: c.id }); renderChat(); } },
      el("span", { class: "t" }, c.title || ("Без названия")),
      el("button", { class: "icon", title: ("Переименовать"), onclick: async (e) => { e.stopPropagation(); const nm = prompt(("Название диалога"), c.title || ""); if (nm !== null) { await core.try("agent.rename_chat", { chat_id: c.id, title: nm }); renderChat(); } } }, iconNode("edit", 14)),
      el("button", { class: "icon", title: ("Удалить"), onclick: (e) => { e.stopPropagation(); confirmClick(e.currentTarget, async () => { await core.try("agent.delete_chat", { chat_id: c.id }); if (A.chat === c.id) A.chat = null; renderChat(); }); } }, iconNode("close", 14)))));
  const log = el("div", { class: "log" },
    A.messages.length ? A.messages.filter((m) => m.role === "user" || m.role === "assistant").map(msgView)
      : el("div", { class: "hello" }, helloMark.el, el("h2", {}, ("Привет! Я Эйдос.")),
        el("p", {}, ("Попросите открыть приложение, найти что-то в интернете, написать письмо или настроить Windows. Можно голосом — PageUp.")),
        el("div", { class: "chips" }, ["Собери сводку по моим заметкам", "Найди свежее про курс рубля и перескажи", "Сделай скриншот и объясни, что на экране", "Открой блокнот и составь список покупок"].map((s) =>
          el("button", { class: "chip", onclick: () => send(s) }, (s))))),
    el("div", { class: "steps-live" }, A.steps.map(stepView)),
    A.live ? el("div", { class: "msg assistant live" }, el("div", { class: "bubble" }, A.live)) : null);
  const box = el("textarea", { rows: 1, placeholder: ("Напишите задачу…  Enter — отправить, Shift+Enter — новая строка") });
  box.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); if (box.value.trim()) { send(box.value.trim()); box.value = ""; } } });
  box.addEventListener("input", () => { box.style.height = "auto"; box.style.height = Math.min(200, box.scrollHeight) + "px"; });
  const busy = A.state !== "idle";
  const composer = el("div", { class: "composer" }, modelPicker(), box,
    el("button", { class: "icon mic", title: ("Голосом (PageUp)"), onclick: () => (mic.active ? mic.stop() : mic.start("ask")) }, micIcon()),
    busy ? el("button", { class: "btn danger", onclick: stopAgent }, ("■ Стоп"))
      : el("button", { class: "btn primary", onclick: () => { if (box.value.trim()) { send(box.value.trim()); box.value = ""; } } }, ("Отправить")));
  main.replaceChildren(el("div", { class: "chatpage" }, list, el("div", { class: "chatmain" }, log, composer)));
  log.scrollTop = log.scrollHeight;
  box.focus();
}

// Выбор модели прямо в чате: «Авто — по списку» идёт по приоритетному списку с автопереключением,
// любая другая строка — принудительно только эта модель (ключи при этом всё равно чередуются).
function modelPicker() {
  const sel = el("select", { class: "modelpick", title: ("Модель для чата") }, el("option", { value: "" }, "Авто — по списку"));
  // не label: label пересылает клик скрытому select; стрелка — своя иконка, одна (csel-chev в пилюле не рисуется)
  const wrap = el("span", { class: "modelpick-wrap" }, el("span", { class: "dot" }), sel, el("span", { class: "pick-chev" }, iconNode("chev", 12)));
  const paint = () => {
    wrap.classList.toggle("forced", !!sel.value);
    wrap.title = sel.value ? ("Принудительно: ") + sel.value + (" — без переключения на другие модели")
      : ("Авто: иду по приоритетному списку моделей, при лимитах — к резерву") + (A.modelActive ? " (сейчас " + A.modelActive + ")" : "");
  };
  let signature = "";
  const fill = async () => {
    if (cselOpen && !cselOpen.wrap.isConnected) cselClose(); // попап от пересобранной обёртки висеть не должен
    const r = await core.try("router.catalog", {}, UI_TIMEOUT);
    if (!r || !Array.isArray(r.models)) return paint();
    A.modelActive = r.active || "";
    // Пересобираем список только когда он реально изменился: router.status приходит часто,
    // и пересборка на каждый запрос закрывала бы выбор пользователя.
    const next = JSON.stringify(r.models.map((m) => [m.spec, m.ready, m.provider]));
    if (next !== signature) {
      signature = next;
      const groups = new Map();
      for (const model of r.models) {
        if (!groups.has(model.provider)) groups.set(model.provider, []);
        groups.get(model.provider).push(model);
      }
      sel.replaceChildren(el("option", { value: "" }, "Авто — по списку"),
        ...[...groups].map(([name, items]) => el("optgroup", { label: name },
          items.map((m) => el("option", { value: m.spec, disabled: !m.ready },
            (m.label || m.model) + (m.vision ? " · зрение" : "") + (m.ready ? "" : (" (нет ключа)")))))));
    }
    const force = r.force || "";
    if (force && ![...sel.options].some((o) => o.value === force)) {
      sel.append(el("option", { value: force }, force + (" (вне списка)")));
    }
    sel.value = force;
    paint();
  };
  sel.addEventListener("change", async () => {
    const want = sel.value;
    const r = await core.try("router.force", { spec: want }, UI_TIMEOUT);
    if (!r || r.ok === false) { toast((r && r.error) || ("не удалось выбрать модель"), "error"); await fill(); return; }
    toast(want ? ("Модель закреплена: ") + want.split(":").pop() : ("Авто — иду по приоритетному списку"), "ok");
    paint();
  });
  A.modelPickerFill = fill;
  fill();
  return wrap;
}

async function send(text) {
  A.messages.push({ role: "user", text });
  A.steps = [];
  A.live = "";
  if (A.tab === "chat") renderChatSoft();
  const r = await core.try("agent.ask", { text, chat_id: A.chat, source: "text" });
  if (r && r.error) toast(r.error, "error");
  else if (r && r.chat_id) A.chat = r.chat_id;
}

// Перерисовать только ленту, не трогая введённый текст.
function renderChatSoft() {
  const log = main.querySelector(".log");
  if (!log) return;
  const stick = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
  log.replaceChildren(...A.messages.filter((m) => m.role === "user" || m.role === "assistant").map(msgView),
    el("div", { class: "steps-live" }, A.steps.map(stepView)),
    ...(A.live ? [el("div", { class: "msg assistant live" }, el("div", { class: "bubble" }, A.live))] : []));
  if (stick) log.scrollTop = log.scrollHeight;
  const composer = main.querySelector(".composer");
  if (composer) {
    const last = composer.lastElementChild;
    const busy = A.state !== "idle";
    if (busy !== last.classList.contains("danger")) {
      const btn = busy ? el("button", { class: "btn danger", onclick: stopAgent }, ("■ Стоп"))
        : el("button", { class: "btn primary", onclick: () => { const b = composer.querySelector("textarea"); if (b.value.trim()) { send(b.value.trim()); b.value = ""; } } }, ("Отправить"));
      last.replaceWith(btn);
    }
  }
}

// ------------------------------------------------------------------ memory

async function renderMemory(query = "") {
  const res = query ? await core.try("memory.search", { query, limit: 50 }, UI_TIMEOUT) : await core.try("memory.list", { limit: 200 }, UI_TIMEOUT);
  if (A.tab !== "memory") return;
  if (res && res.error) throw new Error(res.error);
  const items = Array.isArray(res) ? res : (res && res.items) || [];
  const search = el("input", { class: "field", placeholder: ("Поиск по памяти…"), value: query });
  search.addEventListener("keydown", (e) => { if (e.key === "Enter") renderMemory(search.value.trim()); });
  const add = el("input", { class: "field", placeholder: ("Запомнить факт (например: «Я живу в Казани»)…") });
  add.addEventListener("keydown", async (e) => { if (e.key === "Enter" && add.value.trim()) { await core.try("memory.save", { text: add.value.trim() }); renderMemory(); } });
  main.replaceChildren(el("div", { class: "page" },
    grEyebrow(TABS[1]), el("h1", {}, ("Память")), el("p", { class: "mut" }, ("Локальная долговременная память агента. Эйдос сам сохраняет важное и вспоминает по смыслу.")),
    el("div", { class: "row2" }, search, add),
    el("div", { class: "cards-list" }, items.length ? items.map((m) => el("div", { class: "item" },
      el("div", { class: "t" }, m.text || m.content || ""),
      el("div", { class: "meta" },
        m.kind ? el("span", { class: "tag" }, m.kind) : null,
        [].concat(m.tags || []).filter(Boolean).map((t) => el("span", { class: "tag ok" }, t)),
        m.created ? el("span", {}, new Date((m.created > 1e12 ? m.created : m.created * 1000)).toLocaleString("ru-RU")) : null),
      el("button", { class: "icon", title: ("Удалить"), onclick: async () => { await core.try("memory.delete", { mid: m.id }); renderMemory(query); } }, iconNode("close", 14))))
      : el("div", { class: "empty" }, ("Пока ничего не запомнено")))));
}

// ------------------------------------------------------------------ keys & models

function bucketLine(model, b) {
  const lim = Number(b.limit_requests) || 0, rem = Number(b.remaining_requests);
  const known = lim > 0 && Number.isFinite(rem);
  const pct = known ? Math.max(0, Math.min(100, Math.round((rem / lim) * 100))) : null;
  // Лимит неизвестен — полосы нет вовсе (класс .empty на полосе ловил глобальный
  // padding из body.view-app .empty и раздувал её до огромного блока, фото 1).
  // Текст встаёт на место полосы и приглушается: .bucket.no-lim .n в app.css.
  return el("div", { class: "bucket" + (known ? "" : " no-lim") }, el("span", { class: "m" }, model),
    known ? el("span", { class: "bar" }, el("i", { style: { width: pct + "%", background: pct < 15 ? "var(--err)" : pct < 40 ? "var(--warn)" : "var(--ok)" } })) : null,
    el("span", { class: "n" }, known ? rem + " / " + lim + (" запр. · сегодня ") + (b.used_today || 0) : ("лимит неизвестен · сегодня ") + (b.used_today || 0)),
    formatMoney(b.cost_today) ? el("span", { class: "mut small" }, (" · ") + formatMoney(b.cost_today)) : null,
    [b.reset_requests_in, b.reset_tokens_in].some((value) => Number.isFinite(value) && value > 0)
      ? el("span", { class: "mut small" }, (" · сброс через ")
          + formatEta(Math.min(...[b.reset_requests_in, b.reset_tokens_in].filter((value) => Number.isFinite(value) && value > 0)))) : null,
    b.cooldown_in ? el("span", { class: "warn" }, ("пауза ") + b.cooldown_in + "с") : null);
}

/* Двойной клик вместо window.confirm: в окне Tauri системный диалог может не появиться и вернуть false. */
function confirmClick(btn, action) {
  if (btn.dataset.armed) { delete btn.dataset.armed; clearTimeout(btn._t); btn.textContent = btn.dataset.label || "✕"; action(); return; }
  btn.dataset.armed = "1"; btn.dataset.label = btn.textContent; btn.textContent = "Удалить?"; btn.classList.add("armed");
  btn._t = setTimeout(() => { delete btn.dataset.armed; btn.textContent = btn.dataset.label; btn.classList.remove("armed"); }, 3000);
}

// Свои провайдеры: любая OpenAI-совместимая (Chat Completions) или Anthropic-совместимая
// (Messages) конечная точка. Конфиг лежит в models.custom_providers, ключи — в хранилище ключей.
function accountRow(a, provider) {
  return el("div", { class: "account" + (a.current ? " current" : "") + (a.disabled ? " off" : "") },
    el("div", { class: "row2" },
      el("div", { class: "account-id" },
        el("b", {}, a.provider), " ", el("span", { class: "mono" }, a.masked || "")),
      a.current ? el("span", { class: "tag ok" }, ("активен")) : null,
      a.disabled ? el("span", { class: "tag warn" }, a.disabled_reason || ("отключён")) : null,
      el("span", { class: "mut small", title: a.last_used_at ? new Date(a.last_used_at * 1000).toLocaleString("ru-RU") : "" },
        a.last_used_at ? ("последний раз: ") + formatWhen(a.last_used_at) : ("ещё не использовался")),
      el("span", { class: "grow" }),
      provider && provider.balance_path ? el("button", { class: "btn ghost", title: ("Запросить баланс провайдера"), onclick: async () => {
        const r = await core.try("router.balance", { account_id: a.id }, 30000);
        if (!r || r.ok === false) toast((r && r.error) || ("Баланс недоступен"), "error");
        else toast(r.message || ("Баланс получен"), "ok");
      } }, "Баланс") : null,
      el("button", { class: "btn ghost", title: ("Проверить ключ коротким запросом"), onclick: async () => {
        const r = await core.try("router.test", { account_id: a.id });
        r && (r.error || r.ok === false) ? toast(r.error || r.message || ("Ключ не отвечает"), "error")
          : toast((r && r.message) || ("Ключ работает"), "ok");
        renderModels();
      } }, "Проверить"),
      a.source === "env" ? el("span", { class: "tag", title: ("Ключ из .env или переменных окружения") }, ".env") : null,
      a.source !== "local" ? [
        el("label", { class: "switch" }, el("input", { type: "checkbox", checked: a.enabled !== false,
          onchange: async (e) => { await core.try("keys.enable", { key_id: a.id, enabled: e.target.checked }); renderModels(); } }), el("i")),
        el("button", { class: "icon del", title: ("Удалить ключ"), onclick: (e) => confirmClick(e.currentTarget, async () => {
          const r = await core.try("keys.remove", { key_id: a.id });
          if (r && r.ok) toast(r.env ? ("Ключ скрыт. Он записан в .env — уберите его оттуда, чтобы удалить совсем") : ("Ключ удалён"), "ok");
          else toast((r && r.error) || ("Не удалось удалить ключ"), "error");
          renderModels();
        }) }, iconNode("close", 14))] : null),
    Object.entries(a.buckets || {}).map(([m, b]) => bucketLine(m, b)));
}

function providerKeyBox(providerId, accounts, provider) {
  const mine = (accounts || []).filter((a) => a.provider === providerId);
  const area = el("textarea", { class: "field mono", rows: 2, placeholder: ("ключи API — по одному на строку") });
  const add = el("button", { class: "btn", onclick: async () => {
    const lines = area.value.split(/[\s,;]+/).map((s) => s.trim()).filter(Boolean);
    if (!lines.length) return;
    const r = lines.length > 1
      ? await core.try("keys.add_many", { provider: providerId, text: lines.join("\n") })
      : await core.try("keys.add", { provider: providerId, secret: lines[0] });
    if (r && r.error) toast(r.error, "error");
    else { toast(("Добавлено ключей: ") + lines.length, "ok"); area.value = ""; }
    renderModels();
  } }, "Добавить ключ");
  return el("div", { class: "keys-block" },
    mine.length ? mine.map((a) => accountRow(a, provider)) : el("div", { class: "mut small" }, ("Ключей пока нет")),
    area,
    el("div", { class: "row2 end" }, add));
}

// Ёмкости моделей: пользователь пишет «128», «128K» или «1M», на провод уходят токены.
function parseCapacityText(text) {
  const raw = String(text == null ? "" : text).trim().toLowerCase().replace(",", ".");
  if (!raw) return undefined;
  const match = /^(\d+(?:\.\d+)?)\s*([km])?$/.exec(raw);
  if (!match) return NaN;
  const scale = match[2] === "m" ? 1_000_000 : match[2] === "k" ? 1_000 : 1;
  return Math.round(Number(match[1]) * scale);
}
function formatCapacityText(tokens) {
  const value = Number(tokens);
  if (!Number.isFinite(value) || value <= 0) return "";
  if (value % 1_000_000 === 0) return (value / 1_000_000) + "M";
  if (value % 1_000 === 0) return (value / 1_000) + "K";
  return String(value);
}
function parsePriceText(text) {
  const raw = String(text == null ? "" : text).trim().replace(",", ".");
  if (!raw) return undefined;
  const value = Number(raw);
  return Number.isFinite(value) && value >= 0 ? value : NaN;
}
function formatMoney(value) {
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? "$" + number.toFixed(4) : "";
}
function formatEta(seconds) {
  const value = Math.max(0, Math.round(Number(seconds) || 0));
  if (value < 60) return value + " с";
  if (value < 3600) return Math.round(value / 60) + " мин";
  return Math.round(value / 3600) + " ч";
}
function formatWhen(seconds) {
  const value = Number(seconds) || 0;
  if (!value) return "";
  return new Date(value * 1000).toLocaleString("ru-RU", { day: "2-digit", month: "2-digit",
                                                          hour: "2-digit", minute: "2-digit" });
}

function customProvidersBox(status, configs) {
  const known = (status && status.providers) || {};
  const customs = Object.entries(known).filter(([, p]) => p && p.custom);
  const network = el("div", { class: "mut small" });
  const transferStatus = el("div", { class: "mut small" });
  const importMode = el("select", { class: "field small" },
    el("option", { value: "copy" }, "копировать"),
    el("option", { value: "replace" }, "заменить"),
    el("option", { value: "skip" }, "пропустить"));
  const importFile = el("input", { type: "file", accept: ".json,application/json", style: { display: "none" } });
  const exportProviders = async (ids = []) => {
    const r = await core.try("router.custom_export", { ids }, 30000);
    if (!r || r.ok === false) { toast((r && r.error) || ("Не удалось экспортировать"), "error"); return; }
    transferStatus.textContent = ("Файл: ") + r.path;
    toast(("Экспортировано: ") + r.count + (" → ") + r.path, "ok");
  };
  const importProviders = async (event) => {
    const file = event.target.files && event.target.files[0];
    event.target.value = "";
    if (!file) return;
    let data;
    try { data = JSON.parse(await file.text()); }
    catch { toast(("Некорректный JSON: ") + file.name, "error"); return; }
    transferStatus.textContent = "Импортирую…";
    const r = await core.try("router.custom_import", { data, mode: importMode.value }, 30000);
    if (!r || r.ok === false) {
      transferStatus.textContent = (r && r.error) || "Импорт не удался";
      toast(transferStatus.textContent, "error");
      return;
    }
    const parts = [];
    if (r.added && r.added.length) parts.push(("добавлено ") + r.added.length);
    if (r.replaced && r.replaced.length) parts.push(("заменено ") + r.replaced.length);
    if (r.skipped && r.skipped.length) parts.push(("пропущено ") + r.skipped.length);
    if (r.errors && r.errors.length) parts.push(("ошибок ") + r.errors.length);
    transferStatus.textContent = parts.join(", ") || "нечего импортировать";
    toast(transferStatus.textContent, r.errors && r.errors.length ? "error" : "ok");
    if (r.errors && r.errors.length) toast(r.errors[0].id + ": " + r.errors[0].error, "error");
    renderModels();
  };
  importFile.addEventListener("change", importProviders);
  const editing = { id: "" };
  let lastProbe = null;
  const field = (label, node, hint) => el("div", { class: "setrow" }, el("span", { class: "k" }, label), node, hint ? el("span", { class: "mut small" }, hint) : null);
  const area = (rows = 3) => el("textarea", { class: "field mono", rows });
  const idInput = el("input", { class: "field mono", placeholder: "my-gateway" });
  const nameInput = el("input", { class: "field", placeholder: "Мой шлюз" });
  const kindSelect = el("select", { class: "field" },
    el("option", { value: "openai" }, "OpenAI Chat Completions"),
    el("option", { value: "anthropic" }, "Anthropic Messages"));
  const baseInput = el("input", { class: "field mono", placeholder: "https://gateway.example/v1" });
  const keyInput = el("input", { class: "field mono", type: "password", autocomplete: "new-password",
    placeholder: "ключ API (хранится отдельно от настроек)" });
  const KEY_MASK = "********";
  let keyStored = false;  // у провайдера уже есть сохранённый ключ
  let keyMasked = false;  // в поле сейчас декоративная маска, а не новый ключ
  const keySecret = () => (keyMasked || keyInput.value === KEY_MASK ? "" : keyInput.value.trim());
  keyInput.addEventListener("focus", () => {
    if (!keyMasked) return;
    keyMasked = false;
    keyInput.value = "";
    keyInput.type = "password";
  });
  keyInput.addEventListener("input", () => { keyMasked = false; });
  keyInput.addEventListener("blur", () => {
    // Ничего не ввели — оставляем прежний ключ и снова показываем маску.
    if (keyStored && !keyInput.value.trim()) {
      keyMasked = true;
      keyInput.value = KEY_MASK;
      keyInput.type = "text";
    }
  });
  const authHeaderInput = el("input", { class: "field mono" });
  const authPrefixInput = el("input", { class: "field mono" });
  let modelFilter = "";
  let modelSort = "";
  const syncAuthHints = () => {
    const anthropic = kindSelect.value === "anthropic";
    authHeaderInput.placeholder = ("по умолчанию: ") + (anthropic ? "x-api-key" : "Authorization");
    authPrefixInput.placeholder = anthropic ? "по умолчанию: без префикса" : 'по умолчанию: "Bearer "';
  };
  kindSelect.addEventListener("change", syncAuthHints);
  syncAuthHints();
  let modelRows = [];
  const rowsBox = el("div", { class: "model-rows" });
  const renderRows = () => {
    const reasoningSelect = (row) => el("select", { class: "field",
      onchange: (e) => { row.reasoning = e.target.value; } },
      [["", "Не задано"], ["none", "Нет"], ["low", "Низкая"], ["medium", "Средняя"], ["high", "Высокая"]]
        .map(([value, label]) => el("option", { value, selected: row.reasoning === value }, label)));
    let items = modelRows.map((row, index) => ({ row, index }));
    if (modelFilter) items = items.filter(({ row }) => row.id.toLowerCase().includes(modelFilter));
    if (modelSort) {
      items = [...items].sort((left, right) => {
        const order = left.row.id.localeCompare(right.row.id, "ru", { numeric: true, sensitivity: "base" });
        return modelSort === "asc" ? order : -order;
      });
    }
    rowsBox.replaceChildren(
      el("div", { class: "model-head mut small" }, el("span", {}, "вкл"), el("span", {}, "id модели"),
        el("span", {}, "контекст"), el("span", {}, "выход"), el("span", {}, "вход $/1K"), el("span", {}, "выход $/1K"),
        el("span", {}, "зрение"), el("span", {}, "размышления"), el("span")),
      ...items.map(({ row, index }) => el("div", { class: "model-row" },
        el("label", { class: "switch" }, el("input", { type: "checkbox", checked: row.enabled,
          onchange: (e) => { row.enabled = e.target.checked; } }), el("i")),
        el("input", { class: "field mono", value: row.id, placeholder: "model-id",
          oninput: (e) => { row.id = e.target.value; } }),
        el("input", { class: "field", value: row.context, placeholder: "128K", title: "Контекст, токены (K/M)",
          oninput: (e) => { row.context = e.target.value; } }),
        el("input", { class: "field", value: row.output, placeholder: "8K", title: "Максимум выходных токенов",
          oninput: (e) => { row.output = e.target.value; } }),
        el("input", { class: "field", value: row.price_in, placeholder: "0.15", title: "Цена входа, $ за 1000 токенов",
          oninput: (e) => { row.price_in = e.target.value; } }),
        el("input", { class: "field", value: row.price_out, placeholder: "0.60", title: "Цена выхода, $ за 1000 токенов",
          oninput: (e) => { row.price_out = e.target.value; } }),
        el("label", { class: "model-vision", title: "Модель читает изображения" },
          el("input", { type: "checkbox", checked: row.vision,
            onchange: (e) => { row.vision = e.target.checked; } }), el("span", {}, "да")),
        reasoningSelect(row),
        el("button", { class: "icon del", title: "Убрать модель",
          onclick: () => { modelRows.splice(index, 1); renderRows(); } }, iconNode("close", 13)))));
  };
  const searchInput = el("input", { class: "field model-search", type: "search", placeholder: ("Поиск по имени…") });
  searchInput.addEventListener("input", () => { modelFilter = searchInput.value.trim().toLowerCase(); renderRows(); });
  const sortBtn = el("button", { class: "btn ghost", onclick: () => {
    modelSort = modelSort === "asc" ? "desc" : "asc";
    sortBtn.textContent = modelSort === "asc" ? ("Имя ↑") : ("Имя ↓");
    renderRows();
  } }, ("По имени"));
  const headersArea = area(2); headersArea.placeholder = '{"X-Org": "idos"}';
  const paramsArea = area(2); paramsArea.placeholder = '{"temperature": 0.2}';
  const budgetInput = el("input", { class: "field small", type: "number", min: "1000", step: "1000", value: "24000" });
  const priceInInput = el("input", { class: "field small", type: "number", min: "0", step: "0.001", placeholder: "0.15" });
  const priceOutInput = el("input", { class: "field small", type: "number", min: "0", step: "0.001", placeholder: "0.60" });
  const proxyInput = el("input", { class: "field mono", placeholder: "http://127.0.0.1:8080" });
  const timeoutInput = el("input", { class: "field small", type: "number", min: "0", max: "300", step: "1", placeholder: "45" });
  const retryInput = el("input", { class: "field small", type: "number", min: "0", max: "10", step: "1", placeholder: "0" });
  const retryDelayInput = el("input", { class: "field small", type: "number", min: "0", max: "30", step: "0.5", placeholder: "1" });
  const imageSideInput = el("input", { class: "field small", type: "number", min: "0", max: "8192", step: "1", placeholder: "1600" });
  const imageMbInput = el("input", { class: "field small", type: "number", min: "0", max: "100", step: "0.5", placeholder: "4" });
  const balancePathInput = el("input", { class: "field mono", placeholder: "/balance" });
  const noKeyBox = el("input", { type: "checkbox" });
  const noteInput = el("input", { class: "field", placeholder: "заметка (необязательно)" });

  const fill = (id) => {
    const cfg = (configs || {})[id] || {};
    editing.id = id || "";
    lastProbe = null;
    idInput.value = editing.id;
    idInput.disabled = !!editing.id;
    nameInput.value = cfg.name || "";
    kindSelect.value = cfg.kind || "openai";
    syncAuthHints();
    baseInput.value = cfg.base || "";
    keyStored = !!(editing.id && (known[editing.id]?.has_key ?? cfg.has_key));
    keyMasked = keyStored;
    keyInput.value = keyStored ? KEY_MASK : "";
    keyInput.type = keyStored ? "text" : "password";
    keyInput.title = keyStored ? ("Ключ уже сохранён. Начните вводить, чтобы заменить, или сохраните без изменений.") : "";
    authHeaderInput.value = (cfg.auth && cfg.auth.header) || "";
    authPrefixInput.value = (cfg.auth && "prefix" in cfg.auth) ? cfg.auth.prefix : "";
    const legacyVision = new Set(Array.isArray(cfg.vision) ? cfg.vision : []);
    const legacyContext = cfg.model_context && typeof cfg.model_context === "object" ? cfg.model_context : {};
    const legacyReasoning = (mid) => {
      const params = (cfg.model_params || {})[mid];
      const value = params && typeof params === "object" ? (params.reasoning_effort || params.reasoning || "") : "";
      return ["none", "low", "medium", "high"].includes(String(value).toLowerCase()) ? String(value).toLowerCase() : "";
    };
    const entries = Array.isArray(cfg.models) ? cfg.models : [];
    modelRows = entries.map((entry) => {
      if (typeof entry === "string") {
        return { id: entry, context: legacyContext[entry] ? formatCapacityText(legacyContext[entry]) : "", output: "",
                 price_in: "", price_out: "", vision: legacyVision.has(entry),
                 reasoning: legacyReasoning(entry), enabled: true };
      }
      const id = String(entry.id || "");
      return { id, context: entry.context ? formatCapacityText(entry.context)
                 : (legacyContext[id] ? formatCapacityText(legacyContext[id]) : ""),
               output: entry.max_output ? formatCapacityText(entry.max_output) : "",
               price_in: entry.price_in != null ? String(entry.price_in) : "",
               price_out: entry.price_out != null ? String(entry.price_out) : "",
               vision: entry.vision === true || legacyVision.has(id),
               reasoning: entry.reasoning || legacyReasoning(id), enabled: true };
    });
    for (const id of legacyVision) {
      if (!modelRows.some((row) => row.id === id)) {
        modelRows.push({ id, context: "", output: "", price_in: "", price_out: "", vision: true,
                         reasoning: legacyReasoning(id), enabled: true });
      }
    }
    renderRows();
    headersArea.value = JSON.stringify(cfg.headers || {}, null, 2);
    paramsArea.value = JSON.stringify(cfg.params || {}, null, 2);
    budgetInput.value = String(cfg.input_budget || 24000);
    priceInInput.value = cfg.price_in != null ? String(cfg.price_in) : "";
    priceOutInput.value = cfg.price_out != null ? String(cfg.price_out) : "";
    proxyInput.value = cfg.proxy || "";
    timeoutInput.value = cfg.timeout_s ? String(cfg.timeout_s) : "";
    retryInput.value = cfg.retry ? String(cfg.retry) : "";
    retryDelayInput.value = cfg.retry_delay_s != null ? String(cfg.retry_delay_s) : "";
    imageSideInput.value = cfg.image_max_side ? String(cfg.image_max_side) : "";
    imageMbInput.value = cfg.image_max_mb ? String(cfg.image_max_mb) : "";
    balancePathInput.value = cfg.balance_path || "";
    noKeyBox.checked = !!cfg.no_key;
    noteInput.value = cfg.note || "";
    network.textContent = editing.id ? ("Редактируется: " + editing.id) : "Новый провайдер";
  };
  const presets = [
    { label: "OpenAI", name: "OpenAI", kind: "openai", base: "https://api.openai.com/v1" },
    { label: "Anthropic", name: "Anthropic", kind: "anthropic", base: "https://api.anthropic.com/v1" },
    { label: "OpenRouter", name: "OpenRouter", kind: "openai", base: "https://openrouter.ai/api/v1",
      headers: { "HTTP-Referer": "https://localhost/idos", "X-Title": "IDOS" } },
    { label: "llama.cpp", name: "llama.cpp", kind: "openai", base: "http://127.0.0.1:8080/v1", no_key: true },
    { label: "LM Studio", name: "LM Studio", kind: "openai", base: "http://127.0.0.1:1234/v1", no_key: true },
  ];
  const applyPreset = (preset) => {
    fill("");
    nameInput.value = preset.name;
    kindSelect.value = preset.kind;
    syncAuthHints();
    baseInput.value = preset.base || "";
    headersArea.value = JSON.stringify(preset.headers || {}, null, 2);
    noKeyBox.checked = !!preset.no_key;
    network.textContent = ("Заготовка: ") + preset.label + " — укажите ID и ключ";
  };
  const presetRow = el("div", { class: "row2 model-tools" },
    el("span", { class: "mut small" }, ("Заготовка:")),
    ...presets.map((preset) => el("button", { class: "btn ghost", onclick: () => applyPreset(preset) }, preset.label)));
  const parseJson = (text, what) => {
    try { const value = JSON.parse(text || "{}"); return value && typeof value === "object" && !Array.isArray(value) ? value : {}; }
    catch { toast(("Некорректный JSON: ") + what, "error"); return null; }
  };
  const collect = () => {
    const headers = parseJson(headersArea.value, "заголовки");
    const params = parseJson(paramsArea.value, "параметры");
    if (!headers || !params) return null;
    const id = (editing.id || idInput.value || nameInput.value || "").trim().toLowerCase()
      .replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 32);
    const authHeader = authHeaderInput.value.trim();
    const auth = {};
    if (authHeader) auth.header = authHeader;
    // Не trim(): хвостовой пробел — часть схемы ("Bearer "); иначе ключ
    // уходил как "Bearer<key>" и провайдер отвечал 401.
    const authPrefix = authPrefixInput.value.replace(/^\s+/, "");
    if (authPrefix.trim()) auth.prefix = authPrefix;
    const models = [];
    const seen = new Set();
    for (const row of modelRows) {
      if (!row.enabled) continue;
      const model = String(row.id || "").trim();
      if (!model) continue;
      if (seen.has(model)) { toast(("Модель повторяется: ") + model, "error"); return null; }
      const context = parseCapacityText(row.context);
      const output = parseCapacityText(row.output);
      if (Number.isNaN(context) || Number.isNaN(output) || (context !== undefined && context <= 0)
          || (output !== undefined && output <= 0)) {
        toast(("Контекст и выход: положительное число, 128K или 1M"), "error");
        return null;
      }
      const priceIn = parsePriceText(row.price_in);
      const priceOut = parsePriceText(row.price_out);
      if (Number.isNaN(priceIn) || Number.isNaN(priceOut)) {
        toast(("Цены: неотрицательное число долларов за 1000 токенов"), "error");
        return null;
      }
      const entry = { id: model };
      if (context) entry.context = context;
      if (output) entry.max_output = output;
      if (priceIn !== undefined) entry.price_in = priceIn;
      if (priceOut !== undefined) entry.price_out = priceOut;
      if (row.vision) entry.vision = true;
      if (row.reasoning) entry.reasoning = row.reasoning;
      seen.add(model);
      models.push(entry);
    }
    const providerPriceIn = parsePriceText(priceInInput.value);
    const providerPriceOut = parsePriceText(priceOutInput.value);
    if (Number.isNaN(providerPriceIn) || Number.isNaN(providerPriceOut)) {
      toast(("Цены провайдера: неотрицательное число долларов за 1000 токенов"), "error");
      return null;
    }
    return {
      id, name: nameInput.value.trim(), kind: kindSelect.value, base: baseInput.value.trim(),
      auth, models, headers, params,
      input_budget: Number(budgetInput.value) || 24000, no_key: noKeyBox.checked, note: noteInput.value.trim(),
      ...(providerPriceIn !== undefined ? { price_in: providerPriceIn } : {}),
      ...(providerPriceOut !== undefined ? { price_out: providerPriceOut } : {}),
      ...(proxyInput.value.trim() ? { proxy: proxyInput.value.trim() } : {}),
      ...(timeoutInput.value ? { timeout_s: Number(timeoutInput.value) } : {}),
      ...(retryInput.value ? { retry: Number(retryInput.value) } : {}),
      ...(retryDelayInput.value !== "" ? { retry_delay_s: Number(retryDelayInput.value) } : {}),
      ...(imageSideInput.value ? { image_max_side: Number(imageSideInput.value) } : {}),
      ...(imageMbInput.value ? { image_max_mb: Number(imageMbInput.value) } : {}),
      ...(balancePathInput.value.trim() ? { balance_path: balancePathInput.value.trim() } : {}),
      ...(lastProbe ? { model_cache: lastProbe, models_updated_at: Date.now() / 1000 } : {}),
    };
  };
  const save = async () => {
    const data = collect();
    if (!data) return;
    if (!data.id) { toast(("Укажите id или название провайдера"), "error"); return; }
    const r = await core.try("router.custom_save", { data }, 30000);
    if (!r || r.ok === false) { toast((r && r.error) || ("Не удалось сохранить провайдера"), "error"); return; }
    const secret = keySecret();
    if (secret) {
      const k = await core.try("keys.add_many", { provider: data.id, text: secret }, 30000);
      if (k && k.error) toast(k.error, "error");
    }
    toast(("Сохранено: ") + data.id, "ok");
    renderModels();
  };
  const fetchModels = async () => {
    const data = collect();
    if (!data || !data.id) { toast(("Укажите id провайдера"), "error"); return; }
    network.textContent = "Запрашиваю список моделей…";
    const r = await core.try("router.custom_probe", { data, secret: keySecret() }, 60000);
    if (!r || r.ok === false) { network.textContent = (r && r.error) || "Не удалось получить модели"; return; }
    const names = Array.isArray(r.models) ? r.models : [];
    const details = Array.isArray(r.details) ? r.details : [];
    const byId = new Map(details.map((item) => [item.id, item]));
    lastProbe = names;
    const rowsById = new Map(modelRows.map((row) => [row.id, row]));
    let added = 0;
    let detected = 0;
    const fillDetected = (row, detail, overwrite) => {
      if (!detail) return;
      if (detail.context && (overwrite || !row.context)) { row.context = formatCapacityText(detail.context); detected += 1; }
      if (detail.max_output && (overwrite || !row.output)) { row.output = formatCapacityText(detail.max_output); detected += 1; }
      if (detail.vision && overwrite) { row.vision = true; detected += 1; }
    };
    for (const model of names) {
      const detail = byId.get(model);
      const row = rowsById.get(model);
      if (row) { fillDetected(row, detail, false); continue; }
      const fresh = { id: model, context: "", output: "", price_in: "", price_out: "", vision: false,
                      reasoning: "", enabled: true };
      fillDetected(fresh, detail, true);
      modelRows.push(fresh);
      added += 1;
    }
    renderRows();
    network.textContent = ("Моделей получено: ") + names.length
      + (added ? (". Добавлено новых: " + added) : ". Новых моделей нет.")
      + (detected ? (". Распознано возможностей: " + detected + " (заполнены только пустые поля).") : "")
      + (names.length ? " Проверьте строки и сохраните." : " Введите id моделей вручную.");
  };
  const remove = async () => {
    if (!editing.id) return;
    const r = await core.try("router.custom_delete", { provider_id: editing.id }, 30000);
    if (!r || r.ok === false) { toast((r && r.error) || ("Не удалось удалить"), "error"); return; }
    toast(("Удалён: ") + editing.id, "ok");
    renderModels();
  };
  const actions = el("div", { class: "row2 end" },
    el("button", { class: "btn ghost", onclick: () => fill("") }, "Новый"),
    el("button", { class: "btn ghost", onclick: remove }, "Удалить"),
    el("button", { class: "btn", onclick: fetchModels }, "Получить модели"),
    el("button", { class: "btn primary", onclick: save }, "Сохранить"));
  const cards = customs.length ? customs.map(([id, p]) => el("div", { class: "account" },
    el("div", { class: "row2" }, el("b", {}, p.name || id), el("span", { class: "mono mut" }, id),
      el("span", { class: "tag" }, p.kind === "anthropic" ? "Anthropic" : "OpenAI"),
      el("span", { class: "mut small" }, p.base || ""),
      el("span", { class: "tag " + (p.has_key ? "ok" : "warn") }, p.has_key ? ("ключ есть") : ("нет ключа")),
      el("span", { class: "mut small" }, (p.models || []).length ? (p.models.length + " мод.") : "модели не заданы"),
      p.models_updated_at ? el("span", { class: "mut small", title: ("Кэш discovery обновлён") },
        ("кэш: ") + (p.cached_models || 0) + " · " + new Date(p.models_updated_at * 1000).toLocaleDateString("ru-RU")) : null,
      p.tokens_today ? el("span", { class: "tag" }, ("сегодня ") + p.tokens_today + " ток."
        + (formatMoney(p.cost_today) ? (" · ") + formatMoney(p.cost_today) : "")) : null,
      el("span", { class: "grow" }),
      el("button", { class: "btn ghost", onclick: async () => {
        const r = await core.try("router.custom_refresh", { provider_id: id }, 60000);
        if (!r || r.ok === false) { toast((r && r.error) || ("Не удалось обновить модели"), "error"); return; }
        toast(("Модели обновлены: новых ") + r.added.length + (", пропало ") + r.missing.length, "ok");
        renderModels();
      } }, "Обновить модели"),
      el("button", { class: "btn ghost", onclick: () => exportProviders([id]) }, "Экспорт"),
      el("button", { class: "btn ghost", onclick: async () => {
        const r = await core.try("router.custom_duplicate", { provider_id: id }, 30000);
        if (!r || r.ok === false) { toast((r && r.error) || ("Не удалось дублировать"), "error"); return; }
        toast(("Создана копия: ") + r.id, "ok");
        renderModels();
      } }, "Дублировать"),
      el("button", { class: "btn ghost", onclick: () => fill(id) }, "Изменить")),
    p.note ? el("div", { class: "mut small" }, p.note) : null,
    providerKeyBox(id, status.accounts || [], p)))
    : [el("div", { class: "empty" }, ("Провайдеров пока нет — добавьте первого в редакторе ниже"))];
  const transferRow = el("div", { class: "row2 model-tools" },
    el("button", { class: "btn ghost", onclick: () => exportProviders() }, ("Экспорт всех")),
    el("button", { class: "btn ghost", onclick: () => importFile.click() }, ("Импорт JSON")),
    el("span", { class: "mut small" }, ("при конфликте:")), importMode, importFile, transferStatus);
  return el("section", { class: "box" },
    el("h3", {}, ("Провайдеры")),
    el("p", { class: "mut small" }, ("Любая OpenAI-совместимая (Chat Completions) или Anthropic-совместимая (Messages) конечная точка: облачный API, локальный сервер, шлюз или прокси. Встроенного набора провайдеров нет — всё, что нужно, вы добавляете сами. Ключ хранится в хранилище ключей; заголовки и параметры провайдера — в настройках.")),
    transferRow,
    ...cards,
    el("div", { class: "setrow" }, el("span", { class: "k" }, ("Редактор")), el("span", { class: "mut small" }, ("ID — постоянный ключ; название можно не заполнять, тогда подставится ID."))),
    presetRow,
    field(("ID"), idInput, "латиница, цифры, - и _"),
    field(("Название"), nameInput, "необязательно; пусто — будет ID"),
    field(("Тип endpoint"), kindSelect, "Chat Completions (OpenAI) или Messages (Anthropic)"),
    field(("Базовый URL"), baseInput, "например https://host/v1"),
    field(("Ключ API"), keyInput),
    el("div", { class: "setrow" }, el("span", { class: "k" }, ("Модели")),
      el("div", { class: "grow" },
        el("div", { class: "row2 model-tools" },
          searchInput, sortBtn,
          el("button", { class: "btn ghost", onclick: () => { modelRows.forEach((row) => { row.enabled = true; }); renderRows(); } }, ("Включить все")),
          el("button", { class: "btn ghost", onclick: () => { modelRows.forEach((row) => { row.enabled = false; }); renderRows(); } }, ("Отключить все")),
          el("span", { class: "grow" }),
          el("button", { class: "btn ghost", onclick: () => {
            modelRows.push({ id: "", context: "", output: "", price_in: "", price_out: "", vision: false,
                             reasoning: "", enabled: true });
            renderRows();
          } }, ("Добавить модель")),
          el("button", { class: "btn", onclick: fetchModels }, ("Получить модели"))),
        el("div", { class: "mut small" }, ("Ёмкости — в токенах: 128, 128K или 1M. «Размышления» — глубина reasoning или «Нет».")),
        rowsBox)),
    field(("Бюджет ввода, токенов"), budgetInput),
    field(("Заметка"), noteInput),
    el("details", { class: "settings-fold" },
      el("summary", {}, ("Расширенные настройки провайдера")),
      el("div", { class: "provider-advanced" },
        field(("Заголовок ключа"), authHeaderInput, "пусто — стандартный для выбранного endpoint"),
        field(("Префикс ключа"), authPrefixInput, "пусто — стандартный для выбранного endpoint"),
        field(("Заголовки (JSON)"), headersArea),
        field(("Параметры провайдера (JSON)"), paramsArea, "уходят в тело каждого запроса"),
        field(("Цена входа, $/1K"), priceInInput, "для моделей без своей цены"),
        field(("Цена выхода, $/1K"), priceOutInput, "для моделей без своей цены"),
        field(("Прокси"), proxyInput, "http:// или https://; пусто — системный"),
        field(("Таймаут, с"), timeoutInput, "0 — общий models.timeout"),
        field(("Повторы сети"), retryInput, "0–10, только без стриминга"),
        field(("Пауза повтора, с"), retryDelayInput),
        field(("Макс. сторона изображения"), imageSideInput, "0 — по умолчанию; для скриншотов"),
        field(("Макс. размер изображения, МБ"), imageMbInput, "0 — без ограничения"),
        field(("Путь баланса"), balancePathInput, "например /balance; пусто — провайдер не сообщает"),
        field(("Без ключа"), el("label", { class: "switch" }, noKeyBox, el("i")), "локальные серверы без авторизации"))),
    network, actions);
}

function priorityListsBox(status, cfg, catalog) {
  const modelsCfg = (cfg && cfg.models) || {};
  const items = Array.isArray(catalog && catalog.models) ? catalog.models : [];
  const bySpec = new Map(items.map((item) => [item.spec, item]));
  const unique = (list) => [...new Set(list.filter(Boolean))];
  const left = unique([modelsCfg.active, ...(modelsCfg.chain || [])]);
  const right = unique([modelsCfg.vision, ...(modelsCfg.vision_chain || [])])
    .filter((spec) => !bySpec.has(spec) || bySpec.get(spec).vision);
  let dirty = false;
  const checks = new Map();
  const saveBtn = el("button", { class: "btn primary", disabled: true, onclick: async () => {
    const values = {
      "models.active": left[0] || "",
      "models.chain": left.slice(1),
      "models.vision": right[0] || "",
      "models.vision_chain": right.slice(1),
      "models.force": "",
    };
    saveBtn.disabled = true;
    const result = await core.try("settings.update", { values }, 30000);
    if (result && result.error) { toast(result.error, "error"); saveBtn.disabled = false; return; }
    toast(("Списки сохранены"), "ok");
    renderModels();
  } }, ("Сохранить списки"));
  const rowStatus = (spec) => {
    const item = bySpec.get(spec);
    const check = checks.get(spec);
    if (check && check.running) return { text: "…", cls: "" };
    if (check) return { text: check.ok ? "✓" : "✗", cls: check.ok ? "ok" : "err", title: check.message || "" };
    if (item && !item.ready) return { text: "нет ключа", cls: "warn" };
    if (!item) return { text: "нет в каталоге", cls: "warn" };
    return null;
  };
  const checkModel = async (spec) => {
    checks.set(spec, { running: true });
    refresh();
    const result = await core.try("router.selftest", { spec }, 180000);
    checks.set(spec, { running: false, ok: !!(result && result.ok),
                       message: (result && (result.message || result.error)) || ("нет ответа") });
    refresh();
  };
  const move = (list, index, delta) => {
    const [item] = list.splice(index, 1);
    list.splice(index + delta, 0, item);
    dirty = true;
    refresh();
  };
  const addSelect = (list, visionOnly) => {
    const groups = new Map();
    for (const item of items) {
      if (visionOnly && !item.vision) continue;
      if (list.includes(item.spec)) continue;
      if (!groups.has(item.provider)) groups.set(item.provider, []);
      groups.get(item.provider).push(item);
    }
    const options = [el("option", { value: "" }, groups.size ? ("добавить модель…") : ("нет доступных моделей"))];
    for (const [provider, group] of groups) {
      options.push(el("optgroup", { label: provider }, group.map((item) =>
        el("option", { value: item.spec }, (item.label || item.model) + (item.ready ? "" : (" (нет ключа)"))))));
    }
    const select = el("select", { class: "field" }, options);
    const button = el("button", { class: "btn ghost", disabled: !groups.size, onclick: () => {
      if (!select.value) return;
      list.push(select.value);
      dirty = true;
      refresh();
    } }, ("Добавить"));
    return el("div", { class: "row2 priority-add" }, select, button);
  };
  const renderList = (list, body, visionOnly) => {
    body.replaceChildren(
      el("div", { class: "priority-head mut small" }, visionOnly ? ("Зрение — приоритет") : ("Чат — приоритет")),
      ...(list.length ? list.map((spec, index) => {
        const item = bySpec.get(spec);
        const statusInfo = rowStatus(spec);
        const label = item ? (item.provider + " · " + (item.label || item.model)) : (spec + (" (нет в каталоге)"));
        return el("div", { class: "priority-row", title: label },
          el("span", { class: "priority-order" }, String(index + 1)),
          el("span", { class: "priority-name" }, label),
          statusInfo ? el("span", { class: "tag " + statusInfo.cls, title: statusInfo.title || "" }, statusInfo.text) : null,
          el("span", { class: "grow" }),
          el("button", { class: "btn ghost", disabled: index === 0, title: ("Выше"), onclick: () => move(list, index, -1) }, "↑"),
          el("button", { class: "btn ghost", disabled: index === list.length - 1, title: ("Ниже"), onclick: () => move(list, index, 1) }, "↓"),
          el("button", { class: "btn ghost", onclick: () => checkModel(spec) }, ("Проверить")),
          el("button", { class: "icon del", title: ("Убрать"), onclick: () => { list.splice(index, 1); dirty = true; refresh(); } }, iconNode("close", 13)));
      }) : [el("div", { class: "mut small priority-empty" }, ("Список пуст — добавьте модель ниже"))]),
      addSelect(list, visionOnly));
  };
  const leftBody = el("div", { class: "priority-col" });
  const rightBody = el("div", { class: "priority-col" });
  function refresh() {
    renderList(left, leftBody, false);
    renderList(right, rightBody, true);
    saveBtn.disabled = !dirty;
  }
  refresh();
  const section = el("section", { class: "box" },
    el("h3", {}, ("Приоритет моделей")),
    el("p", { class: "mut small" }, ("Агент идёт по списку сверху вниз: первая модель — основная, остальные — резерв при лимитах и ошибках. Модели зрения можно добавлять и в обычный список, но в список зрения — только модели с поддержкой изображений. «Проверить» расходует 2–3 коротких запроса.")),
    el("div", { class: "priority-lists" }, leftBody, rightBody),
    el("div", { class: "row2 priority-footer" },
      el("span", { class: "mut small" }, status && status.current ? ("Последний запрос: " + status.current.spec) : ("Порядок сохраняется кнопкой ниже")),
      el("span", { class: "grow" }), saveBtn));
  return section;
}

async function renderModels() {
  const [st, cfg, catalogData] = await Promise.all([core.try("router.status", {}, UI_TIMEOUT),
    core.try("settings.get", {}, UI_TIMEOUT), core.try("router.catalog", {}, UI_TIMEOUT)]);
  if (A.tab !== "models") return;
  const status = st && !st.error ? st : { accounts: [], providers: [], chain: [] };
  const settingsCfg = cfg && !cfg.error && typeof cfg === "object" ? cfg : {};
  const configs = (settingsCfg.models && settingsCfg.models.custom_providers) || {};
  const catalog = catalogData && !catalogData.error ? catalogData : { models: [] };
  main.replaceChildren(el("div", { class: "page" },
    grEyebrow(TABS[2]), el("h1", {}, ("Ключи и модели")),
    el("p", { class: "mut" }, ("Роутер следит за лимитами каждого ключа и заранее переключается на следующий, когда запросы подходят к концу. Модель можно сменить и голосом: «Эйдос, переключись на …».")),
    priorityListsBox(status, settingsCfg, catalog),
    customProvidersBox(status, configs)));
}

// ------------------------------------------------------------------ tools

const TOOL_ICONS = {
  browser: "globe", computer: "app", weather: "sun", alice: "spark",
  files: "file", notes: "note", screen: "shot", clipboard: "clip",
};
async function renderTools() {
  const [tools, skills, mcp] = await Promise.all([core.try("tools.list", {}, UI_TIMEOUT), core.try("skills.list", {}, UI_TIMEOUT), core.try("mcp.servers", {}, UI_TIMEOUT)]);
  if (A.tab !== "tools") return;
  if (tools && tools.error) throw new Error(tools.error);
  main.replaceChildren(el("div", { class: "page" },
    grEyebrow(TABS[3]), el("h1", {}, ("Инструменты")),
    el("p", { class: "mut" }, ("Всё, чем агент может пользоваться самостоятельно. Скиллы — инструкции в data/skills, MCP-серверы — в настройках.")),
    el("div", { class: "toolgrid" }, (Array.isArray(tools) ? tools : []).map((tl) => el("div", { class: "tool" + (tl.available ? "" : " off") },
      el("div", { class: "row2" }, el("span", { class: "tool-ic" }, iconNode(TOOL_ICONS[tl.name] || "spark", 17)), el("b", {}, tl.name), el("span", { class: "grow" }), el("span", { class: "tag " + (tl.available ? "ok" : "warn") }, tl.available ? ("доступен") : ("недоступен"))),
      el("div", { class: "mut small" }, tl.description || ""),
      el("div", { class: "acts" }, Object.entries(tl.actions || {}).map(([n, a]) => el("span", { class: "act " + (a.kind || ""), title: a.label || "" }, n)))))),
    el("h2", {}, ("Скиллы")),
    el("div", { class: "cards-list" }, (Array.isArray(skills) && skills.length ? skills : []).map((s) => el("div", { class: "item" },
      el("div", { class: "t" }, el("b", {}, s.name || s), s.description ? " — " + s.description : ""),
      el("button", { class: "icon", title: ("Удалить"), onclick: (e) => confirmClick(e.currentTarget, async () => { await core.try("skills.delete", { name: s.name || s }); renderTools(); }) }, "✕"))),
      Array.isArray(skills) && skills.length ? null : el("div", { class: "empty" }, iconNode("spark", 15), ("Скиллов пока нет — агент создаёт их сам, когда осваивает новое приложение"))),
    el("h2", {}, ("MCP-серверы")),
    el("div", { class: "cards-list" }, (Array.isArray(mcp) ? mcp : []).map((m) => el("div", { class: "item" },
      el("div", { class: "t" }, el("b", {}, m.name), " ", el("span", { class: "mono mut" }, m.command ? [m.command].concat(m.args || []).join(" ") : m.url || "")),
      el("span", { class: "tag " + (m.running ? "ok" : "") }, m.running ? ("запущен") : ("остановлен")))),
      Array.isArray(mcp) && mcp.length ? null : el("div", { class: "empty" }, ("Нет подключённых серверов (настройка mcp.servers)")))));
}

// ------------------------------------------------------------------ settings

const SECTION_NAMES = {
  theme: "Тема", island: "Остров", hotkeys: "Горячие клавиши", voice: "Голос", audio: "Звук и микрофон", agent: "Агент",
  models: "Модели", web: "Интернет", capture: "Скриншоты и запись", integrations: "Интеграции", weather: "Погода",
  clipboard: "Буфер обмена", memory: "Память", mcp: "MCP", media: "Музыка", security: "Безопасность",
  alarm: "Будильник", experimental: "Экспериментальные",
  browser: "Браузер", alice: "Алиса (Яндекс)",
};
let settingsMode = "basic";
// Маркер маскированного значения из settings.get (config.redact на стороне ядра).
const MASKED = "•••";

function field(path, value) {
  const save = async (v) => {
    const r = await core.try("settings.set", { key: path, value: v });
    if (r && r.error) toast(r.error, "error"); else toast(("Сохранено: ") + path, "ok");
  };
  if (typeof value === "boolean")
    return el("label", { class: "switch" }, el("input", { type: "checkbox", checked: value, onchange: (e) => save(e.target.checked) }), el("i"));
  if (typeof value === "number") {
    const inp = el("input", { class: "field small", type: "number", step: "any", value: String(value) });
    inp.addEventListener("change", () => save(Number(inp.value)));
    return inp;
  }
  if (value === null || typeof value === "string") {
    // Ядро маскирует ключи/пароли в settings.get: пустое поле с подсказкой вместо «•••»,
    // чтобы сохранение соседнего поля не записало маску обратно как реальное значение.
    const masked = value === MASKED;
    const inp = el("input", { class: "field" + (path.startsWith("hotkeys.") ? " mono hk" : ""),
      value: masked ? "" : (value || ""), placeholder: masked ? ("задан — введите новое значение") : "",
      type: masked ? "password" : "text" });
    if (masked) {
      inp.addEventListener("change", () => { const v = inp.value.trim(); if (v) save(v); else inp.value = ""; });
      return inp;
    }
    if (path.startsWith("hotkeys.")) {
      inp.readOnly = true;
      inp.placeholder = ("нажмите сочетание");
      inp.addEventListener("keydown", (e) => {
        e.preventDefault();
        e.stopPropagation();
        if (e.key === "Escape") { inp.blur(); return; }
        if (e.key === "Backspace" || e.key === "Delete") { inp.value = ""; save(""); inp.blur(); return; }
        if (["Control", "Alt", "Shift", "Meta"].includes(e.key)) return;
        if (e.key === "*" || e.code === "NumpadMultiply") { inp.blur(); toast(("Клавиша * не поддерживается как глобальное сочетание. Выберите другую клавишу."), "error"); return; }
        const mods = [e.ctrlKey && "Ctrl", e.altKey && "Alt", e.shiftKey && "Shift", e.metaKey && "Super"].filter(Boolean);
        let k = e.code.replace(/^Key/, "").replace(/^Digit/, "");
        if (k === " " || e.code === "Space") k = "Space";
        inp.value = mods.concat(k).join("+");
        save(inp.value);
        inp.blur();
      });
    } else inp.addEventListener("change", () => save(inp.value));
    return inp;
  }
  const ta = el("textarea", { class: "field mono", rows: 3 }, JSON.stringify(value, null, 2));
  ta.addEventListener("change", () => { try { save(JSON.parse(ta.value)); } catch (e) { toast(("Неверный JSON"), "error"); } });
  return ta;
}

// Погода: город задаётся здесь — ядро само геокодирует и включает обновление (weather.set_city).
function weatherCityBox(cfg) {
  const input = el("input", { class: "field", value: cfg.weather?.city || "", placeholder: ("Город — например, Казань"), "aria-label": ("Город погоды") });
  const btn = el("button", { class: "btn primary", onclick: async () => {
    const city = input.value.trim();
    if (!city || btn.disabled) return;
    btn.disabled = true; const oldLabel = btn.textContent; btn.textContent = ("Ищу город…");
    // геокод до ~30 с (Open-Meteo → Nominatim) + первый прогноз до ~45 с: рычаг длинный,
    // чтобы ядро успело ответить целиком (короткий таймаут давал «Ядро не ответило»)
    const r = await core.try("weather.set_city", { city }, 90000);
    btn.disabled = false; btn.textContent = oldLabel;
    if (!r || r.error) { toast((r && r.error) || ("Не удалось определить город"), "error"); return; }
    // город с координатами сохраняется, даже если прогноз снять не удалось, — говорим об этом честно
    if (r.ok === false || r.temp === undefined || r.temp === null) {
      toast(`Город «${r.city || city}» сохранён, но прогноз недоступен: ${r.error || r.reason || ""}`, "error");
      renderSettings();
      return;
    }
    toast(("Погода: ") + (r.city || city) + ", " + Math.round(r.temp) + "°", "ok");
    renderSettings();
  } }, ("Сохранить"));
  return el("section", { class: "box settings-weather" }, el("h3", {}, ("Погода")),
    el("p", { class: "mut small" }, ("Укажите город, чтобы видеть погоду на островке")),
    el("div", { class: "row2" }, input, btn));
}

async function renderSettings() {
  const cfg = await core.try("settings.get", {}, UI_TIMEOUT);
  if (A.tab !== "settings") return;
  if (!cfg || cfg.error) { main.replaceChildren(el("div", { class: "page" }, el("div", { class: "empty" }, ("Настройки недоступны: ") + ((cfg && cfg.error) || ("нет связи"))))); return; }
  A.cfg = cfg;
  const modes = el("div", { class: "settings-modes", role: "group", "aria-label": ("Раздел настроек") },
    [["basic", "Обычные"], ["advanced", "Расширенные"]].map(([id, label]) =>
      el("button", { class: "settings-mode" + (settingsMode === id ? " on" : ""), type: "button",
        "data-settings-mode": id, "aria-pressed": settingsMode === id ? "true" : "false",
        onclick: () => { if (settingsMode !== id) { settingsMode = id; renderSettings(); } } }, (label))));
  const header = el("div", { class: "settings-header" },
    el("div", {}, grEyebrow(TABS[5]), el("h1", {}, ("Настройки"))), modes);

  if (settingsMode === "basic") {
    main.replaceChildren(el("div", { class: "page settings-page" }, header,
      el("div", { class: "settings-overview" },
        themeBox(cfg), weatherCityBox(cfg)),
      alarmBox(cfg),
      voiceBox(), islandPartsBox(cfg)));
    return;
  }

  const filter = el("input", { class: "field", placeholder: ("Найти настройку…"), "aria-label": ("Найти настройку…") });
  const body = el("div", {});
  const draw = () => {
    const q = filter.value.trim().toLowerCase();
    body.replaceChildren(...Object.entries(cfg).filter(([, v]) => v && typeof v === "object" && !Array.isArray(v)).map(([sec, vals]) => {
      const rows = Object.entries(vals).filter(([k]) => !(sec === "island" && (PARTS_KEYS.has(k) || k === "waves")))
        .filter(([k]) => !(sec === "models" && ["custom_providers", "paid_default"].includes(k)))
        .filter(([k]) => !q || (sec + "." + k).toLowerCase().includes(q) || (SETTING_LABELS[sec + "." + k] || k).toLowerCase().includes(q) || (SETTING_LABELS[sec + "." + k] || k).toLowerCase().includes(q)).map(([k, v]) =>
        el("div", { class: "setrow" + (q ? " hl" : ""), title: sec + "." + k }, el("span", { class: "k" + (SETTING_LABELS[sec + "." + k] ? "" : " mono") }, (SETTING_LABELS[sec + "." + k] || k)), field(sec + "." + k, v)));
      if (!rows.length) return el("span");
      return el("details", { class: "box settings-section", open: !!q }, el("summary", {}, (SECTION_NAMES[sec] || sec), el("span", { class: "mut small" }, "  " + sec)), rows,
        el("div", { class: "row2 end" }, el("button", { class: "btn ghost", onclick: (e) => confirmClick(e.currentTarget, async () => { await core.try("settings.reset", { key: sec }); renderSettings(); }) }, ("Сбросить раздел"))));
    }));
  };
  filter.addEventListener("input", draw);
  draw();
  main.replaceChildren(el("div", { class: "page settings-page settings-advanced" }, header,
    el("p", { class: "mut settings-intro" }, ("Подробные параметры внешнего вида, островка и работы ядра")),
    el("div", { class: "row2 settings-search" }, filter,
      el("button", { class: "btn", onclick: async () => { const r = await core.try("core.selftest"); showSelftest(r); } }, ("Самопроверка")),
    inTauri ? el("button", { class: "btn ghost", onclick: () => invoke("restart_core") }, ("Перезапустить ядро")) : null),
    settingsFold("Своя тема", themeBox(cfg, true)),
    settingsFold("Словарь произношения", voiceBox(true)),
    settingsFold("Эффекты волн", waveSettingsBox(cfg)),
    body, settingsFold("Островок", islandPartsBox(cfg))));
}

function settingsFold(title, content) {
  return el("details", { class: "settings-fold" }, el("summary", {}, (title)), content);
}

// «Внешний вид»: пресет темы + акцент (гайдбук §9, THEMES §5). Имена пресетов — по Γλῶτте.
function themeBox(cfg, advanced = false) {
  const cur = normalizeTheme(cfg.theme);
  const box = el("section", { class: "box themebox" },
    el("h3", {}, el("span", { class: "gr" }, "Χρώμα ·"), (" Внешний вид")),
    el("div", { class: "mut small" }, ("Тема применяется во всех окнах сразу. «Системная» следует за настройками Windows.")));
  const presets = [["system", "Системная", "auto"], ["dark", "Тёмная", "moon"], ["light", "Светлая", "sun"]];
  const seg = el("div", { class: "theme-seg" }, presets.map(([id, label, ic]) =>
    el("button", { class: "seg-btn" + (cur.preset === id ? " on" : ""), "data-preset": id, title: label,
      onclick: async (e) => {
        seg.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b === e.currentTarget));
        cur.preset = id;
        applyTheme({ preset: id, accent: cur.accent });
        box.querySelector(".custom-themes textarea")?.dispatchEvent(new Event("input"));
        const r = await core.try("settings.set", { key: "theme", value: { preset: id, accent: cur.accent } });
        if (r && r.error) toast(r.error, "error");
      } }, iconNode(ic, 14), (label))));
  const swatches = el("div", { class: "swatches", role: "group", "aria-label": ("Акцент") },
    [["", null], ...Object.entries(ACCENTS)].map(([id, a]) => {
      const sw = el("button", {
        class: "swatch" + ((cur.accent || "") === id ? " on" : "") + (id ? "" : " auto"),
        title: id ? (a.label) : ("Авто"), "aria-label": id ? (a.label) : ("Авто"),
        "aria-pressed": (cur.accent || "") === id ? "true" : "false", "data-accent": id,
        onclick: async () => {
          swatches.querySelectorAll(".swatch").forEach((b) => {
            b.classList.toggle("on", b === sw);
            b.setAttribute("aria-pressed", b === sw ? "true" : "false");
          });
          cur.accent = id;
          applyTheme({ preset: cur.preset, accent: id });
          box.querySelector(".custom-themes textarea")?.dispatchEvent(new Event("input"));
          const r = await core.try("settings.set", { key: "theme", value: { preset: cur.preset, accent: id } });
          if (r && r.error) toast(r.error, "error");
        } }, id ? a.letter : "α");
      const color = a || ACCENTS.nous;
      sw.style.setProperty("--swatch-dark", color.dark);
      sw.style.setProperty("--swatch-light", color.light);
      return sw;
    }));
  box.append(el("div", { class: "setrow" }, el("span", { class: "k" }, ("Тема")), seg),
    el("div", { class: "setrow accent-row" }, el("span", { class: "k" }, ("Акцент")), swatches));
  if (advanced) box.append(customThemesUI(cur));
  return box;
}

// Кастомные темы (THEMES §3): выбор, JSON-редактор, сохранение с контраст-гейтом в ядре.
function customThemesUI(cur) {
  const select = el("select", { class: "field small" }, el("option", { value: "" }, ("— нет —")));
  const editor = el("textarea", { class: "field mono", rows: 6, spellcheck: "false" });
  // редактор сразу с шаблоном: пикеры-буквы пишут в него с первого клика, без пустого JSON
  editor.value = JSON.stringify({ name: "Моя тема", base: "dark", vars: {} }, null, 2);
  const status = el("span", { class: "mut small" }, "");
  let themesMap = {};
  const fillEditor = (slug) => {
    const th = slug && themesMap[slug];
    editor.value = JSON.stringify(th ? { name: th.name, base: th.base, vars: th.vars }
      : { name: ("Моя тема"), base: "dark", vars: { "--surface-0": "", "--accent": "" } }, null, 2);
  };
  const refresh = async () => {
    try {
      const list = await core.call("themes.list", {}, 8000);
      themesMap = Object.fromEntries((Array.isArray(list) ? list : []).map((t) => [t.slug, t]));
      select.replaceChildren(el("option", { value: "" }, "— нет —"),
        ...Object.entries(themesMap).map(([slug, t]) => el("option", { value: slug }, t.name)));
      select.value = cur.preset.startsWith("custom:") ? cur.preset.slice(7) : "";
      if (select.value && themesMap[select.value]) fillEditor(select.value);
    } catch (e) { status.textContent = ("Список тем недоступен"); }
  };
  select.addEventListener("change", async () => {
    fillEditor(select.value);
    await core.try("settings.set", { key: "theme", value: { preset: select.value ? "custom:" + select.value : "dark", accent: cur.accent } });
    const c = await core.try("settings.get", {}, 8000);
    if (c && !c.error) applyTheme(c.theme);
  });
  const saveBtn = el("button", { class: "btn", onclick: async () => {
    let payload;
    try { payload = JSON.parse(editor.value); } catch (e) { toast(("Неверный JSON в теме"), "error"); return; }
    // полное слияние поверх базы: ядро проверяет контраст на итоговых значениях
    const base = payload.base === "light" ? "light" : "dark";
    const merged = Object.assign({}, BASE_VARS[base], payload.vars || {});
    const r = await core.try("themes.save", { name: payload.name || "Тема", base, vars: merged }, 8000);
    if (r && r.error) { toast(r.error, "error"); return; }
    toast(("Тема сохранена"), "ok");
    await core.try("settings.set", { key: "theme", value: { preset: "custom:" + r.slug, accent: cur.accent } });
    await refresh();
    const c = await core.try("settings.get", {}, 8000);
    if (c && !c.error) applyTheme(c.theme);
  } }, "Сохранить");
  const delBtn = el("button", { class: "btn ghost", onclick: async () => {
    if (!select.value) return;
    await core.try("themes.delete", { name: select.value }, 8000);
    await core.try("settings.set", { key: "theme", value: { preset: "dark", accent: cur.accent } });
    applyTheme({ preset: "dark", accent: cur.accent });
    await refresh();
  } }, "Удалить");
  refresh();
  // простой режим: интерактивные греческие буквы — каждая окрашена в текущее значение
  // переменной; клик по букве открывает выбор цвета, после выбора буква перекрашивается
  const PICKS = [
    ["--surface-0", "Α", "Фон"], ["--surface-1", "Β", "Карточки"], ["--surface-2", "Γ", "Панели"], ["--surface-3", "Δ", "Тосты"],
    ["--fg", "Ε", "Текст"], ["--mut", "Ζ", "Вторичный"], ["--accent", "Η", "Акцент"], ["--accent-contrast", "Θ", "На акценте"],
    ["--ok", "Ι", "Успех"], ["--warn", "Κ", "Внимание"], ["--err", "Λ", "Ошибка"],
  ];
  const setVar = (key, value) => {
    let payload;
    try { payload = JSON.parse(editor.value); } catch (e) { return; }
    payload.vars = payload.vars || {};
    if (value) payload.vars[key] = value; else delete payload.vars[key];
    editor.value = JSON.stringify(payload, null, 2);
  };
  const pickers = el("div", { class: "var-pickers" }, PICKS.map(([key, letter, label]) => {
    const input = el("input", { class: "var-picker", type: "color", title: (label), "aria-label": (label) });
    const letterEl = el("span", { class: "var-letter", title: (label) + " · " + key }, letter);
    const paint = () => {
      let vars = {};
      try { vars = (JSON.parse(editor.value) || {}).vars || {}; } catch (e) { /* неверный JSON — красим из темы */ }
      input.value = vars[key] || getComputedStyle(document.documentElement).getPropertyValue(key).trim() || "#000000";
      letterEl.style.color = vars[key] || input.value;
    };
    input.addEventListener("input", () => { setVar(key, input.value); paint(); });
    editor.addEventListener("input", paint);
    paint();
    return el("label", { class: "var-pick" }, letterEl, input, el("span", {}, (label)));
  }));
  return el("div", { class: "custom-themes" },
    el("div", { class: "setrow" }, el("span", { class: "k" }, ("Своя тема")), select, saveBtn, delBtn),
    el("div", { class: "setrow" }, pickers),
    el("div", { class: "setrow" }, editor),
    status,
    el("div", { class: "mut small" }, ("Пикеры пишут в JSON ниже; можно править и вручную (name, base, vars — только семантические переменные). Ядро не сохранит тему с контрастом текста ниже 4.5:1.")));
}

function waveSettingsBox(cfg) {
  const values = Object.assign({
    full_width_enabled: true, full_width_duration_s: 3, full_width_amplitude: 1,
    full_width_density: 32, full_width_offset_percent: -3, full_width_front_width: 1.8, full_width_pulse_hz: 1,
    full_width_glow: 10, color: "", music_enabled: true, music_gain: 1, music_glow: 10,
    music_peak_count: 32, music_peak_width: 0.3, music_attack: 0.55, music_release: 0.18,
    ambient_amplitude: 1, ambient_speed: 1,
    cursor_enabled: true, cursor_strength: 11, away_sag_enabled: true,
    away_sag_strength: 7, success_drop_size: 3.4,
    lip_breath_enabled: true, lip_breath_period_s: 2.4, respect_reduced_motion: false,
  }, cfg.island && cfg.island.waves || {});
  const box = el("section", { class: "box wave-settings" });
  const save = async (key, value) => {
    values[key] = value;
    if (!cfg.island) cfg.island = {};
    cfg.island.waves = values;
    const r = await core.try("settings.set", { key: "island.waves." + key, value });
    if (r && r.error) toast(r.error, "error");
  };
  const row = (label, control, hint = "") => el("div", { class: "setrow wave-setting" },
    el("span", { class: "k" }, label), control,
    hint ? el("span", { class: "mut small wave-hint" }, hint) : null);
  const toggle = (label, key, hint) => row(label,
    el("label", { class: "switch" }, el("input", { type: "checkbox", checked: !!values[key], onchange: (e) => save(key, e.target.checked) }), el("i")), hint);
  const range = (label, key, min, max, step, unit = "", hint = "") => {
    const input = el("input", { class: "wave-range", type: "range", min: String(min), max: String(max), step: String(step), value: String(values[key]) });
    const digits = (String(step).split(".")[1] || "").length;
    const output = el("span", { class: "mono small wave-value" }, Number(values[key]).toFixed(digits) + unit);
    input.addEventListener("input", () => { output.textContent = Number(input.value).toFixed(digits) + unit; });
    input.addEventListener("change", () => save(key, Number(input.value)));
    return row(label, el("div", { class: "wave-range-wrap" }, input, output), hint);
  };
  const subhead = (text) => el("h4", { class: "wave-subhead" }, text);
  const colorInput = el("input", { class: "wave-color", type: "color", value: /^#[0-9a-f]{6}$/i.test(values.color) ? values.color : "#7c8cff", title: ("Переопределить цвет волн") });
  colorInput.addEventListener("change", () => save("color", colorInput.value));
  const resetColor = el("button", { class: "btn ghost wave-color-reset", onclick: () => { colorInput.value = "#7c8cff"; save("color", ""); } }, ("Цвет обложки"));
  box.append(
    el("h3", {}, ("Эффекты волн")),
    el("div", { class: "mut small wave-intro" }, ("Эти параметры настраивают полноэкранную волну, музыкальные пики и вспомогательные жидкие эффекты. Изменения применяются сразу.")),
    subhead(("Полноширинная волна при сворачивании")),
    toggle(("Включить волну при сворачивании"), "full_width_enabled", ("Запускать только если в момент сворачивания играет музыка.")),
    range(("Время распространения"), "full_width_duration_s", 0.8, 8, 0.2, " с"),
    range(("Высота пиков"), "full_width_amplitude", 0.2, 1.8, 0.1, "×"),
    range(("Количество пиков"), "full_width_density", 8, 64, 1),
    range(("Смещение волнового фронта"), "full_width_offset_percent", -50, 50, 1, " %", ("От центра островка: − влево, + вправо; значение — процент ширины экрана.")),
    range(("Ширина фронта"), "full_width_front_width", 0.5, 3.5, 0.1, "×"),
    range(("Пульсация пиков"), "full_width_pulse_hz", 0.2, 3, 0.1, " Гц"),
    range(("Свечение"), "full_width_glow", 0, 24, 1),
    row(("Цвет волн"), el("div", { class: "wave-color-wrap" }, colorInput, resetColor), ("Пустое значение использует цвет обложки.")),
    subhead(("Музыкальная волна островка")),
    toggle(("Включить волну музыкального эквалайзера"), "music_enabled"),
    range(("Чувствительность музыкальных пиков"), "music_gain", 0, 2, 0.1, "×"),
    range(("Количество музыкальных пиков"), "music_peak_count", 4, 32, 1),
    range(("Ширина музыкальных пиков"), "music_peak_width", 0.1, 0.8, 0.05, "×"),
    range(("Свечение музыкальной волны"), "music_glow", 0, 24, 1),
    range(("Скорость реакции на усиление"), "music_attack", 0.05, 1, 0.05, "×"),
    range(("Скорость затухания музыкальных пиков"), "music_release", 0.05, 1, 0.05, "×"),
    range(("Амплитуда фоновой волны"), "ambient_amplitude", 0, 3, 0.1, "×"),
    range(("Скорость фонового колебания"), "ambient_speed", 0.2, 3, 0.1, "×"),
    subhead(("Жидкие реакции")),
    toggle(("Реакция на курсор"), "cursor_enabled"),
    range(("Высота реакции на курсор"), "cursor_strength", 0, 24, 1),
    toggle(("Провисание, когда пользователя нет"), "away_sag_enabled"),
    range(("Сила провисания"), "away_sag_strength", 0, 18, 1),
    range(("Размер капли успешного действия"), "success_drop_size", 1, 8, 0.1, " px"),
    subhead(("Анимация полоски")),
    toggle(("Пульсация полоски при музыке"), "lip_breath_enabled"),
    range(("Период пульсации полоски"), "lip_breath_period_s", 0.5, 6, 0.1, " с"),
    toggle(("Отключать эффекты при системном «уменьшении движения»"), "respect_reduced_motion"),
    el("div", { class: "row2 end" }, el("button", { class: "btn ghost", onclick: async () => { await core.try("settings.reset", { key: "island.waves" }); renderSettings(); } }, ("Сбросить параметры волн"))));
  return box;
}

// «Островок: что показывать» — те же переключатели, что и в режиме ✎ в самом островке.
const PARTS_KEYS = new Set(["parts", "hidden_tabs", "hidden_tools", "visual_layout", "layout", "panel_layout"]);

const islandPartsBox = islandEditor;

const GENDER = { "м": "мужской", "ж": "женский" };

// Будильник: мелодия из стандартных звуков Windows, громкость, повторы и тост
// на экране входа. Обычные настройки — без поиска по расширенному списку.
function alarmBox(cfg) {
  const cfgA = cfg.alarm || {};
  const cfgT = cfg.timer || {};
  const box = el("section", { class: "box alarmbox" },
    el("h3", {}, el("span", { class: "gr", title: "Ὕπνος — бог сна" }, "Ὕπνος ·"), (" Будильник и таймер")));
  const body = el("div", { class: "settings-overview" });
  box.append(body);
  (async () => {
    const info = await core.try("alarm.melodies", {}, UI_TIMEOUT);
    if (!box.isConnected) return;
    const melodies = (info && info.melodies) || [];
    if (!melodies.length) {
      body.replaceChildren(el("div", { class: "mut small" }, ("Мелодии не найдены — положите файлы в папку звуков")));
      return;
    }
    const save = async (key, value) => {
      const r = await core.try("settings.set", { key, value });
      if (r && r.error) toast(r.error, "error"); else toast(("Сохранено: ") + key, "ok");
    };
    // стандартные мелодии различимы по имени, свои - без расширения
    const niceName = (f) => {
      const base = f.replace(/\.(wav|mp3|wma|m4a)$/i, "");
      const m = base.toLowerCase().match(/^(alarm|ring|notify)(\d+)$/);
      if (m) return { alarm: "Стандартный ", ring: "Звонок ", notify: "Уведомление " }[m[1]] + parseInt(m[2], 10);
      return { chimes: "Перезвон", chord: "Аккорд", ding: "Сигнал" }[base.toLowerCase()] || base;
    };
    const folder = () => el("button", { class: "icon square", type: "button", title: ("Открыть папку с мелодиями"),
      onclick: () => invoke("open_folder", { path: info.sounds_dir || "" }) }, iconNode("folder", 16));
    const melodySelect = (key, current, label) => {
      const select = el("select", { class: "field", "aria-label": label },
        melodies.map((f) => el("option", { value: f, selected: f === current }, niceName(f))));
      select.onchange = () => save(key, select.value);
      return select;
    };
    // числовые поля сохраняются по мере ввода (с дебаунсом) и по change — иначе
    // значение терялось, если не увести фокус с поля перед срабатыванием будильника
    const numberSave = (input, key, max) => {
      const commit = () => {
        const v = Math.max(0, Math.min(max, Number(input.value) || 0));
        input.value = String(v);
        save(key, v);
      };
      let timer = null;
      input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(commit, 500); });
      input.addEventListener("blur", () => { clearTimeout(timer); commit(); });
      input.addEventListener("keydown", (e) => { if (e.key === "Enter") { clearTimeout(timer); commit(); } });
    };
    const volume = (value, label, key) => {
      const input = el("input", { class: "field small", type: "number", min: 0, max: 100,
        value: String(value ?? 70), "aria-label": label });
      numberSave(input, key, 100);
      return input;
    };
    const repeats = (value, label, key, max) => {
      const input = el("input", { class: "field small", type: "number", min: 1, max: String(max),
        value: String(value ?? 1), "aria-label": label });
      numberSave(input, key, max);
      return input;
    };
    body.replaceChildren(
      el("label", { class: "row" }, ("Мелодия будильника"),
        el("span", { class: "row melody-pick" }, melodySelect("alarm.melody", cfgA.melody || "Kalimbells.mp3", ("Мелодия будильника")), folder())),
      el("label", { class: "row" }, ("Громкость будильника"), volume(cfgA.volume, ("Громкость будильника"), "alarm.volume")),
      el("label", { class: "row" }, ("Повторов будильника"),
        repeats(cfgA.repeats, ("Повторов мелодии будильника"), "alarm.repeats", 20),
        el("span", { class: "mut small" }, ("0 — играть, пока не остановите"))),
      el("div", { class: "mut small", style: { gridColumn: "1 / -1", marginTop: "10px" } }, ("Звук таймера")),
      el("label", { class: "row" }, ("Мелодия таймера"),
        el("span", { class: "row melody-pick" }, melodySelect("timer.melody", cfgT.melody || "Kalimbells.mp3", ("Мелодия таймера")), folder())),
      el("label", { class: "row" }, ("Громкость таймера"), volume(cfgT.volume, ("Громкость таймера"), "timer.volume")),
      el("label", { class: "row" }, ("Повторов таймера"),
        repeats(cfgT.repeats, ("Повторов мелодии таймера"), "timer.repeats", 5),
        el("span", { class: "mut small" }, ("1–5"))));
  })();
  return box;
}

function voiceBox(advanced = false) {
  const box = el("section", { class: "box voicebox", "data-advanced": String(advanced) }, el("h3", {}, el("span", { class: "gr", title: "Музы — богини голоса и песни" }, "Μοῦσα ·"), (" Голос Эйдоса")), el("div", { class: "mut small" }, ("Загружаю голоса…")));
  refreshVoices(box);
  return box;
}

async function refreshVoices(box, note) {
  const info = await core.try("voice.voices", {}, UI_TIMEOUT);
  if (!box.isConnected && A.tab !== "settings") return;
  drawVoices(box, info, note);
}

function parseLexicon(text) {
  const entries = {};
  text.split("\n").forEach((line) => {
    const separator = line.indexOf("=");
    if (separator <= 0) return;
    const key = line.slice(0, separator).trim();
    const value = line.slice(separator + 1).trim();
    if (key && value) entries[key] = value;
  });
  return entries;
}

function voiceGroup(info, group, current, pick, install) {
  const active = info.engine === group.engine;
  const chosen = current[String(group.setting || "").split(".")[1]] || "";
  const voices = group.voices && group.voices.length
    ? group.voices
    : [{ id: "", name: ("Голос по умолчанию"), gender: "", note: "" }];
  const cards = voices.map((voice) => {
    const selected = active && (voice.id === chosen || (!chosen && voices.length === 1));
    const card = el("button", { class: "vcard" + (selected ? " on" : ""), disabled: !group.available, title: voice.id || "" },
      el("b", {}, voice.name),
      el("span", { class: "mut small" }, [GENDER[voice.gender] && (GENDER[voice.gender]), voice.note].filter(Boolean).join(" · ") || " "));
    card.addEventListener("click", () => pick(group.engine, voice.id, card));
    return card;
  });
  return el("div", { class: "vgroup" + (active ? " active" : "") + (group.available ? "" : " off"),
    role: "group", "aria-label": group.title || ("Голос") },
    group.available ? null : el("div", { class: "vreason small" }, el("span", {}, group.reason || "недоступен"),
      group.installable ? el("button", { class: "btn ghost", onclick: () => install(group) }, ("Установить")) : null),
    el("div", { class: "vcards" }, cards));
}

function drawVoices(box, info, note) {
  const title = el("h3", {}, el("span", { class: "gr", title: "Музы — богини голоса и песни" }, "Μοῦσα ·"), (" Голос Эйдоса"));
  if (!info || info.error || !Array.isArray(info.engines)) {
    box.replaceChildren(title, el("div", { class: "warn" }, ("Голоса недоступны: ") + ((info && info.error) || ("нет связи с ядром"))));
    return;
  }
  const cur = info.current || {};
  const status = el("div", { class: "vstatus small" + (note && note.error ? " warn" : " mut") }, (note && (note.error || note.text)) || ("Нажмите на голос — он включится и скажет пример фразы."));
  let busy = false;
  const setStatus = (text, bad) => { status.textContent = text; status.className = "vstatus small " + (bad ? "warn" : "mut"); };
  const runVoiceAction = async (message, action, resultNote) => {
    if (busy) return;
    busy = true;
    setStatus(message);
    try {
      const result = await action();
      refreshVoices(box, resultNote(result));
    } finally {
      busy = false;
    }
  };
  const pick = async (engine, voice, card) => {
    if (busy) return;
    box.querySelectorAll(".vcard").forEach((n) => n.classList.toggle("busy", n === card));
    return runVoiceAction(
      engine === "off" ? ("Выключаю голос…") : ("Включаю голос… В первый раз модель скачивается — это может занять минуту."),
      () => core.try("voice.apply", { engine, voice, sample: true }, 600000),
      (result) => {
        const ok = result && !result.error && result.ok !== false;
        return ok ? { text: engine === "off" ? ("Голосовые ответы выключены.") : ("Готово, голос сохранён.") }
          : { error: ("Не получилось: ") + ((result && result.error) || ("нет ответа от ядра")) };
      });
  };
  const install = (g) => runVoiceAction(
    ("Устанавливаю ") + g.title + ("… Это занимает 1–3 минуты."),
    () => core.try("voice.install", { engine: g.engine }, 960000),
    (result) => result && result.ok
      ? { text: g.title + (" установлен — выберите голос.") }
      : { error: ("Установка не удалась: ") + ((result && (result.error + (result.log ? " — " + result.log.slice(-300) : ""))) || ("нет ответа")) });
  const rate = Number(info.rate || 1);
  const speed = el("input", { type: "range", min: "0.5", max: "2", step: "0.05", value: String(rate), class: "vspeed" });
  const speedLabel = el("span", { class: "mono small" }, rate.toFixed(2) + "×");
  speed.addEventListener("input", () => { speedLabel.textContent = Number(speed.value).toFixed(2) + "×"; });
  speed.addEventListener("change", async () => {
    await core.try("voice.apply", { rate: Number(speed.value), sample: true, text: ("Так я говорю с новой скоростью.") }, 600000);
  });
  const groups = info.engines.map((group) => voiceGroup(info, group, cur, pick, install));
  const lexText = el("textarea", { class: "field mono vlex", rows: 5, spellcheck: false, placeholder: ("ГПУ = видеокарта\nKubernetes = кубернетес") });
  lexText.value = Object.entries(info.lexicon || {}).map(([k, v]) => k + " = " + v).join("\n");
  const probe = el("input", { class: "field vprobe", value: ("Давление 760 мм рт. ст., ветер 5 м/с, NVIDIA RTX 4050, т.е. всё ок.") });
  const heard = el("div", { class: "mut small vheard" });
  const lexBox = el("div", { class: "vlexbox" },
    el("h4", {}, ("Словарь произношения")),
    el("div", { class: "mut small" }, ("Каждая строка: слово = как читать. Сокращения, единицы и английские слова уже читаются сами — сюда только то, что звучит неверно.")),
    lexText,
    el("div", { class: "row2" },
      el("button", { class: "btn", onclick: async () => {
        const d = parseLexicon(lexText.value);
        const r = await core.try("settings.set", { key: "voice.lexicon", value: d });
        heard.textContent = r === undefined || r === null ? ("Не удалось сохранить словарь") : ("Словарь сохранён: ") + Object.keys(d).length + (" зап.");
      } }, ("Сохранить словарь"))),
    el("div", { class: "row2 vprobe-row" }, probe,
      el("button", { class: "btn ghost", onclick: async () => {
        const r = await core.try("voice.preview", { text: probe.value });
        heard.textContent = r && r.text ? ("Прочитает: ") + r.text : "—";
      } }, ("Как прочитает")),
      el("button", { class: "btn ghost", onclick: () => core.try("voice.say", { text: probe.value }) }, ("Прослушать"))),
    heard);
  box.replaceChildren(title,
    el("div", { class: "row2 vcontrols" }, el("span", {}, ("Скорость речи")), speed, speedLabel,
      el("button", { class: "btn ghost", onclick: () => core.try("voice.say", { text: ("Проверка голоса. Раз, два, три.") }) }, ("Прослушать")),
      el("button", { class: "btn ghost", onclick: () => core.try("voice.stop") }, ("Стоп")),
      info.engine === "off" ? el("span", { class: "tag warn" }, ("голос выключен")) : el("button", { class: "btn ghost", onclick: () => pick("off", "", null) }, ("Выключить голос"))),
    status, ...groups, ...(box.dataset.advanced === "true" ? [lexBox,
      el("div", { class: "mut small" }, ("Можно и голосом: «Эйдос, говори мужским голосом», «включи голос Байя», «говори помедленнее», «произноси ГПУ как видеокарта»."))] : []));
}

function showSelftest(r) {
  const checks = (r && (r.checks || r.results)) || [];
  const box = el("section", { class: "box selftest" }, el("h3", {}, ("Самопроверка")),
    r && r.error ? el("div", { class: "warn" }, r.error) : null,
    (Array.isArray(checks) ? checks : Object.entries(checks).map(([name, v]) => Object.assign({ name }, typeof v === "object" ? v : { ok: !!v }))).map((c) =>
      el("div", { class: "setrow" }, el("span", { class: "tag " + (c.ok ? "ok" : c.warn ? "warn" : "err") }, c.ok ? "OK" : c.warn ? ("ВНИМ.") : ("ОШИБКА")), el("span", { class: "k" }, c.name), el("span", { class: "mut small" }, c.detail || c.message || ""))));
  const page = main.querySelector(".page");
  const old = page.querySelector(".selftest");
  if (old) old.replaceWith(box); else page.children[1].after(box);
}

// ------------------------------------------------------------------ scenario question

function showAsk(d) {
  const old = document.querySelector(".scn-ask");
  if (old) old.remove();
  if (!d || d.state === "done") return;
  const input = el("input", { class: "field", placeholder: ("Ваш ответ… (можно и голосом)") });
  let box = null;
  const send = async (text, skip = false) => {
    const r = await core.try("scenarios.answer", { text, skip });
    if (r && r.ok === false) toast(("Сценарий уже не ждёт ответа"), "error");
    if (box) box.remove();
  };
  input.addEventListener("keydown", (e) => { if (e.key === "Enter" && input.value.trim()) send(input.value.trim()); });
  box = el("div", { class: "scn-ask" },
    el("div", { class: "k small" }, ("💬 Сценарий спрашивает → ") + "{" + (d.var || "answer") + "}"),
    el("div", { class: "q" }, d.question || ""),
    d.choices && d.choices.length ? el("div", { class: "row2 wrap" }, d.choices.map((c) => el("button", { class: "btn", onclick: () => send(c) }, c))) : null,
    el("div", { class: "row2" }, input,
      el("button", { class: "btn primary", onclick: () => { if (input.value.trim()) send(input.value.trim()); } }, ("Ответить")),
      el("button", { class: "btn ghost", title: ("Взять значение по умолчанию"), onclick: () => send("", true) }, ("Пропустить")),
      el("button", { class: "btn danger", onclick: () => { core.try("scenarios.stop", {}); box.remove(); } }, "Стоп")));
  document.body.append(box);
  setTimeout(() => input.focus(), 60);
}

// ------------------------------------------------------------------ wiring

// Фон Γλῶτта: бегущие греческие слова мифов и философов в цвете темы
// (design/bg-preview.html — превью). Дорожки не пересекаются, размеры 0.5×–3×.
const BG_WORDS = ["εἶδος", "Νοῦς", "Λόγος", "Ἀλήθεια", "Μνήμη", "Κόσμος", "Ἀρετή", "Φύσις", "Τύχη", "Μοῖρα",
  "Ὕπνος", "Ἔρως", "Θέμις", "Μοῦσα", "Χάος", "Σοφία", "Γνῶσις", "Δύναμις", "Μίμησις",
  "Θάλασσα", "Πῦρ", "Ἀκάδημα", "Λύκειον", "Στοά", "Προμηθεύς", "Ὠκεανός", "Ἀθήνη", "Ἀπόλλων"];

function buildWordField() {
  const field = el("div", { class: "word-field", "aria-hidden": "true" });
  const laneCount = Math.max(5, Math.min(9, Math.round((window.innerHeight || 900) / 125)));
  const laneH = 100 / laneCount;
  const pool = BG_WORDS.slice().sort(() => Math.random() - 0.5);
  for (let r = 0; r < laneCount; r++) {
    const row = el("div", { class: "row" });
    row.style.top = (r * laneH) + "%";
    row.style.height = laneH + "%";
    let half = "", i = r, width = 0;
    const target = Math.max(1400, (window.innerWidth || 1200) * 1.25);
    while (width < target && i < 500) {
      const w = pool[i % BG_WORDS.length];
      i += 3;
      const sc = 0.5 + Math.random() * 2.5;
      const op = (0.06 + Math.random() * 0.06).toFixed(2);
      const gap = Math.round(70 + Math.random() * 220);
      half += `<span style="font-size:${Math.round(18 * sc)}px;opacity:${op};margin-right:${gap}px">${w}</span>`;
      width += 18 * sc * w.length * 0.62 + gap;
    }
    row.innerHTML = half + half; // дубль половины → бесшовный translateX(-50%)
    row.style.animationDuration = Math.round(80 + Math.random() * 70) + "s";
    row.style.animationDelay = (-Math.random() * 120).toFixed(0) + "s";
    field.append(row);
  }
  return field;
}

// --- выпадающие списки в стиле интерфейса: нативный select скрыт внутри обёртки
// и продолжает держать значение/события change, попап рисуем сами (стеклянная карточка,
// клавиатура, клик вне закрывает). Улучшаются select.field и select.modelpick.
let cselOpen = null; // { sel, wrap, pop, opts, hl }

function cselSyncLabel(sel) {
  const wrap = sel.closest(".csel-wrap");
  if (wrap) wrap.querySelector(".csel-label").textContent = sel.selectedOptions[0] ? sel.selectedOptions[0].textContent : "";
}

function cselClose() {
  if (!cselOpen) return;
  if (cselOpen.cleanup) cselOpen.cleanup();
  cselOpen.pop.remove();
  cselOpen.wrap.classList.remove("open");
  cselOpen = null;
}

function cselToggle(sel, wrap) {
  if (cselOpen && cselOpen.sel === sel) { cselClose(); return; }
  cselClose();
  const opts = [...sel.options];
  let hl = Math.max(0, opts.findIndex((o) => o.selected));
  const pop = el("div", { class: "csel-pop", role: "listbox" });
  const paint = () => pop.replaceChildren(...opts.map((o, idx) => {
    const b = el("div", { class: "csel-opt" + (idx === hl ? " hl" : "") + (o.selected ? " on" : "") + (o.disabled ? " dis" : ""),
      role: "option", "aria-selected": o.selected ? "true" : "false" }, o.textContent,
      o.selected ? el("span", { class: "csel-ck" }, "✓") : null);
    if (!o.disabled) b.addEventListener("click", () => {
      if (sel.value !== o.value) { sel.value = o.value; sel.dispatchEvent(new Event("change", { bubbles: true })); }
      cselClose();
      wrap.focus();
    });
    return b;
  }));
  paint();
  document.body.append(pop);
  cselOpen = { sel, wrap, pop, opts, hl };
  wrap.classList.add("open");
  const place = () => {
    const r = wrap.getBoundingClientRect();
    const pw = pop.offsetWidth, ph = pop.offsetHeight;
    // попап центрируется на триггере (узкие пилюли не «уезжают» вбок) и прижимается к краям экрана
    let left = r.left + r.width / 2 - pw / 2;
    left = Math.max(8, Math.min(left, window.innerWidth - pw - 8));
    let top = r.bottom + 6;
    if (top + ph > window.innerHeight - 8) top = Math.max(8, r.top - ph - 6);
    pop.style.left = left + "px";
    pop.style.top = top + "px";
    pop.style.minWidth = Math.max(160, r.width) + "px";
  };
  place();
  const cleanup = () => { window.removeEventListener("scroll", cselClose, true); window.removeEventListener("resize", cselClose); };
  cselOpen.cleanup = cleanup;
}

function enhanceSelect(sel) {
  const wrap = document.createElement("span");
  wrap.className = ("csel-wrap " + sel.className).trim();
  wrap.tabIndex = 0;
  sel.className = "csel-host";
  sel.before(wrap);
  wrap.append(sel);
  const label = el("span", { class: "csel-label" });
  wrap.append(label);
  // у пикера модели стрелка — иконка в самой пилюле, второй шеврон сюда не нужен
  if (!sel.closest(".modelpick-wrap")) wrap.append(el("i", { class: "csel-chev" }));
  const d = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value");
  Object.defineProperty(sel, "value", {
    get() { return d.get.call(sel); },
    set(v) { d.set.call(sel, v); cselSyncLabel(sel); },
  });
  cselSyncLabel(sel);
  // пересланный label-активацией клик по скрытому select гасим: preventDefault не даёт
  // открыться нативному попапу, а триггер игнорирует это событие — иначе toggle дважды
  sel.addEventListener("click", (e) => e.preventDefault());
  // триггер: сама обёртка, а для пикера модели — пилюля вокруг него; stopPropagation
  // не даёт глобальному «клик вне — закрыть» закрыть только что открытый попап
  const trigger = sel.closest(".modelpick-wrap") || wrap;
  trigger.addEventListener("click", (e) => {
    if (e.target.classList && e.target.classList.contains("csel-host")) return;
    e.stopPropagation();
    cselToggle(sel, wrap);
  });
  wrap.addEventListener("keydown", (e) => {
    if (cselOpen && cselOpen.sel === sel) {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const dir = e.key === "ArrowDown" ? 1 : -1;
        do { cselOpen.hl = (cselOpen.hl + dir + cselOpen.opts.length) % cselOpen.opts.length; }
        while (cselOpen.opts[cselOpen.hl].disabled);
        const pop = cselOpen.pop;
        [...pop.children].forEach((c, idx) => c.classList.toggle("hl", idx === cselOpen.hl));
        return;
      }
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        const o = cselOpen.opts[cselOpen.hl];
        if (!o.disabled) { if (sel.value !== o.value) { sel.value = o.value; sel.dispatchEvent(new Event("change", { bubbles: true })); } }
        cselClose();
        return;
      }
    }
    if (e.key === "Enter" || e.key === " " || (e.key === "ArrowDown" && !cselOpen)) { e.preventDefault(); cselToggle(sel, wrap); }
    if (e.key === "Escape") cselClose();
  });
}

function enhanceSelects(root = document) {
  for (const sel of root.querySelectorAll("select.field, select.modelpick")) {
    if (sel.dataset.csel) continue;
    sel.dataset.csel = "1";
    enhanceSelect(sel);
  }
}

export function mountApp() {
  document.body.classList.add("view-app");
  // Отладка окна приложения в терминал ядра: штамп сборки + адрес.
  // Свои штампы у островка и окна приложения разные — сразу видно свежесть каждого.
  const APP_BUILD = "app-2026-11-19-agent-cards";
  const DEBUG_LOGS = false; // диагностика: true - события окна в консоль и терминал ядра
  const appLog = (m) => {
    if (!DEBUG_LOGS) return;
    const line = `[${APP_BUILD}] ${m}`;
    try { console.log(line); } catch (_) { /* DevTools закрыт */ }
    try { invoke("js_log", { message: line }); } catch (_) { /* браузер без Tauri */ }
  };
  appLog("окно приложения открыто: " + location.href);
  // Фон-слова (5-9 бесконечных слоёв) замораживаются на время прокрутки любой страницы:
  // композитор занят только скроллом, ленты дорисовываются через 200 мс после останова.
  let bgStillT = 0;
  document.addEventListener("scroll", () => {
    document.body.classList.add("bg-still");
    clearTimeout(bgStillT);
    bgStillT = setTimeout(() => document.body.classList.remove("bg-still"), 200);
  }, { capture: true, passive: true });
  nav = el("nav", { class: "nav" }, TABS.map((tab) => el("button", { "data-tab": tab.id, title: (tab.myth), onclick: () => setTab(tab.id) }, el("span", { class: "ic" }, iconNode(tab.icon, 18)), el("span", {}, (tab.name)))));
  main = el("main", { class: "main" });
  document.body.append(el("div", { class: "frame" }, buildWordField(), titlebar(), el("div", { class: "body" }, nav, main)));
  // списки в стиле интерфейса: следим за перерисовками страниц и улучшаем новые select-ы
  enhanceSelects();
  new MutationObserver(() => {
    enhanceSelects();
    // попап, чья обёртка ушла вместе с пересобранной страницей, висеть не должен
    if (cselOpen && !cselOpen.wrap.isConnected) cselClose();
  }).observe(document.body, { childList: true, subtree: true });
  document.addEventListener("click", (e) => { if (cselOpen && !e.target.closest(".csel-wrap, .csel-pop")) cselClose(); });
  listen("main-tab", (tab) => setTab(tab || "chat"));
  listen("emergency-stop", stopAgent);
  core.on("core.connected", () => { A.online = true; appLog("ядро подключено, порт " + (core.info?.port || "?")); updateStatus(); setTab(A.tab); });
  core.on("core.lost", () => { A.online = false; appLog("связь с ядром потеряна"); updateStatus(); });
  core.on("core.waiting", (info) => {
    A.online = false; updateStatus();
    if (!main.firstChild) main.replaceChildren(el("div", { class: "page" }, el("div", { class: "empty" }, ("Жду ядро… ") + ((info && info.error) || ""))));
  });
  core.on("agent.state", (d) => { A.state = d.state || "idle"; A.label = d.label || ""; updateStatus(); if (A.tab === "chat") renderChatSoft(); });
  core.on("agent.delta", (d) => { A.live += d.text || ""; if (A.tab === "chat") renderChatSoft(); });
  core.on("agent.delta_reset", () => { A.live = ""; });
  core.on("agent.step", (d) => {
    const i = A.steps.findIndex((s) => s.id === d.id);
    if (i >= 0) {
      const prev = A.steps[i];
      if (d.status !== "running" && d.ms == null && prev.t0) d.ms = Date.now() - prev.t0;
      A.steps[i] = Object.assign(prev, d);
    } else A.steps.push(Object.assign({ t0: Date.now() }, d));
    if (A.tab === "chat") renderChatSoft();
  });
  core.on("agent.message", (d) => {
    if (d.chat_id && A.chat && d.chat_id !== A.chat) return;
    if (d.chat_id) A.chat = d.chat_id;
    if (d.role === "user" && A.messages.length && A.messages[A.messages.length - 1].role === "user" && A.messages[A.messages.length - 1].text === d.text) return;
    A.messages.push(d);
    if (d.role === "assistant") A.live = "";
    if (A.tab === "chat") renderChatSoft();
  });
  core.on("agent.chats", () => { if (A.tab === "chat") renderChat(); });
  core.on("router.status", () => { if (A.tab === "models") renderModels(); else if (A.tab === "chat" && A.modelPickerFill && document.querySelector(".modelpick") && document.activeElement?.className !== "modelpick") A.modelPickerFill(); });
  core.on("scenario.run", (d) => { if (A.tab === "scenarios") scenarioEvent("run", d); });
  core.on("scenario.step", (d) => { if (A.tab === "scenarios") scenarioEvent("step", d); });
  core.on("scenario.vars", (d) => { if (A.tab === "scenarios") scenarioEvent("vars", d); });
  core.on("scenario.ask", showAsk);
  core.on("core.connected", async () => { const r = await core.try("scenarios.question", {}); if (r && r.question) showAsk(r.question); });
  core.on("island.card", (c) => { if (document.hasFocus() && c.kind === "error") toast(c.title + (c.text ? ": " + c.text : ""), "error"); });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && A.state !== "idle") stopAgent(); });
  setInterval(() => { for (const n of document.querySelectorAll(".ms.live")) n.textContent = fmtMs(Date.now() - Number(n.dataset.t0)); }, 200);
  updateStatus();
  setTab(new URLSearchParams(location.search).get("tab") || "chat");
}
