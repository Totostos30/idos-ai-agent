// Остров Эйдоса: «живая» капсула сверху экрана, которая перетекает между состояниями:
// покой, музыка, агент думает/действует/говорит, подтверждение, таймер, запись экрана, командная строка,
// раскрытая панель с виджетами. Уведомления (карточки) выплывают под капсулой.
import { core } from "./rpc.js";
import { clipboardText, timerSnapshot, invalidateBar, barItem } from './island-actions.js';
import { invoke, listen, el, fmtTime, inTauri, micIcon, setMicState } from "./shell.js";
import { Mic } from "./voice.js";
import { createNous } from "./nous.js";
import { iconNode } from "./icons.js";
import { entries, shown, gridRegion } from "./island-layout.js";
import { panelSize } from "./island-panel.js";
import { timerSeconds } from "./island-motion.js";
import { Fluid } from "./fluid.js";
import { PARTS, TAB_LIST, TOOL_LIST, partOn, listOn, weatherDestination, partValues, RESET_VALUES, applyValues } from "./parts.js";

// видна ли часть интерфейса (настраивается в панели кнопкой ✎ или в настройках)
const AUTOMATIC_PARTS = new Set(["music_cover","music_title","music_progress","music_controls","lyrics","agent_steps","agent_stop","reply_text","mic_meter"]);
const on = (key) => key!=='battery_percent' && (AUTOMATIC_PARTS.has(key) || partOn(S.cfg.island, key));

const icon = (name, size = 15) => iconNode(name, size);

