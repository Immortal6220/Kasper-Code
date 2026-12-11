import ctypes
import hmac
import inspect
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def show_native_error(msg: str):
    if os.name == "nt":
        try:
            ctypes.windll.user32.MessageBoxW(0, msg, "Kasper Code — Ошибка запуска", 0x10)
            return
        except Exception:
            pass
    print(msg)


def _global_excepthook(exc_type, exc_value, exc_tb):
    err_text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    show_native_error(err_text[-3500:])


sys.excepthook = _global_excepthook

try:
    from net_utils import enable_dpi_awareness, open_smart_request

    enable_dpi_awareness()

    from circle_search import GlobalHotkeyManager, capture_circle_region
    from jarvis_ptt import JarvisPushToTalk
    from mcp_manager import MCP_POOL
    from storage import (
        build_openai_tools,
        default_settings,
        get_light_state,
        get_settings,
        load_data,
        save_config_only,
        save_data,
        save_single_chat,
        set_state_saved_hook,
        update_settings,
    )
    from telegram_bot import TelegramBridge
    from tools import (
        BACKUP_DIR,
        BASE_DIR,
        EXPORT_DIR,
        PLUGINS_DIR,
        build_folder_tree,
        capture_screen_data_url,
        delete_plugin_file,
        execute_pc_tool,
        get_manifest_target,
        get_projects_dir,
        index_and_search_local,
        install_plugin_payload,
        is_protected_kasper_path,
        is_safe_path_inside,
        list_plugins,
        read_clipboard_text,
        read_memory_text,
        resolve_user_path,
        run_inline_python,
    )
    from win_tray import MASCOT_DATA_URI, WindowsTrayIcon, ensure_mascot_icon
except Exception:
    show_native_error(traceback.format_exc()[-3500:])
    sys.exit(1)

CODE_DIR = os.path.dirname(os.path.abspath(__file__))
BUNDLE_DIR = getattr(sys, "_MEIPASS", CODE_DIR)
THEMES_DIR = os.path.join(BASE_DIR, "themes")
BUILTIN_THEMES_DIR = os.path.join(BUNDLE_DIR, "themes")
UI_DIR = os.path.join(BUNDLE_DIR, "ui")
os.makedirs(THEMES_DIR, exist_ok=True)
ICON_FILE = os.path.join(BASE_DIR, "mascot.ico")
HTML_FILE = os.path.join(BUNDLE_DIR, "index.html")
SESSION_TOKEN = secrets.token_hex(24)
CSP_NONCE = secrets.token_hex(16)
MAX_POST_BYTES = 50 * 1024 * 1024  # 50 MB hard cap on local API requests

_MAIN_WINDOW = None
_TRAY_CONTROLLER = None
_TG_BRIDGE = None
_FORCE_QUIT = False
_PICK_FOLDER_LOCK = threading.Lock()
_CIRCLE_LOCK = threading.Lock()
_PENDING_LOCK = threading.Lock()
_PENDING_CIRCLE_IMAGE = ""
_PENDING_PTT_PROMPT = ""
_HOTKEY_MGR = None
_JARVIS_PTT = None
_IS_MINI_MODE = False
_NORMAL_WINDOW_BOUNDS = None
_MINI_LOCK = threading.Lock()
_PREVIEW_ORIGIN = ""


def _ps_single_quote(val: str) -> str:
    """Escape a string as a PowerShell literal single-quoted string (no variable/backtick expansion)."""
    return "'" + str(val).replace("'", "''") + "'"


def inject_html_head_hook(raw_bytes: bytes, hook: bytes) -> bytes:
    """Insert a script hook inside <head> or after <!DOCTYPE html> so Standards Mode is never broken."""
    m_head = re.search(rb"<head\b[^>]*>", raw_bytes, flags=re.IGNORECASE)
    if m_head:
        pos = m_head.end()
        return raw_bytes[:pos] + hook + raw_bytes[pos:]
    m_html = re.search(rb"<html\b[^>]*>", raw_bytes, flags=re.IGNORECASE)
    if m_html:
        pos = m_html.end()
        return raw_bytes[:pos] + hook + raw_bytes[pos:]
    m_doc = re.search(rb"<!doctype\b[^>]*>", raw_bytes, flags=re.IGNORECASE)
    if m_doc:
        pos = m_doc.end()
        return raw_bytes[:pos] + hook + raw_bytes[pos:]
    return hook + raw_bytes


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
            with _PENDING_LOCK:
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
    st = get_settings()
    if not st.get("enable_circle_search", True):
        return
    run_circle_capture_flow(restore_after=True)


