import array
import asyncio
import ctypes
from ctypes import wintypes
import difflib
import hashlib
import io
import json
import math
import os
import re
import secrets
import subprocess
import threading
import time
import wave

if os.name == "nt":
    import winreg
else:
    winreg = None

from net_utils import detect_local_proxy
from tools import TEMP_DIR

try:
    import certifi
    os.environ["SSL_CERT_FILE"] = certifi.where()
    os.environ["REQUESTS_CA_BUNDLE"] = certifi.where()
except Exception:
    pass

try:
    import edge_tts
except Exception:
    edge_tts = None

try:
    import speech_recognition as sr
except Exception:
    sr = None

try:
    import winsound
except Exception:
    winsound = None

_MAX_PTT_SECONDS = 30.0

VK_MAP = {
    "CTRL": 0x11,
    "CONTROL": 0x11,
    "ALT": 0x12,
    "SHIFT": 0x10,
    "WIN": 0x5B,
    "SPACE": 0x20,
    "TAB": 0x09,
    "ENTER": 0x0D,
    "CAPSLOCK": 0x14,
    "CAPS": 0x14,
    "INSERT": 0x2D,
    "DELETE": 0x2E,
    "HOME": 0x24,
    "END": 0x23,
    "PAGEUP": 0x21,
    "PAGEDOWN": 0x22,
    "UP": 0x26,
    "DOWN": 0x28,
    "LEFT": 0x25,
    "RIGHT": 0x27,
    "MOUSE4": 0x05,
    "MOUSE5": 0x06,
    "XBUTTON1": 0x05,
    "XBUTTON2": 0x06,
    "~": 0xC0,
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    "\\": 0xDC,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
}

SLANG_ALIASES = {
    "стим": "steam",
    "стрим": "steam",
    "стиму": "steam",
    "дискорд": "discord",
    "дс": "discord",
    "телеграм": "telegram",
    "телегу": "telegram",
    "телега": "telegram",
    "тг": "telegram",
    "спотифай": "spotify",
    "обс": "obs studio",
    "обс студио": "obs studio",
    "фотошоп": "photoshop",
    "премьер": "premiere",
    "афтер эффектс": "after effects",
    "блендер": "blender",
    "вс код": "visual studio code",
    "визуал студио": "visual studio",
    "эпик": "epic games",
    "эпик геймс": "epic games",
    "хром": "chrome",
    "гугл хром": "chrome",
    "яндекс": "yandex",
    "яндекс браузер": "yandex",
    "опера": "opera",
    "оперу": "opera",
    "фаерфокс": "firefox",
    "ворд": "word",
    "эксель": "excel",
    "пауэрпоинт": "powerpoint",
    "торрент": "qbittorrent",
    "кьюбитторрент": "qbittorrent",
    "мюторрент": "utorrent",
    "винрар": "winrar",
    "7зип": "7-zip",
    "нвидиа": "nvidia",
    "фигма": "figma",
    "ноушен": "notion",
    "зум": "zoom",
    "скайп": "skype",
    "анидеск": "anydesk",
    "тимвьювер": "teamviewer",
    "вайбер": "viber",
    "ватсап": "whatsapp",
    "бимка": "beamng",
    "бимку": "beamng",
    "бим энджи": "beamng",
    "бимка драйв": "beamng",
    "кс": "counter-strike",
    "кс го": "counter-strike",
    "кс 2": "counter-strike",
    "кс2": "counter-strike",
    "контра": "counter-strike",
    "контру": "counter-strike",
    "контр страйк": "counter-strike",
    "дота": "dota 2",
    "доту": "dota 2",
    "дота 2": "dota 2",
    "дотка": "dota 2",
    "майн": "minecraft",
    "майнкрафт": "minecraft",
    "гта": "grand theft auto",
    "гта 5": "grand theft auto v",
    "ведьмак": "witcher",
    "ведьмака": "witcher",
    "киберпанк": "cyberpunk",
    "фортнайт": "fortnite",
    "валорант": "valorant",
    "апекс": "apex legends",
    "раст": "rust",
    "тарков": "escape from tarkov",
    "геншин": "genshin impact",
    "роблокс": "roblox",
    "террария": "terraria",
    "сабнавтика": "subnautica",
    "танки": "world of tanks",
    "мир танков": "world of tanks",
}

WEB_SHORTCUTS = {
    "ютуб": ("YouTube", "https://youtube.com"),
    "youtube": ("YouTube", "https://youtube.com"),
    "вк": ("ВКонтакте", "https://vk.com"),
    "вконтакте": ("ВКонтакте", "https://vk.com"),
    "vk": ("ВКонтакте", "https://vk.com"),
    "браузер": ("Браузер", "https://google.com"),
    "гугл": ("Google", "https://google.com"),
    "твич": ("Twitch", "https://twitch.tv"),
    "twitch": ("Twitch", "https://twitch.tv"),
    "гитхаб": ("GitHub", "https://github.com"),
    "github": ("GitHub", "https://github.com"),
}

_CYR_TO_LAT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo",
    "ж": "zh", "з": "z", "и": "i", "й": "y", "к": "k", "л": "l", "м": "m",
    "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u",
    "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch",
    "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}

_TTS_PROC = None
_TTS_LOCK = threading.Lock()
_TTS_GEN_ID = 0
_TTS_CACHE_DIR = os.path.join(TEMP_DIR, "jarvis_tts_cache")


def _make_tone_wav(freq: float, dur_ms: int, vol: float = 0.16) -> bytes:
    rate = 22050
    n = int(rate * dur_ms / 1000.0)
    samples = array.array("h")
    for i in range(n):
        env = math.sin(math.pi * i / max(1, n))
        val = int(32767 * vol * env * math.sin(2.0 * math.pi * freq * i / rate))
        samples.append(max(-32767, min(32767, val)))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(samples.tobytes())
    return buf.getvalue()