// Значения ниже приходят из настроек и из метаданных трека (обложка/акцент): перед записью
// в CSS-переменную их нужно привести к безопасному виду, иначе строка вроде "url(...)" или
// "red; background:url(...)" уедет в стиль как есть.
const cssColor = (value) => {
  const text = String(value ?? "").trim();
  return /^#[0-9a-f]{3,8}$/i.test(text) || /^(rgb|rgba|hsl|hsla)\([\d\s.,%/-]+\)$/i.test(text) ? text : "";
};
const cssUrl = (value) => {
  const text = String(value ?? "").trim();
  return /^(https?:|data:image\/|blob:|file:|\/|\.)/i.test(text) && !/["'()\\\s]/.test(text) ? text : "";
};

const S = {
  cfg: { island: {}, hotkeys: {} },
  coreStarting: true, // с загрузки страницы до первого core.connected: капсула «Ядро запускается» вместо иконок
  agent: { state: "idle", label: "", text: "", steps: [], run: null, confirm: null, lastReply: "" },
  media: { active: false },
  bands: new Array(12).fill(0),
  lyric: "",
  timers: new Map(),
  alarms: [],
  rec: { recording: false },
  obs: {},
  cards: [],
  mic: { state: "idle", level: 0 },
  bar: { open: false, text: "", items: [], sel: 0 },
  expanded: false,
  pinned: false,
  forceTuck: false,
  tab: "now",
  clip: [],
  clipExpanded: null,
  status: {},
  weather: {},
  online: false,
  flash: 0,
  away: false,
  hover: false,
  stick: false,
  musicView: "auto",
  kbd: {},
  privacy: {},
  sysmon: {},
  calendar: {},
  downloads: {},
  ticker: {},
  mixer: {},
  notes: [],
  focus: null,
  sleep: null,
  editMode: "parts",
  capsuleDetail: null,
};

const panelScroll=new Map();
let root, isl, cardsBox, fluid, lip, leaveTimer = null, barTimer = null;
let clipLoadRequest = 0, clipOpenRequest = 0, barRequest = 0;
try { S.focus = JSON.parse(localStorage.getItem("idos.focus") || "null"); } catch (e) { /* пусто */ }
// автоскрытие: полоска → (навели) капсула → (держишь курсор) большая панель
let quietSince = Date.now(), tuckTimer = null, peeked = false;
const mic = new Mic((st) => { S.mic = st; document.querySelectorAll("button.mic").forEach((b) => setMicState(b, st)); if (st.state === "error") pushCard({ title: ("Микрофон"), text: st.text, kind: "error" }); render(); });

// ------------------------------------------------------------------ mode selection

const BUSY = new Set(["thinking", "working", "acting", "speaking", "searching", "waiting", "stopping", "answering"]);

function mode() {
  if (S.bar.open) return "bar";
  if (S.agent.confirm) return "confirm";
  if (S.mic.state === "listening" || S.mic.state === "transcribing") return "mic";
  // Работа агента и его ответ важнее раскрытой панели: запрос из плашки при
  // закреплённом островке обязан показывать карточки шагов и финальный ответ.
  if (BUSY.has(S.agent.state)) return S.agent.text && S.agent.state === "speaking" ? "reply" : "agent";
  if (S.agent.showReply) return "reply";
  if (S.expanded || S.pinned) return "panel";
  if (S.rec.recording) return "rec";
  if (runningTimers().length) return "timer";
  // ПКМ переключает вид капсулы: musicView "normal" показывает обычный островок во время музыки
  if (S.media.active && S.media.title && S.musicView !== "normal") return "music";
  return "idle";
}

const runningTimers = () => [...S.timers.values()].filter((t) => t.state === "running");
const timerLeft = timerSeconds;

// ------------------------------------------------------------------ rendering

// Знак Νοῦς вместо орба-персонажа (гайдбук §12): морфинг-движок, состояние → set().
// 27px — в 1.5 раза крупнее прежних 18: логотип заметнее в капсуле (просьба юзера).
const nous = createNous({ size: 27, getLevel: () => S.mic.level || 0 });
const nousBig = createNous({ size: 22, getLevel: () => S.mic.level || 0 });

function nousState() {
  if (S.mic.state === "transcribing") return "transcribing";
  if (S.mic.state === "listening") return "listen";
  if (S.agent.confirm) return "waiting";
  const a = S.agent.state;
  if (a === "acting" || a === "working") return "working";
  if (["thinking", "searching", "speaking", "idle"].includes(a)) return a;
  return "idle";
}

function orb(extra = "") {
  const big = extra.includes("big");
  const inst = big ? nousBig : nous;
  inst.set(nousState());
  // В редакторных превью (S.editorPreview) узел движка один на всё приложение:
  // отдаём статичный клон, иначе превью палитры крадут живой узел у островка.
  const node = S.editorPreview ? inst.el.cloneNode(true) : inst.el;
  return el("span", { class: "orb nous-wrap " + extra }, node);
}

// SVG-эквалайзеры (eq/eq-ring) удалены — визуализатор будет переделан заново
// на тех же данных: S.bands приходят из события media.levels.

function syncLyric() {
  const data=S.lyricsData;
  if(!data)return;
  const pos=S.media.position||0;
  const line=(data.lines||[]).filter(l=>l.t<=pos).at(-1);
  S.lyric=line?.text||'';
}
async function loadTrackLyrics(force=false) {
  const key=S.media.track_id||[S.media.app,S.media.artist,S.media.title].join('|');
  if(!S.media.active||!S.media.title)return;
  if(!force&&S.lyricsKey===key)return;
  S.lyricsKey=key;S.lyricsData=null;S.lyric='';
  const data=await core.try('media.lyrics',{force},30000);
  if(S.lyricsKey!==key)return;
  S.lyricsData=data&&!data.error?data:{missing:true};syncLyric();render();
}

function cover(size = "s") {
  const src = S.media.cover;
  return el("span", { class: "cover " + size, style: src ? { backgroundImage: "url(" + JSON.stringify(src) + ")" } : {} },
    src ? null : icon("music"));
}

// Ядро присылает батарею объектом { percent, charging, saver, no_battery }; старые версии — числом.
function batInfo() {
  const st = S.status || {};
  let b = st.battery;
  if (b === undefined || b === null) return null;
  if (typeof b !== "object") b = { percent: b, charging: st.charging };
  if (b.no_battery || b.percent === undefined || b.percent === null) return null;
  const p = Number(b.percent);
  if (!Number.isFinite(p)) return null;
  return { percent: Math.max(0, Math.min(100, Math.round(p))), charging: !!b.charging, saver: !!b.saver };
}

// Часы «ЧЧ:ММ» — элементом, а не HTML-строкой: el() вставляет строки как текст,
// из-за чего в раскрытой панели виднелась разметка. Пульс двоеточия — .clock .colon.
function clockNode() {
  const d = new Date();
  return el("span", { class: "clock", "data-tick": "clock" },
    String(d.getHours()).padStart(2, "0"),
    el("span", { class: "colon" }, ":"),
    String(d.getMinutes()).padStart(2, "0"));
}

// Тиковые обновления панели «Сейчас»: правка существующих узлов вместо пересборки DOM,
// чтобы живой элемент скролла не сносился под колесом (см. фикс прокрутки).
function tickNow() {
  if (!isl || !["panel", "agent", "idle"].includes(isl.dataset.mode)) return;
  const d = new Date();
  const hh = String(d.getHours()).padStart(2, "0"), mm = String(d.getMinutes()).padStart(2, "0");
  isl.querySelectorAll('[data-tick="clock"]').forEach((n) => {
    if (n.firstChild && n.firstChild.nodeValue !== hh) n.firstChild.nodeValue = hh;
    if (n.lastChild && n.lastChild.nodeValue !== mm) n.lastChild.nodeValue = mm;
  });
  const date = new Date().toLocaleDateString("ru-RU", { weekday: "long", day: "numeric", month: "long" });
  isl.querySelectorAll('[data-tick="date"]').forEach((n) => { if (n.textContent !== date) n.textContent = date; });
  const m = S.media;
  if (m && m.active && m.duration) {
    const pct = Math.min(100, ((m.position || 0) / m.duration) * 100).toFixed(1) + "%";
    isl.querySelectorAll('[data-tick="prog"]').forEach((n) => { if (n.style.width !== pct) n.style.width = pct; });
    const posTxt = fmtTime(m.position || 0);
    isl.querySelectorAll('[data-tick="pos"]').forEach((n) => { if (n.textContent !== posTxt) n.textContent = posTxt; });
  }
  isl.querySelectorAll('[data-tick="lyric"]').forEach((n) => { if (n.textContent !== S.lyric) n.textContent = S.lyric; });
  // отсчёт до ближайшего будильника
  isl.querySelectorAll('[data-tick="alarmcd"]').forEach((n) => {
    const t = Date.parse(n.dataset.next || "");
    if (isNaN(t)) return;
    const left = Math.max(0, t - Date.now());
    const h = Math.floor(left / 3600000), m = Math.floor((left % 3600000) / 60000);
    const txt = left <= 90000 ? "скоро" : (h ? `${h} ч ${m} мин` : `${m} мин`);
    if (n.textContent !== txt) n.textContent = txt;
  });
  isl.querySelectorAll('[data-tick="timer"]').forEach((n) => {
    const row = n.closest("[data-timer-id]");
    const tm = row && S.timers.get(row.dataset.timerId);
    if (!tm) return;
    const txt = tm.state === "done" ? ("Готово") : fmtTime(tm.state === "running" ? timerLeft(tm) : 0);
    if (n.textContent !== txt) n.textContent = txt;
  });
  // живые миллисекунды шага агента
  isl.querySelectorAll('[data-tick="agentms"]').forEach((n) => {
    const txt = msLabel(Date.now() - Number(n.dataset.t0 || 0));
    if (n.textContent !== txt) n.textContent = txt;
  });
}

// ------------------------------------------------------------------ блоки капсулы и раскладка

// Логотип всегда слева, часы всегда по центру; остальные блоки раскладываются
// редактором по плечам: island.layout = { left: [...], right: [...], width: 0 }.

function batBlock() {
  const b = batInfo();
  if (!b) return el("span",{class:"cblk",title:("Батарея не обнаружена")},iconNode("battery",14),S.status.battery?.no_battery?("Сеть"):"—");
  const display=S.cfg.island.battery_display||"icon";
  const label=(b.charging?("Заряжается"):("Батарея"))+" · "+b.percent+"%";
  if(display==="text")return el("span",{class:"cblk mono"},label);
  const gauge=el("span", { class: "bat-mini"+(display==="horizontal"?" horizontal":"") + (b.charging ? " charging" : "") + (b.percent < 20 ? " low" : ""),
    title: (b.charging ? ("Заряжается") : ("Батарея")) + " · " + Math.round(b.percent) + "%" },
    el("i", { style: { height: Math.max(8, Math.min(100, b.percent)) + "%" } }));
  return display==="combined"?el("span",{class:"cblk mono",title:label},gauge,b.percent+"%"):gauge;
}



function weatherBlock() {
  const w = S.weather || {};
  const temp = w.temp !== undefined && w.temp !== null
    ? el("span", { class: "temp" }, (w.icon || "") + Math.round(w.temp) + "°") : null;
  const cityAsk = !temp && S.online
    ? el("button", { class: "chip w-ask", title: (S.weather && S.weather.reason) || ("Погоде нужен город — Настройки · Погода"),
      onclick: (e) => { e.stopPropagation(); invoke("show_main", { tab: "settings" }); } }, ("город?")) : null;
  return temp || cityAsk || el("span",{class:"cblk"},iconNode("sun",13),"—°");
}

function loadBlock() {
  const st = S.sysmon || {};
  if (st.cpu === undefined || st.cpu === null) return el("span",{class:"cblk",title:("Данные системы пока недоступны")},iconNode("gauge",13),"—%");
  return el("span", { class: "cblk mono", title: `ЦП ${st.cpu}% · ОЗУ ${st.ram ?? "—"}% · Диск ${st.disk ?? "—"}%` },
    iconNode("gauge", 13), el("b", {}, st.cpu + "%"), el("i", { class: "sep" }, "·"), el("b", {}, (st.ram ?? "—") + "%"));
}

function focusBlock() {
  const f = S.focus;
  if (!f) return el("button", {class:"cblk",title:("Начать фокус-сессию"),onclick:e=>{e.stopPropagation();toggleFocus();}},iconNode("ring",13),"25:00");
  const left = f.endsAt ? Math.max(0, f.endsAt - Date.now() / 1000) : (f.left || 0);
  if (!f.endsAt && !f.left) return null;
  return el("button", { class: "cblk mono focus " + f.phase,
    title: (f.phase === "break" ? ("Перерыв") : ("Фокус-сессия")) + " — " + ("пауза/продолжить"),
    onclick: (e) => { e.stopPropagation(); toggleFocus(); } },
    iconNode("ring", 13), el("b", {}, fmtTime(left)), el("i", { class: "sub-t" }, f.phase === "break" ? ("перерыв") : ("фокус")));
}

function eventBlock() {
  const evs = (S.calendar && S.calendar.events) || [];
  const now = Date.now() / 1000;
  const ev = evs.find((e) => e.end > now);
  if (!ev) return el("span",{class:"cblk",title:("Ближайших событий нет")},iconNode("calendar",13),("Нет событий"));
  const time = new Date(ev.start * 1000).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  const inMin = Math.round((ev.start - now) / 60);
  const when = inMin > 0 && inMin < 1440 ? `через ${inMin} мин` : "";
  return el("span", { class: "cblk", title: ev.title + (when ? " · " + when : "") },
    iconNode("calendar", 13), el("b", {}, time), el("i", { class: "ev-t" }, ev.title.slice(0, 22)), when ? el("i", { class: "sub-t" }, when) : null);
}

function dlBlock() {
  const act = (S.downloads && S.downloads.active) || [];
  if (!act.length) return el("span",{class:"cblk",title:("Активных загрузок нет")},iconNode("download",13),"0");
  const d = act[0];
  const pct = d.progress != null ? Math.round(d.progress * 100) : null;
  return el("span", { class: "cblk", title: d.name + (d.speed ? " · " + speedText(d.speed) : "") },
    iconNode("download", 13),
    pct !== null ? el("b", {}, pct + "%") : null,
    el("span", { class: "thin c" }, el("i", { style: { width: Math.round((d.progress || 0) * 100) + "%" } })));
}

function tickerBlock() {
  const rates = (S.ticker && S.ticker.rates) || {};
  const usd = rates.usd, eur = rates.eur;
  if (!usd && !eur) return el("span",{class:"cblk",title:S.ticker.error||("Курсы пока недоступны")},"$ — · € —");
  const cell = (r, sym) => el("span", { class: "tk mono" }, sym + " " + (r.value < 1000 ? r.value.toFixed(1) : Math.round(r.value))
    + (r.diff > 0 ? " ↑" : r.diff < 0 ? " ↓" : ""));
  return el("span", { class: "cblk", title: `Курс ЦБ на ${new Date((S.ticker.updated || Date.now() / 1000) * 1000).toLocaleDateString("ru-RU")}` },
    usd ? cell(usd, "$") : null, eur ? cell(eur, "€") : null);
}

function sleepStart() {
  S.sleep = { endsAt: Date.now() / 1000 + 30 * 60 };
  pushCard({ title: ("Таймер сна"), text: ("Компьютер уснёт через 30 минут. Повторный клик по значку отменит."), kind: "info", icon: "hourglass", timeout: 5 });
  render();
}

function sleepBlock() {
  const sl = S.sleep;
  if (!sl || !sl.endsAt) {
    return el("button", { class: "cblk dim", title: ("Таймер сна: уснуть через 30 минут"),
      onclick: (e) => { e.stopPropagation(); sleepStart(); } }, iconNode("hourglass", 13));
  }
  const left = Math.max(0, sl.endsAt - Date.now() / 1000);
  return el("button", { class: "cblk mono", title: ("Отменить сон"),
    onclick: (e) => { e.stopPropagation(); S.sleep = null; render(); } },
    iconNode("hourglass", 13), el("b", {}, fmtTime(left)), el("i", { class: "sub-t" }, ("сон")));
}

function coreinfoBlock() {
  const st = S.status || {};
  const ms = st.model_status || st.model;
  if (ms && Number(ms.progress ?? ms.percent) > 0) {
    const pct = Math.round(Number(ms.progress ?? ms.percent));
    return el("span", { class: "cblk", title: ms.name || ("Модель") },
      iconNode("chipic", 13), el("span", { class: "thin c" }, el("i", { style: { width: pct + "%" } })), el("b", {}, pct + "%"));
  }
  return el("span", {class:"cblk",title:S.router || ("Модель")},iconNode("chipic",13),S.router || "—");
}

// Реестр блоков капсулы. dots() возвращает массив — flatMap раскрывает его.
const CAPS_BLOCKS = {
  dots: () => dots(),
  battery: batBlock,
  weather: weatherBlock,
  core_status: () => el("span", { class: "chip" + (S.online ? "" : " warn"), title:("Статус ядра") }, S.online ? ("Готов") : ("ядро…")),
  load: loadBlock,
  focus: focusBlock,
  event: eventBlock,
  downloads: dlBlock,
  ticker: tickerBlock,
  sleep: sleepBlock,
  coreinfo: coreinfoBlock,
};
const CAPS_ALL = Object.keys(CAPS_BLOCKS);
const CAPS_DEFAULT = { left: ["dots"], right: ["battery", "weather"] };

function capsLayout() {
  const saved = (S.cfg.island && S.cfg.island.layout) || {};
  const enabled = CAPS_ALL.filter((k) => on(k));
  const clean = (arr) => (Array.isArray(arr) && arr.length ? arr.filter((k) => enabled.includes(k)) : null);
  const left = clean(saved.left) || CAPS_DEFAULT.left.filter((k) => enabled.includes(k));
  let right = clean(saved.right) || CAPS_DEFAULT.right.filter((k) => enabled.includes(k));
  const seen = new Set([...left, ...right]);
  right = right.concat(enabled.filter((k) => !seen.has(k)));
  return { left, right };
}

function speedText(b) {
  if (!b || b <= 0) return "—";
  return b >= 1048576 ? (b / 1048576).toFixed(1) + " " + ("МБ/с") : Math.max(1, Math.round(b / 1024)) + " " + ("КБ/с");
}

function openCapsuleDetail(key) {
  if(key==='weather' && weatherDestination(S.cfg.island)==='now') {
    S.capsuleDetail=null;S.tab='now';S.expanded=true;S.pinned=true;
    render();
    isl.querySelector('[data-grid-key="w_weather"], .lay-w_weather')?.scrollIntoView({block:'nearest',behavior:'instant'});
    return;
  }
  S.capsuleDetail=key;S.expanded=true;S.pinned=true;render();
}

function openExpandedIsland() {
  S.capsuleDetail=null;S.expanded=true;S.stick=false;render();
}

function capsuleDetail() {
  const key=S.capsuleDetail;
  const title=entries("capsule").find(i=>i.key===key)?.label||("Островок");
  const text=(value)=>el("div",{class:"widget"},el("span",{class:"sub"},value));
  const setting=(label,tab="settings")=>el("button",{class:"btn ghost",onclick:()=>invoke("show_main",{tab})},(label));
  let content;
  if(key==="weather")content=[panelWeatherWidget(),daysWidget()];
  else if(key==="event")content=[agendaWidget()];
  else if(key==="downloads")content=[dlWidget()];
  else if(key==="load")content=[sysmonWidget()];
  else if(key==="volume_osd")content=[mixerWidget()];
  else if(key==="battery")content=[text(batInfo()?`${batInfo().percent}% · ${(batInfo().charging?"Заряжается":"Работа от батареи")}`:(S.status.battery?.no_battery?"Питание от сети · батарея не обнаружена":"Данные питания пока недоступны")),setting("Вид питания","island-settings")];
  else if(key==="privacy")content=[text([S.privacy.mic?("Микрофон")+": "+(S.privacy.mic_app||("Занят")):("Микрофон свободен"),S.privacy.camera?("Камера")+": "+(S.privacy.camera_app||("Занята")):("Камера свободна")].join(" · ")),el("button",{class:"btn ghost",onclick:()=>core.try("status.mic_mute",{})},("Включить / выключить микрофон"))];
  else if(key==="coreinfo")content=[text(S.router||("Модель пока не выбрана")),setting("Ключи и модели","models")];
  else if(key==="ticker")content=[text(S.ticker.error||("Курс ЦБ")),tickerBlock(),el("button",{class:"btn ghost",onclick:async e=>{const button=e.currentTarget;button.disabled=true;const r=await core.try("ticker.refresh",{},30000);if(r&&!r.error)S.ticker=r;else toastCard(("Курс валют"),r?.error||("Не удалось обновить"));render();}},("Обновить"))];
  else content=[text(S.online?("Ядро подключено"):("Ядро не подключено")),setting("Настройки")];
  return [el("div",{class:"row"},el("b",{class:"grow"},(title)),el("button",{class:"btn ghost",onclick:()=>{S.capsuleDetail=null;S.pinned=false;S.expanded=false;render();}},("Назад"))),el("div",{class:"panel-body capsule-detail"},...content)];
}

function visualCapsule() {
  const idleIndicators={
    privacy:()=>el("span",{class:"cblk",title:S.privacy.mic_app||S.privacy.camera_app||("Микрофон и камера свободны")},iconNode(S.privacy.camera?"eye":"mic",13),S.privacy.mic||S.privacy.camera?("Занят"):null),
    caps:()=>el("span",{class:"chip caps",title:"Caps Lock"},S.kbd.caps?"⇪":"⇪ —"),
    layout:()=>el("span",{class:"chip lay"},S.kbd.layout||"—"),
    vpn:()=>el("span",{class:"cblk",title:S.status.vpn?.name||("VPN не подключён")},iconNode("shield",14),S.status.vpn?.on?null:"—"),
    volume_osd:()=>el("span",{class:"cblk",title:("Микшер громкости")},iconNode("volume",14),String(S.vol&&Date.now()-S.vol.at<1200?S.vol.v:S.mixer.master??"—"))
  };
  return gridRegion(S.cfg.island, "capsule", entries("capsule").filter(item => shown(S.cfg.island, item)).map(({key,label}) => {
    const node=key==="orb"?orb():key==="clock"?clockNode():idleIndicators[key]?.()||CAPS_BLOCKS[key]?.();
    if(!node||["focus","sleep"].includes(key))return [key,node];
    // Existing buttons keep their direct actions; passive blocks open their controls inside the island.
    // Чипы без содержательного виджета (раскладка, Caps Lock, VPN, статус ядра) просто раскрывают
    // островок — окна-заглушки с одной строкой текста больше нет.
    if(node.tagName==="BUTTON")return [key,node];
    return [key,el("button",{class:"capsule-action",title:(label),"aria-label":(label),onclick:e=>{e.stopPropagation();if(key==="orb")invoke("show_main",{tab:"chat"});else if(["clock","layout","caps","vpn","core_status"].includes(key))openExpandedIsland();else openCapsuleDetail(key);}},node)];
  }));
}

const VIEWS = {
  idle: () => {
    // Пока ядро запускается, показываем одну надпись вместо полупустых иконок —
    // никаких «ядро…» по бокам и дёрганья при поступлении данных.
    if (S.coreStarting) return [el("div", { class: "row pill booting" },
      el("span", { class: "label" }, ("Ядро запускается")))];
    const liquid = (S.cfg.island.character || "liquid") === "liquid";
    if (!S.cfg.island.visual_layout?.capsule && on("volume_osd") && S.vol && Date.now() - S.vol.at < 1200) return [el("div", { class: "row pill" }, el("span", { class: "ic" }, iconNode(S.vol.v ? "volume" : "volume-x", 14)),
      el("span", { class: "vol" }, el("i", { style: { width: S.vol.v + "%" } })), el("span", { class: "mono sub" }, String(S.vol.v)))];
    if (S.cfg.island.visual_layout?.capsule) return [visualCapsule()];
    const lay = capsLayout();
    const cell = (k) => {
      let n = null;
      try { n = CAPS_BLOCKS[k] && CAPS_BLOCKS[k](); } catch (e) { n = null; }
      if (n === null || n === undefined) return [];
      return (Array.isArray(n) ? n : [n]).map(node => el("span", {class:"island-icon-box", onclick:k==='weather' ? e=>{e.stopPropagation();openCapsuleDetail('weather');} : undefined}, node));
    };
    // лого — слева, часы — всегда по центру, блоки раскладываются по плечам редактором
    return [el("div", { class: "row pill tri" },
      el("span", { class: "side l" }, on("orb") ? el("span", {class:"island-icon-box"}, orb()) : null, ...lay.left.flatMap(cell)),
      el("span", { class: "mid" }, on("clock") ? el("span", {class:"island-icon-box"}, clockNode()) : null),
      el("span", { class: "side r" }, ...lay.right.flatMap(cell)))];
  },
  music: () => {
    const kind = musicKind();
    const m = S.media;
    const prog = m.duration ? Math.min(100, ((m.position || 0) / m.duration) * 100).toFixed(1) + "%" : "0%";
    const lyricOn = on("lyrics") && S.lyric;
    const cov = (size) => (on("music_cover") ? cover(size) : null);
    // Мини-эквалайзер (music_eq) удалён — визуализатор будет переделан заново.
    const thin = () => (on("music_progress") ? el("span", { class: "thin" }, el("i", { style: { width: prog } })) : null);
    if (S.cfg.island.visual_layout?.music) {
      const controls = el("span", {class:"row"},
        el("button", {class:"icon", title:("Назад"), disabled:!m.can_prev, onclick:e=>{e.stopPropagation();core.try("media.control",{action:"previous"});}},iconNode("prev")),
        el("button", {class:"icon", title:("Воспроизведение / пауза"), onclick:e=>{e.stopPropagation();core.try("media.control",{action:"play_pause"});}},iconNode(m.playing?"pause":"play")),
        el("button", {class:"icon", title:("Далее"), disabled:!m.can_next, onclick:e=>{e.stopPropagation();core.try("media.control",{action:"next"});}},iconNode("next")));
      return [gridRegion(S.cfg.island,"music",[["music_cover",cov("s")],["music_title",on("music_title")?el("span",{class:"label"},m.title):null],
        ["music_progress",thin()],["music_controls",on("music_controls")?controls:null],["lyrics",lyricOn?el("span",{class:"lyric"},S.lyric):null]])];
    }
    if (kind === "normal") return [el("div", { class: "row pill" }, cov("s"), el("span", { class: "grow" }))];
    if (kind === "wide") return [el("div", { class: "row pill" }, cov("s"),
      on("music_title") || on("music_progress") ? el("span", { class: "wide-meta" },
        on("music_title") ? el("span", { class: "marquee" }, el("span", {}, (m.title || "") + (m.artist ? " — " + m.artist : ""))) : null,
        thin()) : el("span", { class: "grow" })),
      lyricOn ? lyricPill() : null];
    return [el("div", { class: "row mini" }, cov("m"),
      el("span", { class: "mini-meta" },
        on("music_title") ? el("span", { class: "t" }, m.title || "Без названия") : null,
        lyricOn ? el("span", { class: "sung", key: S.lyric }, S.lyric) : on("music_title") ? el("span", { class: "a" }, m.artist || m.app || "") : null,
        thin()),
      !on("music_controls") ? null : el("span", { class: "mini-ctl" },
        el("button", { class: "icon", disabled: !m.can_prev, onclick: (e) => { e.stopPropagation(); core.try("media.control", { action: "previous" }); } }, iconNode("prev", 14)),
        el("button", { class: "icon", onclick: (e) => { e.stopPropagation(); core.try("media.control", { action: "play_pause" }); } }, iconNode(m.playing ? "pause" : "play", 14)),
        el("button", { class: "icon", disabled: !m.can_next, onclick: (e) => { e.stopPropagation(); core.try("media.control", { action: "next" }); } }, iconNode("next", 14))))];
  },
  agent: () => {
    const run = S.agent.steps.find((s) => s.status === "running");
    const done = S.agent.steps.filter((s) => s.status !== "running").length;
    return [
      el("div", { class: "row agent-head" }, orb("big"),
        el("span", { class: "label" }, (run && run.label) || S.agent.label || stateLabel(S.agent.state)),
        S.agent.steps.length ? el("span", { class: "sub" }, `${done}/${S.agent.steps.length}`) : null,
        el("span", { class: "grow" }),
        on("agent_stop") ? el("button", { class: "icon stop", title: ("Остановить"), onclick: (e) => { e.stopPropagation(); stopAll(); } }, iconNode("stop", 14)) : null),
      on("agent_steps") ? stepsMini() : null,
    ];
  },
  reply: () => [
    el("div", { class: "row" }, orb("big"), el("span", { class: "label" }, S.agent.state === "speaking" ? ("Говорю…") : ("Ответ")),
      el("span", { class: "grow" }),
      el("button", { class: "icon", title: ("Открыть диалог"), onclick: (e) => { e.stopPropagation(); invoke("show_main", { tab: "chat" }); } }, "↗"),
      el("button", { class: "icon", title: ("Закрыть"), onclick: (e) => { e.stopPropagation(); S.agent.showReply = false; core.try("voice.stop"); render(); } }, "✕")),
    on("reply_text") ? el("div", { class: "reply-text" }, S.agent.text || S.agent.lastReply) : null,
  ],
  mic: () => [
    el("div", { class: "row pill" }, orb("big"),
      el("span", { class: "label" }, S.mic.state === "transcribing" ? ("Распознаю…") : S.mic.mode === "dictation" ? ("Диктовка…") : ("Слушаю…")),
      el("span", { class: "grow" }), on("mic_meter") ? meter(S.mic.level || 0) : null),
  ],
  rec: () => [
    el("div", { class: "row pill" }, el("span", { class: "rec-dot" }),
      el("span", { class: "label mono" }, fmtTime(S.rec.elapsed || (S.rec.started_at ? Date.now() / 1000 - S.rec.started_at : 0))),
      el("span", { class: "grow" }),
      el("button", { class: "icon stop", title: "Остановить запись", onclick: (e) => { e.stopPropagation(); core.try("recorder.stop"); } }, iconNode("stop", 14))),
  ],
  timer: () => {
    const timer = runningTimers().sort((a, b) => timerLeft(a) - timerLeft(b))[0];
    const left = timerLeft(timer);
    return [el("div", { class: "row pill" }, el("span", { class: "ic" }, icon("timer")),
      el("span", { class: "label mono" }, fmtTime(left)), el("span", { class: "sub" }, timer.label || ""),
      el("span", { class: "grow" }),
      el("button", { class: "icon", title: ("Отменить"), onclick: (e) => { e.stopPropagation(); core.try("island.cancel_timer", { timer_id: timer.id }); } }, "✕"))];
  },
  confirm: () => {
    const c = S.agent.confirm;
    return [
      el("div", { class: "row" }, orb("big"), el("span", { class: "label" }, ("Разрешить действие?"))),
      el("div", { class: "confirm-text" }, c.label || c.tool || ""),
      c.preview ? el("pre", { class: "preview" }, typeof c.preview === "string" ? c.preview : JSON.stringify(c.preview, null, 1)) : null,
      el("div", { class: "row actions" },
        el("button", { class: "btn ghost", onclick: () => answerConfirm(false) }, ("Отклонить")),
        el("button", { class: "btn primary", onclick: () => answerConfirm(true) }, ("Разрешить"))),
    ];
  },
  bar: () => {
    const input = el("input", {
      class: "bar-input", placeholder: ("Спросите Эйдос, найдите приложение, посчитайте…"), value: S.bar.text,
      spellcheck: "false", autocomplete: "off",
    });
    input.addEventListener("input", () => { S.bar.text = input.value; S.bar.sel = 0; queryBar(); });
    input.addEventListener("keydown", barKey);
    const list = el("div", { class: "bar-list" }, S.bar.items.slice(0, 8).map((it, i) =>
      el("div", { class: "bar-item" + (i === S.bar.sel ? " sel" : ""), onmousemove: () => { if (S.bar.sel !== i) { S.bar.sel = i; render(); } }, onclick: () => runBar(i) },
        el("span", { class: "ic" }, icon(it.icon)), el("span", { class: "t" }, it.title), el("span", { class: "s" }, it.subtitle || ""))));
    setTimeout(() => { const i = isl.querySelector(".bar-input"); if (i && document.activeElement !== i) { i.focus(); i.setSelectionRange(i.value.length, i.value.length); } }, 0);
    return [el("div", { class: "row" }, orb(), input,
      micButton(() => { closeBar(); mic.start("ask", micOpts()); })), list];
  },
  panel: () => panel(),
};

function musicKind() {
  const k = S.cfg.island.music_pill || "wide";
  return k === "compact" ? "normal" : k === "mini" || k === "normal" ? k : "wide";
}

// Строка песни в своей пилюле: пропетая строка подсвечивается слева направо (караоке).
function lyricPill() {
  const dur = Math.max(1.2, Math.min(8, S.lyricDur || 3));
  return el("div", { class: "lyric-pill" }, el("span", { class: "sung", key: S.lyric, style: { "--dur": dur + "s" } }, S.lyric));
}

// Точки микрофона и камеры (клик по микрофону — выключить звук), раскладка, Caps Lock, VPN.
function dots() {
  const out = [];
  const p = S.privacy || {};
  if (on("privacy") && p.mic) out.push(el("button", { class: "dot mic" + (p.mic_muted ? " muted" : ""), title: p.mic_app ? "Микрофон: " + p.mic_app : "Микрофон включён",
    onclick: (e) => { e.stopPropagation(); core.try("status.mic_mute", {}); } }));
  if (on("privacy") && p.camera) out.push(el("span", { class: "dot cam", title: p.camera_app ? "Камера: " + p.camera_app : "Камера включена" }));
  if (on("caps") && S.kbd.caps) out.push(el("span", { class: "chip caps" }, "⇪"));
  // Чип раскладки виден постоянно и обновляется событием status.keyboard (оно
  // приходит только при реальной смене — ядро сравнивает значения само).
  if (on("layout") && S.kbd.layout) out.push(el("span", { class: "chip lay" }, S.kbd.layout));
  if (on("vpn") && S.status && S.status.vpn && S.status.vpn.on) out.push(el("span", { class: "chip vpn", title: (S.status.vpn.name || "VPN") + " — защищённое соединение" }, iconNode("shield", 14)));
  return out;
}

function stateLabel(s) {
  return ({ thinking: ("Думаю…"), working: ("Работаю…"), acting: ("Действую…"), searching: ("Ищу…"), speaking: ("Говорю…"),
    waiting: ("Жду подтверждения"), stopping: ("Останавливаюсь…") })[s] || ("Готов");
}

function meter(level) {
  const box = el("span", { class: "eq mic" });
  for (let i = 0; i < 5; i++) {
    const k = [0.55, 0.8, 1, 0.8, 0.55][i];
    box.append(el("b", { style: { transform: "scaleY(" + Math.max(0.15, Math.min(1, level * k * 1.4)).toFixed(3) + ")" } }));
  }
  return box;
}

// Шаги агента — карточки в языке виджетов островка: чип статуса, инструмент моно,
// подпись, живые миллисекунды (тик agentms); результат — текстом прямо в карточке
// (в панели — раскрывается по клику), ошибка видна сразу красным.
function msLabel(ms) {
  return ms < 1000 ? Math.round(ms) + " " + ("мс") : (ms / 1000).toFixed(1) + " " + ("с");
}

function agentStepRow(s, mode = "capsule") {
  const err = s.status === "error" || s.status === "denied";
  const ms = s.status === "running"
    ? el("span", { class: "ms mono live", "data-tick": "agentms", "data-t0": String(s.t0 || Date.now()) }, msLabel(Date.now() - (s.t0 || Date.now())))
    : s.ms != null ? el("span", { class: "ms mono" }, msLabel(s.ms)) : null;
  const row = el("div", { class: "step " + (s.status || "") },
    el("div", { class: "step-head" },
      el("span", { class: "st" }, iconNode(s.status === "running" ? "spinner" : s.status === "ok" ? "check"
        : s.status === "error" ? "alert" : s.status === "denied" ? "close" : "minus", 12)),
      el("span", { class: "tool-mono" }, s.tool + (s.action ? "." + s.action : "")),
      el("span", { class: "t" }, s.label || ""),
      ms));
  if (s.preview) {
    if (mode === "panel" && !err) row.append(el("details", {}, el("summary", {}, ("результат")), el("pre", {}, s.preview)));
    else row.append(el("div", { class: "prev" + (err ? " err" : "") }, s.preview));
  }
  return row;
}

function stepsMini() {
  // Последние 5 карточек: старые исчезают, новые появляются.
  const steps = S.agent.steps.slice(-5);
  if (!steps.length) return null;
  return el("div", { class: "steps" }, steps.map((s) => agentStepRow(s, "capsule")));
}

function visibleTabs() {
  const tabs = TAB_LIST.filter(([id]) => listOn(S.cfg.island, "tabs", id));
  return tabs.length ? tabs : [TAB_LIST[0]];
}

function toggleEdit() {
  if (S.tab === "edit") { S.tab = S.tabBeforeEdit || visibleTabs()[0][0]; S.pinned = !!S.pinBeforeEdit; }
  else { S.tabBeforeEdit = S.tab; S.pinBeforeEdit = S.pinned; S.tab = "edit"; S.pinned = true; }
  render();
}

function panel() {
  if(S.capsuleDetail)return capsuleDetail();
  const tabs = visibleTabs();
  if (S.tab !== "edit" && !tabs.some(([id]) => id === S.tab)) S.tab = tabs[0][0];
  const editing = S.tab === "edit";
  let head = el("div", { class: "row tabs" }, on("h_orb") ? orb() : null,
    editing ? el("span", { class: "label" }, ("Настройка островка"))
      : tabs.length > 1 ? tabs.map(([id, name]) => el("button", { class: "tab" + (S.tab === id ? " on" : ""), title: (name), onclick: (e) => { e.stopPropagation(); S.tab = id; if (id === "clip") loadClip(); render(); } }, (name)))
      : el("span", { class: "label" }, (tabs[0][1])),
    el("span", { class: "grow" }),
    on("h_edit") || editing ? el("button", { class: "icon" + (editing ? " on" : ""), title: ("Настройка островка"), onclick: (e) => { e.stopPropagation(); S.forceTuck = true; S.hideRequested = true; render(); invoke("show_main", { tab: "island-settings" }); } }, editing ? iconNode("check", 13) : iconNode("edit", 20)) : null,
    on("h_pin") && !editing ? el("button", { class: "icon" + (S.pinned ? " on" : ""), title: ("Закрепить"), onclick: (e) => { e.stopPropagation(); S.pinned = !S.pinned; render(); } }, iconNode("pin", 20)) : null,
    on("h_open") && !editing ? el("button", { class: "icon", title: ("Окно Эйдоса"), onclick: (e) => { e.stopPropagation(); invoke("show_main", { tab: "chat" }); } }, iconNode("open", 20)) : null);
  if (S.cfg.island.visual_layout?.header && !editing) {
    const tabNodes = [...head.querySelectorAll("button.tab")];
    const buttons = [...head.querySelectorAll("button.icon")];
    const headerNodes = [["h_orb",on("h_orb")?orb():null], ...tabs.map(([id,name],i)=>["tab_"+id,tabNodes[i] || el("span",{},(name))])];
    let i=0;for(const key of ["h_edit","h_pin","h_open"]) if(on(key))headerNodes.push([key,buttons[i++]]);
    head=gridRegion(S.cfg.island,"header",headerNodes);
  }
  const body = ({ now: panelNow, tools: panelTools, clip: panelClip, agent: panelAgent, edit: panelEdit })[S.tab]();
  return [head, el("div", { class: "panel-body" + (editing ? " edit" : "") }, body)];
}

async function saveValues(values) {
  applyValues(S.cfg, values);
  render();
  const r = await core.try("settings.update", { values });
  if (r && r.error) toastCard(("Не удалось сохранить"), r.error);
}

function toastCard(title, text) {
  S.cards.push({ id: "edit-" + Date.now(), kind: "error", title, text, at: Date.now() });
  renderCards();
}

function hiddenList(kind, id, show) {
  const cur = new Set(S.cfg.island["hidden_" + kind] || []);
  if (show) cur.delete(id); else cur.add(id);
  return { ["island.hidden_" + kind]: [...cur] };
}

function chipT(label, shown, fn) {
  return el("button", { class: "chip-t" + (shown ? " on" : ""), title: shown ? "Скрыть" : "Показать", onclick: (e) => { e.stopPropagation(); fn(); } }, label);
}

function editGroup(title, chips) {
  return el("div", { class: "edit-group" }, el("div", { class: "eg-t" }, title), el("div", { class: "chips" }, chips));
}

// Режим «✎»: две вкладки — «Элементы» (чипы вкл/выкл) и «Раскладка» (перетаскивание блоков
// капсулы, ширина островка, порядок и ширина виджетов панели по сетке).
function panelEdit() {
  if (!S.editMode) S.editMode = "parts";
  const out = [el("div", { class: "row edit-mode" },
    el("button", { class: "tab" + (S.editMode === "parts" ? " on" : ""), onclick: (e) => { e.stopPropagation(); S.editMode = "parts"; render(); } }, ("Элементы")),
    el("button", { class: "tab" + (S.editMode === "layout" ? " on" : ""), onclick: (e) => { e.stopPropagation(); S.editMode = "layout"; render(); } }, ("Раскладка")))];
  out.push(S.editMode === "layout" ? layoutEditor() : partsEditor());
  return out;
}

function partsEditor() {
  const I = S.cfg.island;
  const groups = new Map();
  for (const [key, label, group] of PARTS) {
    const g = (group);
    if (!groups.has(g)) groups.set(g, []);
    const shown = partOn(I, key);
    groups.get(g).push(chipT((label), shown, () => saveValues(partValues(key, !shown))));
  }
  const out = [el("div", { class: "sub edit-hint" }, ("Нажмите на элемент, чтобы скрыть или показать его. Капсула меняется сразу."))];
  out.push(editGroup(("Вкладки панели"), TAB_LIST.map(([id, name]) => {
    const shown = listOn(I, "tabs", id);
    return chipT((name), shown, () => saveValues(hiddenList("tabs", id, !shown)));
  })));
  for (const [group, chips] of groups) out.push(editGroup(group, chips));
  out.push(editGroup(("Кнопки на вкладке «Инструменты»"), TOOL_LIST.map(([id, name]) => {
    const shown = listOn(I, "tools", id);
    return chipT((name), shown, () => saveValues(hiddenList("tools", id, !shown)));
  })));
  out.push(el("div", { class: "row actions" },
    el("button", { class: "btn ghost", onclick: (e) => { e.stopPropagation(); saveValues(RESET_VALUES); } }, ("Показать всё")),
    el("span", { class: "grow" }),
    el("button", { class: "btn primary", onclick: (e) => { e.stopPropagation(); toggleEdit(); } }, ("Готово"))));
  return out;
}

// ---------- редактор раскладки ----------

function saveLayout(patch) {
  saveValues({ "island.layout": Object.assign({}, (S.cfg.island.layout || {}), patch) });
}

function savePanelLayout(patch) {
  saveValues({ "island.panel_layout": Object.assign({}, (S.cfg.island.panel_layout || {}), patch) });
}

const LAYOUT_LABELS = () => ({
  dots: ("Микрофон · камера · VPN"), battery: ("Значок батареи"),
  weather: ("Погода"), core_status: ("Статус ядра"), load: ("Загрузка ЦП и ОЗУ"), focus: ("Фокус-сессия"),
  event: ("Ближайшее событие"), downloads: ("Скачивания"), ticker: ("Курс валют"), sleep: ("Таймер сна"),
  coreinfo: ("Статус модели"),
});

// Капсула: левое плечо — лого (несъёмное), центр — часы (несъёмные), блоки перетаскиваются
// между плечами и внутри них; ниже — выключенные блоки (клик добавляет) и ширина островка.
function layoutEditor() {
  const lay = capsLayout();
  const labels = LAYOUT_LABELS();
  const drag = { key: null, from: null };

  const chip = (key) => el("div", { class: "lay-chip", draggable: "true" }, labels[key] || key,
    el("button", { class: "lay-x", title: ("Убрать"), onclick: (e) => { e.stopPropagation(); saveValues(partValues(key, false)); } }, "✕"));

  const zone = (side) => {
    const z = el("div", { class: "lay-zone" }, el("span", { class: "lz-t" }, side === "left" ? ("Слева от часов") : ("Справа от часов")));
    const keyAt = (x) => {
      let idx = 0;
      for (const c of z.querySelectorAll(".lay-chip")) {
        const r = c.getBoundingClientRect();
        if (x < r.left + r.width / 2) break;
        idx++;
      }
      return idx;
    };
    z.addEventListener("dragover", (e) => {
      e.preventDefault();
      z.classList.add("over");
      const dragged = z.parentElement.querySelector(".lay-chip.drag");
      if (dragged) {
        const chips = [...z.querySelectorAll(".lay-chip:not(.drag)")];
        const idx = keyAt(e.clientX);
        const ref = chips[Math.min(idx, chips.length - 1)];
        z.insertBefore(dragged, idx >= chips.length ? null : ref);
      }
    });
    z.addEventListener("dragleave", () => z.classList.remove("over"));
    z.addEventListener("drop", (e) => {
      e.preventDefault();
      z.classList.remove("over");
      commit();
    });
    return z;
  };
  const leftZ = zone("left");
  const rightZ = zone("right");
  const commit = () => {
    const read = (z) => [...z.querySelectorAll(".lay-chip")].map((c) => c.firstChild.textContent.trim()
      && Object.keys(labels).find((k) => labels[k] === c.firstChild.textContent.trim()));
    const left = read(leftZ).filter(Boolean);
    const right = read(rightZ).filter(Boolean);
    saveLayout({ left, right });
    render();
  };
  for (const k of lay.left) leftZ.append(chip(k));
  for (const k of lay.right) rightZ.append(chip(k));

  const dragStart = (c, key) => {
    c.addEventListener("dragstart", (e) => { drag.key = key; c.classList.add("drag"); e.dataTransfer.effectAllowed = "move"; });
    c.addEventListener("dragend", () => { drag.key = null; c.classList.remove("drag"); });
  };
  for (const c of [...leftZ.querySelectorAll(".lay-chip"), ...rightZ.querySelectorAll(".lay-chip")]) {
    const label = c.firstChild.textContent.trim();
    dragStart(c, Object.keys(labels).find((k) => labels[k] === label));
  }

  const mid = el("div", { class: "lay-mid" }, iconNode("clock", 13), ("Часы"));
  const capsule = el("div", { class: "lay-capsule" }, leftZ, mid, rightZ);

  // выключенные блоки: клик включает их в правом плече
  const disabled = CAPS_ALL.filter((k) => !on(k) && k !== "core_status");
  const addRow = disabled.length ? editGroup(("Добавить блок"), disabled.map((k) =>
    chipT("＋ " + (labels[k] || k), false, () => saveValues(partValues(k, true))))) : null;

  // ширина островка: «авто» или фикс в диапазоне 150–520
  const W = Number((S.cfg.island.layout || {}).width) || 0;
  const range = el("input", { type: "range", min: "150", max: "760", step: "2", value: String(W >= 150 ? W : 280) });
  range.addEventListener("input", () => saveLayout({ width: Number(range.value) }));
  range.addEventListener("pointerdown", (e) => e.stopPropagation());
  const widthRow = el("div", { class: "edit-group width-row" },
    el("div", { class: "eg-t" }, ("Длина островка")),
    el("div", { class: "row" },
      chipT(("Авто"), W < 150, () => saveLayout({ width: 0 })),
      range, el("span", { class: "mono w-val" }, W >= 150 ? W + "px" : ("авто"))));

  // панель: карточки в сетке — перетаскивание меняет порядок, кнопка — ширину (½ или вся)
  const defs = panelOrdered(widgetDescriptors().filter((d) => on(d.key)));
  const partLabel = new Map(PARTS.map(([k, label]) => [k, label]));
  const grid = el("div", { class: "panel-lay" });
  const pdrag = { key: null };
  for (const d of defs) {
    const wide = panelSpan(d.key, d.span) === 2;
    const card = el("div", { class: "pl-card" + (wide ? " wide" : ""), draggable: "true" },
      el("span", { class: "t" }, (partLabel.get(d.key) || d.key)),
      el("button", { class: "lay-x", title: wide ? ("Половина ширины") : ("Во всю ширину"),
        onclick: () => savePanelLayout({ span: Object.assign({}, (S.cfg.island.panel_layout || {}).span || {},
          { [d.key]: wide ? 1 : 2 }) }) }, wide ? "⇤⇥" : "↔"));
    card.addEventListener("dragstart", () => { pdrag.key = d.key; card.classList.add("drag"); });
    card.addEventListener("dragend", () => {
      if (pdrag.key) {
        const order = [...grid.querySelectorAll(".pl-card")].map((c) =>
          defs.find((x) => (partLabel.get(x.key) || x.key) === c.firstChild.textContent.trim())?.key).filter(Boolean);
        savePanelLayout({ order });
        render();
      }
      pdrag.key = null; card.classList.remove("drag");
    });
    grid.append(card);
  }
  grid.addEventListener("dragover", (e) => {
    e.preventDefault();
    if (!pdrag.key) return;
    const cards = [...grid.querySelectorAll(".pl-card:not(.drag)")];
    const dragged = grid.querySelector(".pl-card.drag");
    if (!dragged) return;
    let before = null;
    for (const c of cards) { const r = c.getBoundingClientRect(); if (e.clientY < r.top + r.height / 2) { before = c; break; } }
    grid.insertBefore(dragged, before);
  });

  return [el("div", { class: "sub edit-hint" }, ("Перетащи блоки капсулы между плечами. Лого всегда слева, часы — по центру.")),
    capsule, addRow, widthRow,
    editGroup(("Виджеты панели — порядок и ширина"), [grid])];
}

// ---------- виджеты панели «Сейчас»: сетка с раскладкой (порядок и ширина — в редакторе) ----------

const KIND_ICON = { clear: "☀️", partly: "⛅", cloudy: "☁️", fog: "🌫️", rain: "🌧️", sleet: "🌨️", snow: "❄️", thunder: "⛈️" };

function wHead(ic, label) {
  return el("div", { class: "w-t" }, iconNode(ic, 13), (label));
}

function daysWidget() {
  const days = (S.weather && S.weather.days) || [];
  if (!days.length) {
    return el("button", { class: "widget hint span2", onclick: () => invoke("show_main", { tab: "settings" }) },
      wHead("gauge", "Прогноз на 5 дней"),
      el("div", { class: "sub" }, (S.weather && (S.weather.reason || S.weather.error)) || ("Укажите город в настройках погоды")));
  }
  return el("div", { class: "widget days span2" }, days.slice(0, 5).map((d, i) => {
    const date = new Date(d.date + "T12:00:00");
    return el("div", { class: "day" + (i === 0 ? " today" : "") },
      el("span", { class: "d" }, i === 0 ? ("Сегодня") : date.toLocaleDateString("ru-RU", { weekday: "short" })),
      el("span", { class: "ic" }, KIND_ICON[d.kind] || "☁️"),
      el("span", { class: "t mono" }, d.min + "° " + d.max + "°"));
  }));
}

function agendaWidget() {
  const cal = S.calendar || {};
  const now = Date.now() / 1000;
  const evs = (cal.events || []).filter((e) => e.end > now).slice(0, 4);
  if (!evs.length) {
    return el("button", { class: "widget hint span2", onclick: () => invoke("show_main", { tab: "settings" }) },
      wHead("calendar", "Повестка дня"),
      el("div", { class: "sub" }, cal.configured === false ? ("Подключите Google Календарь: адрес iCal — Настройки · Интеграции")
        : (cal.error ? cal.error : ("Ближайших событий нет"))));
  }
  return el("div", { class: "widget agenda span2" }, wHead("calendar", "Повестка дня"),
    evs.map((ev) => {
      const inMin = Math.round((ev.start - now) / 60);
      const time = new Date(ev.start * 1000).toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
      return el("div", { class: "ag-row" }, el("b", { class: "mono" }, time),
        el("span", { class: "t" }, ev.title),
        inMin > 0 ? el("span", { class: "chip" }, `через ${inMin} мин`) : null);
    }));
}

function sysmonWidget() {
  const st = S.sysmon || {};
  if (st.cpu === undefined || st.cpu === null) return el("div",{class:"widget"},wHead("gauge","Система"),el("div",{class:"sub"},("Данные системы пока недоступны")));
  const row = (label, val) => el("div", { class: "mon-row" }, el("span", { class: "lbl" }, label),
    el("span", { class: "bar" }, el("i", { style: { width: Math.min(100, val || 0) + "%" } })),
    el("span", { class: "mono" }, (val ?? "—") + "%"));
  return el("div", { class: "widget span2" }, wHead("gauge", "Система"),
    row(("ЦП"), st.cpu), row(("ОЗУ"), st.ram), row(("Диск"), st.disk));
}

function dlWidget() {
  const act = (S.downloads && S.downloads.active) || [];
  if (!act.length) {
    return el("div", { class: "widget span2" }, wHead("download", "Загрузки"),
      el("div", { class: "sub" }, ("Активных загрузок нет")));
  }
  return el("div", { class: "widget span2 dl" }, wHead("download", "Загрузки"),
    act.slice(0, 3).map((d) => el("div", { class: "dl-row" },
      el("span", { class: "t", title:d.name }, d.name),
      el("span", { class: "bar" }, el("i", { style: { width: Math.round((d.progress || 0) * 100) + "%" } })),
      d.progress != null ? el("span", { class: "mono" }, Math.round(d.progress * 100) + "%") : null,
      el("span", { class: "mono s" }, speedText(d.speed) + (d.eta ? " · " + `осталось ${fmtTime(d.eta)}` : "")))));
}

function mixerWidget() {
  const st = S.mixer || {};
  if (st.error && !st.apps) {
    return el("div", { class: "widget span2" }, wHead("mixer", "Микшер"), el("div", { class: "sub" }, st.error));
  }
  const slider = (val, fn) => {
    const i = el("input", { type: "range", min: "0", max: "100", value: String(Math.max(0, Math.min(100, val ?? 0))) });
    i.addEventListener("input", () => fn(Number(i.value)));
    i.addEventListener("pointerdown", (e) => e.stopPropagation());
    return i;
  };
  const rows = [el("div", { class: "mx-row master" }, iconNode("volume", 14),
    el("b", { class: "t" }, ("Общая громкость")), slider(st.master ?? 0, (v) => core.try("mixer.set", { pid: 0, volume: v })))];
  for (const a of (st.apps || []).slice(0, 6)) {
    rows.push(el("div", { class: "mx-row" }, el("span", { class: "t" }, String(a.name || "").replace(/\.exe$/i, "")),
      slider(a.volume, (v) => core.try("mixer.set", { pid: a.pid, volume: v }))));
  }
  return el("div", { class: "widget span2 mixer" }, wHead("mixer", "Микшер громкости"), ...rows);
}

function noteWidget() {
  const last = (S.notes || [])[0];
  const input = el("input", { class: "bar-input small", 'data-focus-key': 'quick-note', value:S.noteDraft||'', placeholder: ("Быстрая заметка — Enter сохранит…") });
  input.addEventListener("input",()=>{S.noteDraft=input.value;});
  input.addEventListener("focus",()=>invoke("island_focus",{focus:true}));
  input.addEventListener("blur",()=>invoke("island_focus",{focus:false}));
  input.addEventListener("pointerdown", (e) => e.stopPropagation());
  input.addEventListener("keydown", async (e) => {
    if (e.key === "Enter" && input.value.trim() && !S.noteSaving) {
      const draft=input.value;S.noteSaving=true;
      const result=await core.try("notes.add", { text: draft.trim() });
      S.noteSaving=false;
      if(!result||result.error){pushCard({title:("Не удалось сохранить"),text:result?.error||'',kind:'error'});return;}
      if(S.noteDraft===draft){S.noteDraft='';input.value='';}
      pushCard({ title: ("Заметка сохранена"), kind: "ok", icon: "note", timeout: 2 });
    }
    if (e.key === "Escape") input.blur();
  });
  return el("div", { class: "widget span2 note-w" }, wHead("note", "Заметка"),
    el("div", { class: "row" }, input),
    last ? el("div", { class: "sub note-last" }, String(last.text || "")) : null);
}

function healthWidget() {
  const H = (S.cfg.island && S.cfg.island.health) || {};
  const enabled = !!H.enabled;
  const setHealth = (patch) => saveValues({ "island.health": Object.assign({}, H, patch) });
  const left = enabled && S.healthAt
    ? Math.max(0, Math.ceil(((H.interval || 45) * 60000 - (Date.now() - S.healthAt)) / 1000)) : 0;
  return el("div", { class: "widget health" }, wHead("eye", "Перерывы"),
    el("div", { class: "row" },
      el("button", { class: "btn" + (enabled ? " primary" : " ghost"), onclick: () => setHealth({ enabled: !enabled }) },
        enabled ? ("Включены") : ("Выключены")),
      el('select',{class:'field health-interval','aria-label':('Интервал перерывов'),onchange:e=>setHealth({interval:Number(e.target.value)})},[20,30,45,60].map(m=>el('option',{value:m,selected:(H.interval||45)===m},m+' '+('мин'))))),
    el("div", { class: "sub" }, enabled
      ? (left > 0 ? `Перерыв через ${fmtTime(left)}` : ("Перерыв идёт…"))
      : ("Островок напомнит встать и размяться")));
}

// Дескрипторы виджетов панели: ключ, ширина по умолчанию (колонки сетки), построитель.
function widgetDescriptors() {
  return [
    { key: "w_weather", span: 1, make: () => panelWeatherWidget() },
    { key: "w_days", span: 2, make: daysWidget },
    { key: "w_agenda", span: 2, make: agendaWidget },
    { key: "w_sysmon", span: 2, make: sysmonWidget },
    { key: "w_downloads", span: 2, make: dlWidget },
    { key: "w_mixer", span: 2, make: mixerWidget },
    { key: "w_note", span: 2, make: noteWidget },
    { key: "w_health", span: 1, make: healthWidget },
    { key: "w_clock", span: 1, make: () => el("div", { class: "widget" }, el("div", { class: "big mono" }, clockNode()),
      el("div", { class: "sub", "data-tick": "date" }, new Date().toLocaleDateString("ru-RU", { weekday: "long", day: "numeric", month: "long" }))) },
    { key: "w_battery", span: 1, make: () => batInfo() ? el("div", { class: "widget" },
      el("div", { class: "big" }, (batInfo().charging ? "⚡ " : "") + Math.round(batInfo().percent) + "%"),
      el("div", { class: "sub" }, batInfo().charging ? ("Заряжается") : ("Батарея"))) : el("div",{class:"widget"},wHead("battery","Питание"),el("div",{class:"sub"},(S.status.battery?.no_battery?"Питание от сети · батарея не обнаружена":"Данные питания пока недоступны"))) },
    { key: "w_timers", span: 1, make: () => {
      const list = [...S.timers.values()].slice(0, 3);
      if (!list.length) return el("button",{class:"widget hint",onclick:()=>openBar("таймер ")},wHead("timer","Таймеры"),el("div",{class:"sub"},("Создать таймер")));
      return el("div", { class: "widget" }, list.map((tm) => {
        const left = tm.state === "running" ? timerLeft(tm) : 0;
        return el("div", { class: "trow " + tm.state, "data-timer-id": tm.id },
          el("div", { class: "big mono", "data-tick": "timer" }, tm.state === "done" ? ("Готово") : fmtTime(left)),
          el("div", { class: "sub" }, tm.label || ("Таймер")),
          el("button", { class: "x", onclick: () => { core.try("island.cancel_timer", { timer_id: tm.id }); S.timers.delete(tm.id); render(); } }, "✕"));
      }));
    } },
  ];
}

function panelWeatherWidget() {
  const w = S.weather || {};
  const hasTemp = w.temp !== undefined && w.temp !== null;
  return hasTemp
    ? el("div", { class: "widget weather-summary" }, el("div", { class: "big" }, (w.icon || "") + " " + Math.round(w.temp) + "°"),
      el("div", { class: "sub" }, [w.city, w.text || w.desc].filter(Boolean).join(" · ")))
    : el("button", { class: "widget hint weather-summary", title: "Открыть настройки погоды", onclick: () => invoke("show_main", { tab: "settings" }) },
      el("div", { class: "big" }, "Погода"),
      el("div", { class: "sub" }, w.reason || w.error || "Укажите город в Настройках"));
}

function panelSpan(key, def) {
  const span = ((S.cfg.island.panel_layout || {}).span || {})[key];
  return span === 1 || span === 2 ? span : def;
}

function panelOrdered(defs) {
  const saved = (S.cfg.island.panel_layout || {}).order;
  if (!Array.isArray(saved)) return defs;
  const byKey = new Map(defs.map((d) => [d.key, d]));
  const out = saved.map((k) => byKey.get(k)).filter(Boolean);
  out.push(...defs.filter((d) => !saved.includes(d.key)));
  return out;
}

// Будильники: две плашки панели «Сейчас». Данные — S.alarms (alarm.changed),
// отсчёт обновляет tickNow по data-tick="alarmcd".
const DAY_NAMES = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];

