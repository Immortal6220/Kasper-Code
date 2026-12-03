import base64
import ctypes
from ctypes import wintypes
import hashlib
import hmac
import inspect
import json
import os
import re
import secrets
import shutil
import socket
import struct
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

COMMON_LOCAL_PROXY_PORTS = (10808, 2080, 7890, 10809, 1080)
_SMART_IPV4_ENABLED = True
_ORIG_GETADDRINFO = socket.getaddrinfo
_LOCAL_HOSTS = {"", "localhost", "127.0.0.1", "::1", "0.0.0.0", "ip6-localhost", "ip6-loopback"}


def _smart_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    h_norm = (host.decode("utf-8", "ignore") if isinstance(host, bytes) else str(host or "")).strip().lower()
    is_local = h_norm in _LOCAL_HOSTS
    fam = socket.AF_INET if (_SMART_IPV4_ENABLED and not is_local) else family
    return _ORIG_GETADDRINFO(host, port, fam, type, proto, flags)


socket.getaddrinfo = _smart_getaddrinfo


def detect_local_proxy() -> str:
    for port in COMMON_LOCAL_PROXY_PORTS:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.12):
                return f"http://127.0.0.1:{port}"
        except OSError:
            continue
    return ""


def _probe_tcp(url: str, probe_timeout: float = 5.0) -> None:
    parsed = urllib.parse.urlparse(url)
    host = parsed.hostname
    if not host:
        return
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    with socket.create_connection((host, port), timeout=probe_timeout):
        pass


def open_smart_request(url: str, data: bytes | None, headers: dict, method: str, timeout: int = 180, settings: dict | None = None):
    cfg = settings or {}
    if not cfg.get("enable_smart_bypass", True):
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        return urllib.request.urlopen(req, timeout=timeout)

    px = str(cfg.get("proxy_url", "")).strip() or detect_local_proxy()
    if px:
        if "://" not in px:
            px = "http://" + px
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({"http": px, "https": px}))
            req_px = urllib.request.Request(url, data=data, headers=headers, method=method)
            return opener.open(req_px, timeout=timeout)
        except urllib.error.HTTPError as px_http:
            if px_http.code not in (403, 451, 502, 503, 504):
                raise
        except Exception:
            pass

    relay = str(cfg.get("nim_relay_url", "")).strip().rstrip("/")
    if relay and "integrate.api.nvidia.com/v1" in url:
        if not relay.startswith(("http://", "https://")):
            relay = "https://" + relay
        if not relay.endswith("/v1"):
            relay += "/v1"
        relay_url = url.replace("https://integrate.api.nvidia.com/v1", relay)
        req_relay = urllib.request.Request(relay_url, data=data, headers=headers, method=method)
        return urllib.request.urlopen(req_relay, timeout=timeout)

    _probe_tcp(url, probe_timeout=5.0)
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    return urllib.request.urlopen(req, timeout=timeout)


def show_native_error(msg: str):
    try:
        ctypes.windll.user32.MessageBoxW(0, msg, "Kasper Code — Ошибка запуска", 0x10)
    except Exception:
        print(msg)


def _global_excepthook(exc_type, exc_value, exc_tb):
    err_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    show_native_error(err_text[-3500:])


sys.excepthook = _global_excepthook

try:
    from circle_search import GlobalHotkeyManager, capture_circle_region
    from telegram_bot import TelegramBridge
    from tools import (
        BACKUP_DIR,
        BASE_DIR,
        DEFAULT_PROJECTS_DIR,
        EXPORT_DIR,
        PLUGINS_DIR,
        build_folder_tree,
        capture_screen_data_url,
        delete_plugin_file,
        execute_pc_tool,
        get_manifest_target,
        get_mcp_tools_for_server,
        get_projects_dir,
        index_and_search_local,
        install_plugin_payload,
        is_safe_path_inside,
        list_plugins,
        read_clipboard_text,
        read_memory_text,
        resolve_user_path,
        run_inline_python,
    )
except Exception:
    show_native_error(traceback.format_exc()[-3500:])
    sys.exit(1)

CODE_DIR = os.path.dirname(os.path.abspath(__file__))
BUNDLE_DIR = getattr(sys, "_MEIPASS", CODE_DIR)
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
CHATS_DIR = os.path.join(BASE_DIR, "chats")
THEMES_DIR = os.path.join(BASE_DIR, "themes")
BUILTIN_THEMES_DIR = os.path.join(BUNDLE_DIR, "themes")
os.makedirs(THEMES_DIR, exist_ok=True)
LEGACY_DATA_FILE = os.path.join(BASE_DIR, "kasper_chats.json")
LEGACY_CLAUDE_FILE = os.path.join(BASE_DIR, "claude_chats.json")
ICON_FILE = os.path.join(BASE_DIR, "mascot.ico")
HTML_FILE = os.path.join(BUNDLE_DIR, "index.html")
SESSION_TOKEN = secrets.token_hex(24)

STATE_LOCK = threading.Lock()
_CACHED_STATE = None
_CACHED_CONFIG_MTIME_NS = None
_CACHED_CHAT_HASHES: dict[str, str] = {}

_MAIN_WINDOW = None
_TRAY_CONTROLLER = None
_FORCE_QUIT = False
_PICK_FOLDER_LOCK = threading.Lock()
_CIRCLE_LOCK = threading.Lock()
_PENDING_CIRCLE_IMAGE = ""
_HOTKEY_MGR = None

MASCOT_PALETTE = {
    ".": (0, 0, 0, 0),
    "O": (4, 3, 44, 255),
    "D": (50, 22, 78, 255),
    "P": (61, 53, 120, 255),
    "H": (74, 100, 165, 255),
    "M": (214, 34, 126, 255),
    "K": (253, 62, 152, 255),
    "A": (216, 134, 6, 255),
    "Y": (248, 178, 8, 255),
    "G": (255, 224, 52, 255),
    "B": (38, 155, 220, 255),
    "C": (30, 234, 254, 255),
    "I": (128, 252, 254, 255),
    "W": (254, 254, 254, 255),
}