_TONE_START = _make_tone_wav(680.0, 55, 0.14)
_TONE_STOP = _make_tone_wav(520.0, 55, 0.14)


def play_ui_tone(wav_data: bytes):
    if winsound is not None:
        try:
            winsound.PlaySound(wav_data, winsound.SND_MEMORY | winsound.SND_ASYNC)
        except Exception:
            pass


def normalize_wav_pcm(wav_bytes: bytes) -> bytes:
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            ch = wf.getnchannels()
            sw = wf.getsampwidth()
            fr = wf.getframerate()
            frames = wf.readframes(wf.getnframes())
        if sw != 2 or not frames:
            return wav_bytes
        samples = array.array("h")
        samples.frombytes(frames)
        if ch > 1:
            samples = array.array("h", samples[::ch])
        peak = max((abs(s) for s in samples), default=0)
        if 80 < peak < 24000:
            gain = min(14.0, 26000.0 / peak)
            samples = array.array("h", (max(-32767, min(32767, int(s * gain))) for s in samples))
        out = io.BytesIO()
        with wave.open(out, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(fr)
            wf.writeframes(samples.tobytes())
        return out.getvalue()
    except Exception:
        return wav_bytes


def phonetic_key(text: str) -> str:
    s = str(text or "").lower().strip()
    out = "".join(_CYR_TO_LAT.get(ch, ch) for ch in s)
    out = re.sub(r"[^a-z0-9]+", " ", out).strip()
    out = out.replace("ph", "f").replace("ck", "k").replace("oo", "u").replace("ee", "i").replace("ea", "i")
    out = out.replace("w", "v").replace("c", "k").replace("x", "ks")
    return re.sub(r"\s+", " ", out).strip()


def parse_ptt_vks(combo: str) -> list[int]:
    vks: list[int] = []
    for raw in str(combo or "").split("+"):
        tok = raw.strip().upper()
        if not tok:
            continue
        if tok in VK_MAP:
            vks.append(VK_MAP[tok])
        elif len(tok) == 1 and ("A" <= tok <= "Z" or "0" <= tok <= "9"):
            vks.append(ord(tok))
        elif tok.startswith("F") and tok[1:].isdigit() and 1 <= int(tok[1:]) <= 24:
            vks.append(0x6F + int(tok[1:]))
    return vks


def _prune_tts_cache(max_files: int = 180) -> None:
    try:
        if not os.path.isdir(_TTS_CACHE_DIR):
            return
        files = [
            os.path.join(_TTS_CACHE_DIR, fn)
            for fn in os.listdir(_TTS_CACHE_DIR)
            if fn.endswith(".mp3")
        ]
        if len(files) <= max_files:
            return
        files.sort(key=lambda p: os.path.getmtime(p))
        for stale in files[: len(files) - max_files]:
            try:
                os.remove(stale)
            except OSError:
                pass
    except OSError:
        pass


def _play_audio_file_ps_fallback(file_path: str):
    global _TTS_PROC
    cf = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    ps = (
        "Add-Type -AssemblyName PresentationCore; "
        "$mp = New-Object System.Windows.Media.MediaPlayer; "
        f"$mp.Open([Uri]{json.dumps(os.path.abspath(file_path))}); "
        "$mp.Volume = 1.0; "
        "$mp.Play(); "
        "$t = 0; "
        "while (-not $mp.NaturalDuration.HasTimeSpan -and $t -lt 30) { Start-Sleep -Milliseconds 30; $t++ }; "
        "if ($mp.NaturalDuration.HasTimeSpan) { "
        "  $ms = [int]$mp.NaturalDuration.TimeSpan.TotalMilliseconds + 120; "
        "  Start-Sleep -Milliseconds $ms; "
        "} else { Start-Sleep -Seconds 2 }; "
        "$mp.Stop(); $mp.Close();"
    )
    with _TTS_LOCK:
        if _TTS_PROC is not None and _TTS_PROC.poll() is None:
            try:
                _TTS_PROC.kill()
            except Exception:
                pass
        _TTS_PROC = subprocess.Popen(["powershell", "-NoProfile", "-Command", ps], creationflags=cf)


def _play_audio_file(file_path: str):
    global _TTS_GEN_ID, _TTS_PROC
    abs_path = os.path.abspath(file_path)
    with _TTS_LOCK:
        _TTS_GEN_ID += 1
        my_gen = _TTS_GEN_ID
        if _TTS_PROC is not None and _TTS_PROC.poll() is None:
            try:
                _TTS_PROC.kill()
            except Exception:
                pass
            _TTS_PROC = None

    def _mci_worker():
        alias = f"kasper_tts_{my_gen}"
        try:
            winmm = ctypes.WinDLL("winmm")
            winmm.mciSendStringW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.UINT, wintypes.HANDLE]
            winmm.mciSendStringW.restype = wintypes.DWORD

            err = winmm.mciSendStringW(f'open "{abs_path}" type mpegvideo alias {alias}', None, 0, None)
            if err != 0:
                _play_audio_file_ps_fallback(abs_path)
                return

            err_play = winmm.mciSendStringW(f"play {alias}", None, 0, None)
            if err_play != 0:
                winmm.mciSendStringW(f"close {alias}", None, 0, None)
                _play_audio_file_ps_fallback(abs_path)
                return

            status_buf = ctypes.create_unicode_buffer(64)
            deadline = time.time() + 20.0
            while time.time() < deadline:
                with _TTS_LOCK:
                    cur_gen = _TTS_GEN_ID
                if cur_gen != my_gen:
                    break
                winmm.mciSendStringW(f"status {alias} mode", status_buf, 64, None)
                if status_buf.value.strip().lower() not in ("playing", "seeking"):
                    break
                time.sleep(0.04)

            winmm.mciSendStringW(f"stop {alias}", None, 0, None)
            winmm.mciSendStringW(f"close {alias}", None, 0, None)
        except Exception:
            _play_audio_file_ps_fallback(abs_path)

    threading.Thread(target=_mci_worker, daemon=True).start()


