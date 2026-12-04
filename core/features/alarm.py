"""Будильники с пробуждением компьютера: хранение (data/alarms.json), задачи
планировщика Windows с WakeToRun (будильник будит машину из сна/гибернации),
автовключение таймеров пробуждения через powercfg, события alarm.changed /
alarm.fired / alarm.stopped в островок.

Типы будильников: once — ближайшее время HH:MM; weekly — дни недели (повтор);
date — конкретная дата и время.

Канал экрана входа: задача регистрируется как SYSTEM и через data/alarm_launcher.py
поднимает data/alarm_sound.py в консольной сессии на защищённом рабочем столе
Winlogon — так там работают LogonUI и Экранный диктор: принимается ввод (джигглер
мыши зажигает экран), играет звук консольной сессии и можно показать окно поверх
входа. Регистрация SYSTEM-задачи требует администратора: если ядро не повышено —
один UAC-запрос; при отказе задача регистрируется как пользовательская (машина
просыпается, но звонит ядро уже после входа). Связь с SYSTEM-плеером — через
файлы-сигналы в data/: alarm_stop.flag (останов) и alarm_done_<id>.flag
(live/ok/stop/fail).
"""
from __future__ import annotations

import asyncio
import ctypes
import glob
import json
import logging
import os
import sys
import threading
import time
from datetime import datetime, timedelta
from typing import Any

from .. import config
from ..bus import bus
from ..util import powershell

_winmm = ctypes.windll.winmm
from . import Feature

log = logging.getLogger("idos.alarm")

MEDIA_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Media")
DAYS_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
# версия движка будильника: пишется в лог на старте, чтобы по логу видеть,
# на какой редакции кода шёл тест (ядро грузит модуль один раз при старте)
ENGINE_REV = "13h"


def _now() -> datetime:
    return datetime.now()


def _is_admin() -> bool:
    """Запущено ли ядро с повышенными правами (иначе регистрация SYSTEM-задачи идёт через UAC)."""
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def _next_fire(alarm: dict[str, Any], from_dt: datetime) -> datetime | None:
    """Ближайший момент срабатывания будильника после from_dt."""
    kind = alarm.get("kind", "once")
    try:
        parts = str(alarm.get("time", "07:00")).split(":")
        if len(parts) < 2:
            return None  # битое время: не роняем тик всего будильника
        hh, mm = int(parts[0]), int(parts[1])
    except (ValueError, TypeError):
        return None
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        return None  # вне диапазона: datetime.replace всё равно упал бы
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
        # сегодняшний день не пропускаем: если время сегодня ещё не наступило —
        # ближайшее срабатывание сегодня (как у kind=once и как у задачи планировщика -Weekly)
        for step in range(0, 8):
            cand = today + timedelta(days=step)
            if cand.weekday() in days and cand > from_dt:
                return cand
        return None
    return None


def _to_int(value: Any, default: int) -> int:
    """Безопасный int для настроек громкости/повторов (bool/строка/мусор -> default)."""
    if isinstance(value, bool):
        return default
    try:
        return int(value)
    except (ValueError, TypeError):
        return default


# ---------------------------------------------------------------- плеер (data/alarm_sound.py)

_PLAYER_SRC = r'''"""Плеер будильника Эйдоса. argv = wav, громкость, повторы, стоп-файл, pid
родителя, лог, done-файл, подпись. Запускается лаунчером SYSTEM-задачи на
защищённом рабочем столе Winlogon (pid родителя = 0): там принимается
введённый ввод - джигглер мыши зажигает экран, звук играет в аудиоконтексте
консольной сессии (как Экранный диктор) и можно показать окно поверх входа.
Запуск с живым родителем (pid != 0) сохранён для ручной отладки."""
import ctypes, os, sys, threading, time

wav, volume, repeats = sys.argv[1], int(sys.argv[2]), max(0, int(sys.argv[3]))
stop_flag = sys.argv[4]
parent_pid = int(sys.argv[5])
log_path = sys.argv[6]
done_file = sys.argv[7] if len(sys.argv) > 7 else ""
label = sys.argv[8] if len(sys.argv) > 8 else ""
ring_lock = sys.argv[9] if len(sys.argv) > 9 else ""
launcher_mode = parent_pid == 0
alias = "idalarm"
winmm = ctypes.windll.winmm
kernel32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32
start_time = time.time()
ring_status = "ok"  # чем закончился звонок: ok - сам, stop - просили останов, fail - не смогли начать

def hlog(msg):
    try:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + msg + "\n")
    except Exception:
        pass

def write_done(kind):
    """Сигнал ядру: live - плеер готов звонить на Winlogon (ядро не дублирует),
    ok - закончил сам, stop - остановлен, fail - начать не удалось (ядро звонит сам)."""
    global ring_status
    ring_status = kind
    if done_file:
        try:
            with open(done_file, "w", encoding="ascii") as f:
                f.write(kind)
        except Exception:
            pass

def finish(kind):
    write_done(kind)
    sys.exit(0)

def parent_gone():
    if launcher_mode:
        return time.time() > start_time + 600.0  # звонок не дольше 10 минут, даже если никто не выключил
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

def play_exclusive(wav_path, volume, repeats):
    """Общий exclusive-рендер (alarm_audio.py) в режиме программной громкости:
    аппаратный микшер не трогаем, MCI-фолбэк остаётся у вызывающего кода.
    Возвращает 'stop' | 'done' | 'fail'."""
    try:
        import alarm_audio
    except Exception as e:
        hlog("alarm_audio import failed: %r" % e)
        return "fail"
    status, reason = alarm_audio.play(
        wav_path, volume=volume, repeats=repeats, hardware_volume=True,
        stop=lambda: os.path.exists(stop_flag), log=hlog)
    if status == "ok":
        return "done"
    if status == "stop":
        return "stop"
    hlog("exclusive failed: %s" % reason)
    return "fail"
_broadcast_tick = [0]


def display_on():
    """Зажечь дисплей и удержать: перевыставляем ПОЛНЫЙ ES-набор
    (CONTINUOUS+SYSTEM+DISPLAY) и джигглер мыши каждый вызов (~2-3 с),
    broadcast SC_MONITORPOWER(-1) реже (~10 с) - от частых повторов экран
    заметно моргает."""
    try:
        kernel32.SetThreadExecutionState(0x80000000 | 0x1 | 0x2)  # ES_CONTINUOUS | SYSTEM | DISPLAY
    except Exception:
        pass
    _broadcast_tick[0] += 1
    if _broadcast_tick[0] % 5 == 0:
        try:
            user32.SendMessageTimeoutW(0xFFFF, 0x0112, 0xF170, -1, 0x0002, 1000, None)  # HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, on
        except Exception:
            pass
    try:
        user32.mouse_event(0x0001, 24, 10, 0, 0)   # MOUSEEVENTF_MOVE
        user32.mouse_event(0x0001, -24, -10, 0, 0)  # и обратно
    except Exception:
        pass

user32.OpenInputDesktop.restype = ctypes.c_void_p
user32.CloseDesktop.argtypes = [ctypes.c_void_p]
user32.GetUserObjectInformationW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]

def input_desktop():
    h = user32.OpenInputDesktop(0, False, 0x0001)  # DESKTOP_READOBJECTS
    if not h:
        return ""
    buf = ctypes.create_unicode_buffer(64)
    user32.GetUserObjectInformationW(h, 2, buf, 128, None)  # UOI_NAME
    user32.CloseDesktop(h)
    return buf.value

def input_idle_seconds():
    """Секунд без ввода в текущей сессии (GetLastInputInfo - per-session tick
    последнего ввода). Незваное пробуждение: ввод старый (пользователь спит);
    сидящий за столом генерирует ввод постоянно."""
    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    lii = LASTINPUTINFO()
    lii.cbSize = ctypes.sizeof(lii)
    if not user32.GetLastInputInfo(ctypes.byref(lii)):
        return -1.0
    return ((kernel32.GetTickCount() - lii.dwTime) & 0xFFFFFFFF) / 1000.0

hlog("player start: pid=%s session=%s console=%s mode=%s repeats=%s volume=%s" % (
    os.getpid(),
    (lambda b: (kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(b)) and b.value) or b.value)(ctypes.c_ulong(0)),
    kernel32.WTSGetActiveConsoleSessionId(),
    "winlogon" if launcher_mode else "core", repeats, volume))

prev = None
h_display = None
try:
    if launcher_mode:
        # один звонок на пачку будильников одной минуты: если другой плеер уже
        # звонит - выходим молча (без fail, чтобы ядро не подстраховывалось)
        try:
            if ring_lock and os.path.exists(ring_lock):
                try:
                    other = int(open(ring_lock).read().strip() or 0)
                except Exception:
                    other = 0
                fresh = time.time() - os.path.getmtime(ring_lock) < 600.0
                if other and fresh:
                    h = kernel32.OpenProcess(0x1000, False, other)
                    if h:
                        kernel32.CloseHandle(h)
                        hlog("another player pid=%s is ringing - exit quietly" % other)
                        sys.exit(0)
            if ring_lock:
                for _attempt in range(3):
                    try:
                        with open(ring_lock, "w", encoding="ascii") as f:
                            f.write(str(os.getpid()))
                        break
                    except Exception:
                        time.sleep(0.3)  # свежесозданный файл держит антивирус
        except SystemExit:
            raise
        except Exception:
            pass
        try:
            if os.path.exists(stop_flag) and os.path.getmtime(stop_flag) > start_time - 2.0:
                # останов попросили, пока плеер ещё поднимался - не звоним
                hlog("fresh stop flag - exit")
                finish("stop")
            if os.path.exists(stop_flag):
                os.remove(stop_flag)  # флаг прошлого звонка
        except SystemExit:
            raise
        except Exception:
            pass
        desk = input_desktop().lower()
        idle = input_idle_seconds()
        hlog("input desktop = %r, input idle %.0f s" % (desk, idle))
        if 0 <= idle < 60.0:
            # пользователь за столом (ввод свежий): звонит ядро, не дублируем
            finish("fail")
        # ввода нет: станция без человека (экран блокировки, «обои» или отошёл).
        # Пользовательский звук платформа глушит на экране входа - звоним
        # WASAPI exclusive: поток напрямую в драйвер, сессиям не подчиняется.
        # Никаких уведомлений/окон поверх экрана входа - только звук (по просьбе пользователя).
        write_done("live")

    try:
        kernel32.SetThreadExecutionState(0x80000000 | 0x1 | 0x2)
    except Exception:
        pass
    # PowerRequestDisplayRequired - то, чем медиа-приложения держат дисплей
    try:
        class _REASON(ctypes.Structure):
            _fields_ = [("Version", ctypes.c_ulong), ("Flags", ctypes.c_ulong), ("Reason", ctypes.c_wchar_p)]
        rc = _REASON(0, 1, "идос: будильник")
        h_display = kernel32.PowerCreateRequest(ctypes.byref(rc))
        if h_display:
            kernel32.PowerSetRequest(h_display, 1)
    except Exception:
        pass
    try:
        import comtypes
        comtypes.CoInitialize()
    except Exception:
        pass

    buf = ctypes.create_unicode_buffer(32)
    display_on()
    exclusive_status = None
    on_winlogon = input_desktop().lower() == "winlogon"
    hlog("render start desktop=%r launcher=%s wav=%s volume=%s repeats=%s" % (
        input_desktop(), launcher_mode, wav, volume, repeats))
    # КОМБИНИРОВАННЫЙ вариант pt1: на экране входа СНАЧАЛА обычный общий режим,
    # не насиловать устройство эксклюзивом; эксклюзив - попытка, если обычный не даёт сигнала.
    if launcher_mode and not on_winlogon:
        hlog("trying WASAPI exclusive render")
        try:
            exclusive_status = play_exclusive(wav, volume, repeats)
            hlog("exclusive render result: %s" % exclusive_status)
        except SystemExit:
            raise
        except Exception as e:
            hlog("exclusive render failed: %r" % (e,))
            exclusive_status = None
        if exclusive_status in ("stop", "done"):
            ring_status = exclusive_status
            sys.exit(0)
        hlog("falling back to shared-mode MCI")
    elif launcher_mode:
        hlog("on winlogon - preferring shared-mode MCI first")
    # после выхода из гибернации аудио-стек прицепляется до полуминуты: первый
    # прогон MCI играет «в никуда» - не начинаем, пока endpoint не начнёт отвечать
    ready = False
    for _attempt in range(30):  # до ~30 с после пробуждения
        if parent_gone():
            finish("ok")
        if launcher_mode and os.path.exists(stop_flag):
            finish("stop")
        try:
            get_master()
            ready = True
            break
        except Exception:
            time.sleep(1.0)
    hlog("audio stack ready=%s after %d probes" % (ready, _attempt + 1))
    opened = False
    for _attempt in range(20):  # и открыт быть тоже может не сразу: до ~60 с
        if parent_gone():
            finish("ok")
        if launcher_mode and os.path.exists(stop_flag):
            finish("stop")
        if winmm.mciSendStringW('open "%s" type waveaudio alias %s' % (wav, alias), None, 0, 0) == 0:
            opened = True
            break
        time.sleep(3.0)
    if not opened:
        hlog("MCI open failed after all retries")
        finish("fail")
    hlog("MCI opened, playing")
    winmm.mciSendStringW("play %s from 0" % alias, None, 0, 0)
    try:
        prev = get_master()
    except Exception:
        prev = None
    if prev is not None:
        try:
            set_master(volume)   # схема: запомнить -> выставить -> играть -> восстановить
        except Exception:
            prev = None  # громкость недоступна: играет как играет
    start = time.time()
    tick = 0
    while time.time() - start < 2.0:   # короткая пауза: разбудить дисплей и проверить стоп
        tick += 1
        if tick % 2 == 0:
            display_on()
        if os.path.exists(stop_flag):
            finish("stop")
        if parent_gone():
            finish("ok")
        time.sleep(0.5)
        time.sleep(0.5)
    # контроль потока: пик-метр первые ~3 с. Нулевой пик при играющем треке =
    # сигнал не доходит до устройства - переоткрываем весь звонок сначала + цельная громкость.
    audible = [False]
    MAX_ZERO_PEAK_RESTARTS = 5
    _restart = 0
    while True:
        peak = 0.0
        for _ in range(6):
            if os.path.exists(stop_flag):
                finish("stop")
            if parent_gone():
                finish("ok")
            try:
                peak = max(peak, meter_peak())
            except Exception:
                pass
            time.sleep(0.5)
        hlog("flow check %d: peak=%.4f audible=%s desktop=%r restarts=%d" % (
            _restart, peak, audible[0], input_desktop(), _restart))
        if peak > 0.005:
            audible[0] = True  # сигнал реально дошёл до устройства
            break
        # КОМБИНИРОВАННЫЙ вариант: peak=0 НЕ считаем «сыграно»; не резать бесконечно;
        # не восстанавливать громкость в 0; дальше - пост-входное повторение
        if _restart >= MAX_ZERO_PEAK_RESTARTS:
            hlog("zero peak after all attempts - NOT counting as played; defer replay after login")
            break
        hlog("zero peak - reopening player from start at full target volume (signal not reaching device)")
        winmm.mciSendStringW("stop %s" % alias, buf, 32, 0)
        winmm.mciSendStringW("close %s" % alias, None, 0, 0)
        for _attempt in range(5):
            if parent_gone():
                finish("ok")
            if launcher_mode and os.path.exists(stop_flag):
                finish("stop")
            if winmm.mciSendStringW('open "%s" type waveaudio alias %s' % (wav, alias), None, 0, 0) == 0:
                break
            time.sleep(2.0)
        winmm.mciSendStringW("play %s from 0" % alias, None, 0, 0)  # всегда СНАЧАЛА, не «с середины»
        try:
            set_master(volume)  # полная целевая громкость, не оставлять 0/тихий
        except Exception:
            hlog("restart: cannot restore volume")
        _restart += 1
        time.sleep(8.0)
    limit = repeats if repeats > 0 else None  # 0 - до отключения
    done = 0
    tick = 0
    while limit is None or done < limit:
        if os.path.exists(stop_flag):
            finish("stop")
        if parent_gone():
            finish("ok")  # 10 минут прошло (плеер с Winlogon) или ядро умерло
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

    def _post_login_replay():
        """Комбинированный вариант: если на экране входа сигнал не был слышен,
        после перехода winlogon->рабочий стол перезапустить звонок СНАЧАЛА
        на полную громкость и перепроверить. peak=0 -> не считаем 'сыграно'."""
        if audible[0]:
            return
        hlog("no audible on lock screen; post-login replay armed")
        was_win = input_desktop().lower() == "winlogon"
        t0 = time.time()
        while time.time() - t0 < 300.0:
            if os.path.exists(stop_flag):
                finish("stop")
            if parent_gone():
                finish("ok")
            desk = input_desktop().lower()
            if was_win and desk != "winlogon":
                hlog("login transition winlogon->%r - replay from start at full volume" % desk)
                time.sleep(1.0)
                winmm.mciSendStringW("stop %s" % alias, buf, 32, 0)
                winmm.mciSendStringW("close %s" % alias, None, 0, 0)
                opened2 = False
                for _ in range(5):
                    if os.path.exists(stop_flag):
                        finish("stop")
                    if winmm.mciSendStringW('open "%s" type waveaudio alias %s' % (wav, alias), None, 0, 0) == 0:
                        opened2 = True
                        break
                    time.sleep(2.0)
                if not opened2:
                    hlog("post-login reopen failed")
                    return
                winmm.mciSendStringW("play %s from 0" % alias, None, 0, 0)
                try:
                    set_master(volume)
                except Exception:
                    hlog("post-login: cannot restore volume")
                peak2 = 0.0
                for _ in range(6):
                    if os.path.exists(stop_flag):
                        finish("stop")
                    try:
                        peak2 = max(peak2, meter_peak())
                    except Exception:
                        pass
                    time.sleep(0.5)
                hlog("post-login recheck peak=%.4f" % peak2)
                if peak2 > 0.005:
                    audible[0] = True
                return
            was_win = was_win or desk == "winlogon"
            time.sleep(0.5)
        hlog("post-login replay: no login transition within timeout")

    _post_login_replay()
    write_done("ok")  # повторы кончились сами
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
            set_master(prev)  # громкость возвращаем при любом исходе
        except Exception:
            pass
    try:
        kernel32.SetThreadExecutionState(0x80000000)
    except Exception:
        pass
    try:
        # снимаем блокировку звонка, только если она наша (иначе затрём соседнюю);
        # удаление с ретраями - свежие файлы подхватывает антивирус
        if ring_lock and os.path.exists(ring_lock):
            mine = False
            for _attempt in range(3):
                try:
                    with open(ring_lock, "r", encoding="ascii") as f:
                        mine = f.read().strip() == str(os.getpid())
                    break
                except Exception:
                    time.sleep(0.3)
            if mine:
                for _attempt in range(3):
                    try:
                        os.remove(ring_lock)
                        break
                    except Exception:
                        time.sleep(0.3)
    except Exception:
        pass
    write_done(ring_status)
    hlog("player exit: %s" % ring_status)

'''