MASCOT_GRID = [
    "............YY.....Y..............",
    "...........YYGA...Y...............",
    "...........YGYA..Y................",
    "............AYG.G.................",
    "...............YG.................",
    "................YY................",
    ".................G................",
    ".................AG...............",
    "...............OOAAOOO............",
    ".............OODPPPPPPOO..........",
    "...........OODPPPPPPHHHPOO........",
    "..........OODPPPPPPPPHHHPOO.......",
    ".K........ODPPPPPPOOOOOPHPO.......",
    ".KK......ODDPPPPPOBCCCBOPHPO......",
    ".KMKK....ODPPPPPOBCIIIIBOPPO......",
    ".KMMMK..ODDPPPPOBCIIIIWWBOPPO.....",
    "..KMMMK.ODDPPPPOCIIIOOWWCOPPO.....",
    "...KMMMKODDPPPPOCIIIOOOICOPPO.....",
    "....KKMMODDPPPPOCIIIOOOICOPPO.....",
    ".....MMKODDDPPPOBIIWIOIIBOPPO.....",
    "....KKK.ODDPPPPPOBIIIIIBOPPDO.....",
    "........ODDDPPPPPOBCCCBOPPPDO.....",
    "........OODDDPPPPPOOOOOPPPDOO.....",
    ".........ODDDDPPPPPPPPPPPPDO......",
    "........OOODDDDPPPPPPPPPPDOO......",
    ".......OPDOODDDDPPPPPPPDDOO.......",
    ".....OOPDOOOODDDDDDDDDDDOO........",
    "..OPOPPOO...OOODDDDDDDOOO.........",
    ".....OOO.....OOOOOOOOOODO.........",
    ".............ODDO....ODPO.........",
    "............ODPDO...ODPO..........",
    "...........ODPDO....OPO...........",
    "...........OOOO.....OOO...........",
    "..................................",
]


def render_mascot_png(scale: int = 3) -> bytes:
    h_src = len(MASCOT_GRID)
    w_src = len(MASCOT_GRID[0])
    w = w_src * scale
    h = h_src * scale
    raw_rows = bytearray()
    for y in range(h):
        raw_rows.append(0)
        src_row = MASCOT_GRID[y // scale]
        for x in range(w):
            ch = src_row[x // scale] if (x // scale) < len(src_row) else "."
            raw_rows.extend(MASCOT_PALETTE.get(ch, (0, 0, 0, 0)))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), 9)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def ensure_mascot_icon() -> str:
    try:
        base_size = len(MASCOT_GRID)
        images = [
            (base_size * 1, render_mascot_png(scale=1)),
            (base_size * 2, render_mascot_png(scale=2)),
            (base_size * 4, render_mascot_png(scale=4)),
        ]
        header = struct.pack("<HHH", 0, 1, len(images))
        offset = 6 + 16 * len(images)
        entries = bytearray()
        payload = bytearray()
        for size, png_bytes in images:
            entries.extend(
                struct.pack("<BBBBHHII", size if size < 256 else 0, size if size < 256 else 0, 0, 0, 1, 32, len(png_bytes), offset)
            )
            payload.extend(png_bytes)
            offset += len(png_bytes)
        with open(ICON_FILE, "wb") as f:
            f.write(header + bytes(entries) + bytes(payload))
    except OSError:
        pass
    return ICON_FILE


MASCOT_DATA_URI = "data:image/png;base64," + base64.b64encode(render_mascot_png(scale=4)).decode("ascii")


# ==================== Системный трей Windows (Win32 API) ====================
WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010
NIIF_INFO = 0x00000001

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
TPM_RIGHTBUTTON = 0x0002
TPM_BOTTOMALIGN = 0x0020
MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800

ID_TRAY_OPEN = 1001
ID_TRAY_HIDE = 1002
ID_TRAY_EXIT = 1003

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


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
    ]


class WindowsTrayIcon:
    def __init__(self, icon_path: str, on_open_cb, on_hide_cb, on_exit_cb):
        self.icon_path = icon_path
        self.on_open_cb = on_open_cb
        self.on_hide_cb = on_hide_cb
        self.on_exit_cb = on_exit_cb
        self.hwnd = None
        self.hicon = None
        self.nid = None
        self._wndproc_ref = None
        self._notified_once = False

    def start(self):
        threading.Thread(target=self._run_loop, daemon=True).start()

    def _run_loop(self):
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        shell32 = ctypes.windll.shell32

        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = ctypes.c_ssize_t
        user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        user32.RegisterClassExW.restype = wintypes.ATOM
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user32.LoadImageW.restype = wintypes.HANDLE
        user32.CreatePopupMenu.restype = wintypes.HMENU
        user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, wintypes.c_size_t, wintypes.LPCWSTR]
        user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, ctypes.c_void_p]
        user32.DestroyMenu.argtypes = [wintypes.HMENU]
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
        shell32.Shell_NotifyIconW.restype = wintypes.BOOL

        hinstance = kernel32.GetModuleHandleW(None)
        class_name = f"KasperTrayWnd_{secrets.token_hex(4)}"

        def wnd_proc(hwnd, msg, wparam, lparam):
            if msg == WM_TRAYICON:
                event = lparam & 0xFFFF
                if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    threading.Thread(target=self.on_open_cb, daemon=True).start()
                elif event == WM_RBUTTONUP:
                    self._show_menu(user32, hwnd)
                return 0
            elif msg == WM_COMMAND:
                cmd_id = wparam & 0xFFFF
                if cmd_id == ID_TRAY_OPEN:
                    threading.Thread(target=self.on_open_cb, daemon=True).start()
                elif cmd_id == ID_TRAY_HIDE:
                    threading.Thread(target=self.on_hide_cb, daemon=True).start()
                elif cmd_id == ID_TRAY_EXIT:
                    threading.Thread(target=self.on_exit_cb, daemon=True).start()
                return 0
            elif msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(wnd_proc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinstance
        wc.lpszClassName = class_name
        user32.RegisterClassExW(ctypes.byref(wc))

        self.hwnd = user32.CreateWindowExW(
            0, class_name, "KasperTrayHidden", 0, 0, 0, 0, 0, None, None, hinstance, None
        )

        if os.path.exists(self.icon_path):
            self.hicon = user32.LoadImageW(None, self.icon_path, IMAGE_ICON, 0, 0, LR_LOADFROMFILE | LR_DEFAULTSIZE)
        if not self.hicon:
            self.hicon = user32.LoadIconW(None, 32512)

        self.nid = NOTIFYICONDATAW()
        self.nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        self.nid.hWnd = self.hwnd
        self.nid.uID = 1
        self.nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        self.nid.uCallbackMessage = WM_TRAYICON
        self.nid.hIcon = self.hicon
        self.nid.szTip = "Kasper Code — ИИ-агент (работает в трее)"
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self.nid))

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def _show_menu(self, user32, hwnd):
        hmenu = user32.CreatePopupMenu()
        user32.AppendMenuW(hmenu, MF_STRING, ID_TRAY_OPEN, "Открыть Kasper Code")
        user32.AppendMenuW(hmenu, MF_STRING, ID_TRAY_HIDE, "Свернуть в трей")
        user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(hmenu, MF_STRING, ID_TRAY_EXIT, "Выход (завершить)")
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(hwnd)
        user32.TrackPopupMenu(hmenu, TPM_RIGHTBUTTON | TPM_BOTTOMALIGN, pt.x, pt.y, 0, hwnd, None)
        user32.PostMessageW(hwnd, 0, 0, 0)
        user32.DestroyMenu(hmenu)

    def notify(self, title: str, text: str):
        if self._notified_once or not self.nid or not self.hwnd:
            return
        self._notified_once = True
        try:
            self.nid.uFlags = NIF_INFO
            self.nid.szInfoTitle = title[:63]
            self.nid.szInfo = text[:255]
            self.nid.dwInfoFlags = NIIF_INFO
            ctypes.windll.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self.nid))
        except Exception:
            pass

    def remove(self):
        if self.nid and self.hwnd:
            try:
                ctypes.windll.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.nid))
            except Exception:
                pass
            self.nid = None