def _speak_winrt_male(clean: str):
    cf = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    ps = (
        "$txt = " + json.dumps(clean[:300], ensure_ascii=False) + "; "
        "try { "
        "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
        "$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]; "
        "Function Await($WinRtTask, $ResultType) { "
        "  $asTask = $asTaskGeneric.MakeGenericMethod($ResultType); "
        "  $netTask = $asTask.Invoke($null, @($WinRtTask)); "
        "  $netTask.Wait(-1) | Out-Null; "
        "  $netTask.Result "
        "}; "
        "[Windows.Media.SpeechSynthesis.SpeechSynthesizer, Windows.Media.SpeechSynthesis, ContentType=WindowsRuntime] | Out-Null; "
        "$synth = New-Object Windows.Media.SpeechSynthesis.SpeechSynthesizer; "
        "$male = $synth.AllVoices | Where-Object { $_.Language -like 'ru*' -and $_.Gender -eq 'Male' } | Select-Object -First 1; "
        "if ($male) { $synth.Voice = $male }; "
        "$synth.Options.SpeakingRate = 1.25; "
        "$synth.Options.AudioPitch = 0.92; "
        "$stream = Await ($synth.SynthesizeTextToStreamAsync($txt)) ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream]); "
        "$dr = New-Object Windows.Storage.Streams.DataReader($stream.GetInputStreamAt(0)); "
        "$len = [uint32]$stream.Size; "
        "$null = Await ($dr.LoadAsync($len)) ([uint32]); "
        "$bytes = New-Object byte[] $len; "
        "$dr.ReadBytes($bytes); "
        "$ms = New-Object System.IO.MemoryStream(,$bytes); "
        "$sp = New-Object System.Media.SoundPlayer($ms); "
        "$sp.PlaySync(); "
        "} catch { "
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "$s.Rate = 2; "
        "$s.Speak($txt); "
        "}"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=15, creationflags=cf)
    except Exception:
        pass


def _synthesize_edge_to_file(clean: str, out_path: str, voice: str = "ru-RU-DmitryNeural", rate: str = "+18%", pitch: str = "-4Hz") -> bool:
    if edge_tts is None:
        return False

    async def _run(proxy_url: str | None):
        comm = edge_tts.Communicate(clean[:450], voice=voice, rate=rate, pitch=pitch, proxy=proxy_url)
        await comm.save(out_path)

    proxy = detect_local_proxy(timeout=0.08) or None
    for p_cand in ([None, proxy] if proxy else [None]):
        try:
            asyncio.run(_run(p_cand))
            if os.path.isfile(out_path) and os.path.getsize(out_path) > 150:
                return True
        except Exception as e:
            try:
                os.makedirs(TEMP_DIR, exist_ok=True)
                with open(os.path.join(TEMP_DIR, "jarvis_tts_err.log"), "a", encoding="utf-8") as lf:
                    lf.write(f"[{time.strftime('%H:%M:%S')}] edge_tts error (proxy={p_cand}): {e}\n")
            except Exception:
                pass
    return False


def speak_jarvis_win(text: str, voice: str = "ru-RU-DmitryNeural", rate: str = "+18%", pitch: str = "-4Hz"):
    clean = re.sub(r"[^А-Яа-яЁёA-Za-z0-9\s.,!?-]", " ", str(text or "")).strip()
    if not clean:
        return

    def _worker():
        os.makedirs(_TTS_CACHE_DIR, exist_ok=True)
        h = hashlib.md5(f"{voice}|{rate}|{pitch}|{clean}".encode("utf-8")).hexdigest()
        cached_mp3 = os.path.abspath(os.path.join(_TTS_CACHE_DIR, f"{h}.mp3"))

        if os.path.isfile(cached_mp3) and os.path.getsize(cached_mp3) > 150:
            try:
                os.utime(cached_mp3, None)
            except OSError:
                pass
            _play_audio_file(cached_mp3)
            return

        if _synthesize_edge_to_file(clean, cached_mp3, voice=voice, rate=rate, pitch=pitch):
            _prune_tts_cache()
            _play_audio_file(cached_mp3)
            return

        _speak_winrt_male(clean)

    threading.Thread(target=_worker, daemon=True).start()


def prewarm_jarvis_phrases():
    def _bg():
        os.makedirs(_TTS_CACHE_DIR, exist_ok=True)
        phrases = ["Сделал громче", "Сделал тише", "Звук переключён", "Свернул окна", "Открываю Steam", "Открываю Telegram", "Открываю Discord"]
        for ph in phrases:
            h = hashlib.md5(f"ru-RU-DmitryNeural|+18%|-4Hz|{ph}".encode("utf-8")).hexdigest()
            dst = os.path.abspath(os.path.join(_TTS_CACHE_DIR, f"{h}.mp3"))
            if not os.path.isfile(dst):
                _synthesize_edge_to_file(ph, dst)

    threading.Thread(target=_bg, daemon=True).start()


def launch_target(kind: str, target: str) -> bool:
    cf = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        if kind in ("file", "exe", "uri"):
            os.startfile(target)
            return True
        if kind == "uwp":
            subprocess.Popen(["explorer.exe", target], creationflags=cf)
            return True
    except Exception:
        try:
            subprocess.Popen(["cmd", "/c", "start", "", target], creationflags=cf)
            return True
        except Exception:
            return False
    return False


