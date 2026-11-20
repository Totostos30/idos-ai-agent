"""Будильники с пробуждением компьютера: хранение (data/alarms.json), задачи
планировщика Windows с WakeToRun (будильник будит машину из сна/гибернации),
автовключение таймеров пробуждения через powercfg, срабатывание: мелодия из
C:\\Windows\\Media (winsound), громкость через мастер-канал микшера, повторы,
события alarm.changed / alarm.fired / alarm.stopped в островок.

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
import threading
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
WAKE_TOAST_APPID = "{4F3B2A1C-9E8D-4A5B-8C7D-6E5F4A3B2C1D}"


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
        self._stop_sound = threading.Event()
        self._sound_thread: threading.Thread | None = None
        self._firing: dict[str, Any] | None = None  # будильник, звонящий прямо сейчас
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
        становится просроченной и машину больше не будит никогда."""
        aid = alarm["id"]
        hh, mm = str(alarm["time"]).split(":")[:2]
        kind = alarm.get("kind", "once")
        if kind == "weekly":
            days = ",".join(DAYS_EN[int(d)] for d in (alarm.get("days") or [0]))
            trigger = f"New-ScheduledTaskTrigger -Weekly -DaysOfWeek {days} -At '{hh}:{mm}:00'"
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
            trigger = f"New-ScheduledTaskTrigger -Once -At '{nxt.strftime('%Y-%m-%d')}T{hh}:{mm}:00'"
        stub = self._ensure_stub()
        ps = (f"$a=New-ScheduledTaskAction -Execute 'wscript.exe' -Argument '//B \"{stub}\"'; "
              f"$t={trigger}; "
              f"$s=New-ScheduledTaskSettingsSet -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
              f"-StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 2); "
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

        cfg = self._cfg()
        wav = self._convert_to_wav(self._melody_path(str(cfg.get("melody") or "Kalimbells.mp3")))
        volume = max(0, min(100, int(cfg.get("volume", 70))))
        repeats = max(0, int(cfg.get("repeats", 1)))
        alias = "idalarm"

        from .mixer import _sessions_impl, _set_impl
        try:
            prev_volume = _sessions_impl().get("master")
        except Exception:  # noqa: BLE001 - после сна микшер может молчать, звук важнее
            prev_volume = None
        # Предохранитель микшера: после пробуждения COM-вызовы к аудиослужбе могут
        # висеть секунды или падать — зацикленный звук должен жить и без громкости.
        mixer_ok = True

        if self._stop_sound.wait(timeout=5.0):
            # остановили ещё до старта звука: карточка не должна зависнуть навсегда
            bus.emit("alarm.stopped", {"id": alarm.get("id"), "label": alarm.get("label")})
            return
        # Пробуждённая задачей машина без пользователя уснёт обратно через ~2 минуты
        # (unattended idle timeout) — на время звонка держим систему и дисплей
        # включёнными, иначе мелодия умрёт посреди звонка.
        try:
            ctypes.windll.kernel32.SetThreadExecutionState(
                0x80000000 | 0x00000001 | 0x00000002)  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED
        except Exception:  # noqa: BLE001 - без удержания всё равно звоним
            pass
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
                try:
                    _set_impl(0, start_vol, None)
                except Exception:  # noqa: BLE001 - дальше громкость не трогаем
                    mixer_ok = False
                self._mci(f"play {alias} from 0")
                started = time.time()
                deadline = started + 10.0
                while time.time() < deadline and not self._stop_sound.is_set():
                    frac = min(1.0, 1.0 - (deadline - time.time()) / 10.0)
                    if mixer_ok:
                        try:
                            _set_impl(0, round(start_vol + (volume - start_vol) * frac), None)
                        except Exception:  # noqa: BLE001 - звук играет и без микшера
                            mixer_ok = False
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
            try:  # отпускаем удержание системы, чтобы машина могла уснуть снова
                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)  # ES_CONTINUOUS
            except Exception:  # noqa: BLE001 - не критично
                pass
            self._firing = None
            try:  # восстановление громкости не должно съесть сигнал остановки
                _set_impl(0, prev_volume, None)
            except Exception:  # noqa: BLE001 - громкость молчит, карточка важнее
                pass
            bus.emit("alarm.stopped", {"id": alarm.get("id"), "label": alarm.get("label")})

    def _wake_display(self) -> None:
        """Зажечь экран: задача планировщика будит машину с выключенным дисплеем.
        Имитация микродвижения мыши будит дисплей (SetThreadExecutionState его
        не включает, только не даёт уснуть)."""
        try:
            user32 = ctypes.windll.user32
            user32.mouse_event(0x0001, 1, 0, 0, 0)            # MOUSEEVENTF_MOVE на 1px
            user32.mouse_event(0x0001, -1, 0, 0, 0)           # и обратно
        except Exception:  # noqa: BLE001 - дисплей может уже гореть
            pass

    def _halt_sound(self) -> None:
        """Экстренный стоп звука: событие + прямой глуш MCI. Поток-плейер после
        пробуждения может стоять в блокирующем COM-вызове микшера и не увидеть
        событие — winmm не требует COM, гасим алиас из вызывающего контекста."""
        self._stop_sound.set()
        self._mci("stop idalarm")
        self._mci("close idalarm")
        self._firing = None

    def _fire(self, alarm: dict[str, Any]) -> None:
        self._firing = {"id": alarm.get("id"), "label": alarm.get("label") or "",
                        "time": alarm.get("time")}
        bus.emit("alarm.fired", {"id": alarm.get("id"), "label": alarm.get("label"),
                                 "time": alarm.get("time")})
        # экран зажигаем и звук запускаем до тоста: PowerShell после пробуждения
        # может висеть до 15 с, а мелодия — главный канал будильника
        self._wake_display()
        if not (self._sound_thread and self._sound_thread.is_alive()):
            self._stop_sound.clear()
            self._sound_thread = threading.Thread(target=self._play, args=(dict(alarm),),
                                                  name="alarm-sound", daemon=True)
            self._sound_thread.start()
        if self._cfg().get("lock_toast"):
            self._toast(alarm)

    def _toast(self, alarm: dict[str, Any]) -> None:
        """Тост на экране блокировки (best effort: требует разрешения Windows)."""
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
            f"$xml.LoadXml(\"<toast scenario='alarm'><text id='1'>Эйдос</text><text id='2'>{label}</text></toast>\"); "
            "$toast = New-Object Windows.UI.Notifications.ToastNotification($xml); "
            f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{WAKE_TOAST_APPID}').Show($toast)"
        )
        try:
            powershell(ps, 15)
        except Exception:  # noqa: BLE001 — тост не критичен
            pass

    # ------------------------------------------------------------ цикл срабатывания

    async def start(self) -> None:
        self.spawn(self._loop(), "alarm-loop")
        self._unsubscribe.append(bus.on("island.action", self._on_card_action))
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
        try:
            import winsound
            winsound.PlaySound(None, winsound.SND_PURGE)
        except Exception:  # noqa: BLE001
            pass


def create(app) -> Alarm:
    return Alarm(app)