def show_main_window():
    if _MAIN_WINDOW is not None:
        try:
            _MAIN_WINDOW.show()
            _MAIN_WINDOW.restore()
        except Exception:
            pass


def hide_main_window():
    if _MAIN_WINDOW is not None:
        try:
            _MAIN_WINDOW.hide()
            if _TRAY_CONTROLLER:
                _TRAY_CONTROLLER.notify(
                    "Kasper Code работает в трее",
                    "Агент и Telegram-мост активны в фоне. Нажмите по иконке в трее для возврата.",
                )
        except Exception:
            pass


def quit_application():
    global _FORCE_QUIT
    _FORCE_QUIT = True
    if _TRAY_CONTROLLER:
        _TRAY_CONTROLLER.remove()
    if _MAIN_WINDOW is not None:
        try:
            _MAIN_WINDOW.destroy()
        except Exception:
            pass


def run_circle_capture_flow(restore_after: bool = True) -> tuple[bool, str]:
    global _PENDING_CIRCLE_IMAGE
    if not _CIRCLE_LOCK.acquire(blocking=False):
        return False, "Circle to Search уже активен"
    try:
        if _MAIN_WINDOW is not None:
            try:
                _MAIN_WINDOW.hide()
                time.sleep(0.18)
            except Exception:
                pass
        ok, res = capture_circle_region()
        if ok and restore_after:
            _PENDING_CIRCLE_IMAGE = res
        return ok, res
    finally:
        if _MAIN_WINDOW is not None:
            try:
                show_main_window()
            except Exception:
                pass
        _CIRCLE_LOCK.release()


def _on_global_circle_hotkey():
    st = load_data().get("settings", {})
    if not st.get("enable_circle_search", True):
        return
    run_circle_capture_flow(restore_after=True)


# ==================== Облачные провайдеры ====================


def detect_nvidia_key() -> str:
    env_key = os.environ.get("NVIDIA_API_KEY", "").strip()
    if env_key.startswith("nvapi-"):
        return env_key
    fcc_env = os.path.expanduser("~/.fcc/.env")
    if os.path.exists(fcc_env):
        try:
            with open(fcc_env, "r", encoding="utf-8") as f:
                for line in f:
                    m = re.search(r"(nvapi-[A-Za-z0-9_\-]+)", line)
                    if m:
                        return m.group(1)
        except OSError:
            pass
    return ""


def default_settings() -> dict:
    return {
        "enable_swarm": False,
        "swarm_active": False,
        "enable_canvas": True,
        "enable_battle": True,
        "battle_active": False,
        "battle_judge": True,
        "battle_fighters": [
            "nvidia::nvidia/nemotron-3.5-super-vl-120b-a12b",
            "nvidia::deepseek-ai/deepseek-v4.1-flash",
            "nvidia::qwen/qwen3-next-80b-a3b-instruct",
        ],
        "enable_reasoning_level": True,
        "reasoning_level": "medium",
        "enable_profile_switch": True,
        "chat_profile": "everyday",
        "temperature": 0.35,
        "enable_memory": True,
        "enable_code_runner": True,
        "enable_doc_reader": True,
        "enable_clipboard_tag": True,
        "enable_smart_index": True,
        "enable_plugins": True,
        "disabled_plugins": [],
        "ru_thinking": True,
        "enable_screenshot": True,
        "enable_circle_search": True,
        "circle_hotkey": "Ctrl+Shift+Space",
        "enable_gui_control": False,
        "projects_dir": DEFAULT_PROJECTS_DIR,
        "enable_backups": True,
        "enable_clipboard_watcher": False,
        "enable_web": True,
        "enable_telegram": False,
        "tg_token": "",
        "tg_chat_id": "",
        "enable_smart_bypass": True,
        "nim_relay_url": "",
        "proxy_url": "",
        "minimize_to_tray": True,
        "enable_emotions": True,
        "theme": "amber",
        "unique_theme": "",
        "video_dim": 0.55,
        "video_scale": 1.0,
        "font_family": "'Cascadia Code', 'JetBrains Mono', monospace",
        "font_weight": 400,
        "enable_tok_stats": True,
        "enable_slash": True,
        "enable_macros": True,
        "enable_sound": True,
    }


def default_state() -> dict:
    return {
        "active_provider_id": "nvidia",
        "access_mode": "ask",
        "settings": default_settings(),
        "macros": [
            {"label": "⚡ Нагрузка ПК", "prompt": "/sys"},
            {"label": "👁 Экран", "prompt": "/screen"},
            {"label": "🧹 Очистить кэш", "prompt": "Проверь временные файлы (%TEMP%) и предложи безопасную очистку."},
            {"label": "🌐 Пинг и сеть", "prompt": "Проверь пинг до 8.8.8.8 и 1.1.1.1 и покажи активные сетевые соединения."},
        ],
        "providers": [
            {
                "id": "nvidia",
                "name": "NVIDIA NIM",
                "base_url": "https://integrate.api.nvidia.com/v1",
                "api_key": detect_nvidia_key(),
                "selected_model": "nvidia/nemotron-3.5-super-vl-120b-a12b",
                "models": [
                    "nvidia/nemotron-3.5-super-vl-120b-a12b",
                    "nvidia/nemotron-3-ultra-550b-a55b",
                    "nvidia/nemotron-3.5-lightning-30b-a3b",
                    "deepseek-ai/deepseek-v4.1-flash",
                    "qwen/qwen3-next-80b-a3b-instruct",
                ],
            },
            {
                "id": "gemini",
                "name": "Google Gemini",
                "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                "api_key": os.environ.get("GEMINI_API_KEY", ""),
                "selected_model": "gemini-3.5-flash-lite",
                "models": ["gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-2.5-pro"],
            },
            {
                "id": "openrouter",
                "name": "OpenRouter",
                "base_url": "https://openrouter.ai/api/v1",
                "api_key": os.environ.get("OPENROUTER_API_KEY", ""),
                "selected_model": "qwen/qwen3-coder:free",
                "models": ["qwen/qwen3-coder:free", "deepseek/deepseek-r1:free", "google/gemma-3-27b-it:free"],
            },
            {
                "id": "groq",
                "name": "Groq",
                "base_url": "https://api.groq.com/openai/v1",
                "api_key": os.environ.get("GROQ_API_KEY", ""),
                "selected_model": "llama-3.3-70b-versatile",
                "models": ["llama-3.3-70b-versatile", "meta-llama/llama-4-scout-17b-16e-instruct"],
            },
        ],
        "chats": [],
    }