class AppIndexer:
    def __init__(self):
        self.apps: list[dict] = []
        self._lock = threading.Lock()
        self._refresh_lock = threading.Lock()
        self._refreshing = False
        self._last_scan = 0.0

    def get_apps(self) -> list[dict]:
        with self._lock:
            cached = list(self.apps)
            stale = (time.time() - self._last_scan) > 300
        if not cached:
            self.refresh()
            with self._lock:
                return list(self.apps)
        if stale:
            self.refresh_async()
        return cached

    def refresh_async(self):
        with self._refresh_lock:
            if self._refreshing:
                return
            self._refreshing = True

        def _bg():
            try:
                self.refresh()
            finally:
                with self._refresh_lock:
                    self._refreshing = False

        threading.Thread(target=_bg, daemon=True).start()

    def refresh(self):
        if winreg is None:
            return
        found: dict[str, dict] = {}
        skip_words = ("uninstall", "удалить", "деинсталл", "readme", "справка", "help", "manual", "redistributable", "sdk", "driver", "update for")

        def add_app(name: str, kind: str, target: str, priority: int):
            clean_name = re.sub(r"\s+", " ", str(name or "")).strip()
            if len(clean_name) < 2 or not target:
                return
            low = clean_name.lower()
            if any(w in low for w in skip_words):
                return
            norm = re.sub(r"[^а-яёa-z0-9]+", " ", low).strip()
            if not norm:
                return
            prev = found.get(norm)
            if prev is None or priority > prev["priority"]:
                found[norm] = {
                    "name": clean_name,
                    "norm": norm,
                    "phonetic": phonetic_key(clean_name),
                    "kind": kind,
                    "target": target,
                    "priority": priority,
                }

        try:
            steam_path = ""
            for root, sub in [(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"), (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam")]:
                try:
                    with winreg.OpenKey(root, sub) as k:
                        val, _ = winreg.QueryValueEx(k, "SteamPath")
                        if val and os.path.isdir(val):
                            steam_path = os.path.normpath(val)
                            break
                except OSError:
                    pass
            if steam_path:
                add_app("Steam", "uri", "steam://open/main", 10)
                libs = {steam_path}
                vdf = os.path.join(steam_path, "steamapps", "libraryfolders.vdf")
                if os.path.isfile(vdf):
                    with open(vdf, "r", encoding="utf-8", errors="ignore") as f:
                        for m in re.finditer(r'"path"\s+"([^"]+)"', f.read()):
                            p = os.path.normpath(m.group(1).replace("\\\\", "\\"))
                            if os.path.isdir(p):
                                libs.add(p)
                for lib in libs:
                    sa = os.path.join(lib, "steamapps")
                    if not os.path.isdir(sa):
                        continue
                    for fn in os.listdir(sa):
                        if fn.startswith("appmanifest_") and fn.endswith(".acf"):
                            try:
                                with open(os.path.join(sa, fn), "r", encoding="utf-8", errors="ignore") as f:
                                    raw = f.read()
                                aid = re.search(r'"appid"\s+"(\d+)"', raw)
                                nm = re.search(r'"name"\s+"([^"]+)"', raw)
                                if aid and nm:
                                    add_app(nm.group(1), "uri", f"steam://rungameid/{aid.group(1)}", 9)
                            except OSError:
                                pass
        except Exception:
            pass

        epic_dir = r"C:\ProgramData\Epic\EpicGamesLauncher\Data\Manifests"
        if os.path.isdir(epic_dir):
            try:
                for fn in os.listdir(epic_dir):
                    if fn.endswith(".item"):
                        try:
                            with open(os.path.join(epic_dir, fn), "r", encoding="utf-8", errors="ignore") as f:
                                item = json.load(f)
                            dname = item.get("DisplayName")
                            ns = item.get("CatalogNamespace")
                            cid = item.get("CatalogItemId")
                            aname = item.get("AppName")
                            if dname and ns and cid and aname:
                                uri = f"com.epicgames.launcher://apps/{ns}%3A{cid}%3A{aname}?action=launch&silent=true"
                                add_app(dname, "uri", uri, 9)
                        except Exception:
                            pass
            except OSError:
                pass

        shortcut_dirs = [
            os.path.expandvars(r"%USERPROFILE%\Desktop"),
            os.path.expandvars(r"%PUBLIC%\Desktop"),
            os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs"),
            os.path.expandvars(r"%PROGRAMDATA%\Microsoft\Windows\Start Menu\Programs"),
        ]
        for base_dir in shortcut_dirs:
            if not os.path.isdir(base_dir):
                continue
            for root, _, files in os.walk(base_dir):
                for fn in files:
                    ext = os.path.splitext(fn)[1].lower()
                    if ext in (".lnk", ".url"):
                        add_app(os.path.splitext(fn)[0], "file", os.path.join(root, fn), 8)

        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(hive, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths") as base_k:
                    i = 0
                    while True:
                        try:
                            sub_name = winreg.EnumKey(base_k, i)
                            i += 1
                            with winreg.OpenKey(base_k, sub_name) as sk:
                                exe_val, _ = winreg.QueryValueEx(sk, "")
                                exe_clean = str(exe_val or "").strip().strip('"')
                                if exe_clean and os.path.isfile(exe_clean):
                                    add_app(os.path.splitext(sub_name)[0], "exe", exe_clean, 7)
                        except OSError:
                            break
            except OSError:
                pass

        uninst_paths = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        ]
        for hive, reg_path in uninst_paths:
            try:
                with winreg.OpenKey(hive, reg_path) as uk:
                    i = 0
                    while True:
                        try:
                            sub_name = winreg.EnumKey(uk, i)
                            i += 1
                            with winreg.OpenKey(uk, sub_name) as sk:
                                try:
                                    sys_comp, _ = winreg.QueryValueEx(sk, "SystemComponent")
                                    if int(sys_comp) == 1:
                                        continue
                                except Exception:
                                    pass
                                dname, _ = winreg.QueryValueEx(sk, "DisplayName")
                                dname = str(dname or "").strip()
                                if not dname:
                                    continue
                                exe_path = ""
                                try:
                                    dicon, _ = winreg.QueryValueEx(sk, "DisplayIcon")
                                    cand = re.sub(r",\s*-?\d+$", "", str(dicon or "").strip()).strip('"')
                                    if cand.lower().endswith(".exe") and os.path.isfile(cand) and "unins" not in cand.lower():
                                        exe_path = cand
                                except OSError:
                                    pass
                                if not exe_path:
                                    try:
                                        iloc, _ = winreg.QueryValueEx(sk, "InstallLocation")
                                        iloc = str(iloc or "").strip().strip('"')
                                        if iloc and os.path.isdir(iloc):
                                            exes = [
                                                os.path.join(iloc, f)
                                                for f in os.listdir(iloc)
                                                if f.lower().endswith(".exe") and not any(x in f.lower() for x in ("unins", "setup", "install", "crash", "report", "update"))
                                            ]
                                            if len(exes) == 1:
                                                exe_path = exes[0]
                                    except OSError:
                                        pass
                                if exe_path:
                                    add_app(dname, "exe", exe_path, 6)
                        except OSError:
                            break
            except OSError:
                pass

        try:
            ps = "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if proc.returncode == 0 and proc.stdout.strip():
                items = json.loads(proc.stdout)
                if isinstance(items, dict):
                    items = [items]
                for it in items:
                    nm = it.get("Name")
                    aid = it.get("AppID")
                    if nm and aid:
                        add_app(nm, "uwp", f"shell:AppsFolder\\{aid}", 5)
        except Exception:
            pass

        with self._lock:
            self.apps = list(found.values())
            self._last_scan = time.time()