function alarmNearest() {
  return S.alarms.filter((a) => a.enabled && a.next)
    .sort((a, b) => Date.parse(a.next) - Date.parse(b.next))[0] || null;
}

function alarmPlaque() {
  const a = alarmNearest();
  if (!a) return el("div", { class: "widget" }, el("div", { class: "sub" },
    ("Будильников нет. Например: будильник на 7 утра")));
  return el("div", { class: "widget alarm-plaque" },
    el("div", { class: "big mono" }, a.time),
    el("div", { class: "sub", "data-tick": "alarmcd", "data-next": a.next }, "через …"),
    a.label ? el("div", { class: "sub" }, a.label) : null);
}

function alarmDaysPlaque() {
  const rows = S.alarms.map((a) => {
    const weekly = a.kind === "weekly";
    const toggle = el("button", { class: "btn ghost", title: a.enabled ? ("Выключить") : ("Включить"),
      onclick: (e) => { e.stopPropagation(); core.try("alarm.toggle", { id: a.id }); } },
      a.enabled ? ("Выключить") : ("Включить"));
    const chips = weekly ? el("div", { class: "day-chips" },
      [0, 1, 2, 3, 4, 5, 6].map((d) => el("button", {
        class: "day-chip" + ((a.days || []).includes(d) ? " on" : ""),
        onclick: (e) => { e.stopPropagation();
          const days = (a.days || []).includes(d) ? (a.days || []).filter((x) => x !== d)
            : [...(a.days || []), d].sort((x, y) => x - y);
          if (days.length) core.try("alarm.set", { id: a.id, time: a.time, kind: "weekly", days, label: a.label });
        } }, DAY_NAMES[d]))) : null;
    return el("div", { class: "trow" + (a.enabled ? "" : " dim") },
      el("div", { class: "tmain" },
        el("div", { class: "big mono" }, a.time),
        el("div", { class: "sub" }, a.label || ("Будильник")),
        chips),
      el("div", { class: "tside" },
        toggle,
        el("button", { class: "btn ghost", title: ("Удалить"),
          onclick: (e) => { e.stopPropagation(); core.try("alarm.cancel", { id: a.id }); } }, ("Удалить"))));
  });
  return el("div", { class: "widget alarm-days" }, wHead("timer", "Будильники"),
    ...(rows.length ? rows : [el("div", { class: "sub" }, ("Нет будильников"))]),
    el("button", { class: "btn ghost add-alarm", onclick: (e) => { e.stopPropagation(); openBar("будильник "); } },
      ("Добавить")));
}