def toggle_mini_window(force_state: bool | None = None) -> bool:
    global _IS_MINI_MODE, _NORMAL_WINDOW_BOUNDS
    if _MAIN_WINDOW is None:
        return False
    with _MINI_LOCK:
        target = (not _IS_MINI_MODE) if force_state is None else bool(force_state)
        try:
            _MAIN_WINDOW.show()
            _MAIN_WINDOW.restore()
        except Exception:
            pass

        if target == _IS_MINI_MODE:
            return _IS_MINI_MODE

        user32 = ctypes.windll.user32
        if target:
            try:
                _NORMAL_WINDOW_BOUNDS = (
                    int(_MAIN_WINDOW.x),
                    int(_MAIN_WINDOW.y),
                    int(_MAIN_WINDOW.width),
                    int(_MAIN_WINDOW.height),
                )
            except Exception:
                _NORMAL_WINDOW_BOUNDS = None

            class RECT(ctypes.Structure):
                _fields_ = [
                    ("left", ctypes.c_long),
                    ("top", ctypes.c_long),
                    ("right", ctypes.c_long),
                    ("bottom", ctypes.c_long),
                ]

            rc = RECT()
            if user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rc), 0):
                wa_w = rc.right - rc.left
                wa_h = rc.bottom - rc.top
                wa_x, wa_y = rc.left, rc.top
            else:
                wa_w = user32.GetSystemMetrics(0) or 1366
                wa_h = user32.GetSystemMetrics(1) or 768
                wa_x, wa_y = 0, 0

            mini_w = min(420, max(320, wa_w - 40))
            mini_h = min(600, max(420, wa_h - 60))
            mini_x = wa_x + wa_w - mini_w - 18
            mini_y = wa_y + wa_h - mini_h - 18

            try:
                _MAIN_WINDOW.on_top = True
            except Exception:
                pass
            try:
                _MAIN_WINDOW.resize(mini_w, mini_h)
                _MAIN_WINDOW.move(mini_x, mini_y)
            except Exception:
                pass
            _IS_MINI_MODE = True
        else:
            try:
                _MAIN_WINDOW.on_top = False
            except Exception:
                pass
            if _NORMAL_WINDOW_BOUNDS and _NORMAL_WINDOW_BOUNDS[2] >= 500 and _NORMAL_WINDOW_BOUNDS[3] >= 400:
                nx, ny, nw, nh = _NORMAL_WINDOW_BOUNDS
            else:
                nw, nh = 1320, 860
                sw = user32.GetSystemMetrics(0) or 1366
                sh = user32.GetSystemMetrics(1) or 768
                nx = max(0, (sw - nw) // 2)
                ny = max(0, (sh - nh) // 2)
            try:
                _MAIN_WINDOW.resize(nw, nh)
                _MAIN_WINDOW.move(nx, ny)
            except Exception:
                pass
            _IS_MINI_MODE = False

        try:
            _MAIN_WINDOW.evaluate_js(f"if (window.setMiniModeUI) window.setMiniModeUI({str(_IS_MINI_MODE).lower()});")
        except Exception:
            pass
        return _IS_MINI_MODE


def _on_global_mini_hotkey():
    st = get_settings()
    if not st.get("enable_mini_mode", True):
        return
    toggle_mini_window()


def _on_state_saved(normalized: dict):
    if _HOTKEY_MGR is not None:
        s = normalized.get("settings", {})
        _HOTKEY_MGR.update_slot(1, bool(s.get("enable_circle_search", True)), str(s.get("circle_hotkey", "")))
        _HOTKEY_MGR.update_slot(2, bool(s.get("enable_mini_mode", True)), str(s.get("mini_hotkey", "")))


set_state_saved_hook(_on_state_saved)


def build_html() -> bytes:
    with open(HTML_FILE, "r", encoding="utf-8") as f:
        tpl = f.read()
    boot_json = json.dumps(
        {
            "MASCOT_SRC": MASCOT_DATA_URI,
            "WORK_DIR": get_projects_dir(get_settings()),
            "SESSION_TOKEN": SESSION_TOKEN,
            "PREVIEW_ORIGIN": _PREVIEW_ORIGIN,
        },
        ensure_ascii=False,
    ).replace("</", "<\\/")
    rendered = (
        tpl.replace("__MASCOT_DATA_URI__", MASCOT_DATA_URI)
        .replace("__KASPER_BOOT_JSON__", boot_json)
        .replace("__CSP_NONCE__", CSP_NONCE)
    )
    return rendered.encode("utf-8")


# ==================== Isolated Preview Server (Separate Cross-Origin Port) ====================
_PREVIEW_MIME = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".map": "application/json; charset=utf-8",
    ".xml": "application/xml; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".ico": "image/x-icon",
    ".wasm": "application/wasm",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".txt": "text/plain; charset=utf-8",
}

_PREVIEW_CONSOLE_HOOK = (
    b'<script>(function(){'
    b'function s(l,t){try{window.parent.postMessage({__kasperCanvasLog:true,level:l,text:String(t)},"*");}catch(e){}}'
    b'window.addEventListener("error",function(e){s("error",(e.message||"Error")+(e.lineno?" (str. "+e.lineno+")":""));});'
    b'window.addEventListener("unhandledrejection",function(e){s("error","Promise: "+(e.reason&&e.reason.message?e.reason.message:e.reason));});'
    b'var oe=console.error;console.error=function(){s("error",Array.from(arguments).join(" "));if(oe)oe.apply(console,arguments);};'
    b'})();</script>'
)


class PreviewHandler(BaseHTTPRequestHandler):
    """Serves ONLY static user project files on a separate localhost port (isolated origin)."""

    def log_message(self, format, *args):
        pass

    def _valid_host(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0].strip().lower()
        return host in ("127.0.0.1", "localhost")

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        if not self._valid_host() or not parsed.path.startswith("/preview/"):
            self.send_response(403 if not self._valid_host() else 404)
            self.end_headers()
            return

        rel_url = urllib.parse.unquote(parsed.path[len("/preview/"):]).lstrip("/")
        cfg_now = get_settings()
        proj_root = resolve_user_path("", root_dir=cfg_now.get("projects_dir", ""))
        target = os.path.abspath(os.path.join(proj_root, rel_url))
        if os.path.isdir(target):
            target = os.path.join(target, "index.html")
        if not is_safe_path_inside(target, proj_root) or is_protected_kasper_path(target) or not os.path.isfile(target):
            self.send_response(404)
            self.end_headers()
            return

        ext_low = os.path.splitext(target)[1].lower()
        ctype = _PREVIEW_MIME.get(ext_low, "application/octet-stream")
        try:
            with open(target, "rb") as f:
                raw_bytes = f.read()
            if ext_low in (".html", ".htm"):
                raw_bytes = inject_html_head_hook(raw_bytes, _PREVIEW_CONSOLE_HOOK)
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw_bytes)))
            self.end_headers()
            self.wfile.write(raw_bytes)
        except OSError:
            pass