APP_INDEXER = AppIndexer()


def _select_active_provider(state: dict) -> dict | None:
    providers = state.get("providers", [])
    active_id = str(state.get("active_provider_id") or "")
    ordered = sorted(
        providers,
        key=lambda p: (0 if str(p.get("id") or "") == active_id else 1),
    )
    for p in ordered:
        if str(p.get("api_key", "")).strip() and str(p.get("base_url", "")).strip():
            return p
    return None


def _llm_pick_app(query: str, apps: list[dict], state: dict, request_fn) -> dict | None:
    if not apps or not state:
        return None
    settings = state.get("settings", {})
    chosen = _select_active_provider(state)
    if not chosen:
        return None

    sample = sorted(apps, key=lambda a: (-int(a.get("priority", 0)), str(a.get("name", "")).lower()))[:160]
    listing = "\n".join(f"{idx}: {a['name']}" for idx, a in enumerate(sample))
    prompt = (
        f"Пользователь попросил открыть программу: «{query}».\n"
        f"Выбери наиболее подходящую программу из списка установленных на ПК. "
        f"Ответь ТОЛЬКО номером строки (одно число) или словом NONE, если ничего не подходит.\n\n{listing}"
    )
    payload = json.dumps({
        "model": chosen.get("selected_model") or "gpt-4o-mini",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.0,
        "max_tokens": 20,
    }).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {chosen['api_key'].strip()}",
        "Content-Type": "application/json",
        "User-Agent": "KasperCodeAgent/4.2",
    }
    url = chosen["base_url"].strip().rstrip("/") + "/chat/completions"
    try:
        with request_fn(url, payload, headers, "POST", timeout=8, settings=settings) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            ans = str(data["choices"][0]["message"]["content"]).strip()
            m = re.search(r"\b(\d+)\b", ans)
            if m:
                idx = int(m.group(1))
                if 0 <= idx < len(sample):
                    return sample[idx]
    except Exception:
        pass
    return None


def match_and_launch_app(raw_target: str, state: dict, request_fn, allow_llm: bool = True) -> tuple[bool, str]:
    q_raw = re.sub(r"^(?:игру|программу|приложение|папку|сайт)\s+", "", raw_target.strip().lower()).strip()
    if not q_raw:
        return False, ""

    if re.match(r"^[a-z0-9.-]+\.(ru|com|org|net|io|tv|gg|me)$", q_raw):
        launch_target("uri", f"https://{q_raw}")
        return True, f"Открываю {q_raw}"

    if q_raw in WEB_SHORTCUTS:
        label, url = WEB_SHORTCUTS[q_raw]
        launch_target("uri", url)
        return True, f"Открываю {label}"

    mapped = SLANG_ALIASES.get(q_raw, q_raw)
    q_phon = phonetic_key(mapped)
    q_norm = re.sub(r"[^а-яёa-z0-9]+", " ", mapped).strip()

    apps = APP_INDEXER.get_apps()
    best_app = None
    best_score = 0.0

    for app in apps:
        score = 0.0
        if q_norm == app["norm"] or (q_phon and q_phon == app["phonetic"]):
            score = 1.0
        elif q_phon and len(q_phon) >= 3 and re.search(r"\b" + re.escape(q_phon) + r"\b", app["phonetic"]):
            score = 0.93
        elif q_norm and len(q_norm) >= 3 and re.search(r"\b" + re.escape(q_norm) + r"\b", app["norm"]):
            score = 0.93
        elif q_phon and len(q_phon) >= 4 and q_phon in app["phonetic"]:
            score = 0.85
        elif q_norm and len(q_norm) >= 4 and q_norm in app["norm"]:
            score = 0.85
        else:
            r1 = difflib.SequenceMatcher(None, q_phon, app["phonetic"]).ratio() if q_phon else 0.0
            r2 = difflib.SequenceMatcher(None, q_norm, app["norm"]).ratio() if q_norm else 0.0
            score = max(r1, r2)

        if score > best_score:
            best_score = score
            best_app = app

    if best_app and best_score >= 0.72:
        if launch_target(best_app["kind"], best_app["target"]):
            return True, f"Открываю {best_app['name']}"

    if allow_llm:
        ai_app = _llm_pick_app(q_raw, apps, state, request_fn)
        if ai_app and launch_target(ai_app["kind"], ai_app["target"]):
            return True, f"Открываю {ai_app['name']}"

    return False, ""