function panelNow() {
  const blocks = [];
  if ((on("p_player") || S.cfg.island.visual_layout?.now) && S.media.active) {
    const m = S.media;
    const pos = m.position || 0, dur = m.duration || 0;
    const accent = cssColor(m.accent);
    blocks.push(el("div", { class: "player", style: accent ? { "--accent": accent } : {} },
      cover("l"),
      el("div", { class: "meta" },
        el("div", { class: "head" },
          el("div", { class: "title" }, m.title || ("Без названия")),
          el("div", { class: "artist" }, [m.artist, m.app].filter(Boolean).join(" · "))),
        on("p_lyrics") && S.lyric ? el("div", { class: "lyric", "data-tick": "lyric" }, S.lyric) : null,
        dur ? el("div", { class: "progress", onclick: (e) => { if (!m.can_seek) return; const r = e.currentTarget.getBoundingClientRect(); core.try("media.control", { action: "seek", position: ((e.clientX - r.left) / r.width) * dur }); } },
          el("i", { "data-tick": "prog", style: { width: Math.min(100, (pos / dur) * 100).toFixed(1) + "%" } })) : null,
        dur ? el("div", { class: "times mono" }, el("span", { "data-tick": "pos" }, fmtTime(pos)), el("span", {}, fmtTime(dur))) : null),
      el("div", { class: "controls" },
        el("button", { class: "icon", disabled: !m.can_prev, onclick: () => core.try("media.control", { action: "previous" }) }, iconNode("prev", 14)),
        el("button", { class: "icon big", onclick: () => core.try("media.control", { action: "play_pause" }) }, iconNode(m.playing ? "pause" : "play", 16)),
        el("button", { class: "icon", disabled: !m.can_next, onclick: () => core.try("media.control", { action: "next" }) }, iconNode("next", 14)))));
  }
  const defs = panelOrdered(widgetDescriptors().filter((d) => on(d.key)));
  const widgets = el("div", { class: "widgets wgrid" });
  for (const d of defs) {
    let node = null;
    try { node = d.make(); } catch (e) { node = null; }
    if (node) {
      node.classList.add("lay-" + d.key, "span" + panelSpan(d.key, d.span));
      widgets.append(node);
    }
  }
  if (S.cfg.island.visual_layout?.now) {
    const nodes=[];
    if(blocks[0]) {
      const player=blocks[0];
      if(on('p_lyrics')){
        const data=S.lyricsData;
        const text=data?.plain||(data?.lines||[]).map(l=>l.text).join('\n')||('Текст песни пока недоступен');
        nodes.push(['p_lyrics',el('div',{class:'lyrics-panel'},el('div',{class:'row'},el('span',{class:'sub grow'},data?.source||'LRCLIB'),el('button',{class:'icon',title:('Обновить текст песни'),onclick:()=>loadTrackLyrics(true)},iconNode('refresh',14))),el('div',{class:'lyrics-full'+(S.lyricsScroll?' scroll-enabled':''),tabindex:'0',role:'region','aria-label':('Текст песни'),onclick:e=>{e.stopPropagation();S.lyricsScroll=true;e.currentTarget.classList.add('scroll-enabled');},onkeydown:e=>{if(e.key==='Enter'){S.lyricsScroll=true;e.currentTarget.classList.add('scroll-enabled');}}},text))]);
      }
      if(on("p_player"))nodes.unshift(["p_player",player]);
    }
    for(const d of defs) {const node=widgets.querySelector(".lay-"+d.key);if(node)nodes.push([d.key,node]);}
    if(on('p_alarm'))nodes.push(['p_alarm',alarmPlaque()]);
    if(on('p_alarm_days'))nodes.push(['p_alarm_days',alarmDaysPlaque()]);
    const empty={p_player:()=>el("div",{class:"widget"},wHead("music","Плеер"),el("div",{class:"sub"},("Запустите музыку в любом плеере"))),p_lyrics:()=>el("div",{class:"widget"},wHead("note","Текст песни"),el("div",{class:"sub"},("Текст песни пока недоступен")))};
    // Эквалайзер панели (p_eq) удалён — будет переделан заново.
    for(const [key,make]of Object.entries(empty))if(on(key)&&!nodes.some(([k])=>k===key))nodes.push([key,make()]);
    return [gridRegion(S.cfg.island,"now",nodes)];
  }
  if (widgets.children.length) blocks.push(widgets);
  if (on("p_alarm")) blocks.push(alarmPlaque());
  if (on("p_alarm_days")) blocks.push(alarmDaysPlaque());
  if (!blocks.length) blocks.push(el("div", { class: "empty" }, ("Здесь всё скрыто — нажмите ✎, чтобы вернуть элементы")));
  return blocks;
}

