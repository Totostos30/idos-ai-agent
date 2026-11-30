r"""Отдельный минимальный тест бесконечной мелодии напрямую в аудиодрайвер.

Ничего не отменяет, не перезапускает, не глушит по 'тишине', не проверяет
пароль/вход/будильник. Цель — изолировать вопрос: «играет ли звук через
драйвер, если заблокировать машину».

Использование (Windows, в проекте, из .venv):
    .venv\Scripts\pythonw.exe scripts\alarm_infinite_probe.py
    .venv\Scripts\python.exe  scripts\alarm_infinite_probe.py C:\Windows\Media\Alarm01.wav 5

Остановка: закрыть процесс / Ctrl+C. На экране входа — завершить процесс.

Порядок попыток (ничего не ломаем):
  1) WASAPI EXCLUSIVE, бесконечное кольцо, без перезапусков по тишине;
  2) если эксклюзив недоступен — обычный общий режим, бесконечный цикл;
  3) самый простой вариант — встроенный системный звук в бесконечном цикле.

Подробный лог пишется в `alarm_infinite_probe.log` рядом со скриптом.
"""
from __future__ import annotations

import ctypes
import os
import sys
import threading
import time

LOG = os.path.join(os.path.dirname(os.path.abspath(__file__)), "alarm_infinite_probe.log")


def log(msg: str) -> None:
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + msg + "\n")
    except Exception:
        pass
    try:
        print(msg)
    except Exception:
        pass


def _to_wav(src: str, dst: str) -> str:
    if os.path.splitext(src)[1].lower() == ".wav":
        return src
    import wave
    import miniaudio
    decoded = miniaudio.decode_file(src)
    with wave.open(dst, "wb") as w:
        w.setnchannels(decoded.nchannels)
        w.setsampwidth(2)
        w.setframerate(decoded.sample_rate)
        w.writeframes(bytes(decoded.samples))
    return dst


def _normalize_track(pcm: bytes, kind: str, target_peak: float = 0.90) -> bytes:
    """Auto-normalize whole track to a fixed peak level (no per-melody knob; no clipping).

    peak normalization; silence left unchanged; clamp to range. NOT loudness/RMS.
    """
    from array import array
    if not pcm:
        return pcm
    if kind == "s16":
        a = array("h")
        a.frombytes(pcm)
        if len(a) == 0:
            return pcm
        max_abs = max(max(a), -min(a))
        if max_abs <= 0:
            return pcm
        factor = (target_peak * 32767.0) / float(max_abs)
        for i, v in enumerate(a):
            a[i] = max(-32768, min(32767, int(round(v * factor))))
        return a.tobytes()
    a = array("f")
    a.frombytes(pcm)
    if len(a) == 0:
        return pcm
    max_abs = max(abs(v) for v in a)
    if max_abs <= 0.0:
        return pcm
    factor = target_peak / max_abs
    for i, v in enumerate(a):
        a[i] = max(-1.0, min(1.0, v * factor))
    return a.tobytes()


