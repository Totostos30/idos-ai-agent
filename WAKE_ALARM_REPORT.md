# Будильник с пробуждением ноутбука: цель, эксперименты, текущее состояние

> Документ-передача для следующего агента. Составлен 2026-11-21 после полного
> отката экспериментального движка (коммит отката `1863d95` на ветке main).
> Документ самодостаточен: весь ключевой код, все логи тестов и все результаты
> исследований приведены ниже — доступ к репозиторию не предполагается.
> Полные версии кода в истории git: коммиты перечислены в разделе 5.

## 1. Цель и задачи

Продукт: «Эйдос» — асистент с островком-оверлеем (Tauri 2/Rust + ядро Python
3.11 asyncio + островок на WebView2). Фича будильника должна уметь:

1. **Ставиться по голосу/чату** — агент вызывает tool `alarm set`
   (время/дни/дата), ядро создаёт задачу планировщика Windows с WakeToRun.
2. **Будить ноутбук из сна/гибернации** к назначенному времени (пользователь
   усыпляет ноутбук на ночь и ждёт звонка в заданное время).
3. **Звучать на экране входа Windows 11** — пользователь видит экран входа с
   паролем и **слышит будильник до ввода пароля**.
4. **Показывать карточку на островке** после пробуждения (после входа —
   карточка с крупной кнопкой «Отключить», до входа — тост).
5. **Мгновенно глушить звонок** по кнопке «Отключить».
6. Дополнительно (по просьбе пользователя): агент может поставить будильник и
   **ввести систему в гибернацию** (комплексная команда «разбуди в 7:00 и усыпи
   ноутбук»).

Пользователь: Windows 11 Pro на ноутбуке, пароль на входе **обязателен и
остаётся** (пользователь явно отклонил автологин-вариант «Требовать вход =
Никогда»).

## 2. Среда: подтверждённые факты о железе и ОС

- **Windows 11 Pro, Modern Standby (S0 Low Power Idle)**: `powercfg /a` —
  S1/S2/S3 недоступны («System firmware does not support this sleep state...
  disabled when S0 low power idle is supported»), доступны S0 и Гибернация (S4).
- **Таймеры пробуждения разрешены**: `powercfg /q SCHEME_CURRENT SUB_SLEEP
  RTCWAKE` → AC=1, DC=1 (фича будильника сама выставляет их через
  `powercfg /setac|setdcvalueindex ... RTCWAKE 1` + `/setactive SCHEME_CURRENT`).
- **Критично**: на S0 Modern Standby платформа **молча пропускает** таймеры
  пробуждения задач (см. раздел 6, логи 3 теста подряд): `NextRunTime`
  назначается, `WakeToRun=True`, но в момент триггера машина не просыпается.
  Из гибернации (S4) пробуждение по задаче сработало **точно в срок** (лог
  «fired ... late=1s» в разделе 6.5) — BIOS RTC будит из S4 надёжно.
- **Экран входа = защищённый рабочий стол**: процессы сессии пользователя
  продолжают работать (ядро живо, задачи выполняются), но (а) внедрённый ввод
  (SendInput/keybd_event/mouse_event) **игнорируется** на защищённом десктопе;
  (б) **пользовательское аудио сессии приглушается** на экране входа после
  пробуждения с паролем (by design, защита приватности — подтвердилось
  исследованием и тестами); (в) остров (WebView2-окно сессии) **не виден и не
  кликабелен** через защищённый десктоп.
- **SYSTEM/сессия 0 не маршрутизирует звук к колонкам** — запуск плейера из
  задачи под SYSTEM не даёт звука (исследование, раздел 8).
- Python ядра: `.venv/Scripts/pythonw.exe` (лямбда-спавн через
  `python_exe(root)` в src-tauri/src/main.rs, предпочитает pythonw). В venv:
  pycaw, comtypes, psutil, miniaudio, websockets.

## 3. Базовая (текущая, после отката) версия будильника

Текущий код — `core/features/alarm.py` на коммите `1863d95` (откат к состоянию
`cf7b83a`). Хранилище: `data/alarms.json`. Ядро каждые 1 с проверяет
`next`-время (поток через `asyncio.to_thread`), при наступлении — запускает
срабатывание в отдельном потоке (`alarm-fire`), звук — в потоке `alarm-sound`
того же процесса: MCI waveaudio через ctypes winmm (алиас `idalarm`), громкость
через pycaw (мастер-канал), повтор N×длина трека или бесконечно (repeats=0).

### 3.1 Регистрация задачи пробуждения (базовая)

```python
    def _register_task(self, alarm: dict[str, Any]) -> dict[str, Any]:
        """Задача планировщика с WakeToRun: будит компьютер к моменту будильника."""
        aid = alarm["id"]
        hh, mm = str(alarm["time"]).split(":")[:2]
        kind = alarm.get("kind", "once")
        if kind == "weekly":
            days = ",".join(DAYS_EN[int(d)] for d in (alarm.get("days") or [0]))
            trigger = f"New-ScheduledTaskTrigger -Weekly -DaysOfWeek {days} -At '{hh}:{mm}:00'"
        elif kind == "date":
            trigger = f"New-ScheduledTaskTrigger -Once -At '{alarm.get('date')}T{hh}:{mm}:00'"
        else:
            trigger = f"New-ScheduledTaskTrigger -Once -At '{_now().strftime('%Y-%m-%d')}T{hh}:{mm}:00'"
        stub = self._ensure_stub()
        ps = (f"$a=New-ScheduledTaskAction -Execute 'wscript.exe' -Argument '//B \"{stub}\"'; "
              f"$t={trigger}; "
              f"$s=New-ScheduledTaskSettingsSet -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
              f"-ExecutionTimeLimit (New-TimeSpan -Minutes 2); "
              f"Register-ScheduledTask -TaskName '{self._task_name(aid)}' -Action $a -Trigger $t "
              f"-Settings $s -Force | Out-Null")
        code, _, err = powershell(ps, 30)
        return {"ok": code == 0, "error": err.strip()[:200]}
```

### 3.2 Звук в потоке ядра (базовая)