_PLAYER_SRC_EXCL = r'''"""Exclusive lock-screen alarm (HIBERNATE-ONLY). WASAPI exclusive + own one-volume + auto-normalize.
argv = wav, volume, repeats, stop_flag, pid, log_path, done_file, label, ring_lock."""
import ctypes, os, sys, threading, time

wav, volume, repeats = sys.argv[1], int(sys.argv[2]), max(0, int(sys.argv[3]))
stop_flag = sys.argv[4]
parent_pid = int(sys.argv[5]) if len(sys.argv) > 5 and str(sys.argv[5]).strip().isdigit() else 0
log_path = sys.argv[6] if len(sys.argv) > 6 else ""
done_file = sys.argv[7] if len(sys.argv) > 7 else ""
ring_lock = sys.argv[9] if len(sys.argv) > 9 else ""
start_time = time.time()
MAX_RING_SECONDS = 600.0  # звонок не дольше 10 минут, даже если никто не выключил
ring_status = "ok"

def hlog(msg):
    try:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + msg + "\n")
    except Exception:
        pass

def write_done(kind):
    global ring_status
    ring_status = kind
    if done_file:
        try:
            with open(done_file, "w", encoding="ascii") as f:
                f.write(kind)
        except Exception:
            pass

def finish(kind):
    write_done(kind)
    sys.exit(0)

def parent_gone():
    """Плеер живёт не дольше MAX_RING_SECONDS и выходит, когда ядро умерло."""
    if time.time() > start_time + MAX_RING_SECONDS:
        return True
    if parent_pid <= 0:
        return False
    h = ctypes.windll.kernel32.OpenProcess(0x1000, False, parent_pid)
    if not h:
        return True
    ctypes.windll.kernel32.CloseHandle(h)
    return False

def _claim_ring_lock():
    """True - другой плеер уже звонит, этому надо тихо выйти (без fail)."""
    if not ring_lock:
        return False
    try:
        if os.path.exists(ring_lock):
            try:
                other = int((open(ring_lock).read() or "0").strip() or 0)
            except Exception:
                other = 0
            fresh = time.time() - os.path.getmtime(ring_lock) < MAX_RING_SECONDS
            if other and other != os.getpid() and fresh:
                h = ctypes.windll.kernel32.OpenProcess(0x1000, False, other)
                if h:
                    ctypes.windll.kernel32.CloseHandle(h)
                    hlog("another player pid=%s is ringing - exit quietly" % other)
                    return True
        for _ in range(3):
            try:
                with open(ring_lock, "w", encoding="ascii") as f:
                    f.write(str(os.getpid()))
                break
            except Exception:
                time.sleep(0.3)  # свежесозданный файл держит антивирус
    except Exception:
        pass
    return False

def _release_ring_lock():
    if not ring_lock:
        return
    try:
        if os.path.exists(ring_lock):
            try:
                owner = int((open(ring_lock).read() or "0").strip() or 0)
            except Exception:
                owner = os.getpid()
            if owner == os.getpid():
                os.remove(ring_lock)
    except Exception:
        pass

def _kill_stray():
    """Прошлый плеер держит устройство в exclusive (AUDCLNT_E_DEVICE_IN_USE) -
    гасим его до Initialize. Себя и своего родителя не трогаем."""
    try:
        import psutil
    except ImportError:
        return
    needles = ("alarm_sound_exclusive", "alarm_sound.py", "alarm_infinite_probe", "alarm_launcher")
    me = os.getpid()
    launcher = os.getppid()
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            info = proc.info
            pid = info.get("pid")
            name = (info.get("name") or "").lower()
            cmd = " ".join(info.get("cmdline") or []).lower()
            if pid in (me, parent_pid, launcher) or not name.startswith("python"):
                continue
            if any(n in cmd for n in needles):
                hlog("killing stray %s pid=%s" % (name, pid))
                proc.terminate()
                try:
                    proc.wait(timeout=2)
                except Exception:
                    proc.kill()
        except Exception:
            continue

def _run(stop_event):
    """Общий exclusive-рендер (alarm_audio.py) с аппаратной громкостью.
    Сигнал live уходит ядру сразу после старта потока."""
    try:
        import alarm_audio
    except Exception as e:
        hlog("alarm_audio import failed: %r" % e)
        finish("fail")
    status, reason = alarm_audio.play(
        wav, volume=volume, repeats=repeats, hardware_volume=True,
        stop=lambda: stop_event.is_set() or os.path.exists(stop_flag),
        on_started=lambda: write_done("live"), log=hlog)
    if status == "stop":
        return
    if status != "ok":
        hlog("exclusive failed: %s" % reason)
        finish("fail")
def main():
    try:
        import comtypes; comtypes.CoInitialize()
    except Exception:
        pass
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x1 | 0x2)
    except Exception:
        pass
    # PowerRequestDisplayRequired: держим систему и дисплей, пока звонок не кончится
    try:
        class _REASON(ctypes.Structure):
            _fields_ = [("Version", ctypes.c_ulong), ("Flags", ctypes.c_ulong), ("Reason", ctypes.c_wchar_p)]
        rc = _REASON(0, 1, "идос: будильник")
        h_pow = ctypes.windll.kernel32.PowerCreateRequest(ctypes.byref(rc))
        if h_pow:
            ctypes.windll.kernel32.PowerSetRequest(h_pow, 1)
    except Exception:
        pass
    if _claim_ring_lock():
        sys.exit(0)  # другой плеер уже звонит - молча выходим, без fail
    _kill_stray()
    # флаг остановки от прошлого звонка не должен гасить новый
    try:
        if os.path.exists(stop_flag):
            if os.path.getmtime(stop_flag) > start_time - 2.0:
                finish("stop")
            os.remove(stop_flag)
    except SystemExit:
        raise
    except Exception:
        pass
    stop_event = threading.Event()
    t = threading.Thread(target=_run, args=(stop_event,), daemon=True); t.start()
    while not os.path.exists(stop_flag) and t.is_alive():
        time.sleep(0.2)
    stop_event.set(); t.join(timeout=3)
    _release_ring_lock()
    finish("stop" if os.path.exists(stop_flag) else ring_status)

if __name__ == "__main__":
    main()
'''