const TOOL_BUTTONS = [
  ["shot_area", "crop", "Область", () => hotkey("shot_area")],
  ["shot_screen", "monitor", "Экран", () => hotkey("shot_screen")],
  ["ocr", "ocr", "Текст (OCR)", () => hotkey("ocr")],
  ["qr", "qr", "QR-код", () => hotkey("qr")],
  ["color", "pip", "Пипетка", () => hotkey("color")],
  ["record", "rec", "Запись экрана", () => hotkey("record")],
  ["record_area", "shot", "Запись области", () => invoke("open_selector", { purpose: "record" })],
  ["dictation", "keyboard", "Диктовка", () => hotkey("dictation")],
  ["note", "note", "Заметка", () => openBar("заметка: ")],
  ["timer", "timer", "Таймер", () => openBar("таймер ")],
];

function panelTools() {
  const visibleTools = TOOL_BUTTONS.filter(([id]) => listOn(S.cfg.island, "tools", id));
  const grid = el("div", { class: "grid" }, TOOL_BUTTONS.filter(([id]) => listOn(S.cfg.island, "tools", id)).map(([, ic, name, fn]) =>
    el("button", { class: "tile", onclick: (e) => { e.stopPropagation(); S.expanded = false; S.pinned = false; render(); fn(); } }, el("span", { class: "ic" }, iconNode(ic, 18)), el("span", {}, (name)))));
  const out = [grid];
  if (on("obs") && S.obs && S.obs.connected) {
    out.push(el("div", { class: "row obs" }, el("span", { class: "sub" }, "OBS"),
      el("button", { class: "btn" + (S.obs.recording ? " danger" : ""), onclick: () => core.try("obs.record", { command: "toggle" }) }, S.obs.recording ? ("Остановить запись") : ("Запись экрана")),
      el("button", { class: "btn" + (S.obs.streaming ? " danger" : ""), onclick: () => core.try("obs.stream", { command: "toggle" }) }, ("Эфир")),
      (S.obs.scenes || []).slice(0, 4).map((sc) => el("button", { class: "btn ghost" + (sc === S.obs.scene ? " on" : ""), onclick: () => core.try("obs.set_scene", { name: sc }) }, sc))));
  }
  if(on("obs")&&!out[1])out.push(el("button",{class:"widget hint",onclick:()=>invoke("show_main",{tab:"settings"})},wHead("rec","Управление OBS"),el("span",{class:"sub"},("Подключите OBS в настройках интеграций"))));
  if(S.cfg.island.visual_layout?.tools) return [gridRegion(S.cfg.island,"tools",[
    ...[...grid.children].map((node,i)=>[visibleTools[i][0],node]),["obs",out[1]]])];
  return out;
}

async function loadClip() {
  const request = ++clipLoadRequest;
  const res = await core.try("clipboard.list", { limit: 20 });
  if (request !== clipLoadRequest) return;
  const items = Array.isArray(res) ? res : res && Array.isArray(res.items) ? res.items : null;
  if (!items) {
    if (res && res.error) toastCard(("Буфер обмена"), res.error);
    return;
  }
  S.clip = items;
  if (S.clipExpanded && !items.some((item) => item.id === S.clipExpanded.id)) {
    clipOpenRequest++;
    S.clipExpanded = null;
  }
  render();
}

async function toggleClip(itemId) {
  if (S.clipExpanded && S.clipExpanded.id === itemId) {
    clipOpenRequest++;
    S.clipExpanded = null;
    render();
    return;
  }
  const request = ++clipOpenRequest;
  S.clipExpanded = { id: itemId, loading: true, text: "" };
  render();
  const item = await core.try("clipboard.get", { item_id: itemId });
  if (request !== clipOpenRequest || !S.clipExpanded || S.clipExpanded.id !== itemId) return;
  if (!item || item.error || typeof item.text !== "string") {
    S.clipExpanded = null;
    toastCard(("Буфер обмена"), item && item.error || ("Не удалось загрузить полный текст записи"));
  } else {
    S.clipExpanded = { id: itemId, loading: false, text: item.text };
  }
  render();
}

// «Копировать»: полный текст записи — в системный буфер пользователя (без вставки в активное окно).
async function copyClip(item) {
  let text;
  try { text = await clipboardText(core,item.id); }
  catch(error){toastCard(('Буфер обмена'),error.message);return;}

  try {
    await navigator.clipboard.writeText(text);
  } catch (e) {
    toastCard(("Буфер обмена"), (e && e.message) || ("Не удалось скопировать запись"));
    return;
  }
  pushCard({ title: ("Скопировано"), text: text.slice(0, 90), kind: "ok", icon: "clip", timeout: 2 });
}

async function setClipPinned(itemId, pinned) {
  const result = await core.try("clipboard.pin", { item_id: itemId, pinned });
  if (!result || result.error || !result.ok) {
    toastCard(("Буфер обмена"), result && result.error || ("Не удалось изменить закрепление записи"));
    return;
  }
  await loadClip();
}

async function deleteClip(itemId) {
  const result = await core.try("clipboard.delete", { item_id: itemId });
  if (!result || result.error || !result.ok) {
    toastCard(("Буфер обмена"), result && result.error || ("Не удалось удалить запись"));
    return;
  }
  await loadClip();
}

function panelClip() {
  if (!S.clip.length) return [el("div", { class: "empty" }, ("История буфера пуста"))];
  return [el("div", { class: "clip-list" }, S.clip.map((c) => {
    const expanded = S.clipExpanded && S.clipExpanded.id === c.id;
    const preview = String(c.preview || c.text || "");
    const text = expanded ? S.clipExpanded.loading ? ("Загрузка полного текста…") : S.clipExpanded.text : preview.slice(0, 160);
    return el("div", { class: "clip" + (c.pinned ? " pinned" : "") + (expanded ? " expanded" : "") },
      el("button", { class: "clip-content", type: "button", "aria-expanded": !!expanded,
        "aria-label": expanded ? ("Свернуть запись буфера обмена") : ("Раскрыть запись буфера обмена") + ", " + (c.length || preview.length) + " " + ("симв."),
        title: expanded ? ("Свернуть запись буфера обмена") : ("Показать полностью"), onclick: () => toggleClip(c.id) },
        c.kind === "image" && c.preview && !expanded ? el("img", { src: c.preview, alt: "Предпросмотр изображения" }) : el("span", { class: "t" }, text)),
      el("button", { class: "btn ghost clip-copy", type: "button", title: ("Скопировать в буфер обмена"), onclick: () => copyClip(c) }, ("Копировать")),
      el("button", { class: "icon", type: "button", title: c.pinned ? ("Открепить") : ("Закрепить"), "aria-label": c.pinned ? ("Открепить запись") : ("Закрепить запись"), onclick: () => setClipPinned(c.id, !c.pinned) }, c.pinned ? "★" : "☆"),
      el("button", { class: "icon", type: "button", title: ("Удалить"), "aria-label": ("Удалить запись"), onclick: () => deleteClip(c.id) }, "✕"));
  }))];
}

function panelAgent() {
  const input=el('textarea',{class:'agent-input',rows:3,placeholder:('Задача для Эйдоса…'),'data-focus-key':'agent-input'},S.agentDraft||'');
  input.addEventListener('input',()=>{S.agentDraft=input.value;});
  input.addEventListener('focus',()=>invoke('island_focus',{focus:true}));
  input.addEventListener('blur',()=>invoke('island_focus',{focus:false}));
  const send=async()=>{
    const text=input.value.trim();if(!text||S.agentSending||BUSY.has(S.agent.state))return;
    S.agentSending=true;S.agentDraft=text;render();
    const r=await core.try('agent.ask',{text,source:'island'});
    S.agentSending=false;
    if(r?.error||!r)toastCard(('Не получилось'),r?.error||('Ядро не подключено'));else S.agentDraft='';
    render();
  };
  input.addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();send();}if(e.key==='Escape')input.blur();});
  const busy=BUSY.has(S.agent.state);
  return [el('section',{class:'agent-panel'},
    el('div',{class:'agent-status'},el('div',{},el('b',{},stateLabel(S.agent.state)),on('pa_model')?el('div',{class:'sub'},S.router||('Модель пока не выбрана')):null),
      busy?el('button',{class:'btn danger',onclick:stopAll},iconNode('stop',14),('Стоп')):iconNode('chat',24)),
    on('pa_steps')&&S.agent.steps.length?el('div',{class:'agent-steps'},S.agent.steps.slice(-6).map((s)=>agentStepRow(s,'panel'))):null,
    on('pa_reply')?el('div',{class:'agent-reply'},S.agent.lastReply||('Задайте вопрос или поручите задачу')):null,
    on('pa_input')?el('div',{class:'agent-compose'},input,el('div',{class:'row'},el('span',{class:'sub grow'},'Enter · '+('Отправить')+' / Shift+Enter · '+('Новая строка')),micButton(()=>mic.start('ask',micOpts())),el('button',{class:'btn primary',disabled:busy||S.agentSending,onclick:send},('Отправить')))):null)];
}

function renderCards() {
  const signature=JSON.stringify(S.cards);
  if(cardsBox.dataset.signature===signature)return;
  cardsBox.dataset.signature=signature;
  cardsBox.replaceChildren(...S.cards.map((c) =>
    el("div", { class: "card " + (c.kind || "info") + (c.out ? " out" : "") },
      c.swatch ? el("span", { class: "ic swatch", style: { background: c.swatch } }) : el("span", { class: "ic" }, icon(c.icon || (c.kind === "ok" ? "check" : c.kind === "error" ? "close" : c.kind === "warn" ? "alert" : "info"))),
      el("div", { class: "body" }, el("div", { class: "title" }, c.title || ""), c.text ? el("div", { class: "text" }, c.text) : null,
        c.image ? el("img", { class: "thumb", src: c.image }) : null,
        (c.actions || []).length ? el("div", { class: "row actions" }, c.actions.map((a) =>
          el("button", { class: "btn" + (a.primary ? " primary" : "") + (a.big ? " big" : ""), onclick: () => { core.try("island.action", { card_id: c.id, action: a.id, data: a.data }); dropCard(c.id); } }, a.label))) : null),
      el("button", { class: "icon x", onclick: () => dropCard(c.id) }, "✕"))));
}

// Раньше здесь жила updateNear(): на пересечении 64px от контура она вызывала render() —
// полную пересборку DOM. Флаг «рядом» нигде не читался, а пересборка заново запускала
// анимации иконок (часы «моргали»), когда курсор проходил мимо островка. Удалено.

// Смена только видимости (подворот/возврат) не должна пересобирать содержимое: полная
// пересборка заново запускает CSS-анимации иконок (двоеточие часов «моргает», логотип
// дёргается). Если вид не изменился, ограничиваемся классом и хит-регионом.
function applyVisibility() {
  if (!isl) return;
  const m = mode();
  if (isl.dataset.mode !== m) { render(); return; }
  const hidden = tucked(m);
  if (hidden !== logHidden) { logHidden = hidden; islandLog(hidden ? "островок скрылся (подворот)" : "островок показан"); }
  root.classList.toggle("hidden", hidden);
  scheduleHit();
}

function tucked(m) {
  // Карандаш настроек: островок убирается сразу, независимо от auto_hide.
  if (S.forceTuck) return true;
  const I = S.cfg.island;
  const editing=isl.contains(document.activeElement?.closest('input,textarea,[contenteditable=true]'));
  const quiet=!!I.auto_hide&&!S.coreStarting&&!S.hover&&!S.expanded&&!S.pinned&&!editing&&!S.bar.open&&['idle','music'].includes(m);
  // Карточки НЕ держат островок: он скрывается, а карточки остаются висеть под полоской
  // и исчезают по своим таймаутам (dropCard), показываясь в полном виде при раскрытии.
  // Пока ядро запускается (S.coreStarting), капсула «Ядро запускается» не скрывается.
  if(!quiet){quietSince=Date.now();clearTimeout(tuckTimer);tuckTimer=null;return false;}
  if(S.hideRequested)return true;
  const wait=1000;
  const left = quietSince + wait - Date.now();
  if (left <= 0) { peeked = false; return true; }
  if (!tuckTimer) tuckTimer = setTimeout(() => { tuckTimer = null; applyVisibility(); }, left + 30);
  return false;
}

function peek() {
  if (!root.classList.contains("hidden")) return;
  S.forceTuck = false;
  S.hideRequested=false;peeked = true; S.hover = true; S.peekAt = Date.now();
  clearTimeout(leaveTimer);
  applyVisibility();
}

let lastMode = "";

// ------------------------------------------------------------------ отладка в консоль
// Пользовательская диагностика: какой вид островка открыт и что происходит.
// Пишет в DevTools (console) и в терминал ядра через команду js_log (println! в Rust).
// Штамп сборки в каждой строке сразу показывает, какой бандл загрузило окно.
const ISLAND_BUILD = "island-2026-11-19-agent-cards";
let logHidden = null, logWaiting = false;
const DEBUG_LOGS = false; // диагностика: true - события островка в консоль и терминал ядра
function islandLog(message) {
  if (!DEBUG_LOGS) return;
  const line = `[${ISLAND_BUILD}] ${message}`;
  try { console.log(line); } catch (_) { /* DevTools закрыт */ }
  try { invoke("js_log", { message: line }); } catch (_) { /* браузер без Tauri */ }
}
// Новый CSS содержит правило .tool-mono (карточки шагов агента); его отсутствие
// в styleSheets означает, что окно работает со старыми стилями.
function cssStamp() {
  try {
    const fresh = [...document.styleSheets].some((s) => {
      let rules; try { rules = s.cssRules; } catch (_) { return false; }
      return [...rules].some((r) => r.selectorText && r.selectorText.includes("tool-mono"));
    });
    return fresh ? "CSS новый" : "CSS СТАРЫЙ";
  } catch (_) { return "CSS ?"; }
}

// состояние плавной прокрутки: модульного уровня - render() тоже проверяет активную прокрутку
const smoothScrolls = new Map();
let scrollRaf = 0, scrollLast = 0;