def try_instant_voice_action(raw_text: str, state: dict, request_fn, allow_llm: bool = True) -> tuple[bool, str]:
    clean = re.sub(r"[.!?,]+$", "", str(raw_text or "").strip())
    low = clean.lower()
    low = re.sub(r"^(?:каспер|джарвис|эй каспер|слушай)[,\s]+", "", low).strip()
    if not low:
        return False, ""

    cf = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    def _tap_vk(vk_code: int, times: int = 1):
        u32 = ctypes.windll.user32
        KEYEVENTF_KEYUP = 0x0002
        for _ in range(times):
            u32.keybd_event(vk_code, 0, 0, 0)
            u32.keybd_event(vk_code, 0, KEYEVENTF_KEYUP, 0)

    if re.fullmatch(r"(?:пожалуйста\s+)?(?:выключи\s+звук|без\s+звука|замуть|мут|mute)(?:\s+пожалуйста)?", low):
        _tap_vk(0xAD, 1)
        return True, "Звук переключён"
    if re.fullmatch(r"(?:сделай\s+)?(?:громче|прибавь\s+звук|звук\s+на\s+максимум)", low):
        _tap_vk(0xAF, 6)
        return True, "Сделал громче"
    if re.fullmatch(r"(?:сделай\s+)?(?:тише|убавь\s+звук)", low):
        _tap_vk(0xAE, 6)
        return True, "Сделал тише"
    if re.fullmatch(r"(?:сверни\s+вс[её](?:\s+окна)?|покажи\s+рабочий\s+стол|рабочий\s+стол)", low):
        subprocess.Popen(["powershell", "-NoProfile", "-Command", "(New-Object -ComObject Shell.Application).MinimizeAll()"], creationflags=cf)
        return True, "Свернул окна"
    if re.fullmatch(r"(?:(?:открой|запусти|покажи)\s+)?диспетчер\s+задач", low):
        launch_target("exe", "taskmgr.exe")
        return True, "Открываю диспетчер задач"
    if re.fullmatch(r"(?:(?:открой|запусти|покажи)\s+)?проводник", low):
        launch_target("exe", "explorer.exe")
        return True, "Открываю проводник"

    m = re.match(r"^(?:открой|открыть|запусти|запустить|включи|включить|вруби|подруби|старт|open|run|launch|start)\s+(.+)$", low)
    if not m:
        return False, ""

    return match_and_launch_app(m.group(1), state, request_fn, allow_llm=allow_llm)