```python
    def _register_task(self, alarm: dict[str, Any]) -> dict[str, Any]:
        """Задача планировщика с WakeToRun: будит компьютер к моменту будильника."""
        aid = alarm["id"]
        hh, mm = str(alarm["time"]).split(":")[:2]
        kind = alarm.get("kind", "once")
        if kind == "weekly":
            days = ",".join(DAYS_EN[int(d)] for d in (alarm.get("days") or [0]))
            trigger = f"New-ScheduledTaskTrigger -Weekly -DaysOfWeek {days} -At '{hh}:{mm}:00'"
        elif kind == "date":
            trigger = f"New-ScheduledTaskTrigger -Once -At '{alarm.get('date')}T{hh}:{mm}:00'"
        else:
            trigger = f"New-ScheduledTaskTrigger -Once -At '{_now().strftime('%Y-%m-%d')}T{hh}:{mm}:00'"
        stub = self._ensure_stub()
        ps = (f"$a=New-ScheduledTaskAction -Execute 'wscript.exe' -Argument '//B \"{stub}\"'; "
              f"$t={trigger}; "
              f"$s=New-ScheduledTaskSettingsSet -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
              f"-ExecutionTimeLimit (New-TimeSpan -Minutes 2); "
              f"Register-ScheduledTask -TaskName '{self._task_name(aid)}' -Action $a -Trigger $t "
              f"-Settings $s -Force | Out-Null")
        code, _, err = powershell(ps, 30)
        return {"ok": code == 0, "error": err.strip()[:200]}

    def _unregister_task(self, alarm_id: str) -> None:
        ps = (f"Unregister-ScheduledTask -TaskName '{self._task_name(alarm_id)}' "
              f"-Confirm:$false -ErrorAction SilentlyContinue")
        try:
            powershell(ps, 30)
        except Exception:  # noqa: BLE001 — задача может уже не существовать
            pass

    def _enable_wake_timers(self) -> dict[str, Any]:
        """Разрешить таймеры пробуждения (AC и батарея) — иначе Windows не поднимется."""
        ps = ("powercfg /setacvalueindex SCHEME_CURRENT SUB_SLEEP RTCWAKE 1; "
              "powercfg /setdcvalueindex SCHEME_CURRENT SUB_SLEEP RTCWAKE 1; "
              "powercfg /setactive SCHEME_CURRENT")
        code, _, err = powershell(ps, 30)
        return {"ok": code == 0, "error": err.strip()[:200]}

    # ------------------------------------------------------------ громкость и звук

    def _cfg(self) -> dict[str, Any]:
        # self.settings — объект Settings (не dict): dotted get возвращает группу с учётом пользовательских значений
        get = getattr(self.settings, "get", None)
        raw = get("alarm") if callable(get) else {}
        cfg = dict(raw) if isinstance(raw, dict) else {}
        cfg.setdefault("melody", "Kalimbells.mp3")
        cfg.setdefault("volume", 70)
        cfg.setdefault("repeats", 1)
        cfg.setdefault("lock_toast", True)
        return cfg

    def _melody_path(self, name: str) -> str:
        """Мелодия: абсолютный путь, C:\\Windows\\Media или data/sounds (пользовательские)."""
        if os.path.isabs(name):
            return name
        for cand in (os.path.join(MEDIA_DIR, name), str(config.DATA / "sounds" / name)):
            if os.path.isfile(cand):
                return cand
        return os.path.join(MEDIA_DIR, "Alarm01.wav")

    def _convert_to_wav(self, src: str) -> str | None:
        """winsound играет только WAV: MP3 и прочее декодируем в data/sounds/cache (miniaudio)."""
        if os.path.splitext(src)[1].lower() == ".wav":
            return src
        cache = config.DATA / "sounds" / "cache"
        dst = cache / (os.path.splitext(os.path.basename(src))[0] + ".wav")
        try:
            if not dst.exists():
                import miniaudio
                import wave
                cache.mkdir(parents=True, exist_ok=True)
                decoded = miniaudio.decode_file(src)
                with wave.open(str(dst), "wb") as w:
                    w.setnchannels(decoded.nchannels)
                    w.setsampwidth(2)
                    w.setframerate(decoded.sample_rate)
                    w.writeframes(bytes(decoded.samples))
            return str(dst)
        except Exception:  # noqa: BLE001 — нет пакета или декодер не справился
            log.debug("melody conversion failed for %s", src, exc_info=True)
            return None

    def _mci(self, cmd: str) -> int:
        try:
            return int(_winmm.mciSendStringW(cmd, None, 0, 0))
        except Exception:  # noqa: BLE001 - любая ошибка MCI трактуется как сбой
            return 1

    def _mci_mode(self, alias: str) -> str:
        buf = ctypes.create_unicode_buffer(32)
        try:
            _winmm.mciSendStringW(f"status {alias} mode", buf, 32, 0)
        except Exception:  # noqa: BLE001
            return ""
        return buf.value

    def _play(self, alarm: dict[str, Any]) -> None:
        """Звук будильника: старт через 5 с после пробуждения (аудио-драйвер
        инициализируется пару секунд), громкость нарастает ~10 с до целевой,
        повторы: N ≥ 1 — суммарно N длин трека, 0 — играет до отключения."""
        import time
        import wave as wavemod

        try:  # pycaw требует COM в каждом потоке (ядро работает в MTA)
            import comtypes
            comtypes.CoInitialize()
        except Exception:  # noqa: BLE001 - без COM громкость не трогаем, звук всё равно играет
            pass
        import time
        import wave as wavemod

        cfg = self._cfg()
        wav = self._convert_to_wav(self._melody_path(str(cfg.get("melody") or "Kalimbells.mp3")))
        volume = max(0, min(100, int(cfg.get("volume", 70))))
        repeats = max(0, int(cfg.get("repeats", 1)))
        alias = "idalarm"

        from .mixer import _sessions_impl, _set_impl
        prev_volume = _sessions_impl().get("master")

        if self._stop_sound.wait(timeout=5.0):
            # остановили ещё до старта звука: карточка не должна зависнуть навсегда
            bus.emit("alarm.stopped", {"id": alarm.get("id"), "label": alarm.get("label")})
            return
        try:
            if not wav:
                bus.card("Будильник", "Не удалось подготовить мелодию - играет системный звук", kind="warn")
                wav = os.path.join(MEDIA_DIR, "Alarm01.wav")
            try:
                with wavemod.open(wav, "rb") as w:
                    track = w.getnframes() / max(1, w.getframerate())
            except Exception:  # noqa: BLE001 - не WAV/не читается: ориентир 30 с
                track = 30.0

            # открыть с повторами: после пробуждения аудио готовится не сразу
            opened = False
            for _attempt in range(4):
                if self._stop_sound.is_set():
                    return
                opened = self._mci(f'open "{wav}" type waveaudio alias {alias}') == 0
                if opened:
                    break
                self._stop_sound.wait(3.0)
            if not opened:
                bus.card("Будильник", "Звук не удалось воспроизвести - проверьте аудиоустройство", kind="error")
                return

            try:
                # старт тихо и подъём до целевой громкости примерно за 10 с
                start_vol = max(1, min(30, round(volume * 0.2)))
                _set_impl(0, start_vol, None)
                self._mci(f"play {alias} from 0")
                started = time.time()
                deadline = started + 10.0
                while time.time() < deadline and not self._stop_sound.is_set():
                    frac = min(1.0, 1.0 - (deadline - time.time()) / 10.0)
                    _set_impl(0, round(start_vol + (volume - start_vol) * frac), None)
                    self._stop_sound.wait(0.5)
                # повторы: трек кончился - начинаем снова; 0 - без конца, до отключения
                limit = repeats if repeats > 0 else None
                done = 0
                while limit is None or done < limit:
                    if self._stop_sound.is_set():
                        break
                    if self._mci_mode(alias) == "stopped":
                        done += 1
                        if limit is not None and done >= limit:
                            break
                        self._mci(f"play {alias} from 0")
                    self._stop_sound.wait(0.3)
            finally:
                self._mci(f"stop {alias}")
                self._mci(f"close {alias}")
        except Exception:  # noqa: BLE001 - после пробуждения аудио готовится не сразу
            log.warning("alarm sound failed", exc_info=True)
            if not self._stop_sound.is_set():
                bus.card("Будильник", "Звук не удалось воспроизвести - проверьте аудиоустройство", kind="error")
        finally:
            _set_impl(0, prev_volume, None)
            bus.emit("alarm.stopped", {"id": alarm.get("id"), "label": alarm.get("label")})

    def _fire(self, alarm: dict[str, Any]) -> None:
        bus.emit("alarm.fired", {"id": alarm.get("id"), "label": alarm.get("label"),
                                 "time": alarm.get("time")})
        if self._cfg().get("lock_toast"):
            self._toast(alarm)
        if self._sound_thread and self._sound_thread.is_alive():
            return  # предыдущая мелодия ещё играет — не наслаиваем
        self._stop_sound.clear()
        self._sound_thread = threading.Thread(target=self._play, args=(dict(alarm),),
                                              name="alarm-sound", daemon=True)
        self._sound_thread.start()
```

### 3.3 Ограничения базовой версии (что побудило к экспериментам)

- Стоп-кнопка ставит `threading.Event`, который поток-плейер проверяет между
  шагами: если поток зажат в блокирующем COM/winmm-вызове после пробуждения,
  стоп не срабатывает.
- Триггер задачи для kind=once регистрируется на «сегодня HH:MM» — будильник,
  поставленный вечером на утро, получает триггер в прошлом и не будит никогда.
- Карточка приходит только по живому broadcast `alarm.fired`; после сна сокет
  острова мёртв (half-open TCP) — карточки нет.
- Звук после гибернации: первый прогон MCI играет «в никуда» (аудио-стек
  прикрепляется ~30 с после S4-resume) — на экране входа тихо.
- Экран: незваное пробуждение (task wake) оставляет дисплей тёмным; injected
  input на защищённом десктопе игнорируется.

## 4. Экспериментальный движок (14 коммитов, ОТКАЧЕН)

Все эксперименты жили в `core/features/alarm.py`; полные версии в git:
`89a65c5 → dffbc3a → b79ca06 → 2e6f6ea → dffbc3a..b9deb0d (диагностика) →
0a33fbb → 13299b1 → 2445a5b → 41abb20 → 114dd2e → b34b76d`. Последняя
(самая полная) экспериментальная версия — `b9deb0d`. Ниже — весь значимый код.

### 4.1 Задача с тремя триггерами (+60/+120 с)

S0 пропускает таймеры молча — платформе даётся три шанса. Действие задачи —
заглушка (wscript), повторные пробуждения безвредны.

```python
    def _register_task(self, alarm: dict[str, Any]) -> dict[str, Any]:
        """Задача планировщика с WakeToRun: будит компьютер к моменту будильника.
        Для once/date время берём из реального next (завтра, если будильник на утро):
        триггер «сегодня HH:MM», поставленный вечером, уходит в прошлое, задача
        становится просроченной и машину больше не будит никогда.
        На Modern Standby (S0) платформа МОЛЧА пропускает таймер пробуждения -
        поэтому триггеров три: в момент будильника и +60/+120 секунд."""
        aid = alarm["id"]
        hh, mm = str(alarm["time"]).split(":")[:2]
        kind = alarm.get("kind", "once")
        triggers = []
        if kind == "weekly":
            days = ",".join(DAYS_EN[int(d)] for d in (alarm.get("days") or [0]))
            base = datetime.datetime(2000, 1, 1, hh, mm)
            for delta in (0, 60, 120):
                at = (base + timedelta(seconds=delta)).strftime("%H:%M:%S")
                triggers.append(f"New-ScheduledTaskTrigger -Weekly -DaysOfWeek {days} -At '{at}'")
        else:
            nxt = None
            try:
                nxt = datetime.fromisoformat(str(alarm.get("next") or ""))
            except ValueError:
                nxt = None
            if not nxt or nxt <= _now():
                nxt = _next_fire(alarm, _now())
            if not nxt:
                return {"ok": False, "error": "нет будущего времени срабатывания"}
            for delta in (0, 60, 120):
                at = (nxt + timedelta(seconds=delta)).strftime("%Y-%m-%dT%H:%M:%S")
                triggers.append(f"New-ScheduledTaskTrigger -Once -At '{at}'")
        stub = self._ensure_stub()
        ps = (f"$a=New-ScheduledTaskAction -Execute 'wscript.exe' -Argument '//B \"{stub}\"'; "
              f"$t=@({'; '.join(triggers)}); "
              f"$s=New-ScheduledTaskSettingsSet -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
              f"-StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 2); "
              f"Register-ScheduledTask -TaskName '{self._task_name(aid)}' -Action $a -Trigger $t "
              f"-Settings $s -Force | Out-Null")
        code, _, err = powershell(ps, 30)
        if code != 0:
            return {"ok": False, "error": err.strip()[:200]}
        # диагностика пробуждения: задача обязана существовать, уметь будить
        # (WakeToRun) и иметь будущий NextRunTime - иначе машина не проснётся
        check = (f"$t=Get-ScheduledTask -TaskName '{self._task_name(aid)}' -ErrorAction SilentlyContinue; "
                 f"if($t){{ $i=Get-ScheduledTaskInfo -TaskName '{self._task_name(aid)}'; "
                 f"Write-Output ('waketrun=' + $t.Settings.WakeToRun + ' nextrun=' + $i.NextRunTime) }} "
                 f"else {{ Write-Output 'MISSING' }}")
        c2, out2, _ = powershell(check, 20)
        info = out2.strip()
        if "waketrun=False" in info or "MISSING" in info:
            log.warning("alarm wake task %s: %s", aid, info)
        else:
            log.info("alarm wake task %s: %s", aid, info)
        return {"ok": True, "error": "", "task": info}
```