# Общий exclusive-рендер для обоих плееров (материализуется в data/alarm_audio.py).
_AUDIO_SRC = r'''"""Общий WASAPI-exclusive транспорт плееров будильника (Эйдос).

Одна реализация на два процесса: основной плеер (программное масштабирование
громкости, MCI-фолбэк остаётся снаружи) и hibernation-плеер (аппаратная
громкость через IAudioEndpointVolume + нормализация трека по пику).

Документация, на которую опирается код:
  * exclusive-поток не подчиняется сессионному микшеру, громкость — только
    IAudioEndpointVolume (MS: Exclusive-Mode Streams);
  * EVENTCALLBACK требует hnsBufferDuration == hnsPeriodicity
    (MS: IAudioClient::Initialize);
  * AUDCLNT_E_BUFFER_SIZE_NOT_ALIGNED (0x88890019) лечится GetBufferSize ->
    пересчёт длительности -> повторный Initialize;
  * AUDCLNT_E_DEVICE_IN_USE (0x8889000A) — устройство занято другим клиентом.
"""
import ctypes, os, time
from array import array

REFTIMES_PER_SEC = 10000000
AUDCLNT_SHAREMODE_EXCLUSIVE = 1
AUDCLNT_STREAMFLAGS_EVENTCALLBACK = 0x00040000
AUDCLNT_E_BUFFER_SIZE_NOT_ALIGNED = 0x88890019
AUDCLNT_E_DEVICE_IN_USE = 0x8889000A


def _noop(_msg):
    pass


def normalize(pcm, kind, target_peak=0.90):
    """Нормализация по пику: трек играет одинаково громко независимо от мастеринга."""
    if not pcm:
        return pcm
    if kind == "s16":
        a = array("h"); a.frombytes(pcm)
        if not len(a):
            return pcm
        m = max(max(a), -min(a))
        if m <= 0:
            return pcm
        f = (target_peak * 32767.0) / float(m)
        for i, v in enumerate(a):
            a[i] = max(-32768, min(32767, int(round(v * f))))
        return a.tobytes()
    a = array("f"); a.frombytes(pcm)
    if not len(a):
        return pcm
    m = max(abs(v) for v in a)
    if m <= 0.0:
        return pcm
    f = target_peak / m
    for i, v in enumerate(a):
        a[i] = max(-1.0, min(1.0, v * f))
    return a.tobytes()


def scale(pcm, factor, kind):
    """Программная громкость: exclusive-поток не подчиняется микшеру сессии."""
    if not pcm or factor >= 1.0:
        return pcm
    if kind == "s16":
        a = array("h"); a.frombytes(pcm)
        for i, v in enumerate(a):
            a[i] = max(-32768, min(32767, int(v * factor)))
        return a.tobytes()
    a = array("f"); a.frombytes(pcm)
    for i, v in enumerate(a):
        a[i] = max(-1.0, min(1.0, v * factor))
    return a.tobytes()


def endpoint_volume():
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    from comtypes import CLSCTX_ALL
    sp = AudioUtilities.GetSpeakers()
    raw = getattr(sp, "_dev", None) or sp
    unknown = raw.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return unknown.QueryInterface(IAudioEndpointVolume)


def play(wav_path, volume=100, repeats=1, hardware_volume=True, stop=None,
         on_started=None, log=None):
    """Играет wav в exclusive-режиме.

    hardware_volume=True  — аппаратная громкость + нормализация (hibernate-плеер);
    hardware_volume=False — программное масштабирование (основной плеер).

    Возвращает (status, reason): status ∈ {"ok", "stop", "fail", "in_use"}.
    """
    log = log or _noop
    stop = stop or (lambda: False)
    import comtypes
    from comtypes import GUID, IUnknown, COMMETHOD, HRESULT, CoCreateInstance, CLSCTX_ALL
    from ctypes import POINTER, c_void_p, c_ulong
    from pycaw.pycaw import IAudioClient, IMMDevice, IMMDeviceEnumerator
    from pycaw.api.audioclient import WAVEFORMATEX
    import miniaudio
    comtypes.CoInitialize()

    class IAudioRenderClient(IUnknown):
        _iid_ = GUID("{F294ACFC-3146-4483-A7BF-ADDCA7C260E2}")
        _methods_ = [
            COMMETHOD([], HRESULT, "GetBuffer",
                      (["in"], c_ulong, "frames"), (["out"], POINTER(c_void_p), "data")),
            COMMETHOD([], HRESULT, "ReleaseBuffer",
                      (["in"], c_ulong, "frames"), (["in"], c_ulong, "flags")),
        ]

    k32 = ctypes.windll.kernel32
    ep = prev = prev_muted = None
    if hardware_volume:
        try:
            ep = endpoint_volume()
            prev = ep.GetMasterVolumeLevelScalar()
            prev_muted = bool(ep.GetMute())
            ep.SetMasterVolumeLevelScalar(max(0, min(100, volume)) / 100.0, None)
            try:
                ep.SetMute(False, None)
            except Exception:
                pass
            log("volume remember old=%.3f -> set %.2f" % (prev, volume / 100.0))
        except Exception as e:
            log("volume control failed %r" % e)
            ep = None

    client = None
    ev = None
    mmcss = None
    try:
        enum = CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"),
                                interface=IMMDeviceEnumerator, clsctx=CLSCTX_ALL)
        device = enum.GetDefaultAudioEndpoint(0, 0).QueryInterface(IMMDevice)
        client = device.Activate(IAudioClient._iid_, CLSCTX_ALL, None).QueryInterface(IAudioClient)
        mix = client.GetMixFormat().contents
        fmt = WAVEFORMATEX()
        fmt.wFormatTag = 1
        fmt.nChannels = mix.nChannels
        fmt.nSamplesPerSec = mix.nSamplesPerSec
        fmt.wBitsPerSample = 16
        fmt.nBlockAlign = mix.nChannels * 2
        fmt.nAvgBytesPerSec = mix.nSamplesPerSec * mix.nChannels * 2
        fmt.cbSize = 0
        kind = "s16"
        try:
            client.IsFormatSupported(AUDCLNT_SHAREMODE_EXCLUSIVE, fmt)
        except comtypes.COMError as e:
            log("16-bit rejected 0x%08x; try mix-as-is" % (e.hresult & 0xFFFFFFFF))
            fmt = mix
            if mix.wBitsPerSample == 16:
                kind = "s16"
            elif mix.wBitsPerSample == 32:
                kind = "float"
            else:
                log("unsupported mix format %d-bit" % mix.wBitsPerSample)
                return "fail", "format"

        rate, ch = fmt.nSamplesPerSec, fmt.nChannels
        block = ch * (2 if kind == "s16" else 4)
        sfmt = miniaudio.SampleFormat.FLOAT32 if kind == "float" else miniaudio.SampleFormat.SIGNED16
        dec = miniaudio.decode_file(wav_path, output_format=sfmt, nchannels=ch, sample_rate=rate)
        pcm = bytes(dec.samples)
        if hardware_volume:
            pcm = normalize(pcm, kind, 0.90)
        else:
            pcm = scale(pcm, max(0.0, min(1.0, volume / 100.0)) * 0.2, kind)
        total_frames = len(pcm) // block
        if total_frames <= 0:
            return "fail", "empty"

        def_period, min_period = client.GetDevicePeriod()
        ev = k32.CreateEventW(None, False, False, None)
        # Питон+COM не успевают за 10-мс событиями: берём буфер в 20 периодов
        # (~200 мс), как в проверенном основном плеере, и только потом мельче.
        aligned = False
        for buf_dur in (def_period * 20, def_period * 10, def_period, min_period):
            try:
                client.Initialize(AUDCLNT_SHAREMODE_EXCLUSIVE, AUDCLNT_STREAMFLAGS_EVENTCALLBACK,
                                  buf_dur, buf_dur, fmt, None)
                aligned = True
                break
            except comtypes.COMError as e:
                code = e.hresult & 0xFFFFFFFF
                if code == AUDCLNT_E_DEVICE_IN_USE:
                    log("AUDCLNT_E_DEVICE_IN_USE (0x%08x)" % code)
                    return "in_use", "device in use"
                if code != AUDCLNT_E_BUFFER_SIZE_NOT_ALIGNED:
                    log("Initialize failed 0x%08x (period %d)" % (code, buf_dur))
                    continue
                try:
                    n_frames = client.GetBufferSize()
                    buf_dur = int(round(REFTIMES_PER_SEC / float(rate) * n_frames))
                    client.Initialize(AUDCLNT_SHAREMODE_EXCLUSIVE, AUDCLNT_STREAMFLAGS_EVENTCALLBACK,
                                      buf_dur, buf_dur, fmt, None)
                    aligned = True
                    log("aligned buffer=%d frames" % n_frames)
                    break
                except comtypes.COMError as e2:
                    log("aligned Initialize failed 0x%08x" % (e2.hresult & 0xFFFFFFFF))
        if not aligned:
            return "fail", "initialize"

        client.SetEventHandle(ev)
        frames = client.GetBufferSize()
        render = client.GetService(IAudioRenderClient._iid_).QueryInterface(IAudioRenderClient)
        log("buffer=%d frames total=%d" % (frames, total_frames))

        def render_chunk(n, start):
            if n <= 0:
                return start, 0
            first = min(n, total_frames - start)
            try:
                ptr = render.GetBuffer(n)
                ctypes.memmove(ptr, pcm[start * block:(start + first) * block], first * block)
                if first < n:
                    ctypes.memmove(ctypes.c_void_p(ptr + first * block),
                                   pcm[0:(n - first) * block], (n - first) * block)
                render.ReleaseBuffer(n, 0)
            except comtypes.COMError as e:
                log("render error 0x%08x" % (e.hresult & 0xFFFFFFFF))
                return start, 0
            new = (start + n) % total_frames
            wrapped = 1 if (start + n) >= total_frames else 0
            return new, wrapped

        pos = 0
        done = 0
        pos, w = render_chunk(min(frames, total_frames), pos)
        done += w
        client.Start()
        try:
            mmcss = ctypes.windll.avrt.AvSetMmThreadCharacteristicsW(
                "Pro Audio", ctypes.byref(ctypes.c_ulong(0)))
        except Exception:
            mmcss = None
        if on_started:
            try:
                on_started()
            except Exception:
                pass
        timeouts = 0
        while not stop():
            if repeats > 0 and done >= repeats:
                break
            rc = k32.WaitForSingleObject(ev, 200)
            if rc != 0:  # WAIT_OBJECT_0 == 0
                timeouts += 1
                if timeouts >= 50:  # ~10 с без буферных событий
                    return "fail", "no events"
                continue
            timeouts = 0
            pos, w = render_chunk(frames, pos)
            done += w
        try:
            client.Stop()
        except Exception:
            pass
        try:
            client.Reset()
        except Exception:
            pass
        return ("stop" if stop() else "ok"), ""
    except Exception as e:
        log("render failed %r" % e)
        return "fail", repr(e)
    finally:
        try:
            if mmcss:
                ctypes.windll.avrt.AvRevertMmThreadCharacteristics(mmcss)
        except Exception:
            pass
        try:
            if ev:
                k32.CloseHandle(ev)
        except Exception:
            pass
        if ep is not None and prev is not None:
            try:
                ep.SetMasterVolumeLevelScalar(prev, None)
                ep.SetMute(prev_muted, None)
                log("volume restored old=%.3f" % prev)
            except Exception:
                pass
'''