def _transcribe_via_whisper(clean_wav: bytes, provider: dict, settings: dict, request_fn) -> str:
    key = str(provider.get("api_key", "")).strip()
    url = str(provider.get("base_url", "")).strip().rstrip("/")
    if not key or not url:
        return ""
    w_model = "whisper-large-v3-turbo" if "groq.com" in url else "whisper-1"
    boundary = f"----KasperPttBoundary{secrets.token_hex(8)}"
    body = bytearray()
    body.extend(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\n{w_model}\r\n"
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"language\"\r\n\r\nru\r\n"
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"ptt.wav\"\r\n"
        f"Content-Type: audio/wav\r\n\r\n".encode("utf-8")
    )
    body.extend(clean_wav)
    body.extend(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    headers = {"Authorization": f"Bearer {key}", "Content-Type": f"multipart/form-data; boundary={boundary}"}
    try:
        with request_fn(f"{url}/audio/transcriptions", bytes(body), headers, "POST", timeout=15, settings=settings) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return str(data.get("text", "")).strip()
    except Exception:
        return ""


def transcribe_wav_candidates(wav_bytes: bytes, state: dict, request_fn) -> tuple[bool, list[str]]:
    if len(wav_bytes) < 2000:
        return False, ["Слишком коротко"]

    clean_wav = normalize_wav_pcm(wav_bytes)
    settings = state.get("settings", {})
    providers = state.get("providers", [])

    for p in providers:
        if str(p.get("api_key", "")).strip() and "groq.com" in str(p.get("base_url", "")):
            txt = _transcribe_via_whisper(clean_wav, p, settings, request_fn)
            if txt:
                return True, [txt]

    if sr is not None:
        try:
            rec = sr.Recognizer()
            with sr.AudioFile(io.BytesIO(clean_wav)) as source:
                audio_data = rec.record(source)
            raw_res = rec.recognize_google(audio_data, language="ru-RU", show_all=True)
            if isinstance(raw_res, dict) and raw_res.get("alternative"):
                alts = [str(a.get("transcript", "")).strip() for a in raw_res["alternative"] if a.get("transcript")]
                if alts:
                    return True, alts
            elif isinstance(raw_res, str) and raw_res.strip():
                return True, [raw_res.strip()]
        except Exception:
            pass

    for p in providers:
        if str(p.get("api_key", "")).strip() and "openai.com" in str(p.get("base_url", "")):
            txt = _transcribe_via_whisper(clean_wav, p, settings, request_fn)
            if txt:
                return True, [txt]

    return False, ["Не удалось распознать речь"]


def _hex_to_colorref(hex_color: str) -> int:
    c = str(hex_color or "#4EE2FF").strip().lstrip("#")
    if len(c) != 6:
        return 0x00FFE24E
    try:
        r = int(c[0:2], 16)
        g = int(c[2:4], 16)
        b = int(c[4:6], 16)
        return r | (g << 8) | (b << 16)
    except ValueError:
        return 0x00FFE24E


class JarvisPushToTalk:
    def __init__(self, state_loader_fn, request_fn, on_chat_prompt_cb, settings_loader_fn=None):
        self.load_state = state_loader_fn
        self.load_settings = settings_loader_fn
        self.request_fn = request_fn
        self.on_chat_prompt_cb = on_chat_prompt_cb
        self.running = True
        self._hud_hwnd = None
        self._hud_wndproc_ref = None
        self._hud_lock = threading.Lock()
        self._hud_state = {"visible": False, "text": "", "color": "#4EE2FF"}
        self._hud_hide_at = 0.0

    def show_hud(self, text: str, color: str = "#4EE2FF", auto_hide_sec: float = 0.0):
        with self._hud_lock:
            self._hud_state = {"visible": True, "text": str(text or ""), "color": color}
            self._hud_hide_at = (time.time() + auto_hide_sec) if auto_hide_sec > 0 else 0.0

    def hide_hud(self):
        with self._hud_lock:
            self._hud_state = {"visible": False, "text": "", "color": "#4EE2FF"}
            self._hud_hide_at = 0.0

    def start(self):
        if os.name != "nt":
            return
        APP_INDEXER.refresh_async()
        prewarm_jarvis_phrases()
        threading.Thread(target=self._hud_thread, daemon=True).start()
        threading.Thread(target=self._ptt_poll_thread, daemon=True).start()

    def stop(self):
        self.running = False
        hwnd = self._hud_hwnd
        if hwnd and os.name == "nt":
            try:
                ctypes.windll.user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
            except Exception:
                pass

    def _hud_thread(self):
        """Pure Win32 topmost HUD window (no tkinter, zero cross-thread Tcl/Tk conflicts)."""
        try:
            user32 = ctypes.windll.user32
            gdi32 = ctypes.windll.gdi32
            kernel32 = ctypes.windll.kernel32
        except Exception:
            return

        WM_DESTROY = 0x0002
        WM_PAINT = 0x000F
        WM_CLOSE = 0x0010
        WM_ERASEBKGND = 0x0014
        WM_TIMER = 0x0113

        WS_POPUP = 0x80000000
        WS_EX_TOPMOST = 0x00000008
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_NOACTIVATE = 0x08000000
        SW_HIDE = 0
        SW_SHOWNOACTIVATE = 4
        DT_CENTER = 0x00000001
        DT_VCENTER = 0x00000004
        DT_SINGLELINE = 0x00000020
        TRANSPARENT = 1

        WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT),
                ("style", wintypes.UINT),
                ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
                ("hIconSm", wintypes.HICON),
            ]

        class PAINTSTRUCT(ctypes.Structure):
            _fields_ = [
                ("hdc", wintypes.HDC),
                ("fErase", wintypes.BOOL),
                ("rcPaint", wintypes.RECT),
                ("fRestore", wintypes.BOOL),
                ("fIncUpdate", wintypes.BOOL),
                ("rgbReserved", ctypes.c_byte * 32),
            ]

        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = ctypes.c_ssize_t
        user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        user32.RegisterClassExW.restype = wintypes.ATOM
        user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
        user32.BeginPaint.restype = wintypes.HDC
        user32.EndPaint.argtypes = [wintypes.HWND, ctypes.POINTER(PAINTSTRUCT)]
        user32.FillRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
        user32.FrameRect.argtypes = [wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.HBRUSH]
        user32.DrawTextW.argtypes = [wintypes.HDC, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT), wintypes.UINT]
        user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.InvalidateRect.argtypes = [wintypes.HWND, ctypes.c_void_p, wintypes.BOOL]
        user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
        user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.DestroyWindow.argtypes = [wintypes.HWND]

        gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
        gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
        gdi32.CreateFontW.argtypes = [
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
            wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR,
        ]
        gdi32.CreateFontW.restype = wintypes.HFONT
        gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        gdi32.SelectObject.restype = wintypes.HGDIOBJ
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
        gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]

        hfont = gdi32.CreateFontW(-15, 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 5, 0, "Consolas")
        bg_brush = gdi32.CreateSolidBrush(_hex_to_colorref("#141418"))

        last_vis = False
        last_key = ("", "")

        def wnd_proc(hwnd, msg, wparam, lparam):
            nonlocal last_vis, last_key
            if msg == WM_ERASEBKGND:
                return 1
            if msg == WM_PAINT:
                ps = PAINTSTRUCT()
                hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
                rc = wintypes.RECT()
                user32.GetClientRect(hwnd, ctypes.byref(rc))
                user32.FillRect(hdc, ctypes.byref(rc), bg_brush)

                with self._hud_lock:
                    cur_text = self._hud_state["text"]
                    cur_color = self._hud_state["color"]

                fg_ref = _hex_to_colorref(cur_color)
                border_brush = gdi32.CreateSolidBrush(fg_ref)
                user32.FrameRect(hdc, ctypes.byref(rc), border_brush)
                gdi32.DeleteObject(border_brush)

                old_font = gdi32.SelectObject(hdc, hfont)
                gdi32.SetBkMode(hdc, TRANSPARENT)
                gdi32.SetTextColor(hdc, fg_ref)
                user32.DrawTextW(hdc, cur_text, -1, ctypes.byref(rc), DT_CENTER | DT_VCENTER | DT_SINGLELINE)
                gdi32.SelectObject(hdc, old_font)
                user32.EndPaint(hwnd, ctypes.byref(ps))
                return 0
            if msg == WM_TIMER:
                if not self.running:
                    user32.DestroyWindow(hwnd)
                    return 0
                with self._hud_lock:
                    if self._hud_hide_at and time.time() >= self._hud_hide_at:
                        self._hud_state = {"visible": False, "text": "", "color": "#4EE2FF"}
                        self._hud_hide_at = 0.0
                    vis = self._hud_state["visible"]
                    cur_key = (self._hud_state["text"], self._hud_state["color"])

                if vis:
                    if not last_vis:
                        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
                        last_vis = True
                    if cur_key != last_key:
                        last_key = cur_key
                        user32.InvalidateRect(hwnd, None, False)
                elif last_vis:
                    user32.ShowWindow(hwnd, SW_HIDE)
                    last_vis = False
                return 0
            if msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.KillTimer(hwnd, 1)
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._hud_wndproc_ref = WNDPROC(wnd_proc)
        hinst = kernel32.GetModuleHandleW(None)
        cls_name = f"KasperJarvisHud_{secrets.token_hex(4)}"

        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._hud_wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        atom = user32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            gdi32.DeleteObject(bg_brush)
            gdi32.DeleteObject(hfont)
            return

        sw = user32.GetSystemMetrics(0) or 1366
        w, h = 420, 42
        x = (sw - w) // 2
        hwnd = user32.CreateWindowExW(
            WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
            cls_name,
            "KasperHUD",
            WS_POPUP,
            x, 16, w, h,
            None, None, hinst, None,
        )
        if not hwnd:
            gdi32.DeleteObject(bg_brush)
            gdi32.DeleteObject(hfont)
            user32.UnregisterClassW(cls_name, hinst)
            return

        self._hud_hwnd = hwnd
        user32.SetTimer(hwnd, 1, 45, None)

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

        gdi32.DeleteObject(bg_brush)
        gdi32.DeleteObject(hfont)
        user32.UnregisterClassW(cls_name, hinst)
        self._hud_hwnd = None

    def _ptt_poll_thread(self):
        user32 = ctypes.windll.user32
        winmm = ctypes.WinDLL("winmm")
        winmm.mciSendStringW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.UINT, wintypes.HANDLE]
        winmm.mciSendStringW.restype = wintypes.DWORD

        wav_path = os.path.abspath(os.path.join(TEMP_DIR, "jarvis_ptt.wav"))
        recording = False
        rec_started_at = 0.0
        wait_release = False
        cached_enabled = True
        cached_vks = parse_ptt_vks("Ctrl+Space")
        last_cfg_sync = 0.0

        while self.running:
            now = time.time()
            if (now - last_cfg_sync) >= 0.8:
                try:
                    cfg_sync = self.load_settings() if callable(self.load_settings) else self.load_state().get("settings", {})
                    cached_enabled = bool(cfg_sync.get("enable_jarvis_ptt", True))
                    cached_vks = parse_ptt_vks(cfg_sync.get("jarvis_ptt_hotkey", "Ctrl+Space"))
                except Exception:
                    pass
                last_cfg_sync = now

            if not cached_enabled:
                if recording:
                    winmm.mciSendStringW("close ptt_rec", None, 0, None)
                    recording = False
                    self.hide_hud()
                wait_release = False
                time.sleep(0.25)
                continue

            if not cached_vks:
                time.sleep(0.25)
                continue

            pressed = all((user32.GetAsyncKeyState(vk) & 0x8000) != 0 for vk in cached_vks)
            if not pressed:
                wait_release = False

            timed_out = recording and ((now - rec_started_at) >= _MAX_PTT_SECONDS)

            if pressed and not recording and not wait_release:
                os.makedirs(TEMP_DIR, exist_ok=True)
                try:
                    if os.path.exists(wav_path):
                        os.remove(wav_path)
                except OSError:
                    pass
                winmm.mciSendStringW("close ptt_rec", None, 0, None)
                err = winmm.mciSendStringW("open new Type waveaudio Alias ptt_rec", None, 0, None)
                if err == 0:
                    winmm.mciSendStringW("set ptt_rec bitspersample 16", None, 0, None)
                    winmm.mciSendStringW("set ptt_rec channels 1", None, 0, None)
                    winmm.mciSendStringW("set ptt_rec samplespersec 44100", None, 0, None)
                    winmm.mciSendStringW("record ptt_rec", None, 0, None)
                    recording = True
                    rec_started_at = now
                    play_ui_tone(_TONE_START)
                    self.show_hud("Говори... (отпусти для запуска)", "#F26464")
                else:
                    self.show_hud("Микрофон не найден", "#F26464", auto_hide_sec=2.0)
                    time.sleep(0.6)

            elif (not pressed or timed_out) and recording:
                recording = False
                if timed_out:
                    wait_release = True
                play_ui_tone(_TONE_STOP)
                self.show_hud("Обрабатываю...", "#F5A623")
                time.sleep(0.24)
                winmm.mciSendStringW("stop ptt_rec", None, 0, None)
                winmm.mciSendStringW(f'save ptt_rec "{wav_path}"', None, 0, None)
                winmm.mciSendStringW("close ptt_rec", None, 0, None)

                wav_bytes = b""
                if os.path.exists(wav_path):
                    try:
                        with open(wav_path, "rb") as f:
                            wav_bytes = f.read()
                    except OSError:
                        pass

                fresh_state = self.load_state()
                threading.Thread(
                    target=self._handle_recorded_audio,
                    args=(wav_bytes, fresh_state),
                    daemon=True,
                ).start()

            time.sleep(0.025)

        if recording:
            try:
                winmm.mciSendStringW("close ptt_rec", None, 0, None)
            except Exception:
                pass

    def _handle_recorded_audio(self, wav_bytes: bytes, state: dict):
        if len(wav_bytes) < 2000:
            self.hide_hud()
            return

        ok, candidates = transcribe_wav_candidates(wav_bytes, state, self.request_fn)
        if not ok:
            self.show_hud(f"Ошибка: {candidates[0]}", "#F26464", auto_hide_sec=2.0)
            return

        for cand in candidates:
            handled, reply = try_instant_voice_action(cand, state, self.request_fn, allow_llm=False)
            if handled:
                self.show_hud(f"> {reply}", "#5BD68D", auto_hide_sec=2.0)
                if state.get("settings", {}).get("jarvis_tts", True):
                    speak_jarvis_win(reply)
                return

        primary = candidates[0]
        handled, reply = try_instant_voice_action(primary, state, self.request_fn, allow_llm=True)
        if handled:
            self.show_hud(f"> {reply}", "#5BD68D", auto_hide_sec=2.0)
            if state.get("settings", {}).get("jarvis_tts", True):
                speak_jarvis_win(reply)
            return

        self.show_hud(f"Чат: {primary[:36]}", "#4EE2FF", auto_hide_sec=1.6)
        self.on_chat_prompt_cb(primary)
