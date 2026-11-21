"""Будильники с пробуждением компьютера: хранение (data/alarms.json), задачи
планировщика Windows с WakeToRun (будильник будит машину из сна/гибернации),
автовключение таймеров пробуждения через powercfg, срабатывание: мелодия играет
в ОТДЕЛЬНОМ ПРОЦЕССЕ (data/alarm_sound.py, winmm + pycaw) — после пробуждения
любой его вызов может зажаться в COM/driver, и стоп просто убивает процесс;
громкость через мастер-канал микшера, повторы, события alarm.changed /
alarm.fired / alarm.stopped в островок.

Типы будильников: once — ближайшее время HH:MM; weekly — дни недели (повтор);
date — конкретная дата и время. Экран входа не глушит процессы сессии: мелодия
звучит и над окном входа (тост на экране блокировки — по настройке, best effort).
"""
from __future__ import annotations

import asyncio
import ctypes
import json
import logging
import os
import subprocess
import sys
import threading
from datetime import datetime, timedelta
from typing import Any

from .. import config
from ..bus import bus
from ..util import powershell

from . import Feature

log = logging.getLogger("idos.alarm")

MEDIA_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Media")
DAYS_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
WAKE_TOAST_APPID = "{4F3B2A1C-9E8D-4A5B-8C7D-6E5F4A3B2C1D}"
CREATE_NO_WINDOW = 0x08000000

# Плейер звука: отдельный процесс — держит машину и экран включёнными, играет
# MCI-алиасом, плавно поднимает громкость; стоп-файл просит его выйти мягко
# (с восстановлением громкости), при затыке ядро добивает его terminate/kill.
_SOUND_HELPER_SRC = '''"""Плеер будильника Эйдоса: argv = wav, громкость, повторы, стоп-файл, pid ядра."""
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
'''


def _now() -> datetime:
    return datetime.now()


def _next_fire(alarm: dict[str, Any], from_dt: datetime) -> datetime | None:
    """Ближайший момент срабатывания будильника после from_dt."""
    hh, mm = (int(x) for x in str(alarm.get("time", "07:00")).split(":")[:2])
    kind = alarm.get("kind", "once")
    base = from_dt.replace(second=0, microsecond=0)
    if kind == "date":
        try:
            day = datetime.strptime(str(alarm.get("date") or ""), "%Y-%m-%d")
        except ValueError:
            return None
        fire = day.replace(hour=hh, minute=mm)
        return fire if fire > from_dt else None
    today = base.replace(hour=hh, minute=mm)
    if kind == "once":
        return today if today > from_dt else today + timedelta(days=1)
    if kind == "weekly":
        days = alarm.get("days") or []
        if not days:
            return None
        for step in range(1, 8):
            cand = today + timedelta(days=step)
            if cand.weekday() in days:
                return cand
        return None
    return None