function render() {
  if (!isl||S.resizing) return;
  // Активная прокрутка панели: полный render() сносит скроллируемый DOM и рвёт ленту -
  // откладываем до окончания (последний вызов побеждает, тикер сам дотягивает и вызывает).
  if (smoothScrolls.size) { S.renderQueued = true; return; }
  const scrollNodes=()=>[isl,...isl.querySelectorAll('.panel-body,.island-cell,.lyrics-full,.agent-reply')];
  const oldTab=isl.dataset.panelTab;
  const oldDetail=isl.dataset.panelDetail||"";
  // Ключ включает и детальную вкладку: без него скролл деталек не сохранялся и
  // секундный ре-рендер откатывал его вверх.
  if(isl.dataset.mode==='panel'&&oldTab)panelScroll.set(oldTab+(oldDetail?"|"+oldDetail:""),scrollNodes().map(n=>({x:n.scrollLeft,y:n.scrollTop})));
  const focused=document.activeElement?.dataset.focusKey;
  const selection=focused?[document.activeElement.selectionStart,document.activeElement.selectionEnd]:null;
  // Ре-рендер пересобирает DOM: сфокусированный input умирает БЕЗ события blur
  // (фокус молча уходит в body), и Rust навсегда держит island_focus=true.
  const ae=document.activeElement;
  const focusedBefore=ae&&ae.matches?.("input,textarea")&&isl.contains(ae)?ae:null;
  const m = mode();
  // Раскрытие панели/бара: первый рендер задаёт раскладку, повторные в течение 520 мс
  // (индикаторы, погода и прочие асинхронные данные) откладываются - иконки не
  // "дозревают" посреди анимации ширины, островок не дёргается.
  if (S.quietUntil && Date.now() < S.quietUntil && (m === "panel" || m === "bar") && S.quietDone) {
    S.expandQueued = true; return;
  }
  // Большой островок (панель/командная строка) запрашивает полный ввод: Rust-хит-луп
  // отдаёт ему мышь и клавиатуру, когда курсор входит в островок, и возвращает
  // управление пользователю, когда курсор выходит.
  const wantInput = m === "panel" || m === "bar";
  if (wantInput !== render.wantInput) {
    render.wantInput = wantInput;
    invoke("island_input", { want: wantInput });
  }
  // pop-анимация смены вида учитывает и переход «Ядро запускается» → готовые иконки
  const vk = S.coreStarting ? "booting:" + m : m;
  if (vk !== lastMode) {
    islandLog(`вид: ${lastMode || "старт"} → ${vk}` + (BUSY.has(S.agent.state) ? ` (агент: ${S.agent.state})` : ""));
    if (lastMode === "panel" && m !== "panel" && fluid) fluid.resetEdge();
    if (m === "panel" || m === "bar") {
      S.quietUntil = Date.now() + 520; S.quietDone = false;
      clearTimeout(render.quietFlush);
      render.quietFlush = setTimeout(() => { if (S.expandQueued) { S.expandQueued = false; render(); } }, 540);
    } else S.quietUntil = 0;
    isl.dataset.prev = lastMode; lastMode = vk;
    // pop/enter - только на капсулах: при раскрытии в панель наложение анимаций
    // масштаба и ширины давало подёргивание островка и иконок.
    if (["idle", "music", "timer", "rec", "mic"].includes(m)) {
      isl.classList.remove("pop", "enter"); void isl.offsetWidth; isl.classList.add("pop", "enter"); clearTimeout(render.enterT); render.enterT = setTimeout(() => isl.classList.remove("enter"), 380);
    }
  }
  isl.dataset.mode = m;
  isl.dataset.edge = S.cfg.island.eq_edge === false ? "off" : "on";
  isl.dataset.playing = S.media.active && S.media.playing ? "1" : "0";
  // акцент капсулы: цвет трека, если есть, иначе — акцент темы (хардкод #7c8cff
  // перекрывал тему для батареи, щита и всего внутри острова)
  const mediaAccent = cssColor(S.cfg.island.waves?.color || (S.media.active ? S.media.accent : ""));
  if (S.media.active && mediaAccent) isl.style.setProperty("--accent", mediaAccent);
  else isl.style.removeProperty("--accent");
  const coverUrl = S.media.active ? cssUrl(S.media.cover) : "";
  isl.style.setProperty("--cover", coverUrl ? "url(" + JSON.stringify(coverUrl) + ")" : "none");
  isl.classList.toggle("flash", Date.now() - S.flash < 500);
  isl.classList.toggle("away", S.away);
  isl.dataset.music = musicKind();
  isl.dataset.lyric = m === "music" && musicKind() === "wide" && S.cfg.island.lyrics !== false && S.lyric ? "1" : "0";
  const hidden = tucked(m);
  if (hidden !== logHidden) { logHidden = hidden; islandLog(hidden ? "островок скрылся (подворот)" : "островок показан"); }
  root.classList.toggle("hidden", hidden);
  root.dataset.playing = isl.dataset.playing;
  const themeAccent = cssColor(getComputedStyle(document.documentElement).getPropertyValue("--accent"))
    || cssColor(S.media.active ? S.media.accent : "");
  root.style.setProperty("--accent", mediaAccent || themeAccent || "#7c8cff");
  root.style.setProperty("--lip-width", `${Math.max(1, isl.offsetWidth)}px`);
  root.classList.toggle("through", !!S.cfg.island.through_mode && (m === "idle" || m === "music" || m === "timer" || m === "rec"));
  const focusedValue = m === "bar" ? null : undefined;
  let content = (VIEWS[m] || VIEWS.idle)().filter(Boolean);
  if (S.cfg.island.visual_layout?.activity && ["agent","reply","mic"].includes(m)) {
    const nodes=[];
    const stop=content[0]?.querySelector(".stop"), meter=content[0]?.querySelector(".eq.mic");
    if(stop) nodes.push(["agent_stop",stop]);
    if(meter) nodes.push(["mic_meter",meter]);
    if(content[1])nodes.push([m==="reply"?"reply_text":"agent_steps",content[1]]);
    content=[content[0],gridRegion(S.cfg.island,"activity",nodes)];
  }
  isl.replaceChildren(...content);
  if (m === "agent") {
    // Самотчёт отрисовки: сколько карточек шагов реально в DOM и какой CSS.
    // Логируем только при изменении (сигнатура = число карточек + класс первой).
    const cards = [...isl.querySelectorAll(".step")];
    const sig = cards.length + ":" + (cards[0]?.className || "");
    if (render.agentSig !== sig) {
      render.agentSig = sig;
      islandLog(`вид agent отрисован: карточек ${cards.length}, ${cssStamp()}, tool-mono: ${isl.querySelectorAll(".tool-mono").length}` +
        (cards.length ? `, первая: class="${cards[0].className}"` : ""));
    }
  } else render.agentSig = null;
  isl.classList.toggle("visual-capsule",m==="idle" && !!S.cfg.island.visual_layout?.capsule);
  isl.classList.toggle("visual-music",m==="music" && !!S.cfg.island.visual_layout?.music);
  void focusedValue;
  isl.dataset.panelTab=m==='panel'?S.tab:'';
  isl.dataset.panelDetail=m==='panel'?(S.capsuleDetail||''):'';
  if(m==='panel'){
    const size=panelSize(S.cfg.island.panel_size?.[S.tab]);isl.style.width=size.w+'px';isl.style.height=S.capsuleDetail?'auto':S.cfg.island.panel_size?.[S.tab]?.h?size.h+'px':'auto';isl.style.minHeight='0';isl.style.maxHeight=Math.max(120,(innerHeight-20)/(Number(S.cfg.island.scale)||1))+'px';
    const saved=panelScroll.get(S.tab+(S.capsuleDetail?"|"+S.capsuleDetail:""))||[];
    scrollNodes().forEach((n,i)=>{if(saved[i]){n.scrollLeft=saved[i].x;n.scrollTop=saved[i].y;}});
    if(focused){const next=isl.querySelector(`[data-focus-key="${focused}"]`);if(next){next.focus({preventScroll:true});if(selection)next.setSelectionRange(...selection);}}
  }else{isl.style.height='';isl.style.minHeight='';isl.style.maxHeight='';}
  // Фокус не вернулся после пересборки (в panel-ветке выше он восстанавливается) —
  // явно отпускаем island_focus, чтобы окно не оставалось «сфокусированным» навсегда.
  // В открытой панели фокус держим независимо: он нужен колесу прокрутки (см. выше).
  if (focusedBefore && !isl.contains(document.activeElement) && m !== "panel") invoke("island_focus", { focus: false });
  const waveColor=cssColor(S.cfg.island.waves?.color || (S.media.active ? S.media.accent : ""))
    || cssColor(getComputedStyle(isl).getPropertyValue('--accent')) || "#7c8cff";
  isl.style.setProperty('--music-color',waveColor);
  isl.classList.toggle('music-tinted',m!=='panel'&&!!S.media.active);

  // Мини-островок: капсула сжимается и растягивается под набор включённых элементов,
  // плечи слева и справа делаются равными — часы стоят ровно по центру островка.
  // Волны флюида читают offsetWidth каждый кадр и следуют за шириной сами.
  if (m === "idle" && !S.cfg.island.visual_layout?.capsule) {
    const fixed = Number((S.cfg.island.layout || {}).width) || 0;
    if (fixed >= 150) {
      isl.style.width = fixed + "px";
      root.style.setProperty("--lip-width", fixed + "px");
    } else {
      const row = isl.querySelector(".row.tri");
      if (row && row.children.length >= 3) {
        isl.style.width = "max-content";
        const [l, mid, r] = [...row.children].slice(0, 3).map((c) => c.getBoundingClientRect().width);
        const side = Math.max(l, r);
        // 12px — паддинг капсулы (6+6), 16px — два гэпа сетки по 8
        const total = Math.max(150, Math.min(760, Math.ceil(mid + side * 2 + 16 + 12)));
        isl.style.width = total + "px";
        root.style.setProperty("--lip-width", total + "px");
      } else isl.style.width = "";
    }
  } else if (m === "agent") {
    // Островок тянется под карточки шагов агента (340–720px), как капсула под свой контент.
    // Замер без width-перехода: иначе getBoundingClientRect вернёт промежуточное значение.
    const prevTransition = isl.style.transition;
    isl.style.transition = "none";
    isl.style.width = "max-content";
    const natural = Math.ceil(isl.getBoundingClientRect().width);
    const total = Math.max(340, Math.min(720, natural));
    isl.style.width = total + "px";
    void isl.offsetWidth;
    isl.style.transition = prevTransition;
    root.style.setProperty("--lip-width", total + "px");
  } else if (m!=="panel"&&isl.style.width) isl.style.width = "";
  renderCards();
  scheduleHit();
  if (S.quietUntil && Date.now() < S.quietUntil) S.quietDone = true;
}

// ------------------------------------------------------------------ hit region (клики сквозь пустое место)

let hitQueued = false;
function scheduleHit() {
  if (hitQueued) return;
  hitQueued = true;
  requestAnimationFrame(() => {
    hitQueued = false;
    const r = isl.getBoundingClientRect();
    if (root.classList.contains("through")) { invoke("set_hit_region", { x: 0, y: 0, width: 0, height: 0 }); return; }
    if (root.classList.contains("hidden")) {
      // Карточки при скрытом острове всплывают рядом с полоской, а не там, где стояли
      // бы под раскрытой капсулой: до .cards в потоке 6(margin)+H(остров)-3+64(canvas),
      // целевая высота 14px — сразу под 12px-полоской. Возврат на место — по CSS-переходу.
      cardsBox.style.marginTop = `${-(isl.offsetHeight + 53)}px`;
      // Регион кликов обязан накрывать и всплывшие карточки: иначе кнопки карточки
      // (Отключить/закрыть) мертвы — клики проходят сквозь окно мимо 12px-полоски.
      // Без карточек высота остаётся ровно 12px: Rust по ней распознаёт «полоску»
      // и требует секунду удержания курсора (main.rs:301) — островок всплывает
      // не от случайного касания. Карточки регион расширяют и задержку снимают,
      // чтобы их кнопки нажимались сразу.
      const lr = lip.getBoundingClientRect();
      let x1 = lr.left, x2 = lr.right, y2 = 12;
      for (const c of cardsBox.children) {
        const cr = c.getBoundingClientRect();
        x1 = Math.min(x1, cr.left); x2 = Math.max(x2, cr.right); y2 = Math.max(y2, cr.bottom);
      }
      invoke("set_hit_region", { x: Math.round(x1) - 4, y: 0, width: Math.round(x2 - x1) + 8, height: Math.round(y2) });
      return;
    }
    cardsBox.style.marginTop = "";
    let x1 = r.left, y1 = r.top, x2 = r.right, y2 = r.bottom;
    for (const c of cardsBox.children) {
      const cr = c.getBoundingClientRect();
      x1 = Math.min(x1, cr.left); x2 = Math.max(x2, cr.right); y2 = Math.max(y2, cr.bottom);
    }
    const pad = S.cfg.island.edge_open === false ? 4 : 8;
    const halo=root.querySelector('.island-halo');
    if(halo)Object.assign(halo.style,{left:(r.left-pad)+'px',top:r.top+'px',width:(r.width+pad*2)+'px',height:(r.height+pad)+'px'});
    invoke("set_hit_region", { x: x1 - pad, y: y1, width: x2 - x1 + pad * 2, height: y2 - y1 + pad });
  });
}

// ------------------------------------------------------------------ actions

function micButton(onclick) {
  const b = el("button", { class: "icon mic", title: ("Голосом"), onclick: () => (mic.active ? mic.stop() : onclick()) }, micIcon());
  setMicState(b, S.mic);
  return b;
}

function micOpts() {
  const a = S.cfg.audio || {};
  return { deviceId: a.input_device || "", silenceMs: a.silence_ms || 1300 };
}

function stopAll() {
  mic.cancel();
  core.try("agent.stop");
  core.try("voice.stop");
  pushCard({ title: ("Остановлено"), text: ("Агент прервал текущую задачу"), kind: "warn", timeout: 3 });
}

function answerConfirm(approve) {
  const c = S.agent.confirm;
  if (!c) return;
  S.agent.confirm = null;
  core.try("agent.confirm", { step_id: c.id, approve });
  render();
}

function pushCard(card) {
  const c = Object.assign({ id: "local-" + Math.random().toString(36).slice(2), timeout: 6 }, card);
  S.cards = S.cards.filter((x) => x.id !== c.id).concat(c).slice(-4);
  if (c.timeout) setTimeout(() => dropCard(c.id), c.timeout * 1000);
  if (fluid && (c.kind === "ok" || c.kind === "success")) fluid.bead();
  render();
}

function dropCard(id) {
  const c = S.cards.find((x) => x.id === id);
  if (!c || c.out) return;
  c.out = true;
  renderCards();
  setTimeout(() => { S.cards = S.cards.filter((x) => x.id !== id); render(); }, 260);
}

async function openBar(text = "") {
  S.bar = { open: true, text, items: [], sel: 0 };
  S.expanded = false;
  await invoke("island_focus", { focus: true });
  render();
  queryBar();
}

function closeBar() {
  if (!S.bar.open) return;
  S.bar.open = false;
  invoke("island_focus", { focus: false });
  render();
}

function queryBar() {
  clearTimeout(barTimer);
  invalidateBar(S.bar);
  const request=++barRequest;
  render();
  barTimer = setTimeout(async () => {
    const text = S.bar.text;
    const items = await core.try("commandbar.query", { text });
    if (request===barRequest && S.bar.open && S.bar.text === text && Array.isArray(items)) { S.bar.items = items; S.bar.resultsText=text; render(); }
  }, 90);
}

async function runBar(i) {
  // Wait for the current search; Enter must not dispatch a different action meanwhile.
  if(S.bar.resultsText!==S.bar.text)return;
  const it = barItem(S.bar,i);
  if (!it) {
    if (S.bar.text.trim()) { core.try("agent.ask", { text: S.bar.text.trim(), source: "commandbar" }); closeBar(); }
    return;
  }
  closeBar();
  const res = await core.try("commandbar.run", { action: it.action, key: it.key });
  if (res && res.error) pushCard({ title: ("Не получилось"), text: res.error, kind: "error" });
}

function barKey(e) {
  const n = Math.min(8, S.bar.items.length);
  if (e.key === "Escape") { e.preventDefault(); closeBar(); }
  else if (e.key === "ArrowDown") { e.preventDefault(); S.bar.sel = n ? (S.bar.sel + 1) % n : 0; render(); }
  else if (e.key === "ArrowUp") { e.preventDefault(); S.bar.sel = n ? (S.bar.sel - 1 + n) % n : 0; render(); }
  else if (e.key === "Enter") { e.preventDefault(); runBar(S.bar.sel); }
  else if (e.key === "Tab") { e.preventDefault(); const it = S.bar.items[S.bar.sel]; if (it) { S.bar.text = it.title.replace(/^.*?:\s*/, ""); render(); queryBar(); } }
}