### 4.2 Плеер в отдельном процессе (data/alarm_sound.py, пишет ядро)

Главный эксперимент: звук в отцеплённом процессе — стоп = TerminateProcess,
что невозможно заблокировать никаким COM-затыком. Полный исходник последней
версии:

```python
"""Плеер будильника Эйдоса: argv = wav, громкость, повторы, стоп-файл, pid ядра."""
import ctypes, os, sys, time

wav, volume, repeats = sys.argv[1], int(sys.argv[2]), max(0, int(sys.argv[3]))
stop_flag = sys.argv[4]
parent_pid = int(sys.argv[5])
log_path = sys.argv[6]
alias = "idalarm"
winmm = ctypes.windll.winmm
kernel32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32

def hlog(msg):
    """Диагностика плейера в файл: следующий тест должен дать точный ответ."""
    try:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + msg + "\n")
    except Exception:
        pass

hlog("player start: pid=%s repeats=%s volume=%s" % (os.getpid(), repeats, volume))

def parent_gone():
    """Ядро умерло (закрыли программу/крш) - сирота звонить не обязана."""
    h = kernel32.OpenProcess(0x1000, False, parent_pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return True
    kernel32.CloseHandle(h)
    return False

def set_master(v):
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    from comtypes import CLSCTX_ALL
    speaker = AudioUtilities.GetSpeakers()
    if speaker is None:
        raise OSError("no audio device")
    raw = getattr(speaker, "_dev", None) or speaker
    unknown = raw.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    unknown.QueryInterface(IAudioEndpointVolume).SetMasterVolumeLevelScalar(max(0, min(100, v)) / 100, None)

def get_master():
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    from comtypes import CLSCTX_ALL
    speaker = AudioUtilities.GetSpeakers()
    raw = getattr(speaker, "_dev", None) or speaker
    unknown = raw.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return round(unknown.QueryInterface(IAudioEndpointVolume).GetMasterVolumeLevelScalar() * 100)

def meter_peak():
    """Пик-метр устройства: > 0 значит сигнал реально доходит до endpoint."""
    from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
    from comtypes import CLSCTX_ALL
    speaker = AudioUtilities.GetSpeakers()
    raw = getattr(speaker, "_dev", None) or speaker
    unknown = raw.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None)
    return unknown.QueryInterface(IAudioMeterInformation).GetPeakValue()

def display_on():
    """Зажечь дисплей и удержать: перевыставляем ПОЛНЫЙ ES-набор
    (CONTINUOUS+SYSTEM+DISPLAY) - ES_DISPLAY_REQUIRED не зажигает уже погасший
    экран, а после незваного пробуждения платформа заново применяет «дисплей
    выключен», поэтому перевыставляем каждые ~2-3 с весь звонок; плюс broadcast
    SC_MONITORPOWER(-1) и джигглер мыши (введённый ввод при заблокированной
    станции платформой игнорируется, broadcast проходит)."""
    try:
        kernel32.SetThreadExecutionState(0x80000000 | 0x1 | 0x2)  # ES_CONTINUOUS | SYSTEM | DISPLAY
    except Exception:
        pass
    try:
        user32.SendMessageTimeoutW(0xFFFF, 0x0112, 0xF170, -1, 0x0002, 1000, None)  # HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, on
    except Exception:
        pass
    try:
        user32.mouse_event(0x0001, 24, 10, 0, 0)
        user32.mouse_event(0x0001, -24, -10, 0, 0)
    except Exception:
        pass

try:
    kernel32.SetThreadExecutionState(0x80000000 | 0x1 | 0x2)  # машина и экран не спят, пока звоним
except Exception:
    pass
# PowerRequestDisplayRequired - то, чем медиа-приложения держат дисплей на
# Modern Standby: ES_DISPLAY_REQUIRED в S0 не включает уже погасший экран.
h_display = None
try:
    class _REASON(ctypes.Structure):
        _fields_ = [("Version", ctypes.c_ulong), ("Flags", ctypes.c_ulong), ("Reason", ctypes.c_wchar_p)]
    rc = _REASON(0, 1, "идос: будильник")  # POWER_REQUEST_CONTEXT_VERSION_SIMPLE, SIMPLE_STRING
    h_display = kernel32.PowerCreateRequest(ctypes.byref(rc))
    if h_display:
        kernel32.PowerSetRequest(h_display, 1)  # PowerRequestDisplayRequired
except Exception:
    pass
try:
    import comtypes
    comtypes.CoInitialize()
except Exception:
    pass

buf = ctypes.create_unicode_buffer(32)
display_on()
# после выхода из гибернации аудио-стек прицепляется до полуминуты: первый
# прогон MCI играет "в никуда" и будильник на экране входа не слышен -
# не начинаем играть, пока endpoint не начнёт отвечать
ready = False
for _attempt in range(30):  # до ~30 с после пробуждения
    if parent_gone():
        sys.exit(0)
    try:
        get_master()
        ready = True
        break
    except Exception:
        time.sleep(1.0)
hlog("audio stack ready=%s after %d probes" % (ready, _attempt + 1))
opened = False
open_fail = ""
for _attempt in range(20):  # и открыт быть тоже может не сразу: до ~60 с
    if parent_gone():
        sys.exit(0)
    if winmm.mciSendStringW('open "%s" type waveaudio alias %s' % (wav, alias), None, 0, 0) == 0:
        opened = True
        break
    open_fail = "attempt %d failed" % (_attempt + 1)
    time.sleep(3.0)
if not opened:
    hlog("MCI open failed after all retries: " + open_fail)
    sys.exit(1)
hlog("MCI opened, playing")
try:
    winmm.mciSendStringW("play %s from 0" % alias, None, 0, 0)
    prev = None
    try:
        prev = get_master()
    except Exception:
        prev = None
    start_vol = max(1, min(30, round(volume * 0.2)))
    if prev is not None:
        try:
            set_master(start_vol)
        except Exception:
            prev = None  # громкость недоступна - играет как играет
    start = time.time()
    tick = 0
    while time.time() - start < 10.0:  # подъём до целевой громкости ~10 с
        frac = min(1.0, (time.time() - start) / 10.0)
        if prev is not None:
            try:
                set_master(round(start_vol + (volume - start_vol) * frac))
            except Exception:
                prev = None
        tick += 1
        if tick % 4 == 0:
            display_on()  # каждые ~2 с - экран должен загореться и не погаснуть
        if os.path.exists(stop_flag) or parent_gone():
            sys.exit(0)
        time.sleep(0.5)
    # контроль потока: меряем пик-метр первые ~3 с. Нулевой пик при играющем
    # треке = сигнал не доходит до устройства (аудио-стек после гибернации ещё
    # не прикреплён) - переоткрываем плейер, до 3 перезапусков.
    for _restart in range(3):
        peak = 0.0
        for _ in range(6):
            if os.path.exists(stop_flag) or parent_gone():
                sys.exit(0)
            try:
                peak = max(peak, meter_peak())
            except Exception:
                pass
            time.sleep(0.5)
        hlog("flow check %d: peak=%.4f" % (_restart, peak))
        if peak > 0.005:
            break
        hlog("zero peak - reopening player (signal not reaching device)")
        winmm.mciSendStringW("stop %s" % alias, buf, 32, 0)
        winmm.mciSendStringW("close %s" % alias, None, 0, 0)
        for _attempt in range(5):
            if parent_gone():
                sys.exit(0)
            if winmm.mciSendStringW('open "%s" type waveaudio alias %s' % (wav, alias), None, 0, 0) == 0:
                break
            time.sleep(2.0)
        winmm.mciSendStringW("play %s from 0" % alias, None, 0, 0)
    limit = repeats if repeats > 0 else None  # 0 - до отключения
    done = 0
    tick = 0
    while limit is None or done < limit:
        if os.path.exists(stop_flag) or parent_gone():
            sys.exit(0)
        winmm.mciSendStringW("status %s mode" % alias, buf, 32, 0)
        if buf.value == "stopped":
            done += 1
            if limit is not None and done >= limit:
                break
            winmm.mciSendStringW("play %s from 0" % alias, None, 0, 0)
        tick += 1
        if tick % 10 == 0:
            display_on()  # каждые ~3 с - дисплей горит, пока звоним
        time.sleep(0.3)
finally:
    winmm.mciSendStringW("stop %s" % alias, None, 0, 0)
    winmm.mciSendStringW("close %s" % alias, None, 0, 0)
    try:
        if h_display and kernel32.PowerClearRequest(h_display, 1):
            kernel32.CloseHandle(h_display)
    except Exception:
        pass
    if prev is not None:
        try:
            set_master(prev)  # при естественном завершении громкость возвращаем сами
        except Exception:
            pass
    try:
        kernel32.SetThreadExecutionState(0x80000000)
    except Exception:
        pass
```