def build_openai_tools(settings: dict) -> list:
    def fn_schema(name: str, desc: str, props: dict, req: list):
        return {
            "type": "function",
            "function": {
                "name": name,
                "description": desc,
                "parameters": {"type": "object", "properties": props, "required": req},
            },
        }

    tools = [
        fn_schema(
            "create_project",
            "Создать отдельную подпапку для нового проекта внутри пользовательской папки проектов и (опционально) начальные файлы.",
            {"name": {"type": "string"}, "files": {"type": "object"}},
            ["name"],
        ),
        fn_schema("powershell", "Выполнить команду PowerShell в Windows.", {"command": {"type": "string"}}, ["command"]),
        fn_schema("read_file", "Прочитать текстовый файл.", {"path": {"type": "string"}}, ["path"]),
        fn_schema(
            "write_file",
            "Создать или перезаписать файл внутри папки проектов (с авто-бэкапом).",
            {"path": {"type": "string"}, "content": {"type": "string"}},
            ["path", "content"],
        ),
        fn_schema("list_dir", "Показать список файлов и папок в директории проектов.", {"path": {"type": "string"}}, ["path"]),
    ]
    if settings.get("enable_screenshot", True):
        tools.append(fn_schema("screenshot", "Сделать снимок экрана Windows.", {}, []))
    if settings.get("enable_gui_control", False):
        tools.append(
            fn_schema(
                "gui_input",
                "Управление мышью и клавиатурой.",
                {
                    "action": {"type": "string"},
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "text": {"type": "string"},
                    "keys": {"type": "string"},
                    "delta": {"type": "integer"},
                },
                ["action"],
            )
        )
    if settings.get("enable_web", True):
        tools.append(fn_schema("fetch_url", "Прочитать веб-страницу по URL.", {"url": {"type": "string"}}, ["url"]))
    if settings.get("enable_doc_reader", True):
        tools.append(fn_schema("read_doc", "Прочитать ZIP, DOCX, XLSX или PDF.", {"path": {"type": "string"}}, ["path"]))
    if settings.get("enable_smart_index", True):
        tools.append(
            fn_schema(
                "search_index",
                "Полнотекстовый поиск по локальным файлам в папке.",
                {"folder": {"type": "string"}, "query": {"type": "string"}},
                ["folder", "query"],
            )
        )
    if settings.get("enable_memory", True):
        tools.append(fn_schema("save_memory", "Сохранить важный факт в MEMORY.md.", {"note": {"type": "string"}}, ["note"]))
    if settings.get("enable_plugins", True):
        active_plugins = [pl for pl in list_plugins(settings) if pl.get("enabled")]
        if any(pl.get("skills") for pl in active_plugins):
            tools.append(
                fn_schema(
                    "read_skill",
                    "Прочитать полную инструкцию и файлы активного навыка/плагина Claude Code перед выполнением задачи.",
                    {"skill_name": {"type": "string"}},
                    ["skill_name"],
                )
            )
        for pl in active_plugins:
            if pl.get("kind") == "python":
                tools.append(
                    fn_schema(
                        f"plugin_{pl['id']}",
                        f"Плагин {pl['title']}: {pl['description']}",
                        {"query": {"type": "string"}, "args": {"type": "object"}},
                        [],
                    )
                )
            for sname, scfg in (pl.get("mcp_servers") or {}).items():
                s_clean = re.sub(r"[^A-Za-z0-9_]", "_", sname).strip("_") or "srv"
                for mtool in get_mcp_tools_for_server(sname, scfg)[:15]:
                    m_name = str(mtool.get("name", "")).strip()
                    if not m_name:
                        continue
                    schema = mtool.get("inputSchema") if isinstance(mtool.get("inputSchema"), dict) else {"type": "object", "properties": {}}
                    tools.append({
                        "type": "function",
                        "function": {
                            "name": f"mcp__{s_clean}__{m_name}",
                            "description": f"[MCP {sname}] {mtool.get('description', m_name)}",
                            "parameters": schema,
                        },
                    })
    return tools


def _safe_chat_filename(chat_id: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_.-]", "_", str(chat_id or "chat"))[:80] or "chat"
    return f"{clean}.json"


def _write_json_atomic(path: str, payload: dict) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp_path = f"{path}.{threading.get_ident()}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def _normalize_config(raw: dict) -> dict:
    base = default_state()
    if not isinstance(raw, dict):
        return base
    if isinstance(raw.get("providers"), list) and raw["providers"]:
        base["providers"] = raw["providers"]
    if raw.get("active_provider_id"):
        base["active_provider_id"] = raw["active_provider_id"]
    if raw.get("access_mode") in ("ask", "full", "chat"):
        base["access_mode"] = raw["access_mode"]
    merged_settings = default_settings()
    if isinstance(raw.get("settings"), dict):
        merged_settings.update(raw["settings"])
    base["settings"] = merged_settings
    if isinstance(raw.get("macros"), list):
        base["macros"] = raw["macros"]
    return base


def _write_split_storage(data: dict) -> None:
    global _CACHED_STATE, _CACHED_CONFIG_MTIME_NS, _CACHED_CHAT_HASHES, _SMART_IPV4_ENABLED
    os.makedirs(CHATS_DIR, exist_ok=True)
    chats = data.get("chats") if isinstance(data.get("chats"), list) else []
    chat_order: list[str] = []
    active_files: set[str] = set()

    for idx, chat in enumerate(chats):
        if not isinstance(chat, dict):
            continue
        cid = str(chat.get("id") or f"chat_{int(time.time() * 1000)}_{idx}")
        chat["id"] = cid
        chat_order.append(cid)
        fname = _safe_chat_filename(cid)
        active_files.add(fname)
        cpath = os.path.join(CHATS_DIR, fname)
        raw_json = json.dumps(chat, ensure_ascii=False, indent=2)
        digest = hashlib.sha256(raw_json.encode("utf-8")).hexdigest()
        if _CACHED_CHAT_HASHES.get(cid) != digest or not os.path.exists(cpath):
            tmp_c = f"{cpath}.{threading.get_ident()}.tmp"
            with open(tmp_c, "w", encoding="utf-8") as f:
                f.write(raw_json)
            os.replace(tmp_c, cpath)
            _CACHED_CHAT_HASHES[cid] = digest

    try:
        for existing_fn in os.listdir(CHATS_DIR):
            if existing_fn.endswith(".json") and existing_fn not in active_files:
                stale_cid = existing_fn[:-5]
                _CACHED_CHAT_HASHES.pop(stale_cid, None)
                try:
                    os.remove(os.path.join(CHATS_DIR, existing_fn))
                except OSError:
                    pass
    except OSError:
        pass

    cfg_payload = {
        "active_provider_id": data.get("active_provider_id", "nvidia"),
        "access_mode": data.get("access_mode", "ask"),
        "settings": data.get("settings", default_settings()),
        "macros": data.get("macros", default_state()["macros"]),
        "providers": data.get("providers", default_state()["providers"]),
        "chat_order": chat_order,
    }
    _write_json_atomic(CONFIG_FILE, cfg_payload)
    _SMART_IPV4_ENABLED = bool(cfg_payload["settings"].get("enable_smart_bypass", True))
    _CACHED_STATE = {**cfg_payload, "chats": chats}
    _CACHED_CONFIG_MTIME_NS = os.stat(CONFIG_FILE).st_mtime_ns