def render_infinite_exclusive(wav_path: str, volume: int, stop_event=None) -> str:
    """WASAPI exclusive, бесконечное кольцо. ВАРИАНТ C (по официальной документации Microsoft):

    Initialize(exclusive, event, hnsBufferDuration, hnsPeriodicity=hnsBufferDuration, format)
      -> GetBufferSize -> ЗАПОЛНИТЬ ВЕСЬ БУФЕР (GetBuffer+ReleaseBuffer) ДО Start
      -> Start -> цикл GetCurrentPadding -> available -> GetBuffer -> ReleaseBuffer
      -> Sleep/event по таймингу -> Stop -> Reset -> Release.
    peak=0 не останавливает; не перезапускаем по тишине. Не считаем успехом без сигнала.
    """
    import comtypes
    from comtypes import GUID, IUnknown, COMMETHOD, HRESULT, CoCreateInstance, CLSCTX_ALL
    from ctypes import POINTER, c_void_p, c_ulong
    from pycaw.pycaw import IAudioClient, IMMDevice, IMMDeviceEnumerator
    from pycaw.api.audioclient import WAVEFORMATEX
    import miniaudio

    AUDCLNT_SHAREMODE_EXCLUSIVE = 1
    AUDCLNT_STREAMFLAGS_EVENTCALLBACK = 0x00040000
    AUDCLNT_BUFFERFLAGS_SILENT = 0x2
    AUDCLNT_E_BUFFER_SIZE_NOT_ALIGNED = 0x88890019  # re-Initialize с выровненным размером
    AUDCLNT_E_DEVICE_IN_USE = 0x8889000a
    REFTIMES_PER_SEC = 10000000
    k32 = ctypes.windll.kernel32

    class IAudioRenderClient(IUnknown):
        _iid_ = GUID("{F294ACFC-3146-4483-A7BF-ADDCA7C260E2}")
        _methods_ = [
            COMMETHOD([], HRESULT, "GetBuffer", (["in"], c_ulong, "frames"), (["out"], POINTER(c_void_p), "data")),
            COMMETHOD([], HRESULT, "ReleaseBuffer", (["in"], c_ulong, "frames"), (["in"], c_ulong, "flags")),
        ]

    enum = CoCreateInstance(GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}"),
                            interface=IMMDeviceEnumerator, clsctx=CLSCTX_ALL)
    device = enum.GetDefaultAudioEndpoint(0, 0).QueryInterface(IMMDevice)  # eRender, eConsole
    client = device.Activate(IAudioClient._iid_, CLSCTX_ALL, None).QueryInterface(IAudioClient)
    mix = client.GetMixFormat().contents
    log("mix rate=%s ch=%s bits=%s tag=0x%x" % (mix.nSamplesPerSec, mix.nChannels, mix.wBitsPerSample, mix.wFormatTag))

    def pcm16(rate: int, ch: int):
        f = WAVEFORMATEX()
        f.wFormatTag = 1; f.nChannels = ch; f.nSamplesPerSec = rate; f.wBitsPerSample = 16
        f.nBlockAlign = ch * 2; f.nAvgBytesPerSec = rate * ch * 2; f.cbSize = 0
        return f

    candidates = [("pcm16@mix", pcm16(mix.nSamplesPerSec, mix.nChannels), "s16"),
                  ("mix-as-is", mix, "s16" if mix.wBitsPerSample != 32 else "float"),
                  ("pcm16@48000", pcm16(48000, mix.nChannels), "s16"),
                  ("pcm16@44100", pcm16(44100, mix.nChannels), "s16")]
    fmt = kind = None
    for name, f, k in candidates:
        try:
            client.IsFormatSupported(AUDCLNT_SHAREMODE_EXCLUSIVE, f)
            fmt, kind = f, k; log("format %s accepted" % name); break
        except comtypes.COMError as e:
            log("format %s rejected 0x%08x" % (name, e.hresult & 0xFFFFFFFF))
    if fmt is None:
        return "no exclusive format"

    rate, ch = fmt.nSamplesPerSec, fmt.nChannels
    sfmt = miniaudio.SampleFormat.FLOAT32 if kind == "float" else miniaudio.SampleFormat.SIGNED16
    decoded = miniaudio.decode_file(wav_path, output_format=sfmt, nchannels=ch, sample_rate=rate)
    pcm = bytes(decoded.samples)
    block = ch * (2 if kind == "s16" else 4)
    pcm = _normalize_track(pcm, kind, 0.90)  # auto normalize; no per-melody volume
    total = len(pcm) // block
    if total <= 0:
        return "empty track"
    log("decoded %d frames %s" % (total, kind))

    def_period, min_period = client.GetDevicePeriod()
    log("device period default=%d min=%d" % (def_period, min_period))
    ev = k32.CreateEventW(None, False, False, None)
    block_align = getattr(fmt, "nBlockAlign", block) or block
    initialized = False
    event_mode = False
    used_duration = used_periodicity = None
    # ВАРИАНТ C: hnsPeriodicity==hnsBufferDuration (event+exclusive); BUFFER_SIZE_NOT_ALIGNED -> re-init aligned
    for buf_dur in (def_period, def_period * 2, min_period, def_period * 10, REFTIMES_PER_SEC // 100, REFTIMES_PER_SEC):
        try:
            client.Initialize(AUDCLNT_SHAREMODE_EXCLUSIVE, AUDCLNT_STREAMFLAGS_EVENTCALLBACK,
                              buf_dur, buf_dur, fmt, None)  # hnsPeriodicity == hnsBufferDuration
            initialized = True; event_mode = True; used_duration = used_periodicity = buf_dur; break
        except comtypes.COMError as e:
            code = e.hresult & 0xFFFFFFFF
            log("Initialize(exclusive,event,buf=%d,per=%d) failed 0x%08x" % (buf_dur, buf_dur, code))
            if code == AUDCLNT_E_DEVICE_IN_USE:
                log("AUDCLNT_E_DEVICE_IN_USE - устройство занято; fallback shared")
                return "AUDCLNT_E_DEVICE_IN_USE"
            if code == AUDCLNT_E_BUFFER_SIZE_NOT_ALIGNED:
                frames_req = max(1, buf_dur * rate // REFTIMES_PER_SEC)
                frames_aligned = max(1, (frames_req + block_align - 1) // block_align * block_align)
                aligned = frames_aligned * REFTIMES_PER_SEC // rate
                try:
                    client.Initialize(AUDCLNT_SHAREMODE_EXCLUSIVE, AUDCLNT_STREAMFLAGS_EVENTCALLBACK,
                                      aligned, aligned, fmt, None)
                    initialized = True; event_mode = True; used_duration = used_periodicity = aligned; break
                except comtypes.COMError as e2:
                    log("re-init aligned=%d failed 0x%08x" % (aligned, e2.hresult & 0xFFFFFFFF))
            continue
    if not initialized:
        try:
            client.Initialize(AUDCLNT_SHAREMODE_EXCLUSIVE, 0, REFTIMES_PER_SEC, 0, fmt, None)
            initialized = True; event_mode = False; used_duration = REFTIMES_PER_SEC; used_periodicity = 0
        except comtypes.COMError as e:
            log("Initialize(no event) failed 0x%08x" % (e.hresult & 0xFFFFFFFF))
    if not initialized:
        return "Initialize failed"
    # АВТООЧИСТКА буфера ПОСЛЕ Initialize: Reset допустим только теперь (не до)
    try:
        client.Stop()
    except comtypes.COMError:
        pass
    try:
        client.Reset()  # очистить буфер/состояние потока; не считать padding мусором
    except comtypes.COMError as e:
        log("Reset after Initialize returned 0x%08x (continuing)" % (e.hresult & 0xFFFFFFFF))
    except Exception:
        pass
    if event_mode:
        client.SetEventHandle(ev)
    frames = client.GetBufferSize()  # реальный размер буфера (может отличаться от запрошенного)
    render = client.GetService(IAudioRenderClient._iid_).QueryInterface(IAudioRenderClient)
    log("exclusive buffer=%d frames hnsBufferDuration=%s hnsPeriodicity=%s event=%s" % (
        frames, used_duration, used_periodicity, event_mode))

    pos = 0
    total_frames = total

    def render_chunk(n_frames: int, start_frame: int, silent: bool = False) -> int:
        if n_frames <= 0:
            return start_frame
        first = min(n_frames, total_frames - start_frame)
        try:
            ptr = render.GetBuffer(n_frames)
            if silent:
                ctypes.memset(ptr, 0, n_frames * block)
                render.ReleaseBuffer(n_frames, AUDCLNT_BUFFERFLAGS_SILENT)
            else:
                ctypes.memmove(ptr, pcm[start_frame * block:(start_frame + first) * block], first * block)
                if first < n_frames:
                    ctypes.memmove(ctypes.c_void_p(ptr + first * block),
                                   pcm[0:(n_frames - first) * block], (n_frames - first) * block)
                render.ReleaseBuffer(n_frames, 0)
        except comtypes.COMError as e:
            log("render error 0x%08x (continuing)" % (e.hresult & 0xFFFFFFFF))
            return start_frame
        return (start_frame + n_frames) % total_frames

    # ВАРИАНТ C: ЗАПОЛНИТЬ ВЕСЬ БУФЕР ДО Start (официальный пример Microsoft)
    prefill = frames  # exclusive+event: fill FIRST buffer; packet==buffer
    pos = render_chunk(prefill, pos)
    log("prefill %d frames before Start" % prefill)
    client.Start()

    hns_actual = (frames * REFTIMES_PER_SEC) // rate
    sleep_ms = max(1, hns_actual // 10000 // 2)  # половина буфера
    t_last = time.time()
    # OPTION C + official exclusive event-driven (ping-pong):
    # two buffers allocated; on each event PROCESS THE WHOLE buffer;
    # packet size == buffer size; GetCurrentPadding NOT needed in exclusive+event.
    hns_actual = (frames * REFTIMES_PER_SEC) // rate
    sleep_ms = max(1, hns_actual // 10000 // 2)  # half buffer
    t_last = time.time()
    while not (stop_event is not None and stop_event.is_set()):  # play; stop on user key; peak=0 != played
        if event_mode:
            k32.WaitForSingleObject(ev, 200)
            pos = render_chunk(frames, pos)  # exclusive+event: render ENTIRE buffer
            t_last = time.time()
            continue
        time.sleep(sleep_ms / 1000.0)  # non-event exclusive (push)
        try:
            padding = client.GetCurrentPadding()
        except comtypes.COMError as e:
            log("GetCurrentPadding error 0x%08x (continuing)" % (e.hresult & 0xFFFFFFFF))
            continue
        avail = frames - padding
        if avail <= 0:
            if time.time() - t_last > 5.0:
                log("padding=%d frames=%d nothing rendered (continuing; NOT counting as played)" % (padding, frames))
                t_last = time.time()
            continue
        pos = render_chunk(min(avail, total_frames), pos)
        t_last = time.time()
    # stopped by user key: cleanup stream
    try:
        client.Stop()
    except comtypes.COMError:
        pass
    try:
        client.Reset()
    except comtypes.COMError:
        pass
    try:
        k32.CloseHandle(ev)
    except Exception:
        pass
    return "stopped"


def render_infinite_shared_mci(wav_path: str, volume: int, stop_event=None) -> None:
    """Обычный общий режим, бесконечный цикл. Не перезапускаем по тишине."""
    winmm = ctypes.windll.winmm
    alias = "infprobe"
    log("shared MCI infinite: open %s" % wav_path)
    rc = winmm.mciSendStringW('open "%s" type waveaudio alias %s' % (wav_path, alias), None, 0, 0)
    log("mci open rc=%s" % rc)
    # громкость через pycaw best-effort
    # NOTE: shared mode still uses the Windows audio engine/mixer for mixing/format;
    # this render does NOT itself change master. main wrapper remembers+sets+restores.
    winmm.mciSendStringW("play %s from 0" % alias, None, 0, 0)
    buf = ctypes.create_unicode_buffer(32)
    while not (stop_event is not None and stop_event.is_set()):  # БЕСКОНЕЧНО
        winmm.mciSendStringW("status %s mode" % alias, buf, 32, 0)
        if buf.value == "stopped":
            winmm.mciSendStringW("play %s from 0" % alias, None, 0, 0)  # заново СНАЧАЛА
        time.sleep(0.2)
    winmm.mciSendStringW("stop %s" % alias, None, 0, 0)
    winmm.mciSendStringW("close %s" % alias, None, 0, 0)


def render_infinite_winsound(wav_path: str, stop_event=None) -> None:
    """Самый простой вариант: встроенный системный звук, бесконечный цикл."""
    import winsound
    log("winsound SND_LOOP infinite")
    winsound.PlaySound(wav_path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_LOOP)
    while not (stop_event is not None and stop_event.is_set()):
        time.sleep(0.2)
    winsound.PlaySound(None, winsound.SND_PURGE)


def _get_endpoint_volume():
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    from comtypes import CLSCTX_ALL
    sp = AudioUtilities.GetSpeakers()
    raw = getattr(sp, "_dev", None) or sp
    unknown = raw.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return unknown.QueryInterface(IAudioEndpointVolume)


def _remember_and_set_volume(scalar: float = 0.90):
    """Remember current system volume + mute, set scalar (default 90%), unmute. Restore with _restore_volume."""
    ep = _get_endpoint_volume()
    prev = ep.GetMasterVolumeLevelScalar()
    prev_muted = bool(ep.GetMute())
    ep.SetMasterVolumeLevelScalar(scalar, None)
    try:
        ep.SetMute(False, None)
    except Exception:
        pass
    return ep, prev, prev_muted


def _restore_volume(ep, prev: float, prev_muted: bool) -> None:
    ep.SetMasterVolumeLevelScalar(prev, None)
    try:
        ep.SetMute(prev_muted, None)
    except Exception:
        pass


def _wait_any_key() -> None:
    print("...")
    print("Press any key in console to stop and restore volume.")
    try:
        import msvcrt
        msvcrt.getch()
        return
    except Exception:
        pass
    try:
        input()
    except Exception:
        pass


def _render_worker(wav_path, volume, stop_event) -> None:
    try:
        import comtypes
        comtypes.CoInitialize()
    except Exception:
        pass
    try:
        res = render_infinite_exclusive(wav_path, volume, stop_event)
        if stop_event.is_set():
            return
        log("exclusive returned %r; falling to shared" % res)
    except Exception as e:
        log("exclusive failed %r; falling to shared MCI" % e)
    if stop_event.is_set():
        return
    try:
        render_infinite_shared_mci(wav_path, volume, stop_event)
        if stop_event.is_set():
            return
    except Exception as e:
        log("shared MCI failed %r; falling to winsound" % e)
    if stop_event.is_set():
        return
    try:
        render_infinite_winsound(wav_path, stop_event)
    except Exception as e:
        log("winsound failed %r" % e)


def _kill_stray_python() -> None:
    """Автоочистка: завершить СТАРЫЕ процессы python/pythonw с тем же скриптом
    (и, по возможности, осиротевшие `_PLAYER_SRC`/`alarm_sound.py`), НЕ убивая
    самого себя, чтобы устройство не было занято `AUDCLNT_E_DEVICE_IN_USE`.
    """
    me = os.getpid()
    self_script = os.path.abspath(__file__).lower()
    needles = ("alarm_infinite_probe.py", "alarm_sound.py", "_player_src", "alarm_launcher.py")
    try:
        import psutil  # type: ignore
        for p in psutil.process_iter(["pid", "name", "cmdline", "exe"]):
            try:
                info = p.info
                pid = info.get("pid")
                name = (info.get("name") or "").lower()
                cmd = " ".join(info.get("cmdline") or []).lower()
                exe = (info.get("exe") or "").lower()
                if pid == me:
                    continue
                if name not in ("python.exe", "pythonw.exe", "python", "pythonw"):
                    continue
                # свой же экземпляр + будильник + лаунчер; не трогаем несвязанный python
                if self_script in cmd or any(n in cmd for n in needles):
                    log("killing stray python pid=%s cmd=%s" % (pid, cmd))
                    p.terminate()
                    try:
                        p.wait(timeout=3)
                    except Exception:
                        p.kill()
                    continue
                # если вообще ничего не понятно из cmdline, но это pythonw нашего venv — оставить
            except Exception:
                continue
        return
    except ImportError:
        pass
    # fallback: taskkill по имени + фильтр по командной строке нельзя без psutil; гасим наши копии по имени скрипта
    try:
        import subprocess
        subprocess.run(
            ["taskkill", "/F", "/IM", "pythonw.exe", "/FI", "WINDOWTITLE eq alarm_infinite_probe*"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def main() -> int:
    _kill_stray_python()
    wav_src = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.environ.get("WINDIR", r"C:\Windows"),
                                                                 "Media", "Alarm01.wav")
    volume = int(sys.argv[2]) if len(sys.argv) > 2 else 90  # ONE volume; set system master; default 90
    try:
        import comtypes
        comtypes.CoInitialize()
    except Exception:
        pass
    try:
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x1 | 0x2)
    except Exception:
        pass
    try:
        _REASON = type("_REASON", (ctypes.Structure,), {"_fields_": [("Version", ctypes.c_ulong),
                       ("Flags", ctypes.c_ulong), ("Reason", ctypes.c_wchar_p)]})
        rc = _REASON(0, 1, "alarm probe")
        h = ctypes.windll.kernel32.PowerCreateRequest(ctypes.byref(rc))
        if h:
            ctypes.windll.kernel32.PowerSetRequest(h, 1)
    except Exception:
        pass

    tmp_wav = os.path.join(os.path.dirname(LOG), "_probe.wav")
    try:
        wav_path = _to_wav(wav_src, tmp_wav)
    except Exception as e:
        log("decode failed %r; using raw %s" % (e, wav_src))
        wav_path = wav_src
    log("start probe wav=%s volume=%s; remember system volume -> set %s%% -> restore on key" % (wav_path, volume, volume))

    # remember current system volume + mute; set to 90%; unmute; restore at end
    ep = None
    prev_scalar = None
    prev_muted = None
    try:
        target = max(0, min(100, volume)) / 100.0
        ep, prev_scalar, prev_muted = _remember_and_set_volume(target)
        log("system volume remembered old=%.3f muted=%s -> set %.2f (single volume; restore later)" % (prev_scalar, prev_muted, target))
    except Exception as e:
        log("system volume control failed %r (continuing; no own volume scaling)" % e)

    stop_event = threading.Event()
    t = threading.Thread(target=_render_worker, args=(wav_path, volume, stop_event), daemon=True)
    t.start()
    try:
        _wait_any_key()  # any key in console finishes
    except KeyboardInterrupt:
        pass
    finally:
        stop_event.set()
    t.join(timeout=3)

    if ep is not None and prev_scalar is not None:
        try:
            _restore_volume(ep, prev_scalar, prev_muted)
            log("system volume restored old=%.3f muted=%s" % (prev_scalar, prev_muted))
        except Exception as e:
            log("volume restore failed %r" % e)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