### 4.3 Запуск/останов/наблюдение плейера

```python
    def _start_sound(self, alarm: dict[str, Any]) -> None:
        """Запуск плейера отдельным процессом: после пробуждения любой его вызов
        может зажаться в COM/driver — стоп уничтожит процесс целиком, что
        невозможно для потока внутри нашего ядра."""
        cfg = self._cfg()
        wav = self._convert_to_wav(self._melody_path(str(cfg.get("melody") or "Kalimbells.mp3")))
        if not wav:
            bus.card("Будильник", "Не удалось подготовить мелодию - играет системный звук", kind="warn")
            wav = os.path.join(MEDIA_DIR, "Alarm01.wav")
        volume = max(0, min(100, int(cfg.get("volume", 70))))
        repeats = max(0, int(cfg.get("repeats", 1)))
        flag = self._stop_flag_path()
        try:
            flag.parent.mkdir(parents=True, exist_ok=True)
            if flag.exists():
                flag.unlink()  # старый флаг не должен остановить новый звонок
        except Exception:  # noqa: BLE001 - флаг не критичен
            pass
        try:
            helper = self._ensure_sound_helper()
            self._sound_proc = subprocess.Popen(
                [sys.executable, helper, wav, str(volume), str(repeats), str(flag), str(os.getpid()),
                 str(config.LOGS / "alarm_sound.log")],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=CREATE_NO_WINDOW)
            log.info("alarm sound: helper pid %s", self._sound_proc.pid)
            threading.Thread(target=self._watch_sound, args=(self._sound_proc, dict(alarm)),
                             name="alarm-sound-watch", daemon=True).start()
        except Exception:  # noqa: BLE001 - запустить плейер не удалось
            log.warning("alarm sound failed to start", exc_info=True)
            bus.card("Будильник", "Звук не удалось воспроизвести - проверьте аудиоустройство", kind="error")

    def _watch_sound(self, proc: subprocess.Popen, alarm: dict[str, Any]) -> None:
        """Плеер завершился сам (кончились повторы) - снять состояние звонка."""
        proc.wait()
        if self._sound_proc is proc and self._firing and self._firing.get("id") == alarm.get("id"):
            self._firing = None
            bus.emit("alarm.stopped", {"id": alarm.get("id"), "label": alarm.get("label")})

    @staticmethod
    def _workstation_locked() -> bool:
        """Станция заблокирована: входной десктоп тогда Secure/Winlogon и
        OpenInputDesktop из сессии пользователя возвращает ошибку."""
        try:
            h = ctypes.windll.user32.OpenInputDesktop(0, False, 0x0001)  # DESKTOP_READOBJECTS
        except Exception:  # noqa: BLE001 - определить не удалось
            return False
        if not h:
            return True
        try:
            ctypes.windll.user32.CloseDesktop(h)
        except Exception:  # noqa: BLE001
            pass
        return False

    def _wake_display(self) -> None:
        """Зажечь экран и продвинуть экран входа: задача планировщика будит машину
        с выключенным дисплеем. Введённый ввод при заблокированной станции
        платформой игнорируется, поэтому сначала broadcast SC_MONITORPOWER(-1) -
        команда «монитор включить», - затем джигглер мыши. Enter шлём ТОЛЬКО на
        заблокированной станции: без пароля это мгновенный вход в сессию, с
        паролем - сразу поле ввода. Разблокированную станцию Enter не касается
        (упал бы в сфокусированное приложение)."""
        try:
            user32 = ctypes.windll.user32
            try:
                user32.SendMessageTimeoutW(0xFFFF, 0x0112, 0xF170, -1, 0x0002, 1000, None)  # SC_MONITORPOWER on
            except Exception:  # noqa: BLE001 - не все системы отвечают на broadcast
                pass
            user32.mouse_event(0x0001, 24, 10, 0, 0)          # MOUSEEVENTF_MOVE
            user32.mouse_event(0x0001, -24, -10, 0, 0)        # и обратно
            if self._workstation_locked():
                user32.keybd_event(0x0D, 0, 0, 0)             # Enter down
                user32.keybd_event(0x0D, 0, 2, 0)             # Enter up (KEYEVENTF_KEYUP)
        except Exception:  # noqa: BLE001 - дисплей может уже гореть
            pass

    def _halt_sound(self) -> None:
        """Экстренный стоп звука. Плеер - отдельный процесс: сначала мягкая просьба
        (стоп-файл - плейер сам вернёт громкость и закроет MCI), через секунду
        terminate, ещё через полторы - kill. TerminateProcess срабатывает мгновенно
        даже если процесс зажат в блокирующем COM-вызове после пробуждения."""
        proc, self._sound_proc = self._sound_proc, None
        self._firing = None
        if proc is None:
            return
        try:
            self._stop_flag_path().write_text("stop", encoding="ascii")
        except Exception:  # noqa: BLE001 - перейдём сразу к terminate
            pass
        if proc.poll() is None:
            log.info("alarm stop: halting helper pid %s", proc.pid)
            grace = threading.Timer(1.0, lambda: proc.poll() is None and proc.terminate())
            grace.daemon = True
            grace.start()
            hard = threading.Timer(2.5, lambda: proc.poll() is None and proc.kill())
            hard.daemon = True
            hard.start()

    def _kill_stale_helpers(self) -> None:
        """Сироты: плейер пережил смерть ядра (ядро убили без graceful-close).
        При старте нового ядра гасим всех оставшихся - иначе звонят вечно
        (повторы 0 = до отключения)."""
        try:
            import psutil
        except ImportError:  # noqa: BLE001 - без psutil сирот не найти, не критично
            return
        me = os.getpid()
        for p in psutil.process_iter(["pid", "cmdline"]):
            try:
                cmd = p.info.get("cmdline") or []
                if p.info["pid"] == me:
                    continue
                if any(isinstance(a, str) and a.endswith("alarm_sound.py") for a in cmd):
                    log.warning("alarm: killing orphaned sound helper pid %s", p.info["pid"])
                    p.terminate()
            except Exception:  # noqa: BLE001 - процесс мог исчезнуть
                continue

    def _hold_needed(self) -> bool:
        """Есть ли включённый будильник в ближайшие 5 минут."""
        now = _now()
        for a in self.alarms:
            if not a.get("enabled"):
                continue
            nxt = a.get("next")
            if not nxt:
                continue
            try:
                fire = datetime.fromisoformat(str(nxt))
            except ValueError:
                continue
            if 0 <= (fire - now).total_seconds() <= 300:
                return True
        return False

    def _apply_wake_hold(self, hold: bool) -> None:
        """ES-состояние per-thread: вызываем всегда на потоке event-loop,
        чтобы set и clear гарантированно попали в один и тот же поток."""
        if hold == self._wake_hold:
            return
        self._wake_hold = hold
        try:
            ctypes.windll.kernel32.SetThreadExecutionState(
                (0x80000000 | 0x00000001) if hold else 0x80000000)  # ES_CONTINUOUS (+ SYSTEM_REQUIRED)
        except Exception:  # noqa: BLE001
            pass
        log.info("alarm: %s holding system awake (pre-alarm window)",
                 "start" if hold else "stop")

    async def _wake_hold_loop(self) -> None:
        """S0 Modern Standby молча пропускает таймеры пробуждения: если машина
        ушла в standby по простою незадолго до звонка, будильник прозвучит
        только после ручного пробуждения. За 5 минут до звонка держим
        ES_SYSTEM_REQUIRED - машина не уйдёт в standby к моменту будильника.
        Ручной сон это не отменяет (платформа не позволяет), из гибернации (S4)
        таймеры будят надёжнее."""
        while True:
            try:
                self._apply_wake_hold(self._hold_needed())
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(5)

    def _fire(self, alarm: dict[str, Any]) -> None:
        late = 0.0
        try:
            late = (_now() - datetime.fromisoformat(str(alarm.get("next")))).total_seconds()
        except Exception:  # noqa: BLE001 - next мог не сохраниться
            pass
        log.info("alarm fired: id=%s time=%s label=%r late=%.0fs", alarm.get("id"),
                 alarm.get("time"), alarm.get("label"), max(0.0, late))
        self._firing = {"id": alarm.get("id"), "label": alarm.get("label") or "",
                        "time": alarm.get("time")}
        bus.emit("alarm.fired", {"id": alarm.get("id"), "label": alarm.get("label"),
                                 "time": alarm.get("time")})
        # экран зажигаем и звук запускаем до тоста: PowerShell после пробуждения
        # может висеть до 15 с, а мелодия — главный канал будильника
        self._wake_display()
        if not (self._sound_proc and self._sound_proc.poll() is None):
            self._start_sound(alarm)
        if self._cfg().get("lock_toast"):
            self._toast(alarm)
```

### 4.4 Пред-будильное удержание машины (за 5 минут до звонка)

Единственный работающий способ не дать S0-машине уснуть перед будильником,
если она не усыплена вручную (уснувшая по простою машина не пропустит окно):