class Alarm(Feature):
    name = "alarm"

    def __init__(self, app: Any) -> None:
        super().__init__(app)
        self.alarms: list[dict[str, Any]] = []
        self._sound_proc: subprocess.Popen | None = None
        self._firing: dict[str, Any] | None = None  # будильник, звонящий прямо сейчас
        self._wake_hold = False  # ES_SYSTEM_REQUIRED удерживается (окно перед звонком)
        self._load()

    # ------------------------------------------------------------ хранение

    def _path(self) -> Any:
        return config.DATA / "alarms.json"

    def _load(self) -> None:
        try:
            raw = json.loads(self._path().read_text(encoding="utf-8"))
            self.alarms = raw.get("alarms", [])
        except Exception:  # noqa: BLE001 — файла нет или он битый: начинаем с пустого списка
            self.alarms = []

    def _save(self) -> None:
        self._path().write_text(json.dumps({"alarms": self.alarms}, ensure_ascii=False, indent=1),
                                encoding="utf-8")
        bus.emit("alarm.changed", self.public())

    # ------------------------------------------------------------ публичные данные

    def public(self) -> list[dict[str, Any]]:
        return [{k: a.get(k) for k in ("id", "kind", "time", "days", "date", "label", "enabled", "next")}
                for a in self.alarms]

    # ------------------------------------------------------------ планировщик Windows

    def _task_name(self, alarm_id: str) -> str:
        return f"IDOS-Alarm-{alarm_id}"

    def _stub_path(self) -> Any:
        return config.DATA / "alarm_noop.vbs"

    def _ensure_stub(self) -> str:
        """Заглушка-действие задачи: wscript — GUI-процесс, планировщик открывает его без консоли."""
        path = self._stub_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text("WScript.Quit 0\r\n", encoding="ascii")
        return str(path)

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

    def _stop_flag_path(self) -> Any:
        return config.RUNTIME / "alarm_stop.flag"

    def _ensure_sound_helper(self) -> str:
        """Скрипт процесса-плейера: переписываем каждый раз, чтобы версия всегда совпадала с ядром."""
        path = config.DATA / "alarm_sound.py"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_SOUND_HELPER_SRC, encoding="utf-8")
        return str(path)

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

    # ------------------------------------------------------------ цикл срабатывания

    async def start(self) -> None:
        self.spawn(self._loop(), "alarm-loop")
        self.spawn(self._wake_hold_loop(), "alarm-wake-hold")
        self._unsubscribe.append(bus.on("island.action", self._on_card_action))
        await asyncio.to_thread(self._kill_stale_helpers)  # сироты прошлой сессии
        # перерегистрация включённых будильников: обновляет действие задачи
        # (например, миграция cmd.exe → wscript у задач, созданных прежней версией)
        for a in self.alarms:
            if a.get("enabled"):
                try:
                    await asyncio.to_thread(self._register_task, a)
                except Exception:  # noqa: BLE001 — один будильник не должен валить старт
                    log.debug("re-register failed for %s", a.get("id"), exc_info=True)

    def _on_card_action(self, data: Any) -> None:
        data = data or {}
        card_id, action = str(data.get("card_id") or ""), str(data.get("action") or "")
        if not card_id.startswith("alarm-"):
            return
        if action == "stop":
            self._halt_sound()
            bus.emit("alarm.stopped", {"id": card_id[len("alarm-"):], "label": ""})

    async def _loop(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self._check)
            except Exception:  # noqa: BLE001
                log.debug("alarm check failed", exc_info=True)
            await asyncio.sleep(1)

    def _check(self) -> None:
        now = _now()
        changed = False
        for alarm in self.alarms:
            if not alarm.get("enabled"):
                continue
            nxt = alarm.get("next")
            if not nxt:
                alarm["next"] = (_next_fire(alarm, now) or _now() + timedelta(days=1)).isoformat()
                changed = True
                continue
            fire = datetime.fromisoformat(nxt)
            if now < fire:
                continue
            if now - fire > timedelta(hours=6):
                # пропущенный будильник (машина была выключена): еженедельный переносится,
                # разовые/date выключаются — иначе enabled-будильник с прошлым next зомби
                if alarm.get("kind") == "weekly":
                    alarm["next"] = (_next_fire(alarm, now) or _now() + timedelta(days=1)).isoformat()
                else:
                    alarm["enabled"] = False
                    threading.Thread(target=self._unregister_task, args=(alarm["id"],),
                                     name="alarm-unregister", daemon=True).start()
                changed = True
                continue
            if alarm.get("last_fired") == nxt:
                continue
            alarm["last_fired"] = nxt
            changed = True
            threading.Thread(target=self._fire, args=(dict(alarm),), name="alarm-fire",
                             daemon=True).start()
            if alarm.get("kind") in ("once", "date"):
                alarm["enabled"] = False
                threading.Thread(target=self._unregister_task, args=(alarm["id"],),
                                 name="alarm-unregister", daemon=True).start()
            elif alarm.get("kind") == "weekly":
                alarm["next"] = (_next_fire(alarm, _now()) or _now() + timedelta(days=1)).isoformat()
        if changed:
            self._save()

    # ------------------------------------------------------------ методы для острова и агента

    def methods(self) -> dict[str, Any]:
        async def alarm_set(time: str = "07:00", kind: str = "once", days: list[int] | None = None,
                            date: str = "", label: str = "", id: str = "") -> dict[str, Any]:
            if kind not in ("once", "weekly", "date"):
                return {"error": "неизвестный тип будильника"}
            parts = str(time).split(":")
            if len(parts) < 2 or not all(p.strip().isdigit() for p in parts[:2]):
                return {"error": "время в формате ЧЧ:ММ"}
            hh, mm = int(parts[0]), int(parts[1])
            if not (0 <= hh <= 23 and 0 <= mm <= 59):
                return {"error": "время 0–23 часов, 0–59 минут"}
            if kind == "weekly" and not (days or []):
                return {"error": "для недельного будильника нужны дни недели"}
            if kind == "date" and not date:
                return {"error": "для будильника на день нужна дата ГГГГ-ММ-ДД"}
            existing = next((a for a in self.alarms if a["id"] == id), None) if id else None
            alarm = existing or {"id": _now().strftime("%Y%m%d%H%M%S%f"), "enabled": True}
            alarm.update({"kind": kind, "time": f"{hh:02d}:{mm:02d}", "days": days or [],
                          "date": date, "label": label or "", "enabled": True})
            alarm["next"] = (_next_fire(alarm, _now()) or _now() + timedelta(days=1)).isoformat()
            alarm.pop("last_fired", None)
            await asyncio.to_thread(self._enable_wake_timers)
            task = await asyncio.to_thread(self._register_task, alarm)
            if not task.get("ok"):
                return {"error": "задача планировщика не создана: " + str(task.get("error"))}
            if not existing:
                self.alarms.append(alarm)
            self._save()
            # компактный возврат: полный список островок получает событием alarm.changed
            return {"ok": True, "id": alarm["id"], "next": alarm["next"]}

        async def alarm_toggle(id: str = "") -> dict[str, Any]:
            alarm = next((a for a in self.alarms if a["id"] == id), None)
            if not alarm:
                return {"error": "будильник не найден"}
            alarm["enabled"] = not alarm.get("enabled")
            if alarm["enabled"]:
                alarm["next"] = (_next_fire(alarm, _now()) or _now() + timedelta(days=1)).isoformat()
                await asyncio.to_thread(self._register_task, alarm)
            else:
                await asyncio.to_thread(self._unregister_task, id)
            self._save()
            return {"ok": True, "enabled": alarm["enabled"], "alarms": self.public()}

        async def alarm_cancel(id: str = "") -> dict[str, Any]:
            ids = [a["id"] for a in self.alarms if not id or a["id"] == id]
            if id and not ids:
                return {"error": "будильник не найден"}
            self.alarms = [a for a in self.alarms if a["id"] not in ids]
            self._save()
            # снятие задачи планировщика — в фоне: удаление из списка не ждёт PowerShell
            asyncio.get_running_loop().run_in_executor(
                None, lambda: [self._unregister_task(aid) for aid in ids])
            return {"ok": True, "cancelled": len(ids)}

        async def alarm_list() -> dict[str, Any]:
            return {"alarms": self.public()}

        async def alarm_state() -> dict[str, Any]:
            # островок тянет при подключении: если звонок начался, пока остров
            # был отключён (сон/пробуждение), карточка всё равно появится
            return {"firing": self._firing}

        async def alarm_stop() -> dict[str, Any]:
            firing = self._firing
            self._halt_sound()
            if firing:
                bus.emit("alarm.stopped", firing)
            return {"ok": True}

        async def alarm_melodies() -> dict[str, Any]:
            try:
                files = sorted(f for f in os.listdir(MEDIA_DIR)
                               if f.lower().endswith(".wav")
                               and (f[:5].lower() in ("alarm", "chime", "chord", "notif", "ding")
                                    or f[:4].lower() == "ring"))
            except OSError:
                files = []
            sounds = []
            try:
                sdir = config.DATA / "sounds"
                if sdir.is_dir():
                    sounds = sorted(f for f in os.listdir(sdir)
                                    if f.lower().endswith((".mp3", ".wav", ".wma", ".m4a"))
                                    and not (sdir / "cache").match(f))
            except OSError:
                pass
            return {"melodies": sounds + files, "media_dir": MEDIA_DIR, "sounds_dir": str(config.DATA / "sounds")}

        return {"alarm.set": alarm_set, "alarm.cancel": alarm_cancel, "alarm.list": alarm_list,
                "alarm.stop": alarm_stop, "alarm.state": alarm_state,
                "alarm.melodies": alarm_melodies, "alarm.toggle": alarm_toggle}

    def close(self) -> None:
        self._halt_sound()


def create(app) -> Alarm:
    return Alarm(app)