def _migrate_legacy_if_needed() -> dict | None:
    if os.path.exists(CONFIG_FILE):
        return None
    for legacy_path in (LEGACY_DATA_FILE, LEGACY_CLAUDE_FILE):
        if not os.path.exists(legacy_path):
            continue
        try:
            with open(legacy_path, "r", encoding="utf-8") as f:
                legacy = json.load(f)
            if isinstance(legacy, dict) and isinstance(legacy.get("providers"), list) and legacy["providers"]:
                cfg = _normalize_config(legacy)
                cfg["chats"] = legacy.get("chats", []) if isinstance(legacy.get("chats"), list) else []
                _write_split_storage(cfg)
                try:
                    shutil.copy2(legacy_path, legacy_path + ".migrated.bak")
                except OSError:
                    pass
                return _CACHED_STATE
        except (OSError, json.JSONDecodeError):
            pass
    return None


def load_data() -> dict:
    global _CACHED_STATE, _CACHED_CONFIG_MTIME_NS, _SMART_IPV4_ENABLED
    with STATE_LOCK:
        migrated = _migrate_legacy_if_needed()
        if migrated is not None:
            return migrated

        if os.path.exists(CONFIG_FILE):
            try:
                st_ns = os.stat(CONFIG_FILE).st_mtime_ns
                if _CACHED_STATE is not None and _CACHED_CONFIG_MTIME_NS == st_ns:
                    return _CACHED_STATE

                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    raw_cfg = json.load(f)
                cfg = _normalize_config(raw_cfg)
                chat_order = raw_cfg.get("chat_order", []) if isinstance(raw_cfg.get("chat_order"), list) else []

                chats_by_id: dict[str, dict] = {}
                if os.path.isdir(CHATS_DIR):
                    for fn in os.listdir(CHATS_DIR):
                        if not fn.endswith(".json"):
                            continue
                        cpath = os.path.join(CHATS_DIR, fn)
                        try:
                            with open(cpath, "r", encoding="utf-8") as cf:
                                raw_c = cf.read()
                            c_obj = json.loads(raw_c)
                            if isinstance(c_obj, dict) and c_obj.get("id"):
                                cid = str(c_obj["id"])
                                chats_by_id[cid] = c_obj
                                _CACHED_CHAT_HASHES[cid] = hashlib.sha256(raw_c.encode("utf-8")).hexdigest()
                        except (OSError, json.JSONDecodeError):
                            pass

                ordered_chats: list[dict] = []
                seen_ids: set[str] = set()
                for cid in chat_order:
                    if cid in chats_by_id and cid not in seen_ids:
                        ordered_chats.append(chats_by_id[cid])
                        seen_ids.add(cid)
                for cid, c_obj in chats_by_id.items():
                    if cid not in seen_ids:
                        ordered_chats.append(c_obj)
                        seen_ids.add(cid)

                cfg["chats"] = ordered_chats
                _SMART_IPV4_ENABLED = bool(cfg["settings"].get("enable_smart_bypass", True))
                _CACHED_STATE = cfg
                _CACHED_CONFIG_MTIME_NS = st_ns
                return cfg
            except (OSError, json.JSONDecodeError):
                pass

        fresh = default_state()
        _write_split_storage(fresh)
        return _CACHED_STATE


def save_data(data: dict) -> None:
    with STATE_LOCK:
        normalized = _normalize_config(data)
        normalized["chats"] = data.get("chats", []) if isinstance(data.get("chats"), list) else []
        _write_split_storage(normalized)
    if _HOTKEY_MGR is not None:
        s = normalized.get("settings", {})
        _HOTKEY_MGR.update(bool(s.get("enable_circle_search", True)), str(s.get("circle_hotkey", "")))


def save_single_chat(chat: dict) -> None:
    global _CACHED_STATE
    if not isinstance(chat, dict) or not chat.get("id"):
        return
    with STATE_LOCK:
        os.makedirs(CHATS_DIR, exist_ok=True)
        cid = str(chat["id"])
        cpath = os.path.join(CHATS_DIR, _safe_chat_filename(cid))
        raw_json = json.dumps(chat, ensure_ascii=False, indent=2)
        digest = hashlib.sha256(raw_json.encode("utf-8")).hexdigest()
        if _CACHED_CHAT_HASHES.get(cid) != digest or not os.path.exists(cpath):
            tmp_c = f"{cpath}.{threading.get_ident()}.tmp"
            with open(tmp_c, "w", encoding="utf-8") as f:
                f.write(raw_json)
            os.replace(tmp_c, cpath)
            _CACHED_CHAT_HASHES[cid] = digest

        if isinstance(_CACHED_STATE, dict) and isinstance(_CACHED_STATE.get("chats"), list):
            chats = _CACHED_STATE["chats"]
            idx = next((i for i, c in enumerate(chats) if isinstance(c, dict) and c.get("id") == cid), -1)
            if idx >= 0:
                chats[idx] = chat
            else:
                chats.insert(0, chat)
                order = _CACHED_STATE.setdefault("chat_order", [])
                if cid not in order:
                    order.insert(0, cid)
                _write_json_atomic(CONFIG_FILE, {k: v for k, v in _CACHED_STATE.items() if k != "chats"})


def build_html() -> bytes:
    with open(HTML_FILE, "r", encoding="utf-8") as f:
        tpl = f.read()
    escaped_dir = get_projects_dir().replace("\\", "\\\\")
    rendered = (
        tpl.replace("__MASCOT_DATA_URI__", MASCOT_DATA_URI)
        .replace("__WORK_DIR__", escaped_dir)
        .replace("__SESSION_TOKEN__", SESSION_TOKEN)
    )
    return rendered.encode("utf-8")


class KasperHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _valid_host(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0].strip().lower()
        return host in ("127.0.0.1", "localhost")

    def _authorized(self) -> bool:
        if not self._valid_host():
            return False
        origin = (self.headers.get("Origin") or "").strip()
        if origin and not re.match(r"^https?://(127\.0\.0\.1|localhost)(:\d+)?$", origin, flags=re.I):
            return False
        hdr_tok = self.headers.get("X-Kasper-Token", "")
        return hmac.compare_digest(hdr_tok.encode("utf-8"), SESSION_TOKEN.encode("utf-8"))

    def send_json(self, obj: dict, status: int = 200):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except OSError:
            pass

    def do_GET(self):
        if self.path == "/":
            if not self._valid_host():
                self.send_response(403)
                self.end_headers()
                return
            raw = build_html()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except OSError:
                pass
            return

        if self.path.startswith("/theme_media/"):
            if not self._valid_host():
                self.send_response(403)
                self.end_headers()
                return
            rel_name = urllib.parse.unquote(self.path[len("/theme_media/"):]).split("?", 1)[0]
            safe_name = os.path.basename(rel_name)
            stem, ext = os.path.splitext(safe_name)
            alt_exts = (".jpg", ".png", ".webp", ".jpeg") if ext.lower() in (".jpg", ".png", ".webp", ".jpeg") else (".mp4", ".webm")
            candidates = [safe_name] + [stem + ae for ae in alt_exts if ae != ext.lower()]

            fpath = ""
            for base_folder in (THEMES_DIR, BUILTIN_THEMES_DIR):
                if not os.path.isdir(base_folder):
                    continue
                for cand_name in candidates:
                    cand_path = os.path.abspath(os.path.join(base_folder, cand_name))
                    if is_safe_path_inside(cand_path, base_folder) and os.path.isfile(cand_path):
                        fpath = cand_path
                        break
                if fpath:
                    break

            if not fpath:
                self.send_response(404)
                self.end_headers()
                return

            ext_low = os.path.splitext(fpath)[1].lower()
            ctype = {
                ".mp4": "video/mp4",
                ".webm": "video/webm",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".png": "image/png",
                ".webp": "image/webp",
            }.get(ext_low, "application/octet-stream")

            file_size = os.path.getsize(fpath)
            range_hdr = self.headers.get("Range")
            try:
                if range_hdr and range_hdr.startswith("bytes="):
                    rng = range_hdr[6:].split(",")[0].strip()
                    start_s, end_s = rng.split("-", 1)
                    start = int(start_s) if start_s else 0
                    end = int(end_s) if end_s else file_size - 1
                    end = min(end, file_size - 1)
                    if start > end or start >= file_size:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{file_size}")
                        self.end_headers()
                        return
                    chunk_len = end - start + 1
                    self.send_response(206)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                    self.send_header("Content-Length", str(chunk_len))
                    self.end_headers()
                    with open(fpath, "rb") as f:
                        f.seek(start)
                        rem = chunk_len
                        while rem > 0:
                            buf = f.read(min(65536, rem))
                            if not buf:
                                break
                            self.wfile.write(buf)
                            rem -= len(buf)
                else:
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Content-Length", str(file_size))
                    self.end_headers()
                    with open(fpath, "rb") as f:
                        while True:
                            buf = f.read(65536)
                            if not buf:
                                break
                            self.wfile.write(buf)
            except OSError:
                pass
            return

        if not self._authorized():
            self.send_json({"error": "Unauthorized local request"}, status=403)
            return

        if self.path == "/api/state":
            self.send_json(load_data())
        elif self.path == "/api/clipboard":
            self.send_json({"text": read_clipboard_text()})
        elif self.path == "/api/memory":
            self.send_json({"text": read_memory_text()})
        elif self.path == "/api/circle_pending":
            global _PENDING_CIRCLE_IMAGE
            img = _PENDING_CIRCLE_IMAGE
            _PENDING_CIRCLE_IMAGE = ""
            hk_ok = _HOTKEY_MGR.status_ok if _HOTKEY_MGR else True
            hk_msg = _HOTKEY_MGR.status_text if _HOTKEY_MGR else ""
            self.send_json({"image": img, "hotkey_ok": hk_ok, "hotkey_status": hk_msg})
        elif self.path == "/api/plugins":
            st = load_data()
            self.send_json({"plugins": list_plugins(st.get("settings", {})), "plugins_dir": PLUGINS_DIR})
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if not self._authorized():
            self.send_json({"error": "Unauthorized local request"}, status=403)
            return

        length = int(self.headers.get("Content-Length", 0))
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except Exception:
            self.send_json({"error": "Invalid JSON body"}, status=400)
            return

        current_state = load_data()
        current_settings = current_state.get("settings", default_settings())
        access_mode = current_state.get("access_mode", "ask")

        if self.path == "/api/save":
            if (
                not isinstance(body, dict)
                or not isinstance(body.get("providers"), list)
                or not body["providers"]
                or not isinstance(body.get("chats"), list)
            ):
                self.send_json({"error": "Invalid state payload"}, status=400)
                return
            save_data(body)
            self.send_json({"ok": True})

        elif self.path == "/api/chat/save":
            if not isinstance(body, dict) or not isinstance(body.get("chat"), dict) or not body["chat"].get("id"):
                self.send_json({"error": "Invalid chat payload"}, status=400)
                return
            save_single_chat(body["chat"])
            self.send_json({"ok": True})

        elif self.path == "/api/hide_tray":
            hide_main_window()
            self.send_json({"ok": True})

        elif self.path == "/api/plugins/upload":
            ok, msg, installed = install_plugin_payload(body.get("filename", ""), body.get("content_b64", ""))
            if ok and installed:
                disabled = set(str(x) for x in (current_settings.get("disabled_plugins") or []))
                disabled.difference_update(installed)
                current_settings["disabled_plugins"] = sorted(disabled)
                current_settings["enable_plugins"] = True
                current_state["settings"] = current_settings
                save_data(current_state)
            self.send_json({
                "ok": ok,
                "message": msg,
                "installed": installed,
                "plugins": list_plugins(current_settings),
            })

        elif self.path == "/api/plugins/delete":
            pid = str(body.get("id", ""))
            ok, msg = delete_plugin_file(pid)
            if ok:
                disabled = [x for x in (current_settings.get("disabled_plugins") or []) if x != pid]
                current_settings["disabled_plugins"] = disabled
                current_state["settings"] = current_settings
                save_data(current_state)
            self.send_json({"ok": ok, "message": msg, "plugins": list_plugins(current_settings)})

        elif self.path == "/api/plugins/open_dir":
            os.makedirs(PLUGINS_DIR, exist_ok=True)
            try:
                os.startfile(PLUGINS_DIR)
            except Exception:
                pass
            self.send_json({"ok": True})

        elif self.path == "/api/themes/open_dir":
            os.makedirs(THEMES_DIR, exist_ok=True)
            try:
                os.startfile(THEMES_DIR)
            except Exception:
                pass
            self.send_json({"ok": True})

        elif self.path == "/api/open_url":
            url = str(body.get("url", "")).strip()
            if url.startswith(("http://", "https://")):
                webbrowser.open(url)
            self.send_json({"ok": True})

        elif self.path == "/api/exec":
            if access_mode == "chat":
                self.send_json({"ok": False, "output": "Режим «только чат» активен — выполнение инструментов отключено."})
                return
            tool_name = body.get("tool", "")
            args = body.get("args", {})
            result = execute_pc_tool(tool_name, args, current_settings)
            self.send_json(result)

        elif self.path == "/api/run_python":
            if not current_settings.get("enable_code_runner", True):
                self.send_json({"ok": False, "output": "Запуск Python отключён в настройках"})
                return
            self.send_json(run_inline_python(body.get("code", "")))

        elif self.path == "/api/pick_projects_dir":
            if not _PICK_FOLDER_LOCK.acquire(blocking=False):
                self.send_json({"ok": False, "error": "Окно выбора папки уже открыто"})
                return
            try:
                import tkinter as tk
                from tkinter import filedialog

                init_dir = get_projects_dir(current_settings)
                req_dir = str(body.get("initial_dir", "")).strip()
                if req_dir and os.path.isdir(req_dir):
                    init_dir = req_dir

                root = tk.Tk()
                root.withdraw()
                root.attributes("-topmost", True)
                chosen = filedialog.askdirectory(
                    parent=root,
                    title="Выбери папку, куда Каспер будет сохранять проекты",
                    initialdir=init_dir,
                    mustexist=False,
                )
                root.destroy()
                if chosen:
                    self.send_json({"ok": True, "path": os.path.abspath(chosen)})
                else:
                    self.send_json({"ok": False, "cancelled": True})
            except Exception as e:
                self.send_json({"ok": False, "error": str(e)})
            finally:
                _PICK_FOLDER_LOCK.release()

        elif self.path == "/api/open_projects_dir":
            target_dir = get_projects_dir(current_settings)
            raw_path = str(body.get("path", "")).strip()
            if raw_path and os.path.isdir(raw_path):
                target_dir = os.path.abspath(raw_path)
            os.makedirs(target_dir, exist_ok=True)
            try:
                os.startfile(target_dir)
            except Exception:
                pass
            self.send_json({"ok": True, "path": target_dir})

        elif self.path == "/api/index_search":
            if not current_settings.get("enable_smart_index", True):
                self.send_json({"ok": False, "output": "Локальный поиск отключён в настройках"})
                return
            proj_root = get_projects_dir(current_settings)
            self.send_json(index_and_search_local(body.get("folder", ""), body.get("query", ""), root_dir=proj_root))

        elif self.path == "/api/folder":
            proj_root = get_projects_dir(current_settings)
            self.send_json({"tree": build_folder_tree(body.get("path", ""), root_dir=proj_root)})

        elif self.path == "/api/restore":
            if not current_settings.get("enable_backups", True):
                self.send_json({"ok": False, "error": "Бэкапы отключены в настройках"})
                return
            bp = resolve_user_path(body.get("backup_path", ""), root_dir=BACKUP_DIR)
            if not is_safe_path_inside(bp, BACKUP_DIR) or not os.path.exists(bp):
                self.send_json({"ok": False, "error": "Некорректный или отсутствующий файл бэкапа"})
                return
            tp = get_manifest_target(bp)
            if not tp or is_safe_path_inside(tp, PLUGINS_DIR) or is_safe_path_inside(tp, BACKUP_DIR):
                self.send_json({"ok": False, "error": "Целевой путь бэкапа не найден в манифесте или запрещён"})
                return
            parent = os.path.dirname(tp)
            if parent:
                os.makedirs(parent, exist_ok=True)
            shutil.copy2(bp, tp)
            self.send_json({"ok": True})

        elif self.path == "/api/screenshot":
            if not current_settings.get("enable_screenshot", True):
                self.send_json({"ok": False, "error": "Скриншоты отключены в настройках"})
                return
            ok, res = capture_screen_data_url()
            self.send_json({"ok": ok, "image": res} if ok else {"ok": False, "error": res})

        elif self.path == "/api/circle_search":
            if not current_settings.get("enable_circle_search", True):
                self.send_json({"ok": False, "error": "Circle to Search отключён в настройках"})
                return
            ok, res = run_circle_capture_flow(restore_after=False)
            self.send_json({"ok": ok, "image": res} if ok else {"ok": False, "error": res})

        elif self.path == "/api/export":
            chat = body.get("chat", {})
            os.makedirs(EXPORT_DIR, exist_ok=True)
            safe_title = re.sub(r'[\\/*?:"<>|]', "_", chat.get("title", "session"))[:40].strip() or "session"
            fpath = os.path.join(EXPORT_DIR, f"{time.strftime('%Y%m%d_%H%M%S')}_{safe_title}.md")
            lines = [f"# Kasper Code — {chat.get('title', 'Session')}\n"]
            for m in chat.get("messages", []):
                if m.get("role") == "user":
                    lines.append(f"## > Пользователь\n{m.get('content', '')}\n")
                elif m.get("role") == "assistant":
                    lines.append(f"## ● Kasper\n{m.get('content', '')}\n")
            with open(fpath, "w", encoding="utf-8") as f:
                f.write("\n".join(lines))
            self.send_json({"ok": True, "path": fpath})

        elif self.path == "/api/models":
            base_url = body.get("base_url", "").rstrip("/")
            api_key = body.get("api_key", "")
            headers = {"User-Agent": "KasperCodeAgent/3.8"}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            try:
                with open_smart_request(f"{base_url}/models", None, headers, "GET", timeout=20, settings=current_settings) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                    raw_list = payload.get("data", []) if isinstance(payload, dict) else payload
                    ids = sorted(
                        m["id"] for m in raw_list
                        if isinstance(m, dict) and "id" in m
                        and "embed" not in m["id"] and "rerank" not in m["id"]
                    )
                    self.send_json({"models": ids})
            except Exception as e:
                self.send_json({"error": str(e)}, status=500)

        elif self.path == "/api/chat":
            client_gone = False
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
            except OSError:
                return

            base_url = body.get("base_url", "").rstrip("/")
            api_key = body.get("api_key", "")
            model = body.get("model", "")
            messages = body.get("messages", [])
            reasoning_level = body.get("reasoning_level", "")
            temp_val = float(body.get("temperature", 0.35))

            sys_text = str(messages[0].get("content", "")) if messages and messages[0].get("role") == "system" else ""
            wants_tools = (access_mode != "chat") and ("Инструменты:" in sys_text)

            def send_sse(obj: dict) -> bool:
                nonlocal client_gone
                try:
                    msg = f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode("utf-8")
                    self.wfile.write(msg)
                    self.wfile.flush()
                    return True
                except OSError:
                    client_gone = True
                    return False

            def stream_from(target_url: str, target_key: str, target_model: str, use_effort: bool, use_tools: bool):
                payload_dict = {
                    "model": target_model,
                    "messages": messages,
                    "temperature": temp_val,
                    "max_tokens": 16384,
                    "stream": True,
                }
                if use_effort and reasoning_level in ("low", "medium", "high"):
                    payload_dict["reasoning_effort"] = reasoning_level
                if use_tools:
                    payload_dict["tools"] = build_openai_tools(current_settings)
                    payload_dict["tool_choice"] = "auto"

                req_payload = json.dumps(payload_dict).encode("utf-8")
                headers = {
                    "Content-Type": "application/json",
                    "Accept": "text/event-stream",
                    "User-Agent": "KasperCodeAgent/3.8",
                }
                if target_key:
                    headers["Authorization"] = f"Bearer {target_key}"
                tool_calls_acc = {}

                with open_smart_request(f"{target_url}/chat/completions", req_payload, headers, "POST", timeout=180, settings=current_settings) as resp:
                    for raw_line in resp:
                        if client_gone:
                            return
                        line = raw_line.decode("utf-8", errors="replace").strip()
                        if not line.startswith("data: "):
                            continue
                        data_str = line[6:]
                        if data_str == "[DONE]":
                            break
                        chunk = json.loads(data_str)
                        choices = chunk.get("choices", [])
                        if not choices:
                            continue
                        delta = choices[0].get("delta", {})
                        out = {}
                        reasoning_part = delta.get("reasoning_content") or delta.get("reasoning")
                        if reasoning_part:
                            out["reasoning"] = reasoning_part
                        if delta.get("content"):
                            out["content"] = delta["content"]

                        for tc in delta.get("tool_calls") or []:
                            idx = tc.get("index", 0)
                            entry = tool_calls_acc.setdefault(idx, {"name": "", "arguments": ""})
                            fn = tc.get("function") or {}
                            if fn.get("name"):
                                entry["name"] += fn["name"]
                            if fn.get("arguments"):
                                entry["arguments"] += fn["arguments"]

                        if out and not send_sse(out):
                            return

                if not client_gone and tool_calls_acc:
                    tc_blocks = []
                    for _, tc_item in sorted(tool_calls_acc.items(), key=lambda x: x[0]):
                        if not tc_item["name"]:
                            continue
                        try:
                            parsed_args = json.loads(tc_item["arguments"]) if tc_item["arguments"].strip() else {}
                        except Exception:
                            parsed_args = {}
                        tc_blocks.append(
                            "<tool_call>\n"
                            + json.dumps({"tool": tc_item["name"], "args": parsed_args}, ensure_ascii=False)
                            + "\n</tool_call>"
                        )
                    if tc_blocks:
                        send_sse({"content": "\n" + "\n".join(tc_blocks)})

            try:
                try:
                    stream_from(base_url, api_key, model, use_effort=True, use_tools=wants_tools)
                except urllib.error.HTTPError as e400:
                    if e400.code == 400 and reasoning_level in ("low", "medium", "high"):
                        detail = e400.read().decode("utf-8", errors="replace").strip()[:220]
                        send_sse({"reasoning": f"[API HTTP 400 ({detail}) → повтор без reasoning_effort]\n"})
                        try:
                            stream_from(base_url, api_key, model, use_effort=False, use_tools=wants_tools)
                        except urllib.error.HTTPError as e400_2:
                            detail2 = e400_2.read().decode("utf-8", errors="replace").strip()[:220]
                            send_sse({"reasoning": f"[API HTTP 400 ({detail2}) → повтор в текстовом режиме без tools]\n"})
                            stream_from(base_url, api_key, model, use_effort=False, use_tools=False)
                    elif e400.code == 400 and wants_tools:
                        detail = e400.read().decode("utf-8", errors="replace").strip()[:220]
                        send_sse({"reasoning": f"[API HTTP 400 ({detail}) → повтор в текстовом режиме без tools]\n"})
                        stream_from(base_url, api_key, model, use_effort=False, use_tools=False)
                    else:
                        raise
            except Exception as primary_err:
                if client_gone:
                    return

                err_str = (
                    f"HTTP {primary_err.code}: {primary_err.read().decode('utf-8', errors='replace')}"
                    if isinstance(primary_err, urllib.error.HTTPError)
                    else str(primary_err)
                )
                send_sse({"error": err_str})


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_native_window(url: str, icon_path: str):
    global _MAIN_WINDOW
    try:
        wv_data_dir = os.path.join(BASE_DIR, ".webview2")
        os.makedirs(wv_data_dir, exist_ok=True)
        os.environ["WEBVIEW2_USER_DATA_FOLDER"] = wv_data_dir
        import webview
    except Exception as e:
        show_native_error(f"Не найден модуль pywebview ({e}).")
        return

    try:
        cw_kwargs = {"width": 1320, "height": 860, "background_color": "#1B1B1E"}
        if "icon" in inspect.signature(webview.create_window).parameters and os.path.exists(icon_path):
            cw_kwargs["icon"] = icon_path
        _MAIN_WINDOW = webview.create_window("Kasper Code", url, **cw_kwargs)

        def on_closing():
            st = load_data().get("settings", {})
            if not _FORCE_QUIT and st.get("minimize_to_tray", True):
                hide_main_window()
                return False
            return True

        _MAIN_WINDOW.events.closing += on_closing

        start_kwargs = {"gui": "edgechromium"}
        if "icon" in inspect.signature(webview.start).parameters and os.path.exists(icon_path):
            start_kwargs["icon"] = icon_path
        webview.start(**start_kwargs)
    except Exception as e:
        show_native_error(f"Ошибка при открытии окна Kasper Code:\n{e}")


if __name__ == "__main__":
    os.makedirs(PLUGINS_DIR, exist_ok=True)
    icon_file = ensure_mascot_icon()

    _TRAY_CONTROLLER = WindowsTrayIcon(
        icon_path=icon_file,
        on_open_cb=show_main_window,
        on_hide_cb=hide_main_window,
        on_exit_cb=quit_application,
    )
    _TRAY_CONTROLLER.start()

    tg_bridge = TelegramBridge(load_data)
    tg_bridge.start()

    init_cfg = load_data().get("settings", {})
    _HOTKEY_MGR = GlobalHotkeyManager(_on_global_circle_hotkey)
    _HOTKEY_MGR.start(
        bool(init_cfg.get("enable_circle_search", True)),
        str(init_cfg.get("circle_hotkey", "Ctrl+Shift+Space")),
    )

    port = find_free_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), KasperHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        start_native_window(f"http://127.0.0.1:{port}", icon_file)
    finally:
        if _TRAY_CONTROLLER:
            _TRAY_CONTROLLER.remove()
        tg_bridge.running = False
        server.shutdown()