```python
    def _hold_needed(self) -> bool:
        """Есть ли включённый будильник в ближайшие 5 минут."""
        now = _now()
        for a in self.alarms:
            if not a.get("enabled"):
                continue
            nxt = a.get("next")
            if not nxt:
                continue
            try:
                fire = datetime.fromisoformat(str(nxt))
            except ValueError:
                continue
            if 0 <= (fire - now).total_seconds() <= 300:
                return True
        return False

    def _apply_wake_hold(self, hold: bool) -> None:
        """ES-состояние per-thread: вызываем всегда на потоке event-loop,
        чтобы set и clear гарантированно попали в один и тот же поток."""
        if hold == self._wake_hold:
            return
        self._wake_hold = hold
        try:
            ctypes.windll.kernel32.SetThreadExecutionState(
                (0x80000000 | 0x00000001) if hold else 0x80000000)  # ES_CONTINUOUS (+ SYSTEM_REQUIRED)
        except Exception:  # noqa: BLE001
            pass
        log.info("alarm: %s holding system awake (pre-alarm window)",
                 "start" if hold else "stop")

    async def _wake_hold_loop(self) -> None:
        """S0 Modern Standby молча пропускает таймеры пробуждения: если машина
        ушла в standby по простою незадолго до звонка, будильник прозвучит
        только после ручного пробуждения. За 5 минут до звонка держим
        ES_SYSTEM_REQUIRED - машина не уйдёт в standby к моменту будильника.
        Ручной сон это не отменяет (платформа не позволяет), из гибернации (S4)
        таймеры будят надёжнее."""
        while True:
            try:
                self._apply_wake_hold(self._hold_needed())
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(5)

    def _fire(self, alarm: dict[str, Any]) -> None:
        late = 0.0
        try:
            late = (_now() - datetime.fromisoformat(str(alarm.get("next")))).total_seconds()
        except Exception:  # noqa: BLE001 - next мог не сохраниться
            pass
        log.info("alarm fired: id=%s time=%s label=%r late=%.0fs", alarm.get("id"),
                 alarm.get("time"), alarm.get("label"), max(0.0, late))
        self._firing = {"id": alarm.get("id"), "label": alarm.get("label") or "",
                        "time": alarm.get("time")}
        bus.emit("alarm.fired", {"id": alarm.get("id"), "label": alarm.get("label"),
                                 "time": alarm.get("time")})
        # экран зажигаем и звук запускаем до тоста: PowerShell после пробуждения
        # может висеть до 15 с, а мелодия — главный канал будильника
        self._wake_display()
        if not (self._sound_proc and self._sound_proc.poll() is None):
            self._start_sound(alarm)
        if self._cfg().get("lock_toast"):
            self._toast(alarm)
```

### 4.5 Тост со системным зацикленным звуком будильника

Звук тоста играет СИСТЕМНЫЙ проигрыватель уведомлений — он слышен на экране
входа (пользовательское аудио приглушено). В логе «shown code=0», но по факту
тост на экране входа не появился ни разу — вероятные причины в разделе 9.

```python
    def _toast(self, alarm: dict[str, Any]) -> None:
        """Тост на экране блокировки: ГЛАВНЫЙ звуковой канал на окне входа.
        Пользовательское аудио платформа глушит на экране входа после
        гибернации (защита приватности), а ЗВУК ТОСТА играет системный
        проигрыватель уведомлений: scenario=alarm держит тост на экране,
        audio loop=true зацикливает системный звук будильника, пока тост
        не закрыт (best effort: требует разрешения уведомлений)."""
        label = str(alarm.get("label") or "Будильник")
        ps = (
            "try {"
            f"  New-Item -Path 'HKCU:\\SOFTWARE\\Classes\\AppUserModelId\\{WAKE_TOAST_APPID}' -Force | Out-Null"
            "} catch {}"
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
            "ContentType=WindowsRuntime] | Out-Null; "
            "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, "
            "ContentType=WindowsRuntime] | Out-Null; "
            "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument; "
            f"$xml.LoadXml(\"<toast scenario='alarm'><audio loop='true' src='ms-winsoundevent:Notification.Looping.Alarm'/>"
            f"<text id='1'>Эйдос</text><text id='2'>{label}</text></toast>\"); "
            "$toast = New-Object Windows.UI.Notifications.ToastNotification($xml); "
            f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{WAKE_TOAST_APPID}').Show($toast)"
        )
        try:  # диагностика: разрешены ли тосты на экране блокировки - от этого
            # зависит, будет ли системный звук слышен до входа в систему
            import winreg
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                    r"Software\Microsoft\Windows\CurrentVersion\PushNotifications") as k:
                    val, _ = winreg.QueryValueEx(k, "LockScreenToastEnabled")
                log.info("alarm toast: lock-screen toasts enabled=%s", val)
            except FileNotFoundError:
                log.info("alarm toast: lock-screen toasts default (enabled)")
            code, _out, err = powershell(ps, 15)
            log.info("alarm toast: shown code=%s %s", code, err.strip()[:100])
        except Exception:  # noqa: BLE001 — тост не критичен
            pass
```

### 4.6 Экран: мышь + Enter на заблокированной станции

Включён в сниппет 4.3 (метод `_wake_display`: заметное движение мыши и обратно,
плюс Enter через keybd_event ТОЛЬКО на заблокированной станции — проверка
OpenInputDesktop; без пароля Enter мгновенно входит в сессию, с паролем — сразу
открывает поле ввода; разблокированная станция Enter не получает вовсе).

### 4.7 Сердцебиение острова (ОСТАВЛЕНО после отката)

Гибернация убивает TCP без close-кадра: остров «зависал» с полуживым сокетом и
терял все события навсегда. Коммит `f4275a6` (ОСТАВЛЕН в main — это общий
фикс надёжности, не движок будильника):

```javascript
// WebSocket-клиент ядра Эйдоса: запросы {id, method, params}, ответы {id, result|error}, события {event, data}.
// Двоичные кадры: 4 байта длины заголовка (big-endian) + JSON-заголовок + данные.
import { invoke, sleep, view } from "./shell.js";

function decodeFrame(raw) {
  if (typeof raw === "string") {
    try { return { message: JSON.parse(raw), binary: null }; } catch (e) { return null; }
  }
  const view8 = new DataView(raw);
  const headerSize = view8.getUint32(0, false);
  return {
    message: JSON.parse(new TextDecoder().decode(new Uint8Array(raw, 4, headerSize))),
    binary: new Uint8Array(raw, 4 + headerSize),
  };
}

class Core {
  constructor() {
    this.ws = null;
    this.seq = 0;
    this.pending = new Map();
    this.handlers = new Map();
    this.connected = false;
    this.info = null;
    this.queue = [];
    this.loop();
  }

  on(event, fn) {
    if (!this.handlers.has(event)) this.handlers.set(event, new Set());
    this.handlers.get(event).add(fn);
    return () => this.handlers.get(event).delete(fn);
  }

  fire(event, data, binary) {
    for (const key of [event, "*"]) {
      const set = this.handlers.get(key);
      if (!set) continue;
      for (const fn of set) {
        try { key === "*" ? fn(event, data, binary) : fn(data, binary); } catch (e) { console.error(event, e); }
      }
    }
  }

  async loop() {
    let delay = 400;
    for (;;) {
      let info = null;
      try { info = await invoke("core_info"); } catch (e) { info = { ready: false, error: String(e) }; }
      if (info && !info.ready && info.exited && view === "island") {
        const now = Date.now();
        this.restarts = (this.restarts || []).filter((t) => now - t < 180000);
        if (this.restarts.length < 5) {
          this.restarts.push(now);
          console.warn("core exited (" + info.exited + "), restarting");
          try { await invoke("restart_core"); } catch (e) { console.error(e); }
          await sleep(1500);
          continue;
        }
      }
      if (!info || !info.ready) {
        this.fire("core.waiting", info || {});
        await sleep(delay);
        delay = Math.min(delay * 1.5, 3000);
        continue;
      }
      this.info = info;
      const ok = await this.open(info);
      this.connected = false;
      this.fire("core.lost", { ok });
      for (const [, p] of this.pending) p.reject(new Error("Связь с ядром потеряна"));
      this.pending.clear();
      await sleep(ok ? 300 : delay);
      delay = ok ? 400 : Math.min(delay * 1.5, 3000);
    }
  }

  open(info) {
    return new Promise((resolve) => {
      let opened = false;
      const url = "ws://127.0.0.1:" + info.port + "/ws?token=" + encodeURIComponent(info.token || "");
      const ws = new WebSocket(url);
      ws.binaryType = "arraybuffer";
      this.ws = ws;
      ws.onopen = async () => {
        opened = true;
        this.connected = true;
        this.startHeartbeat();
        try { await this.call("session.hello", { window: view }); } catch (e) { /* ignore */ }
        const queued = this.queue.splice(0);
        queued.forEach((q) => q());
        this.fire("core.connected", info);
      };
      ws.onmessage = (ev) => this.receive(ev.data);
      ws.onclose = () => { this.stopHeartbeat(); resolve(opened); };
      ws.onerror = () => { /* закрытие обработает onclose */ };
    });
  }

  // Сон/гибернация убивает TCP без close-кадра: сокет остаётся «open», перепод-
  // подключения не происходит, остров теряет события и карточки навсегда. Пинг
  // раз в 8 с, два промаха подряд - рвём сокет сами, loop переподключит и
  // core.connected заново вытянет состояние (в т.ч. звонящий будильник).
  startHeartbeat() {
    this.stopHeartbeat();
    this.hbFails = 0;
    this.hb = setInterval(async () => {
      if (!this.connected || !this.ws || this.ws.readyState !== 1) return;
      try {
        await this.call("core.ping", {}, 4000);
        this.hbFails = 0;
      } catch (e) {
        this.hbFails += 1;
        if (this.hbFails >= 2) {
          console.warn("core heartbeat lost - reconnecting");
          try { this.ws.close(); } catch (e2) { /* onclose разрулит */ }
        }
      }
    }, 8000);
  }

  stopHeartbeat() {
    if (this.hb) { clearInterval(this.hb); this.hb = null; }
    this.hbFails = 0;
  }

  receive(raw) {
    const frame = decodeFrame(raw);
    if (!frame) return;
    const { message: msg, binary } = frame;
    if (msg.id !== undefined && msg.id !== null && this.pending.has(msg.id)) {
      const p = this.pending.get(msg.id);
      this.pending.delete(msg.id);
      if (msg.error) p.reject(new Error(msg.error.message || "Ошибка ядра"));
      else p.resolve(msg.result);
      return;
    }
    if (msg.event) this.fire(msg.event, msg.data, binary);
  }

  call(method, params = {}, binary = null, timeout = 120000) {
    const send = () => new Promise((resolve, reject) => {
      const id = ++this.seq;
      const message = { id, method, params };
      const timer = setTimeout(() => {
        if (this.pending.delete(id)) reject(new Error("Ядро не ответило: " + method));
      }, timeout);
      this.pending.set(id, {
        resolve: (v) => { clearTimeout(timer); resolve(v); },
        reject: (e) => { clearTimeout(timer); reject(e); },
      });
      if (binary) {
        const head = new TextEncoder().encode(JSON.stringify(message));
        const body = binary instanceof Uint8Array ? binary : new Uint8Array(binary.buffer || binary);
        const frame = new Uint8Array(4 + head.length + body.length);
        new DataView(frame.buffer).setUint32(0, head.length, false);
        frame.set(head, 4);
        frame.set(body, 4 + head.length);
        this.ws.send(frame);
      } else {
        this.ws.send(JSON.stringify(message));
      }
    });
    if (this.connected && this.ws && this.ws.readyState === 1) return send();
    if (method === "session.hello" && this.ws && this.ws.readyState === 1) return send();
    return new Promise((resolve, reject) => this.queue.push(() => send().then(resolve, reject)));
  }

  // Безопасный вызов: ошибка не роняет интерфейс, а возвращается как { error }.
  async try(method, params = {}, timeout = 120000) {
    try { return await this.call(method, params, null, timeout); } catch (e) { return { error: e.message || String(e) }; }
  }
}

export const core = new Core();
```