_LAUNCHER_SRC = r'''
"""Эйдос: лаунчер будильника. SYSTEM-задача планировщика (сессия 0) стартует
этот скрипт; он поднимает плеер в консольной сессии на защищённом рабочем
столе Winlogon - так на экране входа работают LogonUI и Экранный диктор:
там принимается ввод, видны окна и слышен звук консольной сессии.
argv = id будильника."""
import ctypes, json, os, sys, time
from ctypes import wintypes as w

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
adv = ctypes.WinDLL("advapi32", use_last_error=True)
H = w.HANDLE

class SI(ctypes.Structure):
    _fields_ = [("cb", w.DWORD), ("lpReserved", w.LPWSTR), ("lpDesktop", w.LPWSTR), ("lpTitle", w.LPWSTR),
                ("dwX", w.DWORD), ("dwY", w.DWORD), ("dwXSize", w.DWORD), ("dwYSize", w.DWORD),
                ("dwXCountChars", w.DWORD), ("dwYCountChars", w.DWORD), ("dwFillAttribute", w.DWORD),
                ("dwFlags", w.DWORD), ("wShowWindow", w.WORD), ("cbReserved2", w.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", H), ("hStdOutput", H), ("hStdError", H)]

class PI(ctypes.Structure):
    _fields_ = [("hProcess", H), ("hThread", H), ("dwProcessId", w.DWORD), ("dwThreadId", w.DWORD)]

k32.GetCurrentProcess.restype = H
k32.WaitForSingleObject.argtypes = [H, w.DWORD]
adv.OpenProcessToken.argtypes = [H, w.DWORD, ctypes.POINTER(H)]
adv.DuplicateTokenEx.argtypes = [H, w.DWORD, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.POINTER(H)]
adv.SetTokenInformation.argtypes = [H, ctypes.c_int, ctypes.c_void_p, w.DWORD]
adv.CreateProcessAsUserW.argtypes = [H, w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, w.BOOL,
                                     w.DWORD, ctypes.c_void_p, w.LPCWSTR, ctypes.POINTER(SI), ctypes.POINTER(PI)]
def main():
    here = os.path.dirname(os.path.abspath(__file__))
    try:
        with open(os.path.join(here, "alarm_lock.json"), encoding="utf-8") as f:
            m = json.load(f)
    except Exception:
        return  # манифеста нет - звать нечего (задача отключённого или удалённого будильника)
    aid = sys.argv[1] if len(sys.argv) > 1 else ""
    cfg = (m.get("alarms") or {}).get(aid)

    def log(msg):
        try:
            with open(m.get("log") or os.path.join(here, "alarm_sound.log"), "a", encoding="utf-8") as f:
                f.write(time.strftime("%H:%M:%S ") + "launcher: " + msg + "\n")
        except Exception:
            pass

    if not aid or not isinstance(cfg, dict):
        return log("no manifest entry for id=%r - nothing to ring" % aid)
    sid = k32.WTSGetActiveConsoleSessionId()
    if sid == 0xFFFFFFFF:
        return log("no active console session")
    tok, dup = H(), H()
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0xF01FF, ctypes.byref(tok)):  # TOKEN_ALL_ACCESS
        return log("OpenProcessToken failed: %d" % ctypes.get_last_error())
    if not adv.DuplicateTokenEx(tok, 0x02000000, None, 2, 1, ctypes.byref(dup)):  # primary token SYSTEM
        return log("DuplicateTokenEx failed: %d" % ctypes.get_last_error())
    if not adv.SetTokenInformation(dup, 12, ctypes.byref(w.DWORD(sid)), 4):  # TokenSessionId = консоль
        return log("SetTokenInformation failed: %d" % ctypes.get_last_error())
    done = (m.get("done_prefix") or os.path.join(here, "alarm_done_")) + aid + ".flag"
    hib_flag = m.get("hibernate_flag")
    hibernate = bool(m.get("hibernate")) or (bool(hib_flag) and os.path.exists(hib_flag))
    pl = m.get("player") or ""
    if hibernate:
        pl = m.get("player_exclusive") or pl  # ONLY hibernate/lock-screen uses exclusive code
    cmd = '"{p}" "{pl}" "{wav}" {vol} {rep} "{flag}" 0 "{log}" "{done}" "{lbl}" "{lock}"'.format(
        p=m.get("python") or sys.executable, pl=pl, wav=cfg.get("wav") or "",
        vol=int(cfg.get("volume", 70)), rep=int(cfg.get("repeats", 1)), flag=m.get("flag") or "",
        log=m.get("log") or "", done=done, lbl=cfg.get("label") or "",
        lock=m.get("ring_lock") or "")
    buf = ctypes.create_unicode_buffer(cmd)
    si = SI()
    si.cb = ctypes.sizeof(si)
    si.lpDesktop = "winsta0\\winlogon"
    pi = PI()
    if not adv.CreateProcessAsUserW(dup, None, buf, None, None, False, 0x08000000, None, None,
                                    ctypes.byref(si), ctypes.byref(pi)):
        log("CreateProcessAsUser failed: %d" % ctypes.get_last_error())
        try:
            with open(done, "w", encoding="ascii") as f:
                f.write("fail")  # ядро: звоните сами
        except Exception:
            pass
        return
    log("player spawned pid=%d" % pi.dwProcessId)
    k32.WaitForSingleObject(pi.hProcess, 0xFFFFFFFF)  # задача живёт, пока звонит плеер (лимит 15 мин)

main()
'''