async function hotkey(name) {
  switch (name) {
    case "toggle": S.forceTuck = false; S.pinned = !S.pinned; S.expanded = S.pinned; render(); break;
    case "voice": if (mic.active) mic.stop(); else mic.start("ask", micOpts()); break;
    case "dictation": if (mic.active) mic.stop(); else mic.start("dictation", micOpts()); break;
    case "command_bar": S.bar.open ? closeBar() : openBar(); break;
    case "clipboard": S.pinned = true; S.tab = "clip"; await loadClip(); render(); break;
    case "shot_area": invoke("open_selector", { purpose: "shot" }); break;
    case "ocr": invoke("open_selector", { purpose: "ocr" }); break;
    case "qr": invoke("open_selector", { purpose: "qr" }); break;
    case "shot_screen": await reportResult("Скриншот", core.call("capture.screenshot", { mode: "screen" })); break;
    case "color": S.pinned = false; S.expanded = false; render(); await reportResult("Пипетка", core.call("capture.color", { wait: true, timeout: 30 }, 40000), true); break;
    case "record": await reportResult("Запись экрана", core.call("recorder.toggle", {}), true); break;
    case "paste_plain": core.try("clipboard.paste_plain"); break;
    case "mic_mute": core.try("voice.stop"); mic.cancel(); await reportResult(('Микрофон'), core.call('status.mic_mute')); break;
    case "stop_agent": stopAll(); break;
    case "chat": invoke("show_main", { tab: "chat" }); break;
    default: break;
  }
}

async function reportResult(title, promise, quiet = false) {
  try { await promise; } catch (e) { pushCard({ title, text: e.message || String(e), kind: "error" }); return; }
  if (!quiet) S.flash = Date.now();
  render();
}

// ------------------------------------------------------------------ фокус-сессия, таймер сна, здоровье

const FOCUS_KEY = "idos.focus";
function saveFocus() {
  try { localStorage.setItem(FOCUS_KEY, JSON.stringify(S.focus)); } catch (e) { /* приватный режим */ }
}

function focusStart(phase) {
  const mins = phase === "break" ? (S.focus && S.focus.breakMin) || 5 : (S.focus && S.focus.focusMin) || 25;
  S.focus = Object.assign(S.focus || { focusMin: 25, breakMin: 5 }, { phase, endsAt: Date.now() / 1000 + mins * 60, left: 0 });
  saveFocus();
}

// клик по блоку: нет сессии — старт (25 минут), идёт — пауза/продолжить
function toggleFocus() {
  const f = S.focus;
  if (!f) {
    focusStart("focus");
    pushCard({ title: ("Фокус-сессия"), text: ("25 минут работы — затем перерыв"), kind: "info", icon: "ring", timeout: 4 });
    render();
    return;
  }
  if (f.endsAt) { f.left = Math.max(0, f.endsAt - Date.now() / 1000); f.endsAt = 0; }
  else { f.endsAt = Date.now() / 1000 + (f.left || (f.phase === "break" ? 5 : 25) * 60); f.left = 0; }
  saveFocus();
  render();
}

function focusTick() {
  const f = S.focus;
  if (!f || !f.endsAt || f.endsAt - Date.now() / 1000 > 0) return;
  // карточки смены фаз — те же «напоминания о перерывах»: выключены по умолчанию,
  // включаются настройкой «Здоровье и фокус» в общих настройках
  const notify = !!(S.cfg.island && S.cfg.island.health && S.cfg.island.health.enabled);
  if (f.phase === "focus") {
    f.phase = "break";
    f.endsAt = Date.now() / 1000 + (f.breakMin || 5) * 60;
    if (notify) {
      pushCard({ title: ("Перерыв"), text: `Фокус-сессия завершена — ${f.breakMin || 5} минут перерыва`, kind: "ok", icon: "ring", timeout: 6 });
      if (fluid) fluid.bead();
    }
  } else {
    f.phase = "focus";
    f.endsAt = Date.now() / 1000 + (f.focusMin || 25) * 60;
    if (notify) pushCard({ title: ("Фокус-сессия"), text: ("Перерыв закончен — за работу"), kind: "info", icon: "ring", timeout: 5 });
  }
  saveFocus();
}

function sleepTick() {
  const sl = S.sleep;
  if (!sl || !sl.endsAt || sl.endsAt - Date.now() / 1000 > 0) return;
  S.sleep = null;
  core.try("system.power", { action: "sleep" });
  pushCard({ title: ("Таймер сна"), text: ("Перевожу компьютер в сон"), kind: "info", icon: "hourglass", timeout: 5 });
}

// Здоровье: раз в заданный интервал карточка «перерыв»; островок сам всплывает, если включено.
function healthTick() {
  const H = (S.cfg.island && S.cfg.island.health) || {};
  if (!H.enabled || S.cards.some((c) => c.id === "health-break")) return;
  if (Date.now() - (S.healthAt || 0) >= (H.interval || 45) * 60000) {
    S.healthAt = Date.now();
    pushCard({ id: "health-break", title: ("Пора сделать перерыв"), text: ("Встань и пройдись — глаза отдохнут. 20 секунд смотри вдаль."), kind: "info", icon: "eye", timeout: 30,
      actions: [{ id: "done", label: ("Готово"), primary: true }] });
    // Островок НЕ всплывает: карточка живёт под полоской до своего таймаута
    // или действия «Готово», островок скрывается как обычно.
    render();
  }
}