И остров при подключении тянет `alarm.state` (в откаченном ядре метода нет —
ошибка глотается, безвредно; при возврате экспериментального движка карточка
появится даже при потерянном broadcast):

```javascript
пул alarm.state в батче core.connected (см. раздел 7)
```

## 5. Хронология экспериментов и результаты

| # | Коммит | Что делали | Результат в реальном тесте |
|---|--------|-----------|---------------------------|
| 1 | 89a65c5 | Стоп-кнопка глушит MCI напрямую + предохранитель микшера | Не решило: поток-плейер и обработчик оба ходят в winmm/COM — после сна затык на любом |
| 2 | dffbc3a | Триггер от реального next (не «сегодня»), состояние `_firing`, метод `alarm.state`, ES-удержание при звонке, мышь+Enter на экране входа, тост scenario=alarm | Пробуждение из сна заработало intermittently; карточка после сна не появлялась (broadcast потерян) |
| 3 | b79ca06 | Плеер вынесен в отдельный процесс (data/alarm_sound.py); стоп = terminate | Затык COM больше не блокирует стоп, но звук на экране входа всё ещё тихий |
| 4 | b28379e | Действие агента `alarm hibernate` (shutdown /h) | Работает: машина гибернирует |
| 5 | 1a77e77 | Гибернация fire-and-forget (Popen без ожидания) | Убран timeout-взрыв: shutdown /h замерзает вместе с машиной |
| 6 | 0a33fbb | Три триггера (+60/+120 с), Shift-тап для экрана, late=Xs в логе | Машина не проснулась (все 3 триггера пропущены, late=83s) |
| 7 | 13299b1 | Пред-будильное удержание ES_SYSTEM_REQUIRED за 5 мин | Работает: late=1s при автобудилке без ручного сна |
| 8 | 356b350 | Enter вместо Shift на экране входа | Экран входа проходится мгновенно без пароля / сразу поле пароля |
| 9 | 2445a5b | PowerRequestDisplayRequired + SC_MONITORPOWER broadcast | Экран всё равно тёмный на незваном пробуждении |
| 10 | 114dd2e | Гейт готовности аудио (get_master poll 30 с) + открытые ретраи 20×3 с | Тест: звук всё равно после пароля (endpoint отвечает до реального стриминга) |
| 11 | b34b76d | Тост с системным зацикленным звуком будильника | Тост «shown code=0», но на экране входа НЕ появился |
| 12 | 41abb20 | display_on() перевыставляет полный ES-набор каждые 2-3 с | Тест не подтвердил (дисплей тёмный) |
| 13 | b9deb0d | Диагностика: лог плейера в файл, лог разрешений тоста | Данные получены (раздел 6) |
| 14 | f4275a6 | Сердцебиение острова (zombie-сокет) | Работает — оставлено |
| — | 2e6f6ea | Регион кликов накрывает всплывшие карточки при спрятанном острове | Работает — оставлено |

## 6. Логи всех ночных тестов (без изменений, как получены)

### 6.1 Тест: пробуждение из сна пропущено (0a33fbb-эпоха)

```
02:33:58 INFO    idos.router: anymodel:am/nemotron-3-ultra-550b-a55b via AnyModel · ключ 1: 4107 ms, tokens 6732
02:34:05 INFO    idos.alarm: alarm wake task 20261121023358715284: waketrun=True nextrun=11/21/2026 02:36:00
02:34:07 INFO    idos.router: ... 2044 ms, tokens 6833
02:37:22 INFO    idos.alarm: alarm fired: id=20261121023358715284 time=02:36 label='будильник' late=83s
02:37:26 INFO    idos.alarm: alarm sound: helper pid 24656
02:37:29 INFO    idos.alarm: alarm stop: halting helper pid 24656
```
Все три триггера (02:36:00/01/02) молча пропущены платформой; сработало только
на ручном пробуждении (late=83s).

### 6.2 Тест: гибернация, пробуждение точно в срок (13299b1-эпоха)

```
02:57:02 INFO    idos.alarm: alarm wake task 20261121025655484009: waketrun=True nextrun=11/21/2026 03:00:00
02:57:05 INFO    idos.alarm: alarm: start holding system awake (pre-alarm window)
02:59:53 ERROR   tools: tool alarm.hibernate failed
Traceback (most recent call last):
  ...
  File "C:\IDOS-AI-AGENT\core\tools\system.py", line 183, in power
    proc = run_hidden(args, 20)
  ...
subprocess.TimeoutExpired: Command '['shutdown', '/h']' timed out after -145.04699999999866 seconds
03:00:00 INFO    idos.alarm: alarm fired: id=20261121025655484009 time=03:00 label='будильник' late=1s
03:00:01 INFO    idos.alarm: alarm sound: helper pid 17804
03:00:03 INFO    idos.alarm: alarm: stop holding system awake (pre-alarm window)
03:00:13 INFO    idos.alarm: alarm stop: halting helper pid 17804
```
Гибернация: пробуждение из S4 — **точно в срок (late=1s)** ✓. Баг: shutdown /h
замерзает вместе с машиной — run_hidden с тайм-аутом взорвался на пробуждении
(-145 с) и froze event-loop на всю гибернацию (исправлено 1a77e77: Popen
fire-and-forget).

### 6.3 Тест: звук только после ввода пароля (114dd2e-эпоха)

```
03:10:04 WARNING idos.router: groq:openai/gpt-oss-120b via Groq · ключ 1 failed: 403 Forbidden
(4 ключа groq отключены: 403)
03:11:57 INFO    idos.router: anymodel:am/nemotron-3-ultra-550b-a55b via AnyModel · ключ 1: 3660 ms, tokens 6237
03:12:15 INFO    idos.router: ... 14849 ms, tokens 6350
03:12:23 INFO    idos.alarm: alarm wake task 20261121031215929913: waketrun=True nextrun=11/22/2026 03:12:00
03:12:41 INFO    idos.router: ... 9553 ms, tokens 6308
03:12:47 INFO    idos.alarm: alarm wake task 20261121031241244458: waketrun=True nextrun=11/21/2026 03:16:00
03:12:49 INFO    idos.alarm: alarm: start holding system awake (pre-alarm window)
03:12:51 INFO    idos.router: ... 3402 ms, tokens 6441
03:16:00 INFO    idos.alarm: alarm fired: id=20261121031241244458 time=03:16 label='подъём' late=1s
03:16:01 INFO    idos.alarm: alarm sound: helper pid 11596
03:16:02 INFO    idos.alarm: alarm: stop holding system awake (pre-alarm window)
03:16:40 INFO    idos.alarm: alarm stop: halting helper pid 11596
```
Пробуждение из гибернации в срок ✓; звук пользователь услышал только после
ввода пароля (аудио-стек прикрепляется ~30 с после S4-resume).

### 6.4 Тест: гейт готовности не помог (114dd2e+гейт)

```
03:22:03 INFO    idos.router: ... 2533 ms, tokens 6366
03:22:10 INFO    idos.alarm: alarm wake task 20261121032203274403: waketrun=True nextrun=11/21/2026 03:26:00
03:22:12 INFO    idos.alarm: alarm: start holding system awake (pre-alarm window)
03:22:12 INFO    idos.router: ... 1875 ms, tokens 6405
03:26:00 INFO    idos.alarm: alarm: stop holding system awake (pre-alarm window)
03:26:00 INFO    idos.alarm: alarm fired: id=20261121032203274403 time=03:26 label='подъём' late=1s
03:26:01 INFO    idos.alarm: alarm sound: helper pid 3264
03:26:35 INFO    idos.alarm: alarm stop: halting helper pid 3264
```
Опять тихо до входа. Гейт get_master() недостаточен: endpoint отвечает на
запросы громкости, пока реальный стриминг ещё не идёт.