class Alarm(Feature):
    name = "alarm"

    def __init__(self, app: Any) -> None:
        super().__init__(app)
        self.alarms: list[dict[str, Any]] = []
        self._meta: dict[str, Any] = {}
        self._stop_sound = threading.Event()
        self._sound_thread: threading.Thread | None = None
        self._firing: dict[str, Any] | None = None   # звонящий будильник (карточка островка)
        self._sys_live = False                        # SYSTEM-плеер сообщил, что звонит
        self._sys_ring_id: str | None = None          # id звонка, о котором сообщил SYSTEM-плеер
        self._sys_tasks: dict[str, bool] = {}         # id -> задача зарегистрирована как SYSTEM
        self._fallback: threading.Timer | None = None
        self._reg_pending: dict[str, dict[str, Any]] = {}
        self._reg_timer: threading.Timer | None = None
        self._reg_lock = threading.Lock()
        self._elev_lock = threading.Lock()
        # единый замок вокруг переходов состояния звонка (звонящий, «уже звонит»,
        # страховочный таймер, поток звука, сигналы SYSTEM-плеера); реентерабельный
        self._ring = threading.RLock()
        self._load()

    # ------------------------------------------------------------ хранение

    def _path(self) -> Any:
        return config.DATA / "alarms.json"

    def _load(self) -> None:
        try:
            raw = json.loads(self._path().read_text(encoding="utf-8"))
            self.alarms = raw.get("alarms", [])
            meta = raw.get("meta")
            self._meta = dict(meta) if isinstance(meta, dict) else {}
        except Exception:  # noqa: BLE001 — файла нет или он битый: начинаем с пустого списка
            self.alarms = []

    def _save(self) -> None:
        self._path().write_text(json.dumps({"alarms": self.alarms, "meta": self._meta},
                                           ensure_ascii=False, indent=1), encoding="utf-8")
        bus.emit("alarm.changed", self.public())

    def _save_meta(self) -> None:
        try:
            self._path().write_text(json.dumps({"alarms": self.alarms, "meta": self._meta},
                                               ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception:  # noqa: BLE001
            log.debug("alarm meta save failed", exc_info=True)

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
        """Заглушка-действие пользовательской задачи: wscript — GUI-процесс, планировщик
        открывает его без консоли."""
        path = self._stub_path()
        if not path.exists():
            path.write_text("WScript.Quit 0\r\n", encoding="ascii")
        return str(path)

    def _trigger_ps(self, alarm: dict[str, Any]) -> str | None:
        """Триггер задачи: для weekly — по дням недели; для once/date — от реального next
        (триггер «сегодня HH:MM», поставленный вечером, уходит в прошлое, задача
        становится просроченной и машину больше не будит никогда)."""
        parts = str(alarm["time"]).split(":")
        hh, mm = (parts[0], parts[1]) if len(parts) >= 2 else ("07", "00")
        kind = alarm.get("kind", "once")
        if kind == "weekly":
            # дни вне 0..6 отбрасываем, иначе DAYS_EN[d] -> IndexError и валит всю _sync_tasks
            sel = [int(d) for d in (alarm.get("days") or [0]) if isinstance(d, (int, str)) and str(d).lstrip("-").isdigit()]
            sel = [d for d in sel if 0 <= d <= 6] or [0]
            days = ",".join(DAYS_EN[d] for d in sel)
            return f"New-ScheduledTaskTrigger -Weekly -DaysOfWeek {days} -At '{hh}:{mm}:00'"
        nxt = None
        try:
            nxt = datetime.fromisoformat(str(alarm.get("next") or ""))
        except ValueError:
            nxt = None
        if not nxt or nxt <= _now():
            nxt = _next_fire(alarm, _now())
        if not nxt:
            return None
        return f"New-ScheduledTaskTrigger -Once -At '{nxt:%Y-%m-%dT%H:%M:%S}'"

    def _system_reg_ps(self, aid: str, trigger: str) -> str:
        """PS-выражение регистрации SYSTEM-задачи: действие — лаунчер, плеер поднимается
        на защищённом рабочем столе экрана входа. После регистрации выдаём задаче SD с
        чтением для всех: задача, созданная повышенным процессом, по умолчанию невидима
        из неповышенного ядра (Get-ScheduledTask молча не находит её)."""
        launcher = self._ensure_launcher()
        sddl = "D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;GRGX;;;WD)"
        return (f"$a=New-ScheduledTaskAction -Execute '{sys.executable}' -Argument '\"{launcher}\" {aid}'; "
                f"$t={trigger}; "
                f"$p=New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest; "
                f"$s=New-ScheduledTaskSettingsSet -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
                f"-StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 15); "
                f"Register-ScheduledTask -TaskName '{self._task_name(aid)}' -Action $a -Trigger $t "
                f"-Principal $p -Settings $s -Force | Out-Null; "
                f"try {{ $svc = New-Object -ComObject Schedule.Service; $svc.Connect($env:COMPUTERNAME); "
                f"$tk = $svc.GetFolder('\\').GetTask('{self._task_name(aid)}'); "
                f"$tk.SetSecurityDescriptor('{sddl}', 0) | Out-Null }} catch {{ }}")

    def _register_elevated(self, statements: list[str]) -> tuple[bool, str, list[str]]:
        """Регистрация SYSTEM-задач требует прав администратора: без них — один UAC-запрос
        на весь пакет (ps1-файл через Start-Process -Verb RunAs), результат — маркер.
        Вызовы сериализуются замком, имена файлов уникальны на вызов: параллельные
        регистрации (старт ядра + правка будильника) иначе перетирали бы ps1 и маркер
        друг друга, и чужое «ok» читалось как успех своей регистрации."""
        with self._elev_lock:
            tag = f"{os.getpid()}{int(time.time() * 1000) % 100000000}"
            marker = config.DATA / f"alarm_reg_{tag}.result"
            script = config.DATA / f"alarm_reg_{tag}.ps1"
            try:
                lines = ["$ErrorActionPreference = 'Stop'"]
                for i, st in enumerate(statements):
                    lines.append("try { " + st + "; Add-Content -Path '" + str(marker) + "' -Value 'ok " + str(i)
                                 + "' -Encoding UTF8 } catch { Add-Content -Path '" + str(marker)
                                 + "' -Value ('err " + str(i) + " ' + $_.Exception.Message) -Encoding UTF8 }")
                script.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
            except Exception as e:  # noqa: BLE001
                return False, str(e), []
            start = (f"Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden "
                     f"-ArgumentList '-NoProfile','-ExecutionPolicy','Bypass','-File','\"{script}\"'")
            try:
                code, _, _ = powershell(start, 120)
            except Exception:  # noqa: BLE001
                code = 1
            results: list[str] = []
            try:
                results = marker.read_text(encoding="utf-8-sig", errors="ignore").strip().splitlines()
            except Exception:  # noqa: BLE001
                results = []
            for p in (marker, script):
                try:
                    if p.exists():
                        p.unlink()
                except Exception:  # noqa: BLE001
                    pass
            if code != 0 and not results:
                return False, "UAC-запрос отклонён или не отвечен", results
            bad = [r for r in results if r.startswith("err")]
            if bad:
                return False, "; ".join(bad)[:200], results
            if any(r.startswith("ok") for r in results):
                return True, "", results
            return False, "повышенный процесс не дал результата", results

    def _task_info(self, aid: str) -> str:
        """Диагностика задачи: она обязана существовать, уметь будить (WakeToRun)
        и иметь будущий NextRunTime — иначе машина не проснётся."""
        check = (f"$t=Get-ScheduledTask -TaskName '{self._task_name(aid)}' -ErrorAction SilentlyContinue; "
                 f"if($t){{ $i=Get-ScheduledTaskInfo -TaskName '{self._task_name(aid)}'; "
                 f"Write-Output ('waketrun=' + $t.Settings.WakeToRun + ' principal=' + $t.Principal.UserId "
                 f"+ ' nextrun=' + $i.NextRunTime) }} else {{ Write-Output 'MISSING' }}")
        try:
            _, out, _ = powershell(check, 20)
            return out.strip()
        except Exception:  # noqa: BLE001
            return ""

    def _query_task(self, aid: str) -> str:
        """Владелец задачи: 'system' | 'user' | '' (задачи нет). UserId локализован
        («СИСТЕМА» на русской Windows) — сначала пробуем перевести в SID через
        NTAccount.Translate, при неудаче сравниваем известные написания."""
        ps = (f"$t=Get-ScheduledTask -TaskName '{self._task_name(aid)}' -ErrorAction SilentlyContinue; "
              "if($t){ $id=$t.Principal.UserId; "
              "try { $id=(New-Object System.Security.Principal.NTAccount($t.Principal.UserId))"
              ".Translate([System.Security.Principal.SecurityIdentifier]).Value } catch { }; "
              "Write-Output ('principal=' + $id) } else { Write-Output 'MISSING' }")
        try:
            _, out, _ = powershell(ps, 20)
        except Exception:  # noqa: BLE001
            return ""
        out = out.strip()
        if "MISSING" in out or not out:
            return ""
        uid = out.split("=", 1)[-1].strip().upper()
        return "system" if uid in ("S-1-5-18", "SYSTEM", "СИСТЕМА",
                                   "NT AUTHORITY\\SYSTEM", "NT AUTHORITY\\СИСТЕМА") else "user"

    def _system_task_ids(self) -> list[str]:
        """Все SYSTEM-задачи будильников (для уборки задач отключённых будильников)."""
        ps = ("Get-ScheduledTask -TaskName 'IDOS-Alarm-*' -ErrorAction SilentlyContinue | "
              "ForEach-Object { Write-Output ($_.TaskName + '|' + $_.Principal.UserId) }")
        try:
            _, out, _ = powershell(ps, 20)
        except Exception:  # noqa: BLE001
            return []
        ids = []
        for line in out.strip().splitlines():
            name, _, uid = line.strip().partition("|")
            if not name.startswith("IDOS-Alarm-"):
                continue
            if uid.strip().upper() in ("S-1-5-18", "SYSTEM", "NT AUTHORITY\\SYSTEM"):
                ids.append(name[len("IDOS-Alarm-"):])
        return ids

    def _register_system_task(self, alarm: dict[str, Any]) -> dict[str, Any]:
        """SYSTEM-задача: лаунчер поднимает плеер на Winlogon — там принимается ввод,
        зажигается экран и слышен звук, пока пользователь на экране входа."""
        aid = str(alarm["id"])
        trigger = self._trigger_ps(alarm)
        if not trigger:
            return {"ok": False, "error": "нет будущего времени срабатывания"}
        self._write_lock_cfg()
        ps = self._system_reg_ps(aid, trigger)
        if _is_admin():
            code, _, err = powershell(ps, 30)
            if code != 0:
                return {"ok": False, "error": err.strip()[:200]}
        else:
            ok, err, _res = self._register_elevated([ps])
            if not ok:
                # UAC могли одобрить с опозданием: задача могла появиться уже после тайм-аута
                if self._query_task(aid) == "system":
                    log.info("alarm: SYSTEM-задача %s появилась от отложенного UAC", aid)
                else:
                    return {"ok": False, "error": err}
        info = self._task_info(aid)
        log.info("alarm SYSTEM task %s: %s", aid, info or "нет диагностики")
        return {"ok": True, "error": "", "system": True}

    def _register_user_task(self, alarm: dict[str, Any]) -> dict[str, Any]:
        """Пользовательская задача (прежняя схема): будит машину, звонит ядро после входа."""
        trigger = self._trigger_ps(alarm)
        if not trigger:
            return {"ok": False, "error": "нет будущего времени срабатывания"}
        stub = self._ensure_stub()
        ps = (f"$a=New-ScheduledTaskAction -Execute 'wscript.exe' -Argument '//B \"{stub}\"'; "
              f"$t={trigger}; "
              f"$s=New-ScheduledTaskSettingsSet -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
              f"-StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 2); "
              f"Register-ScheduledTask -TaskName '{self._task_name(alarm['id'])}' -Action $a -Trigger $t "
              f"-Settings $s -Force | Out-Null")
        code, _, err = powershell(ps, 30)
        if code != 0:
            return {"ok": False, "error": err.strip()[:200]}
        info = self._task_info(str(alarm["id"]))
        log.info("alarm wake task %s: %s", alarm["id"], info or "нет диагностики")
        return {"ok": True, "error": ""}

    def _register_task(self, alarm: dict[str, Any]) -> dict[str, Any]:
        """Задача пробуждения: сначала как SYSTEM (плеер на экране входа), при отказе —
        пользовательская задача (машина просыпается, звонит ядро после входа)."""
        aid = str(alarm["id"])
        res = self._register_system_task(alarm)
        if res.get("ok"):
            self._sys_tasks[aid] = True
            if self._meta.pop("sys_declined", None):
                self._save_meta()
            return {"ok": True, "error": ""}
        err = str(res.get("error") or "")
        log.warning("alarm: SYSTEM-задача для %s не создана (%s) - регистрирую пользовательскую", aid, err)
        self._sys_tasks[aid] = False
        if "отклонён" in err:
            # UAC отклонили: не спрашиваем при каждом старте ядра, но alarm.set будет пытаться снова
            self._meta["sys_declined"] = True
            self._save_meta()
        return self._register_user_task(alarm)

    def _unregister_task(self, alarm_id: str, prompt: bool = True) -> None:
        """Снятие задачи. SYSTEM-задача снимается только с повышением: один UAC-запрос;
        при отказе задача остаётся, но лаунчер не найдёт будильник в манифесте и не
        станет звонить (машину это разбудит один раз зря по старому времени)."""
        aid = str(alarm_id)
        if prompt and not _is_admin() and self._query_task(aid) == "system":
            ok, err, _res = self._register_elevated(
                [f"Unregister-ScheduledTask -TaskName '{self._task_name(aid)}' -Confirm:$false -ErrorAction Stop"])
            if ok:
                return
            log.warning("alarm: не снята SYSTEM-задача %s (%s)", aid, err)
            return
        ps = (f"Unregister-ScheduledTask -TaskName '{self._task_name(aid)}' "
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

    def _sync_tasks(self) -> None:
        """Старт ядра: манифест лаунчера, статус задач (SYSTEM/пользовательская),
        миграция старых пользовательских задач и уборка задач отключённых будильников —
        одним UAC-запросом на весь пакет."""
        self._write_lock_cfg()
        need: list[dict[str, Any]] = []
        stale: list[str] = []
        for a in self.alarms:
            if not a.get("enabled"):
                continue
            aid = str(a["id"])
            kind = self._query_task(aid)
            self._sys_tasks[aid] = kind == "system"
            if kind != "system":
                need.append(a)  # задачи нет вовсе или старая пользовательская
        for aid in self._system_task_ids():
            # убираем задачи удалённых будильников и отключённых weekly/date: их триггеры
            # продолжают будить машину зря. Отключённый once не трогаем — его разовый
            # триггер либо уже потрачен (безвреден), либо снимется при toggle-off
            a = next((a for a in self.alarms if str(a["id"]) == aid), None)
            if not a or (not a.get("enabled") and a.get("kind") in ("weekly", "date")):
                stale.append(aid)
        if _is_admin():
            for aid in stale:
                self._unregister_task(aid)
            for a in need:
                res = self._register_system_task(a)
                self._sys_tasks[str(a["id"])] = bool(res.get("ok"))
                if not res.get("ok"):
                    self._register_user_task(a)
            return
        if self._meta.get("sys_declined"):
            # повышение уже отклоняли: недостающие задачи — пользовательские (прежняя схема)
            for a in need:
                if self._query_task(str(a["id"])) == "":
                    try:
                        self._register_user_task(a)
                    except Exception:  # noqa: BLE001
                        log.debug("register user task failed", exc_info=True)
            return
        statements = [f"Unregister-ScheduledTask -TaskName '{self._task_name(a)}' -Confirm:$false -ErrorAction Stop"
                      for a in stale]
        statements += [self._system_reg_ps(str(a["id"]), trig) for a, trig in
                       ((a, self._trigger_ps(a)) for a in need) if trig]
        if not statements:
            return
        ok, err, results = self._register_elevated(statements)
        if ok:
            for a in need:
                self._sys_tasks[str(a["id"])] = True
            self._meta.pop("sys_declined", None)
            self._save_meta()
            log.info("alarm: задачи SYSTEM готовы - будильник звонит на экране входа")
            return
        if results:
            # часть пакета прошла: пройденные помечаем, недостающие добираем пользовательскими
            n_stale = len(stale)
            for idx, r in enumerate(results):
                if r.startswith("ok") and idx >= n_stale and idx - n_stale < len(need):
                    self._sys_tasks[str(need[idx - n_stale]["id"])] = True
            log.warning("alarm: миграция прошла частично (%s)", err)
        else:
            log.warning("alarm: повышение отклонено (%s) - работает прежняя схема (звон после входа)", err)
            self._meta["sys_declined"] = True
            self._save_meta()
        for a in need:
            if self._query_task(str(a["id"])) == "":
                try:
                    self._register_user_task(a)
                except Exception:  # noqa: BLE001
                    log.debug("register user task failed", exc_info=True)

    # ------------------------------------------------------------ файлы-сигналы и манифест

    def _ensure_player(self) -> str:
        path = config.DATA / "alarm_sound.py"
        try:
            if not path.exists() or path.read_text(encoding="utf-8") != _PLAYER_SRC:
                path.write_text(_PLAYER_SRC, encoding="utf-8")
        except Exception:  # noqa: BLE001
            log.debug("player materialize failed", exc_info=True)
        return str(path)

    def _ensure_player_exclusive(self) -> str:
        path = config.DATA / "alarm_sound_exclusive.py"
        try:
            if not path.exists() or path.read_text(encoding="utf-8") != _PLAYER_SRC_EXCL:
                path.write_text(_PLAYER_SRC_EXCL, encoding="utf-8")
        except Exception:  # noqa: BLE001
            log.debug("exclusive player materialize failed", exc_info=True)
        return str(path)

    def _ensure_audio(self) -> str:
        """Общий exclusive-рендер: оба плеера импортируют его из своей папки."""
        path = config.DATA / "alarm_audio.py"
        try:
            if not path.exists() or path.read_text(encoding="utf-8") != _AUDIO_SRC:
                path.write_text(_AUDIO_SRC, encoding="utf-8")
        except Exception:  # noqa: BLE001
            log.debug("audio renderer materialize failed", exc_info=True)
        return str(path)

    def _ensure_launcher(self) -> str:
        path = config.DATA / "alarm_launcher.py"
        try:
            if not path.exists() or path.read_text(encoding="utf-8") != _LAUNCHER_SRC:
                path.write_text(_LAUNCHER_SRC, encoding="utf-8")
        except Exception:  # noqa: BLE001
            log.debug("launcher materialize failed", exc_info=True)
        return str(path)

    def _stop_flag_path(self) -> Any:
        return config.DATA / "alarm_stop.flag"

    def _write_lock_cfg(self) -> None:
        """Манифест лаунчера (data/alarm_lock.json): какой плеер поднимать, какая
        мелодия/громкость/повторы/подпись. Настройки будильника общие для всех звонков;
        перезаписывается при регистрации, при смене настроек и на старте ядра."""
        cfg = self._cfg()
        wav = self._convert_to_wav(self._melody_path(str(cfg.get("melody") or "Kalimbells.mp3"))) \
            or os.path.join(MEDIA_DIR, "Alarm01.wav")
        volume = max(0, min(100, _to_int(cfg.get("volume", 70), 70)))
        repeats = max(0, _to_int(cfg.get("repeats", 1), 1))
        alarms: dict[str, dict[str, Any]] = {}
        for a in self.alarms:
            if not a.get("enabled"):
                continue
            lbl = str(a.get("label") or "").replace('"', " ").replace("\r", " ").replace("\n", " ").strip()
            alarms[str(a["id"])] = {"wav": wav, "volume": volume, "repeats": repeats, "label": lbl}
        data = {"python": sys.executable, "player": self._ensure_player(),
                "player_exclusive": self._ensure_player_exclusive(),
                "audio": self._ensure_audio(),
                "hibernate_flag": str(config.DATA / "alarm_hibernate.flag"), "hibernate": False,
                "flag": str(self._stop_flag_path()), "done_prefix": str(config.DATA / "alarm_done_"),
                "ring_lock": str(config.DATA / "alarm_ring.lock"),
                "log": str(config.LOGS / "alarm_sound.log"), "alarms": alarms}
        path = config.DATA / "alarm_lock.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)

    # ------------------------------------------------------------ громкость и звук

    def _cfg(self) -> dict[str, Any]:
        # self.settings — объект Settings (не dict): dotted get возвращает группу с учётом пользовательских значений
        get = getattr(self.settings, "get", None)
        raw = get("alarm") if callable(get) else {}
        cfg = dict(raw) if isinstance(raw, dict) else {}
        cfg.setdefault("melody", "Kalimbells.mp3")
        cfg.setdefault("volume", 70)
        cfg.setdefault("repeats", 1)
        return cfg

    def _melody_path(self, name: str) -> str:
        """Мелодия: абсолютный путь, C:\\Windows\\Media или data/sounds (пользовательские).

        Путь отдаётся только для существующего файла; кавычки/переводы строк вырезаются —
        результат попадает в командную строку SYSTEM-плеера (см. _write_lock_cfg)."""
        name = str(name or "").strip()
        for bad in ('"', "\r", "\n", "\x00"):
            name = name.replace(bad, "")
        if not name:
            return os.path.join(MEDIA_DIR, "Alarm01.wav")
        if os.path.isabs(name):
            if os.path.isfile(name):
                return name
        else:
            for cand in (os.path.join(MEDIA_DIR, name), str(config.DATA / "sounds" / name)):
                if os.path.isfile(cand):
                    return cand
        return os.path.join(MEDIA_DIR, "Alarm01.wav")

    def _convert_to_wav(self, src: str) -> str | None:
        """MCI играет только WAV: MP3 и прочее декодируем в data/sounds/cache (miniaudio)."""
        if os.path.splitext(src)[1].lower() == ".wav" and os.path.isfile(src):
            return src
        cache = config.DATA / "sounds" / "cache"
        # кэш-ключ по полному пути источника + mtime, а не только basename:
        # одноимённые файлы в разных каталогах не затирают друг друга, и
        # замена исходника инвалидирует кэш
        import hashlib
        try:
            tag = hashlib.sha1(os.path.normcase(os.path.abspath(src)).encode("utf-8", "ignore")).hexdigest()[:16]
            mtime = int(os.path.getmtime(src))
        except OSError:
            tag, mtime = hashlib.sha1(src.encode("utf-8", "ignore")).hexdigest()[:16], 0
        stem = os.path.splitext(os.path.basename(src))[0]
        dst = cache / f"{stem}.{tag}.{mtime}.wav"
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

    def _get_master(self) -> int:
        """Текущая громкость endpoint: заодно проверка, что аудио-стек вообще отвечает."""
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
        from comtypes import CLSCTX_ALL
        speaker = AudioUtilities.GetSpeakers()
        raw = getattr(speaker, "_dev", None) or speaker
        unknown = raw.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        return round(unknown.QueryInterface(IAudioEndpointVolume).GetMasterVolumeLevelScalar() * 100)

    def _set_master(self, value: int) -> None:
        """Громкость endpoint (общий микшер Windows) — тот самый ползунок «Динамики»."""
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
        from comtypes import CLSCTX_ALL
        speaker = AudioUtilities.GetSpeakers()
        if speaker is None:
            raise OSError("нет аудиоустройства")
        raw = getattr(speaker, "_dev", None) or speaker
        unknown = raw.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        unknown.QueryInterface(IAudioEndpointVolume).SetMasterVolumeLevelScalar(
            max(0, min(100, int(value))) / 100.0, None)

    def _meter_peak(self) -> float:
        """Пик-метр устройства: > 0 значит сигнал реально доходит до endpoint."""
        from pycaw.pycaw import AudioUtilities, IAudioMeterInformation
        from comtypes import CLSCTX_ALL
        speaker = AudioUtilities.GetSpeakers()
        raw = getattr(speaker, "_dev", None) or speaker
        unknown = raw.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None)
        return unknown.QueryInterface(IAudioMeterInformation).GetPeakValue()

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

    def play_timer(self) -> None:
        """Короткий звук завершения таймера: та же мелодия/громкость, без логики пробуждения."""
        cfg = self.settings.get("timer") or {}
        threading.Thread(target=self._play_timer, args=(dict(cfg),), name="timer-sound", daemon=True).start()

    def _play_timer(self, cfg: dict[str, Any]) -> None:
        try:
            import comtypes
            comtypes.CoInitialize()
        except Exception:  # noqa: BLE001 - без COM громкость не трогаем, звук всё равно играет
            pass
        alias = "idtimer"
        prev_volume = None
        try:
            wav = self._convert_to_wav(self._melody_path(str(cfg.get("melody") or "Kalimbells.mp3")))
            if not wav:
                return
            volume = max(0, min(100, _to_int(cfg.get("volume", 70), 70)))
            repeats = max(1, min(5, _to_int(cfg.get("repeats", 1), 1)))
            try:
                prev_volume = self._get_master()
            except Exception:  # noqa: BLE001
                pass
            try:
                self._set_master(volume)
            except Exception:  # noqa: BLE001
                pass
            if self._mci(f'open "{wav}" type waveaudio alias {alias}') != 0:
                return
            self._mci(f"play {alias} from 0")
            done = 0
            while done < repeats:
                if self._mci_mode(alias) == "stopped":
                    done += 1
                    if done < repeats:
                        self._mci(f"play {alias} from 0")
                time.sleep(0.25)
        except Exception:  # noqa: BLE001 - звук таймера не должен ломать завершение
            log.warning("timer sound failed", exc_info=True)
        finally:
            self._mci(f"stop {alias}")
            self._mci(f"close {alias}")
            if prev_volume is not None:
                try:
                    self._set_master(prev_volume)
                except Exception:  # noqa: BLE001
                    pass

    def _play(self, alarm: dict[str, Any]) -> None:
        """Звук будильника силами ядра (разблокированная станция или отказ SYSTEM-плеера):
        старт через 5 с после пробуждения, громкость нарастает ~10 с до целевой,
        повторы: N ≥ 1 — суммарно N длин трека, 0 — играет до отключения."""
        import time
        import wave as wavemod

        try:  # pycaw требует COM в каждом потоке (ядро работает в MTA)
            import comtypes
            comtypes.CoInitialize()
        except Exception:  # noqa: BLE001 - без COM громкость не трогаем, звук всё равно играет
            pass

        cfg = self._cfg()
        wav = self._convert_to_wav(self._melody_path(str(cfg.get("melody") or "Kalimbells.mp3")))
        volume = max(0, min(100, _to_int(cfg.get("volume", 70), 70)))
        repeats = max(0, _to_int(cfg.get("repeats", 1), 1))
        alias = "idalarm"

        def _set_vol(v: int | None) -> None:
            # громкость endpoint напрямую (общий микшер Windows); best-effort
            if v is None:
                return
            try:
                self._set_master(int(v))
            except Exception:  # noqa: BLE001 - без pycaw/устройства звук всё равно играет
                log.debug("alarm volume set failed", exc_info=True)

        # текущая громкость для восстановления: чтение тоже не должно блокировать звонок
        prev_volume = None
        try:
            prev_volume = self._get_master()
        except Exception:  # noqa: BLE001 - нет pycaw/аудиоустройства/стек ещё не поднялся
            log.debug("alarm: cannot read master volume", exc_info=True)

        try:  # машина и экран не спят, пока звоним (ES-состояние per-thread)
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x1 | 0x2)
        except Exception:  # noqa: BLE001
            pass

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

            # после выхода из гибернации аудио-стек прицепляется до полуминуты:
            # первый прогон MCI играет «в никуда» - не начинаем, пока endpoint
            # не начнёт отвечать
            for _gate in range(30):
                if self._stop_sound.is_set():
                    return
                try:
                    self._get_master()
                    break
                except Exception:  # noqa: BLE001 - endpoint ещё не готов
                    self._stop_sound.wait(1.0)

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
                # схема: запомнить громкость (уже прочитана) → выставить из настроек →
                # играть → на выходе восстановить прежнюю
                _set_vol(volume)
                self._mci(f"play {alias} from 0")
                # контроль потока: нулевой пик при играющем треке = сигнал не доходит
                # до устройства (аудио-стек после гибернации ещё не прикреплён) -
                # переоткрываем плеер, до 3 раз
                for _restart in range(3):
                    peak = 0.0
                    for _ in range(6):
                        if self._stop_sound.is_set():
                            break
                        try:
                            peak = max(peak, self._meter_peak())
                        except Exception:  # noqa: BLE001 - нет пик-метра: играет как играет
                            pass
                        self._stop_sound.wait(0.5)
                    if peak > 0.005:
                        break
                    log.info("alarm sound: zero peak - reopening player")
                    self._mci(f"stop {alias}")
                    self._mci(f"close {alias}")
                    for _attempt in range(5):
                        if self._stop_sound.is_set():
                            return
                        if self._mci(f'open "{wav}" type waveaudio alias {alias}') == 0:
                            break
                        self._stop_sound.wait(2.0)
                    _set_vol(volume)
                    self._mci(f"play {alias} from 0")
                # повторы: трек кончился - начинаем снова; 0 - без конца, до отключения
                limit = repeats if repeats > 0 else None
                done = 0
                tick = 0
                while limit is None or done < limit:
                    if self._stop_sound.is_set():
                        break
                    if self._mci_mode(alias) == "stopped":
                        done += 1
                        if limit is not None and done >= limit:
                            break
                        self._mci(f"play {alias} from 0")
                    tick += 1
                    if tick % 7 == 0:
                        # каждые ~2 с - экран должен загореться и не погаснуть
                        self._wake_display()
                        try:
                            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x1 | 0x2)
                        except Exception:  # noqa: BLE001
                            pass
                    self._stop_sound.wait(0.3)
            finally:
                self._mci(f"stop {alias}")
                self._mci(f"close {alias}")
        except Exception:  # noqa: BLE001 - после пробуждения аудио готовится не сразу
            log.warning("alarm sound failed", exc_info=True)
            if not self._stop_sound.is_set():
                bus.card("Будильник", "Звук не удалось воспроизвести - проверьте аудиоустройство", kind="error")
        finally:
            _set_vol(prev_volume)  # восстановление громкости не должно съедать alarm.stopped
            try:  # снять per-thread удержание машины
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
            except Exception:  # noqa: BLE001
                pass
            bus.emit("alarm.stopped", {"id": alarm.get("id"), "label": alarm.get("label")})

    # ------------------------------------------------------------ цикл срабатывания

    def _wake_display(self) -> None:
        """Зажечь экран при незваном пробуждении: broadcast SC_MONITORPOWER(-1) и
        джигглер мыши. На разблокированной станции введённый ввод принимается —
        мышь будит дисплей и снимает режим «машина проснулась без человека»."""
        try:
            user32 = ctypes.windll.user32
            try:
                user32.SendMessageTimeoutW(0xFFFF, 0x0112, 0xF170, -1, 0x0002, 1000, None)
            except Exception:  # noqa: BLE001 - не все системы отвечают на broadcast
                pass
            user32.mouse_event(0x0001, 24, 10, 0, 0)          # MOUSEEVENTF_MOVE
            user32.mouse_event(0x0001, -24, -10, 0, 0)        # и обратно
        except Exception:  # noqa: BLE001 - дисплей может уже гореть
            pass

    @staticmethod
    def _input_idle_seconds() -> float:
        """Сколько секунд не было ввода в сессии пользователя (GetLastInputInfo -
        per-session tick последнего ввода). Незваное пробуждение: ввод старый
        (пользователь спит); сидящий за столом генерирует ввод постоянно. Имя
        входного десктопа здесь не годится: на «обоях» экрана блокировки он
        остаётся Default и открывается из пользовательской сессии (калибровка
        на живой машине: Win+L — ввод мгновенно denied, но после пробуждения
        по таймеру десктоп минутами остаётся Default при заблокированной
        сессии и заглушённом звуке)."""
        try:
            class LASTINPUTINFO(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
            lii = LASTINPUTINFO()
            lii.cbSize = ctypes.sizeof(lii)
            if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
                return -1.0
            now = ctypes.windll.kernel32.GetTickCount()
            return ((now - lii.dwTime) & 0xFFFFFFFF) / 1000.0
        except Exception:  # noqa: BLE001
            return -1.0

    @staticmethod
    def _input_desktop_name() -> str:
        """Имя входного десктопа (только для диагностики в логе)."""
        try:
            user32 = ctypes.windll.user32
            user32.GetUserObjectInformationW.argtypes = [
                ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p]
            h = user32.OpenInputDesktop(0, False, 0x0001)  # DESKTOP_READOBJECTS
            if not h:
                return "<denied>"
            try:
                buf = ctypes.create_unicode_buffer(64)
                user32.GetUserObjectInformationW(h, 2, buf, 128, None)  # UOI_NAME
                return buf.value or "<empty>"
            finally:
                user32.CloseDesktop(ctypes.c_void_p(h))
        except Exception:  # noqa: BLE001
            return "?"

    def _fire(self, alarm: dict[str, Any]) -> None:
        late = 0.0
        try:
            late = (_now() - datetime.fromisoformat(str(alarm.get("next")))).total_seconds()
        except Exception:  # noqa: BLE001 - next мог не сохраниться
            pass
        log.info("alarm fired: id=%s time=%s label=%r late=%.0fs", alarm.get("id"),
                 alarm.get("time"), alarm.get("label"), max(0.0, late))
        aid = str(alarm.get("id"))
        self._firing = {"id": aid, "label": str(alarm.get("label") or ""),
                        "time": str(alarm.get("time") or "")}
        bus.emit("alarm.fired", {"id": aid, "label": self._firing["label"],
                                 "time": self._firing["time"]})
        # пачка будильников на одну минуту: звонок один на всех, карточка у каждого.
        # Джигглер _wake_display сбрасывает GetLastInputInfo (введённый ввод - тоже
        # ввод!), поэтому решает только ПЕРВЫЙ запуск, остальные не звонят вторым
        # слоем: иначе собственный джигглер читается как «пользователь за столом».
        # _sys_live НЕ сбрасываем здесь до проверки — иначе сигнал SYSTEM-плеера
        # (_consume_done) не сможет заблокировать дубль; сброс — на конце звонка.
        if self._sys_live or (self._sound_thread and self._sound_thread.is_alive()) \
                or self._fallback is not None:
            log.info("alarm: уже звонит другой будильник - только карточка")
            return
        if self._sys_tasks.get(aid):
            # канал SYSTEM вооружён: решает возраст ввода (см. _input_idle_seconds)
            idle = self._input_idle_seconds()
            log.info("alarm: ввод неактивен %.0f с, input desktop=%s", idle, self._input_desktop_name())
            if 0 <= idle < 60.0:
                # пользователь за столом: звоним сами, SYSTEM-плеер увидит свежий
                # ввод и выйдет по fail
                log.info("alarm: пользователь за рабочим столом - звонит ядро")
                self._start_core_sound(alarm)
                return
            # ввода нет: станция без человека (экран блокировки/«обои», отошёл).
            # Пользовательский звук платформа глушит на экране входа - звонит
            # SYSTEM-плеер (контекст SYSTEM консольной сессии). Страховка: если
            # он не сообщит о старте - через 45 с звоним сами. Дисплей зажигает
            # плеер (свой джигглер здесь отравил бы решение следующим будильникам)
            log.info("alarm: станция без ввода - звонит SYSTEM-плеер на экране входа")
            self._fallback = threading.Timer(45.0, self._locked_fallback, args=(dict(alarm),))
            self._fallback.daemon = True
            self._fallback.start()
            return
        # SYSTEM-канала нет (пользовательская задача): прежняя схема
        self._wake_display()
        self._start_core_sound(alarm)

    def _start_core_sound(self, alarm: dict[str, Any]) -> None:
        with self._ring:
            if self._sound_thread and self._sound_thread.is_alive():
                return  # предыдущая мелодия ещё играет — не наслаиваем
            self._stop_sound.clear()
            self._sound_thread = threading.Thread(target=self._play, args=(dict(alarm),),
                                                  name="alarm-sound", daemon=True)
            self._sound_thread.start()

    def _locked_fallback(self, alarm: dict[str, Any]) -> None:
        """SYSTEM-плеер не сообщил о старте (задача не сработала, лаунчер упал):
        звоним сами — звук станет слышен после входа, карточка и тост работают уже
        сейчас. Идентификатор не сверяем: _firing мог перезаписаться соседним
        будильником той же минуты, звонок один на всю пачку."""
        with self._ring:
            if not self._firing or self._sys_live:
                return
            if self._sound_thread and self._sound_thread.is_alive():
                return
            self._fallback = None  # страховка отработала/снята — не блокируем будущие звонки
            log.warning("alarm: SYSTEM-плеер не стартовал за 45 с - звонит ядро")
            self._start_core_sound(alarm)

    def _consume_done(self) -> None:
        """Сигналы SYSTEM-плеера (alarm_done_<id>.flag): live — он звонит, не дублируем;
        ok/stop — звонок кончился, снимаем карточку; fail — начать не удалось, звоним сами."""
        try:
            paths = glob.glob(str(config.DATA / "alarm_done_*.flag"))
        except Exception:  # noqa: BLE001
            return
        for path in paths:
            aid = os.path.basename(path)[len("alarm_done_"):-len(".flag")]
            try:
                content = (config.DATA / os.path.basename(path)).read_text(
                    encoding="ascii", errors="ignore").strip()
            except Exception:  # noqa: BLE001
                content = ""
            with self._ring:
                firing = self._firing
                mine = bool(firing) and firing.get("id") == aid
                if content == "live":
                    # «live» приходит раньше, чем ядро успевает выставить _firing (после
                    # гибернации лаунчер стартует первым): запоминаем id, иначе _fire
                    # запустит второй звонок из ядра
                    self._sys_ring_id = aid
                    self._sys_live = True
                elif content in ("ok", "stop") and (mine or self._sys_ring_id == aid):
                    self._sys_ring_id = None
                    self._sys_live = False
                    if mine:
                        self._firing = None
                        bus.emit("alarm.stopped", {"id": aid, "label": firing.get("label")})
                elif content == "fail" and mine and not (self._sound_thread and self._sound_thread.is_alive()):
                    alarm = next((a for a in self.alarms if str(a["id"]) == aid), {"id": aid})
                    log.warning("alarm: SYSTEM-плеер не смог начать - звонит ядро")
                    self._start_core_sound(alarm)
            try:
                os.remove(path)
            except OSError:
                pass

    def _halt_sound(self) -> None:
        """Экстренный стоп звонка: гасит карточку, останавливает свой поток и пишет
        стоп-флаг для SYSTEM-плеера. Флаг пишется до любых проверок — у того процесса
        внутри ядра нет. Свой поток останавливается событием, SYSTEM-плеер увидит
        флаг в своём цикле (0.3 с) и сам вернёт громкость."""
        with self._ring:
            self._firing = None
            self._sys_live = False
            self._sys_ring_id = None
            if self._fallback:
                self._fallback.cancel()
                self._fallback = None
        self._stop_sound.set()
        try:
            flag = self._stop_flag_path()
            flag.parent.mkdir(parents=True, exist_ok=True)
            flag.write_text("stop", encoding="ascii")
        except Exception:  # noqa: BLE001
            log.debug("alarm stop flag write failed", exc_info=True)

    async def start(self) -> None:
        log.info("alarm engine rev=%s admin=%s", ENGINE_REV, _is_admin())
        self.spawn(self._loop(), "alarm-loop")
        self._unsubscribe.append(bus.on("island.action", self._on_card_action))
        self._unsubscribe.append(bus.on("settings.changed", self._on_settings))
        try:
            await asyncio.to_thread(self._sync_tasks)
        except Exception:  # noqa: BLE001 — один сбой не должен валить старт
            log.debug("alarm task sync failed", exc_info=True)

    def _on_settings(self, data: Any = None) -> None:
        """Мелодия/громкость/повторы изменились: переписываем манифест лаунчера."""
        threading.Thread(target=self._write_lock_cfg, name="alarm-lockcfg", daemon=True).start()

    def _on_card_action(self, data: Any) -> None:
        data = data or {}
        card_id, action = str(data.get("card_id") or ""), str(data.get("action") or "")
        if not card_id.startswith("alarm-"):
            return
        if action == "stop":
            self._halt_sound()

    async def _loop(self) -> None:
        while True:
            try:
                await asyncio.to_thread(self._check)
            except Exception:  # noqa: BLE001
                log.debug("alarm check failed", exc_info=True)
            await asyncio.sleep(1)

    def _sys_player_alive(self) -> bool:
        """Жив ли процесс SYSTEM-плеера (pid лежит в alarm_ring.lock)."""
        try:
            pid = int((config.DATA / "alarm_ring.lock").read_text(encoding="ascii").strip() or 0)
        except (OSError, ValueError):
            return False
        if pid <= 0:
            return False
        try:
            import psutil
            return bool(psutil.pid_exists(pid))
        except Exception:  # noqa: BLE001 - не можем проверить: не рвём звонок
            return True

    def _drop_dead_system_player(self) -> None:
        """Плеер умер, не прислав ok/stop: снимаем блокировку, иначе тишина навсегда."""
        if not self._sys_live:
            return
        if self._sys_player_alive():
            return
        with self._ring:
            if not self._sys_live:
                return
            log.warning("alarm: SYSTEM-плеер пропал без сигнала - снимаю блокировку дубля")
            self._sys_live = False
            self._sys_ring_id = None

    def _check(self) -> None:
        self._consume_done()
        self._drop_dead_system_player()
        # мусор прошлых звонков не должен доживать до следующего: без активного
        # звонка стоп-флаг никому не нужен и мог бы заглушить новый. 10 с - grace
        # больше самого длинного интервала опроса флага в плеере (8 с)
        if not self._firing and not (self._sound_thread and self._sound_thread.is_alive()):
            try:
                flag = self._stop_flag_path()
                if flag.exists() and time.time() - flag.stat().st_mtime > 10.0:
                    flag.unlink()
            except OSError:
                pass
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
            try:
                fire = datetime.fromisoformat(nxt)
            except (ValueError, TypeError):
                log.debug("alarm %s: bad next %r", alarm.get("id"), nxt)
                alarm["next"] = (_next_fire(alarm, now) or _now() + timedelta(days=1)).isoformat()
                changed = True
                continue
            if now < fire:
                continue
            if now - fire > timedelta(hours=6):
                # пропущенный будильник (машина была выключена): еженедельный переносится
                kind = alarm.get("kind")
                if kind == "weekly":
                    alarm["next"] = (_next_fire(alarm, now) or _now() + timedelta(days=1)).isoformat()
                    changed = True
                elif kind in ("once", "date"):
                    # одноразовый/датированный пропущен необратимо: закрываем, не копим мусор
                    alarm["enabled"] = False
                    changed = True
                    self._unregister_task(alarm["id"], prompt=False)
                continue
            if alarm.get("last_fired") == nxt:
                continue
            alarm["last_fired"] = nxt
            changed = True
            threading.Thread(target=self._fire, args=(dict(alarm),), name="alarm-fire",
                             daemon=True).start()
            if alarm.get("kind") in ("once", "date"):
                # одноразовый/датированный сработал: закрываем; фоновая задача потратила
                # свой триггер - снимаем без UAC (SYSTEM-задача с прошедшим триггером всё
                # равно больше не будит, уборка - на старте ядра)
                alarm["enabled"] = False
                self._unregister_task(alarm["id"], prompt=False)
            elif alarm.get("kind") == "weekly":
                alarm["next"] = (_next_fire(alarm, _now()) or _now() + timedelta(days=1)).isoformat()
        if changed:
            self._save()

    # ------------------------------------------------------------ отложенная регистрация

    def _defer_register(self, alarm: dict[str, Any]) -> None:
        """Регистрация откладывается на 3 с и схлопывается: правки будильника в островке
        приходят по одному клику (дни недели) — без схлопывания каждая правка требовала
        бы отдельного UAC-запроса на перерегистрацию SYSTEM-задачи."""
        aid = str(alarm["id"])
        with self._reg_lock:
            prev = self._reg_pending.get(aid)
            if (prev and prev.get("kind") == alarm.get("kind")
                    and prev.get("time") == alarm.get("time")
                    and (prev.get("date") or "") == (alarm.get("date") or "")
                    and sorted(prev.get("days") or []) == sorted(alarm.get("days") or [])):
                return  # повторный save тех же полей — регистрация уже запланирована
            self._reg_pending[aid] = dict(alarm)
            if self._reg_timer:
                self._reg_timer.cancel()
            self._reg_timer = threading.Timer(3.0, self._flush_registrations)
            self._reg_timer.daemon = True
            self._reg_timer.start()

    def _flush_registrations(self) -> None:
        with self._reg_lock:
            pending, self._reg_pending = self._reg_pending, {}
            self._reg_timer = None
        for aid, alarm in pending.items():
            try:
                res = self._register_task(alarm)
                if not res.get("ok"):
                    bus.card("Будильник", "Не удалось создать задачу пробуждения: "
                             + str(res.get("error")), kind="warn")
            except Exception:  # noqa: BLE001
                log.debug("deferred register failed for %s", aid, exc_info=True)

    def _drop_pending(self, aid: str) -> None:
        with self._reg_lock:
            self._reg_pending.pop(str(aid), None)

    # ------------------------------------------------------------ методы для острова и агента

    def methods(self) -> dict[str, Any]:
        async def alarm_set(time: str = "07:00", kind: str = "once", days: list[int] | None = None,
                            date: str = "", label: str = "", id: str = "",
                            defer: bool = True) -> dict[str, Any]:
            if kind not in ("once", "weekly", "date"):
                return {"error": "неизвестный тип будильника"}
            parts = str(time).split(":")
            if len(parts) < 2 or not all(p.strip().isdigit() for p in parts[:2]):
                return {"error": "время в формате ЧЧ:ММ"}
            hh, mm = int(parts[0]), int(parts[1])
            if not (0 <= hh <= 23 and 0 <= mm <= 59):
                return {"error": "время 0–23 часов, 0–59 минут"}
            days = days or []
            if kind == "weekly":
                if not days:
                    return {"error": "для недельного будильника нужны дни недели"}
                try:
                    days = sorted({int(d) for d in days})
                except (ValueError, TypeError):
                    return {"error": "дни недели: целые 0=Пн … 6=Вс"}
                if not days or any(d < 0 or d > 6 for d in days):
                    return {"error": "дни недели: целые 0=Пн … 6=Вс"}
            if kind == "date" and not date:
                return {"error": "для будильника на день нужна дата ГГГГ-ММ-ДД"}
            existing = next((a for a in self.alarms if a["id"] == id), None) if id else None
            if existing is None and not id:
                # повторная команда «разбуди в HH:MM» не должна плодить дубликаты:
                # обновляем существующий будильник с теми же временем и типом
                existing = next((a for a in self.alarms if a.get("enabled")
                                 and a.get("kind") == kind
                                 and a.get("time") == f"{hh:02d}:{mm:02d}"
                                 and sorted(a.get("days") or []) == sorted(days or [])
                                 and (a.get("date") or "") == date), None)
            alarm = existing or {"id": _now().strftime("%Y%m%d%H%M%S%f"), "enabled": True}
            alarm.update({"kind": kind, "time": f"{hh:02d}:{mm:02d}", "days": days or [],
                          "date": date, "label": label or "", "enabled": True})
            alarm["next"] = (_next_fire(alarm, _now()) or _now() + timedelta(days=1)).isoformat()
            alarm.pop("last_fired", None)
            if not existing:
                self.alarms.append(alarm)
            self._save()
            await asyncio.to_thread(self._enable_wake_timers)
            # время/дни не изменились и задача жива - перерегистрация (и UAC) не нужны
            same = (bool(existing) and existing.get("kind") == alarm["kind"]
                    and existing.get("time") == alarm["time"]
                    and sorted(existing.get("days") or []) == sorted(alarm.get("days") or [])
                    and (existing.get("date") or "") == (alarm.get("date") or ""))
            if same and await asyncio.to_thread(self._query_task, str(alarm["id"])):
                await asyncio.to_thread(self._write_lock_cfg)
                return {"ok": True, "id": alarm["id"], "next": alarm["next"]}
            if defer:
                self._defer_register(dict(alarm))
                return {"ok": True, "id": alarm["id"], "next": alarm["next"], "deferred": True}
            task = await asyncio.to_thread(self._register_task, alarm)
            if not task.get("ok"):
                return {"error": "задача планировщика не создана: " + str(task.get("error"))}
            return {"ok": True, "id": alarm["id"], "next": alarm["next"]}

        async def alarm_toggle(id: str = "") -> dict[str, Any]:
            alarm = next((a for a in self.alarms if a["id"] == id), None)
            if not alarm:
                return {"error": "будильник не найден"}
            self._drop_pending(str(id))
            alarm["enabled"] = not alarm.get("enabled")
            if alarm["enabled"]:
                alarm["next"] = (_next_fire(alarm, _now()) or _now() + timedelta(days=1)).isoformat()
                task = await asyncio.to_thread(self._register_task, alarm)
                if not task.get("ok"):
                    alarm["enabled"] = False
                    self._save()
                    return {"error": "задача планировщика не создана: " + str(task.get("error"))}
            else:
                await asyncio.to_thread(self._unregister_task, str(id))
                await asyncio.to_thread(self._write_lock_cfg)
            self._save()
            return {"ok": True, "enabled": alarm["enabled"], "alarms": self.public()}

        async def alarm_cancel(id: str = "") -> dict[str, Any]:
            ids = [a["id"] for a in self.alarms if not id or a["id"] == id]
            if id and not ids:
                return {"error": "будильник не найден"}
            self.alarms = [a for a in self.alarms if a["id"] not in ids]
            for aid in ids:
                self._drop_pending(str(aid))
            self._save()

            # снятие задач и обновление манифеста — в фоне: удаление из списка не ждёт PowerShell
            def _bg() -> None:
                for aid in ids:
                    self._unregister_task(str(aid))
                self._write_lock_cfg()

            asyncio.get_running_loop().run_in_executor(None, _bg)
            return {"ok": True, "cancelled": len(ids)}

        async def alarm_list() -> dict[str, Any]:
            return {"alarms": self.public()}

        async def alarm_state() -> dict[str, Any]:
            # звонящий будильник: островок подтягивает при подключении (в т.ч. после входа)
            return {"firing": self._firing}

        async def alarm_stop() -> dict[str, Any]:
            self._halt_sound()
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
                "alarm.state": alarm_state, "alarm.stop": alarm_stop, "alarm.melodies": alarm_melodies,
                "alarm.toggle": alarm_toggle}

    def close(self) -> None:
        self._stop_sound.set()
        try:
            self._stop_flag_path().write_text("stop", encoding="ascii")
        except Exception:  # noqa: BLE001
            pass
        try:
            import winsound
            winsound.PlaySound(None, winsound.SND_PURGE)
        except Exception:  # noqa: BLE001
            pass


def create(app) -> Alarm:
    return Alarm(app)