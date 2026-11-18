// Каталог настраиваемых частей островка. Общий для островка (режим «✎ Настроить») и окна настроек.
// Хранение: island.parts.<ключ> = true / false — явное состояние элемента; DEFAULT_OFF содержит скрытые по умолчанию,
// island.hidden_tabs / island.hidden_tools — списки скрытых вкладок панели и кнопок инструментов.

export const PARTS = [
  ["orb", "Знак Νοῦς", "Капсула"],
  ["clock", "Часы", "Капсула"],
  ["battery", "Значок батареи", "Капсула"],
  ["weather", "Погода", "Капсула"],
  ["privacy", "Микрофон и камера заняты", "Капсула"],
  ["caps", "Caps Lock", "Капсула"],
  ["layout", "Раскладка клавиатуры", "Капсула"],
  ["vpn", "VPN", "Капсула"],
  ["core_status", "Статус ядра", "Капсула"],
  ["volume_osd", "Индикатор громкости", "Капсула"],
  // дополнительные блоки капсулы — по умолчанию выключены
  ["load", "Загрузка ЦП и ОЗУ", "Капсула"],
  ["focus", "Фокус-сессия", "Капсула"],
  ["event", "Ближайшее событие", "Капсула"],
  ["downloads", "Скачивания", "Капсула"],
  ["ticker", "Курс валют", "Капсула"],
  ["sleep", "Таймер сна", "Капсула"],
  ["coreinfo", "Тип модели", "Капсула"],

  ["music_cover", "Обложка", "Музыка в капсуле"],
  ["music_title", "Название трека", "Музыка в капсуле"],
  ["music_progress", "Полоса прогресса", "Музыка в капсуле"],
  ["music_controls", "Кнопки плеера", "Музыка в капсуле"],
  ["lyrics", "Строка песни", "Музыка в капсуле"],

  ["agent_steps", "Шаги агента", "Агент в капсуле"],
  ["agent_stop", "Кнопка «Стоп»", "Агент в капсуле"],
  ["reply_text", "Текст ответа", "Агент в капсуле"],
  ["mic_meter", "Уровень микрофона", "Агент в капсуле"],

  ["p_player", "Плеер", "Панель: «Сейчас»"],
  ["p_lyrics", "Текст песни", "Панель: «Сейчас»"],
  ["p_alarm", "Будильник", "Панель: «Сейчас»"],
  ["p_alarm_days", "Будильник: дни недели", "Панель: «Сейчас»"],
  ["p_progress", "Прогресс и время трека", "Панель: «Сейчас»"],
  ["w_weather", "Виджет погоды", "Панель: «Сейчас»"],
  ["w_clock", "Виджет часов и даты", "Панель: «Сейчас»"],
  ["w_battery", "Виджет батареи", "Панель: «Сейчас»"],
  ["w_timers", "Таймеры", "Панель: «Сейчас»"],
  ["w_days", "Прогноз на 5 дней", "Панель: «Сейчас»"],
  ["w_agenda", "Повестка дня", "Панель: «Сейчас»"],
  ["w_sysmon", "Системный монитор", "Панель: «Сейчас»"],
  ["w_downloads", "Менеджер загрузок", "Панель: «Сейчас»"],
  ["w_mixer", "Микшер громкости", "Панель: «Сейчас»"],
  ["w_note", "Заметка на лету", "Панель: «Сейчас»"],
  ["w_health", "Здоровье и перерывы", "Панель: «Сейчас»"],

  ["obs", "Управление OBS", "Панель: «Инструменты»"],

  ["pa_model", "Текущая модель", "Панель: «Агент»"],
  ["pa_steps", "Шаги", "Панель: «Агент»"],
  ["pa_reply", "Последний ответ", "Панель: «Агент»"],
  ["pa_input", "Поле задачи и микрофон", "Панель: «Агент»"],

  ["h_orb", "Шарик в заголовке", "Заголовок панели"],
  ["h_edit", "Кнопка «Настроить»", "Заголовок панели"],
  ["h_pin", "Кнопка «Закрепить»", "Заголовок панели"],
  ["h_open", "Кнопка «Окно Эйдоса»", "Заголовок панели"],
];

export const TAB_LIST = [["now", "Сейчас"], ["tools", "Инструменты"], ["clip", "Буфер"], ["agent", "Агент"]];

export const TOOL_LIST = [
  ["shot_area", "Область"], ["shot_screen", "Экран"], ["ocr", "Текст (OCR)"], ["qr", "QR-код"], ["color", "Пипетка"],
  ["record", "Запись экрана"], ["record_area", "Запись области"], ["dictation", "Диктовка"], ["note", "Заметка"], ["timer", "Таймер"],
];

// старые отдельные флажки остаются рабочими
const LEGACY = { battery: "show_battery", weather: "show_weather", lyrics: "lyrics" };

// новые блоки по умолчанию выключены («По умолчанию все иконки и дополнительные панели отключены»)
export const DEFAULT_OFF = new Set(["load", "focus", "event", "downloads", "ticker", "sleep", "coreinfo",
  "w_days", "w_agenda", "w_sysmon", "w_downloads", "w_mixer", "w_note", "w_health", "obs"]);

export function partOn(island, key) {
  const I = island || {};
  if (LEGACY[key] && I[LEGACY[key]] === false) return false;
  if (DEFAULT_OFF.has(key)) return I.parts && I.parts[key] === true;
  return !(I.parts && I.parts[key] === false);
}

export function listOn(island, kind, id) {
  const hidden = (island && island["hidden_" + kind]) || [];
  return !hidden.includes(id);
}

export function weatherDestination(island) {
  return partOn(island, 'w_weather') && listOn(island, 'tabs', 'now') ? 'now' : 'detail';
}

// значения для settings.update: показать/скрыть часть
export function partValues(key, show) {
  const v = { ["island.parts." + key]: show };
  if (LEGACY[key]) v["island." + LEGACY[key]] = show;
  return v;
}

export const RESET_VALUES = {
  "island.parts": {}, "island.hidden_tabs": [], "island.hidden_tools": [],
  "island.show_battery": true, "island.show_weather": true, "island.lyrics": true,
};

function copyValue(value) {
  return Array.isArray(value) ? value.slice() : value && typeof value === "object" ? Object.assign({}, value) : value;
}

function setPath(target, path, value) {
  const parts = path.split(".");
  let node = target;
  for (const part of parts.slice(0, -1)) {
    if (!node[part] || typeof node[part] !== "object") node[part] = {};
    node = node[part];
  }
  node[parts[parts.length - 1]] = copyValue(value);
}

// применить изменение к локальной копии настроек (чтобы интерфейс обновился сразу)
export function applyValues(cfg, values) {
  for (const [path, value] of Object.entries(values)) setPath(cfg, path, value);
}