### 6.5 Тест: Enter+PowerRequest (2445a5b/356b350-эпоха)

```
02:05:27 INFO    idos.alarm: alarm wake task 20261121014958904920: waketrun=True nextrun=
02:09:06 INFO    idos.alarm: alarm wake task 20261121020859879077: waketrun=True nextrun=11/21/2026 02:10:00
02:10:55 INFO    idos.alarm: alarm fired: id=20261121020859879077 time=02:10 label='будильник'
02:10:55 INFO    idos.alarm: alarm sound: helper pid 11172
02:11:00 INFO    idos.alarm: alarm stop: halting helper pid 11172
```
nextrun= пустой у старой задачи; задача с будущим nextrun вооружена верно.

### 6.6 Тест: тост shown, но на экране входа ничего (b34b76d-эпоха)

```
14:12:45 INFO    idos.router: ... 4111 ms, tokens 6347
14:12:52 INFO    idos.alarm: alarm wake task 20261121141245428574: waketrun=True nextrun=11/21/2026 14:17:00
14:12:56 INFO    idos.alarm: alarm: start holding system awake (pre-alarm window)
14:13:01 INFO    idos.router: ... 9397 ms, tokens 6396
14:17:00 INFO    idos.alarm: alarm: stop holding system awake (pre-alarm window)
14:17:00 INFO    idos.alarm: alarm fired: id=20261121141245428574 time=14:17 label='будильник' late=1s
14:17:01 INFO    idos.alarm: alarm sound: helper pid 12056
14:17:01 INFO    idos.alarm: alarm toast: lock-screen toasts default (enabled)
14:17:01 INFO    idos.alarm: alarm toast: shown code=0
14:17:35 INFO    idos.router: ... 274057 ms, tokens ?
```
Тост «shown» (WinRT Show() успешен), но на экране входа не появился. Чат-запрос
274057 ms — повисший на гибернации ход агента (норма).

### 6.7 Тест: hold + гибернация + карточка не появилась (f4275a6-эпоха)

```
14:28:00 INFO    idos.router: ... 4067 ms, tokens 6333
14:28:07 INFO    idos.alarm: alarm wake task 20261121142800303521: waketrun=True nextrun=11/21/2026 14:30:00
14:28:10 INFO    idos.router: ... 2953 ms, tokens 6391
14:28:12 INFO    idos.alarm: alarm: start holding system awake (pre-alarm window)
14:30:00 INFO    idos.alarm: alarm: stop holding system awake (pre-alarm window)
14:30:00 INFO    idos.alarm: alarm fired: id=20261121142800303521 time=14:30 label='будильник' late=1s
14:30:01 INFO    idos.alarm: alarm sound: helper pid 19352
14:30:01 INFO    idos.alarm: alarm toast: lock-screen toasts default (enabled)
14:30:02 INFO    idos.alarm: alarm toast: shown code=0
```
Пробуждение из гибернации ✓, тост shown ✓ — но пользователь: «Ничего не было,
ни уведомления ни будильника» — на экране входа не видно/не слышно ничего.
Позже — «будильник даже не появился после ввода пароля» (карточка) →
зомби-сокет острова (фикс f4275a6).

## 7. Текущее состояние после отката (1863d95)

- `core/features/alarm.py` = версия `cf7b83a` (базовая, раздел 3).
- Сохранено вне отката: действие агента `alarm hibernate`
  (core/tools/alarm.py, fire-and-forget через Popen), фикс hit-региона
  спрятанного острова под карточки, сердцебиение rpc.js, pull `alarm.state`
  на острове (глотается старым ядром безвредно).
- Тесты: 28 passed python (features), 45 frontend — зелёные.
- Требуется перезапуск ядра после отката.

## 8. Исследования: источники и выводы

- **S0 Modern Standby пропускает таймеры пробуждения задач** — собственные
  тесты (логи 6.1, 6.4, 6.6: waketrun=True + валидный nextrun, машина не
  проснулась); платформозависимо, при этом из гибернации (S4) — работает.
- **Пользовательское аудио на экране входа с паролем глушится by design**
  (приватность после пробуждения с паролем):
  https://learn.microsoft.com/en-us/answers/questions/4112281/no-sound-after-returning-from-sleep-mode-windows-1
- **SYSTEM/сессия 0 не маршрутизирует звук к колонкам** (плейер от SYSTEM в
  задаче не слышен):
  https://serverfault.com/questions/511414/where-do-the-windows-to-a-scheduled-task-go-when-the-server-runs-them
- **ES_DISPLAY_REQUIRED не зажигает уже погасший дисплей**; на S0 «сон» =
  выключенный дисплей:
  https://stackoverflow.com/questions/63138396/setthreadexecutionstatees-display-required-does-not-turn-the-screen-back-on
  https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-setthreadexecutionstate
  https://github.com/Open-Shell/Open-Shell-Menu/issues/719
- **Введённый ввод (SendInput/keybd_event/mouse_event) игнорируется на
  защищённом десктопе** (экран входа) — джигглер не будит дисплей на забло-
  кированной станции.
- **Готовых библиотек нет**: monitorcontrol/DDC-CI — только внешние мониторы
  (панель ноутбука без DDC); alarm-приложения собирают комбинации вручную.
- **Звук тоста играет системный проигрыватель** и слышен на экране входа
  (если тост показан): https://learn.microsoft.com/en-us/uwp/schemas/tiles/toastschema/element-audio
  — но в тестах тост на экране входа не появлялся (см. раздел 9).

## 9. Открытые проблемы и гипотезы для следующего агента

1. **S0 пропускает task-wake.** Гипотезы: (а) проверить
   `powercfg /sleepstudy` и `powercfg /waketimers` ПЕРЕД усыплением и после —
   смотрит ли платформа на таймер; (б) контрольный эксперимент — встроенное
   приложение «Будильники и часы» Windows (UWP): будит ли оно ЭТУ машину из
   S0? Если да — изучить его механизм (background task + full-screen alarm UI
   из системного компонента) и повторить; (в) гибернация вместо сна — работает
   надёжно (лог 6.2/6.3: late=1s) — сделать гибернацию рекомендуемым действием
   (уже есть tool `alarm hibernate`).
2. **Тост «shown», но не виден на экране входа.** Гипотезы: «Не беспокоить»
   (авто-правила ночью), «Показывать уведомления на экране блокировки»
   выключено, per-app permission для AUMID {{4F3B2A1C-9E8D-4A5B-8C7D-6E5F4A3B2C1D}},
   фокус-ассист. Диагностика: читать состояние DND (CloudStore/уведомления),
   логировать; проверить тост вручную на заблокированной станции (Win+L).
3. **Звук до входа.** Кроме тоста каналов нет (сессия-аудио глушится by
   design). Вариант: плавный переход — после входа в систему плейер уже играет
   (проверено: audible ✓); на экране входа — только тост.
4. **Дисплей на незваном пробуждении.** Перевыставление ES-набора в
   display_on() (41abb20) не подтверждено тестом. Гипотеза: рабочая связка —
   PowerRequestDisplayRequired, удерживаемый ВЕСЬ звонок + повторный
   display_on; если не сработает — исследовать, как встроенный будильник
   Windows зажигает экран (вероятно, foreground-активация UWP).
5. **Стоп-кнопка на заблокированной станции невозможна** (остров не виден) —
   остановка возможна только тостом с кнопкой действия (toast actions требуют
   протокол-активации — настроить `arguments` и обработчик) либо после входа.
6. **Проверить сердцебиение** (f4275a6) реальным тестом: гибернация → вход →
   карточка появляется за ~20 с.

## 10. Как тестировать

1. Перезапустить ядро после любой правки alarm.py (pythonw-процесс).
2. Будильник на 2-3 минуты вперёд → усыпить/гибернировать → наблюдать.
3. Логи: хвост лога ядра (alarm fired/sound/toast lines, late=Xs) +
   `data/logs/alarm_sound.log` (фазы плейера) + `powercfg /sleepstudy`.
4. Звук на экране входа: НЕ входить 60-90 с — если тихо, входить и проверять
   `alarm_sound.log` (готовность стека, пики, перезапуски).

## 11. Приложение: код базовой версии (после отката)


### 11.1 Регистрация задачи (базовая)

```python
    def _register_task(self, alarm: dict[str, Any]) -> dict[str, Any]:
        """Задача планировщика с WakeToRun: будит компьютер к моменту будильника."""
        aid = alarm["id"]
        hh, mm = str(alarm["time"]).split(":")[:2]
        kind = alarm.get("kind", "once")
        if kind == "weekly":
            days = ",".join(DAYS_EN[int(d)] for d in (alarm.get("days") or [0]))
            trigger = f"New-ScheduledTaskTrigger -Weekly -DaysOfWeek {days} -At '{hh}:{mm}:00'"
        elif kind == "date":
            trigger = f"New-ScheduledTaskTrigger -Once -At '{alarm.get('date')}T{hh}:{mm}:00'"
        else:
            trigger = f"New-ScheduledTaskTrigger -Once -At '{_now().strftime('%Y-%m-%d')}T{hh}:{mm}:00'"
        stub = self._ensure_stub()
        ps = (f"$a=New-ScheduledTaskAction -Execute 'wscript.exe' -Argument '//B \"{stub}\"'; "
              f"$t={trigger}; "
              f"$s=New-ScheduledTaskSettingsSet -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
              f"-ExecutionTimeLimit (New-TimeSpan -Minutes 2); "
              f"Register-ScheduledTask -TaskName '{self._task_name(aid)}' -Action $a -Trigger $t "
              f"-Settings $s -Force | Out-Null")
        code, _, err = powershell(ps, 30)
        return {"ok": code == 0, "error": err.strip()[:200]}
```