# ==================== Main App HTTP Handler ====================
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
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except OSError:
            pass

    def _serve_index(self):
        if not self._valid_host():
            self.send_response(403)
            self.end_headers()
            return
        raw = build_html()
        preview_src = f" {_PREVIEW_ORIGIN}" if _PREVIEW_ORIGIN else ""
        # Strict script-src with cryptographic nonce: zero 'unsafe-inline' scripts!
        csp = (
            "default-src 'self' data: blob:; "
            f"script-src 'self' 'nonce-{CSP_NONCE}'; "
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com data:; "
            "img-src 'self' data: blob:; "
            "media-src 'self' data: blob:; "
            f"frame-src 'self'{preview_src} about: blob: data:; "
            "connect-src 'self'"
        )
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "SAMEORIGIN")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", csp)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except OSError:
            pass

    def _serve_ui_static(self, req_path: str):
        if not self._valid_host():
            self.send_response(403)
            self.end_headers()
            return
        rel = urllib.parse.unquote(req_path[len("/ui/"):]).lstrip("/")
        fpath = os.path.abspath(os.path.join(UI_DIR, rel))
        if not is_safe_path_inside(fpath, UI_DIR) or not os.path.isfile(fpath):
            self.send_response(404)
            self.end_headers()
            return
        ext = os.path.splitext(fpath)[1].lower()
        ctype = {
            ".css": "text/css; charset=utf-8",
            ".js": "application/javascript; charset=utf-8",
            ".mjs": "application/javascript; charset=utf-8",
        }.get(ext, "application/octet-stream")
        try:
            with open(fpath, "rb") as f:
                raw = f.read()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except OSError:
            pass

    def _serve_theme_media(self, req_path: str):
        if not self._valid_host():
            self.send_response(403)
            self.end_headers()
            return
        rel_name = urllib.parse.unquote(req_path[len("/theme_media/"):])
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

    def do_GET(self):
        parsed = urllib.parse.urlsplit(self.path)
        req_path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if req_path == "/":
            self._serve_index()
            return
        if req_path.startswith("/ui/"):
            self._serve_ui_static(req_path)
            return
        if req_path.startswith("/theme_media/"):
            self._serve_theme_media(req_path)
            return

        if not self._authorized():
            self.send_json({"error": "Unauthorized local request"}, status=403)
            return

        if req_path == "/api/state":
            self.send_json(load_data())
        elif req_path == "/api/clipboard":
            self.send_json({"text": read_clipboard_text()})
        elif req_path == "/api/memory":
            self.send_json({"text": read_memory_text()})
        elif req_path == "/api/circle_pending":
            global _PENDING_CIRCLE_IMAGE, _PENDING_PTT_PROMPT
            is_peek = (qs.get("peek", ["0"])[0] in ("1", "true", "yes"))
            if is_peek:
                img = ""
                ptt_txt = ""
            else:
                with _PENDING_LOCK:
                    img = _PENDING_CIRCLE_IMAGE
                    _PENDING_CIRCLE_IMAGE = ""
                    ptt_txt = _PENDING_PTT_PROMPT
                    _PENDING_PTT_PROMPT = ""
            hk_ok = _HOTKEY_MGR.status_ok if _HOTKEY_MGR else True
            hk_msg = _HOTKEY_MGR.status_text if _HOTKEY_MGR else ""
            mini_ok, mini_msg = _HOTKEY_MGR.get_slot_status(2) if _HOTKEY_MGR else (True, "")
            tg_ok, tg_msg = _TG_BRIDGE.get_status() if _TG_BRIDGE else (True, "Выключено")
            self.send_json({
                "image": img,
                "ptt_prompt": ptt_txt,
                "hotkey_ok": hk_ok,
                "hotkey_status": hk_msg,
                "mini_mode": _IS_MINI_MODE,
                "mini_hotkey_ok": mini_ok,
                "mini_hotkey_status": mini_msg,
                "tg_ok": tg_ok,
                "tg_status": tg_msg,
            })
        elif req_path == "/api/plugins":
            self.send_json({"plugins": list_plugins(get_settings()), "plugins_dir": PLUGINS_DIR})
        else:
            self.send_response(404)
            self.end_headers()

    def _handle_pick_projects_dir(self, body: dict, current_settings: dict):
        if not _PICK_FOLDER_LOCK.acquire(blocking=False):
            self.send_json({"ok": False, "error": "Окно выбора папки уже открыто"})
            return
        try:
            init_dir = get_projects_dir(current_settings)
            req_dir = str(body.get("initial_dir", "")).strip()
            if req_dir and os.path.isdir(req_dir):
                init_dir = req_dir

            safe_ps_dir = _ps_single_quote(os.path.abspath(init_dir))
            ps = (
                "Add-Type -AssemblyName System.Windows.Forms; "
                "$owner = New-Object System.Windows.Forms.Form; "
                "$owner.TopMost = $true; $owner.ShowInTaskbar = $false; "
                "$dlg = New-Object System.Windows.Forms.FolderBrowserDialog; "
                "$dlg.Description = 'Выбери папку, куда Каспер будет сохранять проекты'; "
                "$dlg.ShowNewFolderButton = $true; "
                f"$dlg.SelectedPath = {safe_ps_dir}; "
                "$res = $dlg.ShowDialog($owner); "
                "$owner.Dispose(); "
                "if ($res -eq [System.Windows.Forms.DialogResult]::OK) { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8; Write-Output $dlg.SelectedPath }"
            )
            cf = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-STA", "-Command", ps],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
                creationflags=cf,
            )
            chosen = (proc.stdout or "").strip()
            if chosen:
                self.send_json({"ok": True, "path": os.path.abspath(chosen)})
            else:
                self.send_json({"ok": False, "cancelled": True})
        except Exception as e:
            self.send_json({"ok": False, "error": str(e)})
        finally:
            _PICK_FOLDER_LOCK.release()

    def _handle_models(self, body: dict, current_settings: dict):
        base_url = body.get("base_url", "").rstrip("/")
        api_key = body.get("api_key", "")
        headers = {"User-Agent": "KasperCodeAgent/4.2"}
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

    def do_POST(self):
        if not self._authorized():
            self.send_json({"error": "Unauthorized local request"}, status=403)
            return

        req_path = urllib.parse.urlsplit(self.path).path

        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            self.send_json({"error": "Invalid Content-Length"}, status=400)
            return
        if length < 0:
            self.send_json({"error": "Invalid Content-Length"}, status=400)
            return
        if length > MAX_POST_BYTES:
            self.send_json({"error": "Payload Too Large"}, status=413)
            return

        try:
            body = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
        except Exception:
            self.send_json({"error": "Invalid JSON body"}, status=400)
            return

        light_state = get_light_state()
        current_settings = light_state.get("settings", default_settings())
        access_mode = light_state.get("access_mode", "ask")

        if req_path == "/api/save":
            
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

        elif req_path == "/api/config/save":
            if not isinstance(body, dict) or not isinstance(body.get("providers"), list) or not body["providers"]:
                self.send_json({"error": "Invalid config payload"}, status=400)
                return
            save_config_only(body)
            self.send_json({"ok": True})

        elif req_path == "/api/chat/save":
            if not isinstance(body, dict) or not isinstance(body.get("chat"), dict) or not body["chat"].get("id"):
                self.send_json({"error": "Invalid chat payload"}, status=400)
                return
            save_single_chat(body["chat"])
            self.send_json({"ok": True})

        elif req_path == "/api/hide_tray":
            hide_main_window()
            self.send_json({"ok": True})

        elif req_path == "/api/toggle_mini":
            force = body.get("force") if isinstance(body, dict) and "force" in body else None
            state_now = toggle_mini_window(force)
            self.send_json({"ok": True, "mini_mode": state_now})

        elif req_path == "/api/plugins/upload":
            ok, msg, installed = install_plugin_payload(body.get("filename", ""), body.get("content_b64", ""))
            latest_settings = current_settings
            if ok and installed:
                def _enable_installed(cfg: dict):
                    disabled = set(str(x) for x in (cfg.get("disabled_plugins") or []))
                    disabled.difference_update(installed)
                    cfg["disabled_plugins"] = sorted(disabled)
                    cfg["enable_plugins"] = True

                latest_settings = update_settings(_enable_installed)
            self.send_json({
                "ok": ok,
                "message": msg,
                "installed": installed,
                "plugins": list_plugins(latest_settings),
            })

        elif req_path == "/api/plugins/delete":
            pid = str(body.get("id", ""))
            ok, msg = delete_plugin_file(pid)
            latest_settings = current_settings
            if ok:
                def _drop_disabled(cfg: dict):
                    cfg["disabled_plugins"] = [x for x in (cfg.get("disabled_plugins") or []) if x != pid]

                latest_settings = update_settings(_drop_disabled)
            self.send_json({"ok": ok, "message": msg, "plugins": list_plugins(latest_settings)})

        elif req_path == "/api/plugins/open_dir":
            os.makedirs(PLUGINS_DIR, exist_ok=True)
            try:
                os.startfile(PLUGINS_DIR)
            except Exception:
                pass
            self.send_json({"ok": True})

        elif req_path == "/api/themes/open_dir":
            os.makedirs(THEMES_DIR, exist_ok=True)
            try:
                os.startfile(THEMES_DIR)
            except Exception:
                pass
            self.send_json({"ok": True})

        elif req_path == "/api/open_url":
            url = str(body.get("url", "")).strip()
            if url.startswith(("http://", "https://")):
                webbrowser.open(url)
            self.send_json({"ok": True})

        elif req_path == "/api/exec":
            if access_mode == "chat":
                self.send_json({"ok": False, "output": "Режим «только чат» активен — выполнение инструментов отключено."})
                return
            tool_name = body.get("tool", "")
            args = body.get("args", {})
            result = execute_pc_tool(tool_name, args, current_settings)
            self.send_json(result)

        elif req_path == "/api/canvas/save":
            result = execute_pc_tool(
                "write_file",
                {"path": str(body.get("path", "")), "content": str(body.get("content", ""))},
                current_settings,
            )
            self.send_json(result)

        elif req_path == "/api/run_python":
            if not current_settings.get("enable_code_runner", True):
                self.send_json({"ok": False, "output": "Запуск Python отключён в настройках"})
                return
            self.send_json(run_inline_python(body.get("code", ""), cwd=get_projects_dir(current_settings)))

        elif req_path == "/api/pick_projects_dir":
            self._handle_pick_projects_dir(body, current_settings)

        elif req_path == "/api/open_projects_dir":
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

        elif req_path == "/api/index_search":
            if not current_settings.get("enable_smart_index", True):
                self.send_json({"ok": False, "output": "Локальный поиск отключён в настройках"})
                return
            proj_root = get_projects_dir(current_settings)
            self.send_json(index_and_search_local(body.get("folder", ""), body.get("query", ""), root_dir=proj_root))

        elif req_path == "/api/folder":
            proj_root = get_projects_dir(current_settings)
            self.send_json({"tree": build_folder_tree(body.get("path", ""), root_dir=proj_root)})

        elif req_path == "/api/restore":
            if not current_settings.get("enable_backups", True):
                self.send_json({"ok": False, "error": "Бэкапы отключены в настройках"})
                return
            bp = resolve_user_path(body.get("backup_path", ""), root_dir=BACKUP_DIR)
            if not is_safe_path_inside(bp, BACKUP_DIR) or not os.path.exists(bp):
                self.send_json({"ok": False, "error": "Некорректный или отсутствующий файл бэкапа"})
                return
            tp = get_manifest_target(bp)
            if not tp or is_protected_kasper_path(tp):
                self.send_json({"ok": False, "error": "Целевой путь бэкапа не найден в манифесте или запрещён"})
                return
            parent = os.path.dirname(tp)
            if parent:
                os.makedirs(parent, exist_ok=True)
            shutil.copy2(bp, tp)
            self.send_json({"ok": True})

        elif req_path == "/api/screenshot":
            if not current_settings.get("enable_screenshot", True):
                self.send_json({"ok": False, "error": "Скриншоты отключены в настройках"})
                return
            ok, res = capture_screen_data_url()
            self.send_json({"ok": ok, "image": res} if ok else {"ok": False, "error": res})

        elif req_path == "/api/circle_search":
            if not current_settings.get("enable_circle_search", True):
                self.send_json({"ok": False, "error": "Circle to Search отключён в настройках"})
                return
            ok, res = run_circle_capture_flow(restore_after=False)
            self.send_json({"ok": ok, "image": res} if ok else {"ok": False, "error": res})

        elif req_path == "/api/export":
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

        elif req_path == "/api/models":
            self._handle_models(body, current_settings)

        elif req_path == "/api/chat":
            self._handle_chat_sse(body, current_settings, access_mode)
        else:
            self.send_response(404)
            self.end_headers()

            

    def _handle_chat_sse(self, body: dict, current_settings: dict, access_mode: str):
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
        req_tool_choice = str(body.get("tool_choice", "auto") or "auto").strip()
        if req_tool_choice not in ("auto", "required", "none"):
            req_tool_choice = "auto"

        sys_text = str(messages[0].get("content", "")) if messages and messages[0].get("role") == "system" else ""
        if "use_tools" in body:
            wants_tools = (access_mode != "chat") and bool(body.get("use_tools"))
        else:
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

        def _parse_tc_args(raw_args: str) -> tuple[bool, dict]:
            s_args = str(raw_args or "").strip()
            if not s_args:
                return True, {}
            try:
                val = json.loads(s_args)
                return True, (val if isinstance(val, dict) else {"value": val})
            except Exception:
                try:
                    sanitized = re.sub(
                        r'"((?:[^"\\]|\\.)*)"',
                        lambda m: m.group(0).replace("\r", "\\r").replace("\n", "\\n").replace("\t", "\\t"),
                        s_args,
                    )
                    val = json.loads(sanitized)
                    return True, (val if isinstance(val, dict) else {"value": val})
                except Exception:
                    return False, {}

        def _messages_to_text_fallback(orig_msgs: list) -> list:
            out_msgs: list[dict] = []
            for m in orig_msgs:
                if not isinstance(m, dict):
                    continue
                role = m.get("role", "user")
                content = m.get("content")
                if role == "assistant" and isinstance(m.get("tool_calls"), list) and m["tool_calls"]:
                    blocks = []
                    for tc in m["tool_calls"]:
                        fn = tc.get("function") or {}
                        tname = str(fn.get("name") or "")
                        ok_a, parsed_a = _parse_tc_args(fn.get("arguments", ""))
                        if tname:
                            blocks.append(
                                "<tool_call>\n"
                                + json.dumps({"tool": tname, "args": parsed_a if ok_a else {}}, ensure_ascii=False)
                                + "\n</tool_call>"
                            )
                    txt = (str(content or "") + "\n" + "\n".join(blocks)).strip()
                    out_msgs.append({"role": "assistant", "content": txt})
                elif role == "tool":
                    tname = str(m.get("name") or "tool")
                    txt = f'<tool_result tool="{tname}">\n{content or ""}\n</tool_result>'
                    if out_msgs and out_msgs[-1].get("role") == "user" and isinstance(out_msgs[-1].get("content"), str):
                        out_msgs[-1]["content"] += "\n\n" + txt
                    else:
                        out_msgs.append({"role": "user", "content": txt})
                else:
                    if role == "user" and out_msgs and out_msgs[-1].get("role") == "user" and isinstance(out_msgs[-1].get("content"), str) and isinstance(content, str):
                        out_msgs[-1]["content"] += "\n\n" + content
                    else:
                        out_msgs.append({"role": role, "content": "" if content is None else content})
            return out_msgs

        def stream_from(
            target_url: str,
            target_key: str,
            target_model: str,
            use_effort: bool,
            use_tools: bool,
            tool_choice: str = "auto",
            max_tokens: int = 16384,
        ):
            req_msgs = messages if use_tools else _messages_to_text_fallback(messages)
            payload_dict = {
                "model": target_model,
                "messages": req_msgs,
                "temperature": temp_val,
                "max_tokens": max_tokens,
                "stream": True,
            }
            if use_effort and reasoning_level in ("low", "medium", "high"):
                payload_dict["reasoning_effort"] = reasoning_level
            if use_tools:
                payload_dict["tools"] = build_openai_tools(current_settings)
                payload_dict["tool_choice"] = tool_choice

            req_payload = json.dumps(payload_dict).encode("utf-8")
            headers = {
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
                "User-Agent": "KasperCodeAgent/4.2",
            }
            if target_key:
                headers["Authorization"] = f"Bearer {target_key}"

            tool_calls_acc: dict[int, dict] = {}
            tc_id_to_idx: dict[str, int] = {}
            finish_reason = ""
            saw_done = False
            tool_call_truncated = False

            def _consume_chunk(chunk: dict) -> bool:
                nonlocal finish_reason
                if not isinstance(chunk, dict):
                    return False
                if chunk.get("error"):
                    err_obj = chunk["error"]
                    err_msg = err_obj.get("message", str(err_obj)) if isinstance(err_obj, dict) else str(err_obj)
                    send_sse({"error": err_msg})
                    return True
                choices = chunk.get("choices") or []
                if not choices:
                    return False
                ch0 = choices[0] or {}
                fr = ch0.get("finish_reason")
                if fr:
                    finish_reason = str(fr)
                delta = ch0.get("delta") or ch0.get("message") or {}
                out = {}
                reasoning_part = delta.get("reasoning_content") or delta.get("reasoning")
                if reasoning_part:
                    out["reasoning"] = reasoning_part
                if delta.get("content"):
                    out["content"] = delta["content"]

                for tc in delta.get("tool_calls") or []:
                    tc_id = str(tc.get("id") or "").strip()
                    raw_idx = tc.get("index")
                    if raw_idx is not None:
                        idx = int(raw_idx)
                        if tc_id:
                            tc_id_to_idx[tc_id] = idx
                    elif tc_id:
                        if tc_id in tc_id_to_idx:
                            idx = tc_id_to_idx[tc_id]
                        else:
                            idx = len(tool_calls_acc)
                            tc_id_to_idx[tc_id] = idx
                    else:
                        idx = max(tool_calls_acc.keys(), default=0)

                    entry = tool_calls_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    if tc_id and not entry["id"]:
                        entry["id"] = tc_id
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        entry["name"] += str(fn["name"])
                    if "arguments" in fn and fn["arguments"] is not None:
                        arg_piece = fn["arguments"]
                        if isinstance(arg_piece, dict):
                            entry["arguments"] += json.dumps(arg_piece, ensure_ascii=False)
                        else:
                            entry["arguments"] += str(arg_piece)

                if out and not send_sse(out):
                    return True
                return False

            with open_smart_request(f"{target_url}/chat/completions", req_payload, headers, "POST", timeout=180, settings=current_settings) as resp:
                first_line_checked = False
                for raw_line in resp:
                    if client_gone:
                        return
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if not line or line.startswith(":"):
                        continue
                    if not first_line_checked and line.startswith("{"):
                        rest_bytes = resp.read().decode("utf-8", errors="replace")
                        try:
                            full_obj = json.loads(line + rest_bytes)
                            saw_done = True
                            if _consume_chunk(full_obj):
                                return
                        except Exception:
                            pass
                        break
                    first_line_checked = True
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str:
                        continue
                    if data_str == "[DONE]":
                        saw_done = True
                        break
                    try:
                        chunk = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    if _consume_chunk(chunk):
                        return

            if not client_gone and tool_calls_acc:
                structured_calls = []
                for _, tc_item in sorted(tool_calls_acc.items(), key=lambda x: x[0]):
                    if not tc_item["name"]:
                        continue
                    ok_args, parsed_args = _parse_tc_args(tc_item["arguments"])
                    if not ok_args:
                        tool_call_truncated = True
                        continue
                    call_id = tc_item["id"] or f"call_{secrets.token_hex(6)}"
                    structured_calls.append({
                        "id": call_id,
                        "tool": tc_item["name"],
                        "args": parsed_args,
                    })
                if structured_calls:
                    send_sse({"tool_calls": structured_calls})

            if not client_gone:
                send_sse({
                    "done": True,
                    "finish_reason": finish_reason,
                    "saw_done": saw_done,
                    "tool_call_truncated": tool_call_truncated,
                })

        attempts = []
        use_eff_0 = reasoning_level in ("low", "medium", "high")
        attempts.append((use_eff_0, wants_tools, req_tool_choice, 16384))
        if wants_tools and req_tool_choice == "required":
            attempts.append((use_eff_0, True, "auto", 16384))
        if use_eff_0:
            attempts.append((False, wants_tools, "auto", 16384))
        if wants_tools:
            attempts.append((False, True, "auto", 8192))
        attempts.append((False, False, "auto", 8192))

        dedup_attempts = []
        for a in attempts:
            if a not in dedup_attempts:
                dedup_attempts.append(a)

        try:
            last_400_detail = ""
            succeeded = False
            for idx_a, (u_eff, u_tools, u_tc, u_max) in enumerate(dedup_attempts):
                try:
                    stream_from(base_url, api_key, model, use_effort=u_eff, use_tools=u_tools, tool_choice=u_tc, max_tokens=u_max)
                    succeeded = True
                    break
                except urllib.error.HTTPError as e_http:
                    if e_http.code != 400:
                        raise
                    last_400_detail = e_http.read().decode("utf-8", errors="replace").strip()[:240]
                    if idx_a + 1 < len(dedup_attempts):
                        next_eff, next_tools, next_tc, next_max = dedup_attempts[idx_a + 1]
                        send_sse({
                            "reasoning": f"[API HTTP 400 ({last_400_detail}) → повтор: tools={next_tools}, choice={next_tc}, effort={next_eff}, max={next_max}]\n"
                        })
                    else:
                        send_sse({"error": f"HTTP 400: {last_400_detail}"})
                        succeeded = True
            if not succeeded and last_400_detail and not client_gone:
                send_sse({"error": f"HTTP 400: {last_400_detail}"})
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
        cw_params = inspect.signature(webview.create_window).parameters
        if "text_select" in cw_params:
            cw_kwargs["text_select"] = True
        if "icon" in cw_params and os.path.exists(icon_path):
            cw_kwargs["icon"] = icon_path
        _MAIN_WINDOW = webview.create_window("Kasper Code", url, **cw_kwargs)

        def on_closing():
            st = get_settings()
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
    icon_file = ensure_mascot_icon(ICON_FILE)

    _TRAY_CONTROLLER = WindowsTrayIcon(
        icon_path=icon_file,
        on_open_cb=show_main_window,
        on_hide_cb=hide_main_window,
        on_exit_cb=quit_application,
    )
    _TRAY_CONTROLLER.start()

    _TG_BRIDGE = TelegramBridge(get_light_state, request_fn=open_smart_request)
    _TG_BRIDGE.start()

    def _enqueue_voice_chat(prompt_text: str):
        global _PENDING_PTT_PROMPT
        with _PENDING_LOCK:
            _PENDING_PTT_PROMPT = prompt_text
        show_main_window()

    _JARVIS_PTT = JarvisPushToTalk(
        get_light_state,
        open_smart_request,
        _enqueue_voice_chat,
        settings_loader_fn=get_settings,
    )
    _JARVIS_PTT.start()

    init_cfg = get_settings()
    _HOTKEY_MGR = GlobalHotkeyManager(_on_global_circle_hotkey)
    _HOTKEY_MGR.register_slot(
        2,
        bool(init_cfg.get("enable_mini_mode", True)),
        str(init_cfg.get("mini_hotkey", "Ctrl+Shift+M")),
        _on_global_mini_hotkey,
    )
    _HOTKEY_MGR.start(
        bool(init_cfg.get("enable_circle_search", True)),
        str(init_cfg.get("circle_hotkey", "Ctrl+Shift+Space")),
    )

    preview_port = find_free_port()
    _PREVIEW_ORIGIN = f"http://127.0.0.1:{preview_port}"
    preview_server = ThreadingHTTPServer(("127.0.0.1", preview_port), PreviewHandler)
    threading.Thread(target=preview_server.serve_forever, daemon=True).start()

    port = find_free_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), KasperHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        start_native_window(f"http://127.0.0.1:{port}", icon_file)
    finally:
        MCP_POOL.shutdown_all()
        if _TRAY_CONTROLLER:
            _TRAY_CONTROLLER.remove()
        if _JARVIS_PTT:
            _JARVIS_PTT.stop()
        if _HOTKEY_MGR:
            _HOTKEY_MGR.stop()
        if _TG_BRIDGE:
            _TG_BRIDGE.stop()
        preview_server.shutdown()
        server.shutdown()