async function applyConfig(cfg) {
  S.cfg = Object.assign({ island: {}, hotkeys: {} }, cfg || {});
  S.cfg.island = normalizedIsland(S.cfg.island);
  const isl0 = S.cfg.island;
  const waves = isl0.waves || {};
  const lipPeriod = Math.max(0.5, Math.min(6, Number(waves.lip_breath_period_s ?? 2.4)));
  const reducedMotion = waves.respect_reduced_motion !== false && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  root.style.setProperty("--wave-lip-animation", waves.lip_breath_enabled === false || reducedMotion ? "none" : `lipbreath ${lipPeriod}s ease-in-out infinite`);
  if (/^#[0-9a-f]{6}$/i.test(waves.color || "")) root.style.setProperty("--wave-accent", waves.color);
  else root.style.removeProperty("--wave-accent");
  document.documentElement.style.setProperty("--scale", String(isl0.scale || 1));
  document.documentElement.style.setProperty("--op-closed", String(isl0.opacity_collapsed ?? 1));
  document.documentElement.style.setProperty("--op-open", String(isl0.opacity_open ?? 1));
  await invoke("island_place", { monitor: Number(isl0.monitor || 0), offsetX: Number(isl0.offset_x || 0) });
  await invoke("set_capture_visible", { visible: !!isl0.show_in_capture });
  const map = {};
  const invalid = [];
  for (const [k, v] of Object.entries(S.cfg.hotkeys || {})) {
    if (!v) continue;
    const parts = String(v).split("+").map((part) => part.trim().toLowerCase());
    if (parts.includes("*") || parts.includes("numpadmultiply") || (parts.includes("shift") && parts.includes("8"))) {
      invalid.push(k + ": " + `сочетание «${v}» не поддерживается (клавиша * недоступна). Выберите другое сочетание.`);
      continue;
    }
    map[k] = String(v);
  }
  const res = await invoke("register_hotkeys", { map });
  const errors = invalid.concat(res && res.errors ? Object.values(res.errors) : []);
  if (errors.length) pushCard({ title: ("Горячие клавиши"), text: errors.join("\n"), kind: "warn", timeout: 10 });
  render();
}

// ------------------------------------------------------------------ wiring

export function mountIsland() {
  document.body.classList.add("view-island");
  S.healthAt = Date.now();
  root = el("div", { class: "stage" });
  isl = el("div", { class: "island", "data-mode": "idle" });
  cardsBox = el("div", { class: "cards" });
  const cv = el("canvas", { class: "fluid" });
  const wideDrops = el("canvas", { class: "wide-drops" });
  lip = el("div", { class: "lip" });
  root.append(lip, isl, cv, wideDrops, cardsBox);
  let fluidCs = null, fluidCsAt = 0;
  fluid = new Fluid(isl, cv, () => {
    const m = mode();
    // getComputedStyle каждый кадр форсирует пересчёт стилей: кэш на 250 мс
    if (!fluidCs || performance.now() - fluidCsAt > 250) { fluidCs = getComputedStyle(isl); fluidCsAt = performance.now(); }
    const cs = fluidCs;
    const waves = S.cfg.island.waves || {};
    return {
      hidden: root.classList.contains("hidden"),
      waves,
      liquid: (S.cfg.island.character || "liquid") === "liquid" && !root.classList.contains("hidden"),
      // Волны флюида остаются и при показе строки песни (lyrics) — раньше lyrics их глушили.
      pill: m !== "panel" && m !== "bar" && m !== "confirm" && musicKind() !== "mini" || m === "idle",
      playing: !!(S.media.active && S.media.playing), edge: S.cfg.island.eq_edge !== false && waves.music_enabled !== false, bands: S.bands,
      booting: !!S.coreStarting,
      idle: m === "idle",
      accent: (waves.color || cs.getPropertyValue("--accent") || "#7c8cff").trim(), bg: cs.backgroundColor,
      scrolling: smoothScrolls.size > 0,
      rainColor: "rgba(150,190,255,0.9)", away: S.away, rain: S.weather && ["rain", "sleet", "thunder", "snow"].includes(S.weather.kind),
    };
  }, wideDrops);
  // Курсор: батчим через rAF (один проход на кадр вместо шторма на каждый mousemove),
  // один чтение прямоугольника, записи --px/--py только когда персонаж виден и значение
  // изменилось - иначе каждая запись инвалидирует стили всего дерева и :hover запаздывает.
  let cursorRaf = 0, cursorX = 0, cursorY = 0, lastPx = "", lastPy = "";
  const applyCursor = () => {
    cursorRaf = 0;
    const x = cursorX, y = cursorY;
    fluid.setCursor(x, y);
    if (root.classList.contains("hidden") || mode() === "panel" || mode() === "bar") return;
    const r = isl.getBoundingClientRect();
    const px = Math.max(-1, Math.min(1, (x - r.left - r.width / 2) / 260)).toFixed(3);
    const py = Math.max(-1, Math.min(1, (y - r.top - r.height / 2) / 160)).toFixed(3);
    if (px !== lastPx) { isl.style.setProperty("--px", px); lastPx = px; }
    if (py !== lastPy) { isl.style.setProperty("--py", py); lastPy = py; }
  };
  const onCursor = (x, y) => {
    cursorX = x; cursorY = y;
    if (!cursorRaf) cursorRaf = requestAnimationFrame(applyCursor);
  };
  document.addEventListener("mousemove", (e) => onCursor(e.clientX, e.clientY));
  listen("island-cursor", (p) => { if (Array.isArray(p)) onCursor(p[0], p[1]); else if (p) onCursor(p.x, p.y); });
  // Клик по полоске при скрытом островке: капсула раскрывается и ОСТАЁТСЯ открытой
  // (первый клик — «обычный островок»); второй клик по капсуле откроет панель.
  // Наведение раскрывается только через Rust-dwell (island-hover) — DOM-события
  // на lip убрали, чтобы фокус окна не обходил секундную задержку.
  lip.addEventListener("click", (e) => { e.preventDefault(); e.stopPropagation(); peek(); S.stick = true; });
  const enter=()=>{S.hover=true;S.forceTuck=false;S.hideRequested=false;clearTimeout(leaveTimer);};
  const leave=()=>{
    clearTimeout(leaveTimer);
    leaveTimer=setTimeout(()=>{
      if(S.pinned||isl.contains(document.activeElement?.closest('input,textarea,[contenteditable=true]')))return;
      S.hover=false;S.stick=false;S.expanded=false;S.hideRequested=true;applyVisibility();
    },1000);
  };
  const halo=el('div',{class:'island-halo',onclick:()=>isl.click()});root.prepend(halo);
  for(const node of [isl,halo,lip]){node.addEventListener('mouseenter',enter);node.addEventListener('mouseleave',leave);}
  document.body.append(root);
  new ResizeObserver(scheduleHit).observe(isl);
  new ResizeObserver(scheduleHit).observe(cardsBox);
  isl.addEventListener('transitionend',scheduleHit);
  isl.addEventListener('click',e=>{
    const cell=e.target.closest('.island-cell');
    if(!cell||e.target.closest('button,input,textarea,a'))return;
    const buttons=cell.querySelectorAll('button');
    if(buttons.length===1&&!cell.querySelector('input,textarea')){e.stopPropagation();buttons[0].click();}
  });
  document.addEventListener("pointerdown",e=>{if(!e.target.closest(".lyrics-full")){S.lyricsScroll=false;document.querySelectorAll(".lyrics-full").forEach(n=>n.classList.remove("scroll-enabled"));}},true);
  isl.addEventListener("click", (e) => {
    if (e.target.closest("button,input,.bar-item,.clip,.progress")) return;
    const m = mode();
    if (m === "idle" || m === "music" || m === "timer") openExpandedIsland();
  });
  // Двойной клик открывает окно только на капсуле; в раскрытой панели это обычный жест
  // (двойной клик по записи буфера не должен тянуть за собой окно Эйдоса).
  isl.addEventListener("dblclick", (e) => {
    if (mode() === "panel" || mode() === "bar") return;
    if (!e.target.closest("button,input")) invoke("show_main", { tab: "chat" });
  });
  // Плавная прокрутка колесом в панели: нативные скачки по ~100 px за «щёлк» дёргают.
  // Позиция обновляется тикером requestAnimationFrame (кадр = vsync) с постоянной скоростью,
  // нормированной к реальному dt, — ровно на любой герцовке и без пульсаций.
  function scrollableUnder(node) {
    while (node && node !== isl) {
      if (node.nodeType === 1) {
        const st = getComputedStyle(node);
        if (/(auto|scroll)/.test(st.overflowY) && node.scrollHeight > node.clientHeight + 1) return node;
      }
      node = node.parentNode;
    }
    return null;
  }
  function tickIslandScroll(now) {
    const dt = scrollLast ? Math.min(48, now - scrollLast) : 16.7;
    scrollLast = now;
    const step = 12 * (dt / 16.7); // px за кадр, нормировано к 60 Гц — ровно на любой герцовке
    for (const [el, st] of smoothScrolls) {
      const d = st.target - el.scrollTop;
      if (Math.abs(d) < 1) { el.scrollTop = st.target; smoothScrolls.delete(el); continue; }
      // постоянная скорость ленты, хвост дотягивает точно
      el.scrollTop += Math.sign(d) * (Math.abs(d) <= 5 ? Math.abs(d) : Math.min(step, Math.abs(d)));
    }
    if (!smoothScrolls.size) { scrollRaf = 0; if (S.renderQueued) { S.renderQueued = false; render(); } return; }
    scrollRaf = requestAnimationFrame(tickIslandScroll);
  }
  function smoothIslandWheel(e) {
    if (e.ctrlKey) return; // зум браузера не перехватываем
    const el = scrollableUnder(e.target);
    if (!el) return;
    e.preventDefault();
    const lines = e.deltaMode === 1 ? e.deltaY * 33 : e.deltaMode === 2 ? e.deltaY * el.clientHeight : e.deltaY;
    const step = Math.max(-240, Math.min(240, lines * 0.7)); // мягче нативных ~120 px за «щёлк»
    let st = smoothScrolls.get(el);
    if (!st) { st = { target: el.scrollTop }; smoothScrolls.set(el, st); }
    if (!scrollRaf) { scrollLast = 0; scrollRaf = requestAnimationFrame(tickIslandScroll); }
    const max = el.scrollHeight - el.clientHeight;
    st.target = Math.max(0, Math.min(max, st.target + step));
  }
  isl.addEventListener("wheel", (e) => {
    const m = mode();
    if (m === "panel" || m === "bar" || m === "reply" || m === "confirm") { smoothIslandWheel(e); return; }
    e.preventDefault();
    clearTimeout(S.wheelT);
    S.wheelAcc = (S.wheelAcc || 0) + (e.deltaY < 0 ? 2 : -2);
    S.wheelT = setTimeout(async () => {
      const d = S.wheelAcc; S.wheelAcc = 0;
      const r = await core.try("status.volume", { delta: d });
      if (r && typeof r.volume === "number") { S.vol = { v: r.volume, at: Date.now() }; render(); setTimeout(render, 1300); }
    }, 60);
  }, { passive: false });
  // ПКМ по капсуле: переключение музыкального и обычного вида. Голос по ПКМ убрали —
  // запуск микрофона падал карточкой «Нет доступа к микрофону», голос остался на PageUp.
  isl.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    if (mode() === "music") S.musicView = "normal";
    else if (S.media.active && S.media.title) S.musicView = "auto";
    render();
  });

  // Esc - мгновенное скрытие островка (панель/бар держат фокус клавиатуры).
  // Без анимации: переходы отключаются классом no-anim на время перестройки.
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || S.bar.open) return;
    const m = mode();
    if (m !== "panel" && m !== "bar") return;
    e.preventDefault();
    S.forceTuck = true; S.expanded = false; S.pinned = false;
    root.classList.add("no-anim");
    render();
    setTimeout(() => root.classList.remove("no-anim"), 150);
  });
  listen("hotkey", (name) => hotkey(typeof name === "string" ? name : name && name.name));
  listen("emergency-stop", stopAll);
  listen("island-hover", (inside) => {
    // Rust releases the strip hit-region only after the 1-second hover dwell.
    if (inside && root.classList.contains("hidden")) peek();
    if(inside)enter();else leave();
  });
  listen("core-restarted", () => pushCard({ title: ("Ядро перезапущено"), kind: "ok", timeout: 3 }));

  core.on("core.connected", async () => { islandLog("ядро подключено, порт " + (core.info?.port || "?")); logWaiting = false;
    S.online = true;
    // S.coreStarting держим true до конца загрузки пачки: все промежуточные рендеры
    // показывают «Ядро запускается», готовые иконки появляются одним плавным кадром.
    const [cfg, media, status, weather, timers, rec, router, calendar, downloads, ticker, mixer, sysmon, notes, alarms, astate] = await Promise.all([
      core.try("settings.get"), core.try("media.state"), core.try("status.state"), core.try("weather.state"),
      core.try("island.timers"), core.try("recorder.state"), core.try("router.status"),
      core.try("calendar.state"), core.try("downloads.state"), core.try("ticker.state"),
      core.try("mixer.state"), core.try("sysmon.state"), core.try("notes.list", {}), core.try("alarm.list"),
      core.try("alarm.state")]);
    if (media && !media.error) {S.media=media;loadTrackLyrics();}
    if (status && !status.error) S.status = status;
    if (weather && !weather.error) S.weather = weather;
    if (Array.isArray(timers)) S.timers=timerSnapshot(timers);
    if (rec && !rec.error) S.rec = rec;
    if (router && !router.error) S.router = router.active_label || router.active || "";
    if (calendar && !calendar.error) S.calendar = calendar;
    if (downloads && !downloads.error) S.downloads = downloads;
    if (ticker && !ticker.error) S.ticker = ticker;
    if (mixer && !mixer.error) S.mixer = mixer;
    if (sysmon && !sysmon.error) S.sysmon = sysmon;
    if (Array.isArray(notes)) S.notes = notes;
    if (alarms && !alarms.error) S.alarms = alarms.alarms || [];
    // будильник мог зазвонить, пока островок был отключён (сон/пробуждение) —
    // разовое событие потеряно, поэтому состояние «звонит» тянем при подключении
    if (astate && !astate.error && astate.firing) alarmCard(astate.firing);
    S.healthAt = Date.now();
    const indicators=await core.try("status.indicators");if(indicators&&!indicators.error){S.kbd=indicators.keyboard||{};S.privacy=indicators.privacy||{};}
    await applyConfig(cfg && !cfg.error ? cfg : {});
    if (S.coreStarting) {
      S.coreStarting = false;
      // Если в момент готовности ядра играет музыка — показываем иконки пользователя,
      // а не превью музыки с текстом песни (musicView="normal" живёт до конца трека).
      if (S.media.active) S.musicView = "normal";
      render();
    }
  });
  core.on("core.lost", () => { S.online = false; islandLog("связь с ядром потеряна"); render(); });
  core.on("core.waiting", (info) => { S.online = false; if (!logWaiting) { logWaiting = true; islandLog("жду ядро" + (info && info.error ? ": " + info.error : "")); } if (info && info.error && !S.coreErrShown) { S.coreErrShown = true; pushCard({ title: ("Ядро не запущено"), text: info.error, kind: "error", timeout: 0 }); } render(); });

  core.on("settings.changed", async ({ key }) => { if (/^(island|hotkeys|audio)/.test(key || "")) applyConfig(await core.try("settings.get")); });
  core.on("agent.state", (d) => {
    const was = S.agent.state;
    S.agent.state = d.state || "idle";
    S.agent.label = d.label || "";
    if (d.run && d.run !== S.agent.run) { S.agent.run = d.run; S.agent.steps = []; S.agent.text = ""; }
    if (S.agent.state === "idle" && was !== "idle" && S.agent.lastReply) {
      S.agent.showReply = true;
      if (fluid) fluid.bead();
      clearTimeout(S.replyTimer);
      S.replyTimer = setTimeout(() => { S.agent.showReply = false; render(); }, Math.min(20000, 5000 + S.agent.lastReply.length * 40));
    }
    invoke("set_tray_status", { label: S.agent.state === "idle" ? "" : stateLabel(S.agent.state) });
    if (was !== S.agent.state) islandLog(`агент: ${was || "старт"} → ${S.agent.state}` + (S.agent.label ? ` («${S.agent.label}»)` : ""));
    render();
  });
  core.on("agent.delta", (d) => { S.agent.text += d.text || ""; if (mode() === "reply") render(); });
  core.on("agent.delta_reset", () => { S.agent.text = ""; });
  core.on("agent.message", (d) => { if (d.role === "assistant") { islandLog(`ответ агента получен (${(d.text || "").length} симв.)`); S.agent.lastReply = d.text || ""; S.agent.text = ""; render(); } });
  core.on("agent.step", (d) => {
    const i = S.agent.steps.findIndex((s) => s.id === d.id);
    if (i >= 0) {
      const prev = S.agent.steps[i];
      if (d.status !== "running" && d.ms == null && prev.t0) d.ms = Date.now() - prev.t0;
      S.agent.steps[i] = Object.assign(prev, d);
    } else S.agent.steps.push(Object.assign({ t0: Date.now() }, d));
    S.agent.steps = S.agent.steps.slice(-12);
    islandLog(`шаг: ${d.tool}.${d.action} → ${d.status}${d.ms != null ? " за " + msLabel(d.ms) : ""}${d.status === "error" && d.preview ? " · " + String(d.preview).slice(0, 120) : ""}`);
    render();
  });
  core.on("agent.confirm", (d) => { S.agent.confirm = d; S.expanded = false; render(); });
  core.on("scenario.ask", (d) => {
    if (!d || d.state === "done") { dropCard("scn-ask"); return; }
    pushCard({ id: "scn-ask", title: "💬 Сценарий спрашивает", timeout: 0,
      text: (d.question || "") + (d.choices && d.choices.length ? " — " + d.choices.join(" / ") : "") });
    if (d.listen && !mic.active) mic.start("ask", micOpts());
    else if (d.mode === "text") openBar("");
  });
  core.on("agent.confirm_done", (d) => { if (S.agent.confirm && S.agent.confirm.id === d.id) { S.agent.confirm = null; render(); } });
  core.on("island.card", (c) => pushCard(c));
  core.on("island.clear", () => { S.cards = []; render(); });
  core.on('island.timer',timer=>{
    if(timer.state==='done'||timer.state==='cancelled')S.timers.delete(timer.id);
    else S.timers.set(timer.id,{...S.timers.get(timer.id),...timer});
    // Completion alerts (sticky, with dismiss action) are sent by core as island.card.
    render();
  });
  // Размытая обложка готовится один раз на трек (24px-канвас, браузер сам растягивает
  // с мягким градиентом) и накладывается статичным фоном - не пересчитывается при
  // перемещениях островка; размер подгоняется cover-ом, чёрных полос не бывает.
  let coverBlurSrc = "";
  function updateCoverBlur() {
    const raw = S.media.active ? S.media.cover : "";
    const url = typeof raw === "string" ? raw : "";
    if (!url || !(url.startsWith("blob:") || url.startsWith("data:") || url.startsWith("http") || url.startsWith("asset:") || url.startsWith("http://127.0.0.1"))) {
      coverBlurSrc = ""; isl.classList.remove("cover-blur-ok"); return;
    }
    if (url === coverBlurSrc) return;
    coverBlurSrc = url;
    const img = new Image();
    img.onload = () => {
      try {
        const c = document.createElement("canvas");
        c.width = 24; c.height = 24;
        const ctx = c.getContext("2d");
        const sc = Math.max(24 / img.width, 24 / img.height);
        ctx.drawImage(img, (24 - img.width * sc) / 2, (24 - img.height * sc) / 2, img.width * sc, img.height * sc);
        isl.style.setProperty("--cover-blur", `url("${c.toDataURL("image/jpeg", 0.7)}")`);
        isl.classList.add("cover-blur-ok");
      } catch (_) { coverBlurSrc = ""; isl.classList.remove("cover-blur-ok"); }
    };
    img.onerror = () => { coverBlurSrc = ""; isl.classList.remove("cover-blur-ok"); };
    img.src = url;
  }
  updateCoverBlur();
  core.on("media.state", (m) => { const old=S.media.track_id||S.media.title;S.media=m||{active:false};updateCoverBlur();if(!S.media.active){S.musicView="auto";S.lyricsKey=null;S.lyricsData=null;S.lyric="";}else if(old!==(S.media.track_id||S.media.title)){S.lyricsKey=null;loadTrackLyrics();}render(); });
  core.on("media.position", (p) => { if (S.media) { if(p.track_id&&p.track_id!==S.media.track_id)return;S.media.position = p.position;syncLyric(); if (mode() === "panel" && S.tab === "now") tickNow(); } });
  let lastLvl = "", lastBass = "", lastLevelsAt = 0;
  core.on("media.levels", (d) => {
    S.bands = d.bands || S.bands;
    const avg = S.bands.length ? S.bands.reduce((a, b) => a + (b || 0), 0) / S.bands.length : 0;
    const bass = S.bands.length ? Math.max(S.bands[0] || 0, S.bands[1] || 0) : 0;
    const lv = (S.media.playing ? Math.min(1, avg * 1.3) : 0).toFixed(3), bs = (S.media.playing ? Math.min(1, bass) : 0).toFixed(3);
    // запись стиля на корень островка пересчитывает всё дерево - не чаще 10 Гц и только при изменении
    if ((lv !== lastLvl || bs !== lastBass) && Date.now() - lastLevelsAt >= 100) {
      lastLvl = lv; lastBass = bs; lastLevelsAt = Date.now();
      isl.style.setProperty("--lvl", lv);
      isl.style.setProperty("--bass", bs);
    }
  });
  core.on('media.lyrics',d=>{if(d?.track_id&&d.track_id!==S.media.track_id)return;if(d?.lines||d?.plain){S.lyricsData=d;syncLyric();}else S.lyric=d?.line||d?.text||'';if(mode()==='panel'||mode()==='music')render();});
  core.on("alarm.changed", (list) => { S.alarms = list || []; render(); });
  const alarmCard = (a) => pushCard({ id: `alarm-${a.id}`, title: ("Будильник"),
    text: [a.label, a.time].filter(Boolean).join(" · "), kind: "info", icon: "hourglass", timeout: 0,
    actions: [{ id: "stop", label: ("Отключить"), primary: true, big: true }] });
  core.on("alarm.fired", (a) => { render(); alarmCard(a); });
  core.on("alarm.stopped", (a) => dropCard(`alarm-${a.id}`));
  core.on("recorder.state", (r) => { const was = S.rec.recording; S.rec = r || {}; if (was && !S.rec.recording && S.rec.path) pushCard({ title: ("Запись сохранена"), text: S.rec.path, kind: "ok", icon: "rec" }); render(); });
  core.on("obs.state", (o) => { S.obs = o || {}; render(); });
  core.on("status.state", (s) => { S.status = s || {}; render(); });
  core.on("status.charging", (s) => {
    S.status = S.status || {};
    const prev = S.status.battery && typeof S.status.battery === "object" ? S.status.battery : {};
    S.status.battery = Object.assign({}, prev, s || {}, { charging: true });
    render();
  });
  core.on("weather.state", (w) => { S.weather = w || {}; render(); });
  core.on("sysmon.state", (d) => { S.sysmon = d || {}; if (mode() === "idle" || (mode() === "panel" && S.tab === "now")) render(); });
  core.on("calendar.changed", (d) => { S.calendar = d || {}; render(); });
  core.on("downloads.changed", (d) => { S.downloads = Object.assign({}, S.downloads, d); if (mode() === "idle" || (mode() === "panel" && S.tab === "now")) render(); });
  core.on("ticker.changed", (d) => { S.ticker = d || {}; render(); });
  core.on("mixer.changed", (d) => { S.mixer = d || {}; if (mode() === "panel" && S.tab === "now") render(); });
  core.on("notes.changed", (d) => { if (Array.isArray(d && d.items)) S.notes = d.items; if (mode() === "panel" && S.tab === "now") render(); });
  core.on("router.status", (r) => { S.router = (r && (r.active_label || r.active)) || S.router; render(); });
  core.on("status.keyboard", (k) => { S.kbd = k || {}; render(); });
  core.on("status.privacy", (p) => { S.privacy = p || {}; render(); });
  core.on("status.away", (d) => { S.away = !!(d && d.away); render(); });
  core.on("capture.flash", () => { if (fluid) fluid.bead(0.8); S.flash = Date.now(); render(); setTimeout(render, 520); });
  core.on("capture.color_pick", (d) => {
    if (d.state === "armed") pushCard({ id: "color-pick", title: ("Пипетка"), text: ("Наведите курсор на нужный цвет и нажмите Ctrl · Esc — отмена"), kind: "info", icon: "pip", timeout: 0 });
    else if (d.state === "preview") {
      const c = S.cards.find((x) => x.id === "color-pick");
      if (c) { c.title = ("Пипетка") + " · " + d.hex; c.text = ("Нажмите Ctrl, чтобы взять этот цвет · Esc — отмена"); c.swatch = d.hex; renderCards(); }
    } else {
      dropCard("color-pick");
      if (d.state === "cancel") pushCard({ title: ("Пипетка"), text: ("Отменена"), kind: "info", icon: "pip", timeout: 2 });
    }
  });
  core.on("capture.color", (c) => pushCard({ title: ("Цвет ") + (c.hex || ""), text: ("Скопировано в буфер"), kind: "info", icon: "pip", timeout: 4 }));
  core.on("commandbar.open", (d) => openBar((d && d.text) || ""));
  core.on("clipboard.added", () => { if (S.tab === "clip" && mode() === "panel") loadClip(); });
  core.on("voice.stt", (d) => { if (d && d.partial && S.mic.state === "listening") { S.mic.partial = d.partial; } });

  // Часы, таймеры и счётчик записи тикают раз в секунду без лишних перерисовок сложных режимов.
  setInterval(() => {
    const m = mode();
    const ticking = (S.focus && S.focus.endsAt) || (S.sleep && S.sleep.endsAt);
    if (m === "idle" || m === "timer" || m === "rec" || m === "agent" || (m === "panel" && S.tab === "now") || ticking) {
      focusTick();
      sleepTick();
      // Панель «Сейчас» и шаги агента обновляются тиками (tickNow): DOM не пересобирается,
      // и живой элемент скролла не сносится под колесом.
      // idle тоже тикает (часы/дата), а не перерисовывается: полный render() сносил DOM
      // капсулы каждую секунду и :hover на островке мигал. render() нужен только когда
      // идёт фокус-сессия (обратный отсчёт в капсуле).
      if ((m === "panel" && S.tab === "now") || m === "agent" || (m === "idle" && !S.focus)) tickNow();
      else render();
      // Раскладка/приватность: страховочный опрос раз в секунду на случай пропущенных
      // событий (обрыв WS, рестарт ядра) — иначе чип раскладки застывает на старом значении.
      if (on("layout") || on("caps")) core.try("status.indicators", {}, 4000).then((r) => {
        if (!r || r.error) return;
        const kbd = r.keyboard || {};
        const changed = JSON.stringify(kbd) !== JSON.stringify(S.kbd);
        S.kbd = kbd;
        if (r.privacy) S.privacy = r.privacy;
        if (changed) render();
      }).catch(() => {});
    }
    healthTick();
  }, 1000);
  window.addEventListener("focus", render);
  window.addEventListener("resize",render);
  if (!inTauri) document.body.classList.add("demo");
  islandLog("островок открыт: " + location.href + " · " + cssStamp());
  render();
}

export { hotkey as islandHotkey, S as islandState, pushCard };

// Редактор использует те же построители DOM, что и настоящее окно, и реальные снимки ядра.
export function normalizedIsland(I = {}) {
  const visual_layout={capsule:{},header:{},now:{},tools:{},agent:{},...I.visual_layout};
  delete visual_layout.music;delete visual_layout.activity;
  return {...I,visual_layout,lyrics:true};
}
export function renderEditorRegion(cfg, region, data = {}) {
  const previous={...S};
  try {
    Object.assign(S,data,{cfg:{...cfg,island:normalizedIsland(cfg.island)},capsuleDetail:null,tab:region==='header'?(data.previewTab||'now'):region,online:core.connected,editorPreview:true});
    if(S.lyricsData?.track_id&&S.lyricsData.track_id!==S.media.track_id)S.lyricsData=null;
    syncLyric();
    if(region==='capsule')return visualCapsule();
    if(region==='header')return panel()[0];
    if(region==='now')return panelNow()[0];
    if(region==='tools')return panelTools()[0];
    return panelAgent()[0];
  } finally {Object.assign(S,previous);}
}