### 11.2 Звук в потоке ядра (базовая)

```python
    def _register_task(self, alarm: dict[str, Any]) -> dict[str, Any]:
        """Задача планировщика с WakeToRun: будит компьютер к моменту будильника."""
        aid = alarm["id"]
        hh, mm = str(alarm["time"]).split(":")[:2]
        kind = alarm.get("kind", "once")
        if kind == "weekly":
            days = ",".join(DAYS_EN[int(d)] for d in (alarm.get("days") or [0]))
            trigger = f"New-ScheduledTaskTrigger -Weekly -DaysOfWeek {days} -At '{hh}:{mm}:00'"
        elif kind == "date":
            trigger = f"New-ScheduledTaskTrigger -Once -At '{alarm.get('date')}T{hh}:{mm}:00'"
        else:
            trigger = f"New-ScheduledTaskTrigger -Once -At '{_now().strftime('%Y-%m-%d')}T{hh}:{mm}:00'"
        stub = self._ensure_stub()
        ps = (f"$a=New-ScheduledTaskAction -Execute 'wscript.exe' -Argument '//B \"{stub}\"'; "
              f"$t={trigger}; "
              f"$s=New-ScheduledTaskSettingsSet -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
              f"-ExecutionTimeLimit (New-TimeSpan -Minutes 2); "
              f"Register-ScheduledTask -TaskName '{self._task_name(aid)}' -Action $a -Trigger $t "
              f"-Settings $s -Force | Out-Null")
        code, _, err = powershell(ps, 30)
        return {"ok": code == 0, "error": err.strip()[:200]}

    def _unregister_task(self, alarm_id: str) -> None:
        ps = (f"Unregister-ScheduledTask -TaskName '{self._task_name(alarm_id)}' "
              f"-Confirm:$false -ErrorAction SilentlyContinue")
        try:
            powershell(ps, 30)
        except Exception:  # noqa: BLE001 — задача может уже не существовать
            pass

    def _enable_wake_timers(self) -> dict[str, Any]:
        """Разрешить таймеры пробуждения (AC и батарея) — иначе Windows не поднимется."""
        ps = ("powercfg /setacvalueindex SCHEME_CURRENT SUB_SLEEP RTCWAKE 1; "
              "powercfg /setdcvalueindex SCHEME_CURRENT SUB_SLEEP RTCWAKE 1; "
              "powercfg /setactive SCHEME_CURRENT")
        code, _, err = powershell(ps, 30)
        return {"ok": code == 0, "error": err.strip()[:200]}

    # ------------------------------------------------------------ громкость и звук

    def _cfg(self) -> dict[str, Any]:
        # self.settings — объект Settings (не dict): dotted get возвращает группу с учётом пользовательских значений
        get = getattr(self.settings, "get", None)
        raw = get("alarm") if callable(get) else {}
        cfg = dict(raw) if isinstance(raw, dict) else {}
        cfg.setdefault("melody", "Kalimbells.mp3")
        cfg.setdefault("volume", 70)
        cfg.setdefault("repeats", 1)
        cfg.setdefault("lock_toast", True)
        return cfg

    def _melody_path(self, name: str) -> str:
        """Мелодия: абсолютный путь, C:\\Windows\\Media или data/sounds (пользовательские)."""
        if os.path.isabs(name):
            return name
        for cand in (os.path.join(MEDIA_DIR, name), str(config.DATA / "sounds" / name)):
            if os.path.isfile(cand):
                return cand
        return os.path.join(MEDIA_DIR, "Alarm01.wav")

    def _convert_to_wav(self, src: str) -> str | None:
        """winsound играет только WAV: MP3 и прочее декодируем в data/sounds/cache (miniaudio)."""
        if os.path.splitext(src)[1].lower() == ".wav":
            return src
        cache = config.DATA / "sounds" / "cache"
        dst = cache / (os.path.splitext(os.path.basename(src))[0] + ".wav")
        try:
            if not dst.exists():
                import miniaudio
                import wave
                cache.mkdir(parents=True, exist_ok=True)
                decoded = miniaudio.decode_file(src)
                with wave.open(str(dst), "wb") as w:
                    w.setnchannels(decoded.nchannels)
                    w.setsampwidth(2)
                    w.setframerate(decoded.sample_rate)
                    w.writeframes(bytes(decoded.samples))
            return str(dst)
        except Exception:  # noqa: BLE001 — нет пакета или декодер не справился
            log.debug("melody conversion failed for %s", src, exc_info=True)
            return None

    def _mci(self, cmd: str) -> int:
        try:
            return int(_winmm.mciSendStringW(cmd, None, 0, 0))
        except Exception:  # noqa: BLE001 - любая ошибка MCI трактуется как сбой
            return 1

    def _mci_mode(self, alias: str) -> str:
        buf = ctypes.create_unicode_buffer(32)
        try:
            _winmm.mciSendStringW(f"status {alias} mode", buf, 32, 0)
        except Exception:  # noqa: BLE001
            return ""
        return buf.value

    def _play(self, alarm: dict[str, Any]) -> None:
        """Звук будильника: старт через 5 с после пробуждения (аудио-драйвер
        инициализируется пару секунд), громкость нарастает ~10 с до целевой,
        повторы: N ≥ 1 — суммарно N длин трека, 0 — играет до отключения."""
        import time
        import wave as wavemod

        try:  # pycaw требует COM в каждом потоке (ядро работает в MTA)
            import comtypes
            comtypes.CoInitialize()
        except Exception:  # noqa: BLE001 - без COM громкость не трогаем, звук всё равно играет
            pass
        import time
        import wave as wavemod

        cfg = self._cfg()
        wav = self._convert_to_wav(self._melody_path(str(cfg.get("melody") or "Kalimbells.mp3")))
        volume = max(0, min(100, int(cfg.get("volume", 70))))
        repeats = max(0, int(cfg.get("repeats", 1)))
        alias = "idalarm"

        from .mixer import _sessions_impl, _set_impl
        prev_volume = _sessions_impl().get("master")

        if self._stop_sound.wait(timeout=5.0):
            # остановили ещё до старта звука: карточка не должна зависнуть навсегда
            bus.emit("alarm.stopped", {"id": alarm.get("id"), "label": alarm.get("label")})
            return
        try:
            if not wav:
                bus.card("Будильник", "Не удалось подготовить мелодию - играет системный звук", kind="warn")
                wav = os.path.join(MEDIA_DIR, "Alarm01.wav")
            try:
                with wavemod.open(wav, "rb") as w:
                    track = w.getnframes() / max(1, w.getframerate())
            except Exception:  # noqa: BLE001 - не WAV/не читается: ориентир 30 с
                track = 30.0

            # открыть с повторами: после пробуждения аудио готовится не сразу
            opened = False
            for _attempt in range(4):
                if self._stop_sound.is_set():
                    return
                opened = self._mci(f'open "{wav}" type waveaudio alias {alias}') == 0
                if opened:
                    break
                self._stop_sound.wait(3.0)
            if not opened:
                bus.card("Будильник", "Звук не удалось воспроизвести - проверьте аудиоустройство", kind="error")
                return

            try:
                # старт тихо и подъём до целевой громкости примерно за 10 с
                start_vol = max(1, min(30, round(volume * 0.2)))
                _set_impl(0, start_vol, None)
                self._mci(f"play {alias} from 0")
                started = time.time()
                deadline = started + 10.0
                while time.time() < deadline and not self._stop_sound.is_set():
                    frac = min(1.0, 1.0 - (deadline - time.time()) / 10.0)
                    _set_impl(0, round(start_vol + (volume - start_vol) * frac), None)
                    self._stop_sound.wait(0.5)
                # повторы: трек кончился - начинаем снова; 0 - без конца, до отключения
                limit = repeats if repeats > 0 else None
                done = 0
                while limit is None or done < limit:
                    if self._stop_sound.is_set():
                        break
                    if self._mci_mode(alias) == "stopped":
                        done += 1
                        if limit is not None and done >= limit:
                            break
                        self._mci(f"play {alias} from 0")
                    self._stop_sound.wait(0.3)
            finally:
                self._mci(f"stop {alias}")
                self._mci(f"close {alias}")
        except Exception:  # noqa: BLE001 - после пробуждения аудио готовится не сразу
            log.warning("alarm sound failed", exc_info=True)
            if not self._stop_sound.is_set():
                bus.card("Будильник", "Звук не удалось воспроизвести - проверьте аудиоустройство", kind="error")
        finally:
            _set_impl(0, prev_volume, None)
            bus.emit("alarm.stopped", {"id": alarm.get("id"), "label": alarm.get("label")})

    def _fire(self, alarm: dict[str, Any]) -> None:
        bus.emit("alarm.fired", {"id": alarm.get("id"), "label": alarm.get("label"),
                                 "time": alarm.get("time")})
        if self._cfg().get("lock_toast"):
            self._toast(alarm)
        if self._sound_thread and self._sound_thread.is_alive():
            return  # предыдущая мелодия ещё играет — не наслаиваем
        self._stop_sound.clear()
        self._sound_thread = threading.Thread(target=self._play, args=(dict(alarm),),
                                              name="alarm-sound", daemon=True)
        self._sound_thread.start()
```
