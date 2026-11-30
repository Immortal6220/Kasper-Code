import base64
import ctypes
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
import urllib.request
import webbrowser
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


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
    from telegram_bot import TelegramBridge
    from tools import (
        BACKUP_DIR,
        BASE_DIR,
        EXPORT_DIR,
        PLUGINS_DIR,
        build_folder_tree,
        capture_screen_data_url,
        execute_pc_tool,
        get_manifest_target,
        index_and_search_local,
        is_safe_path_inside,
        read_clipboard_text,
        read_memory_text,
        resolve_user_path,
        run_inline_python,
    )
except Exception:
    show_native_error(traceback.format_exc()[-3500:])
    sys.exit(1)

BUNDLE_DIR = getattr(sys, "_MEIPASS", BASE_DIR)
DATA_FILE = os.path.join(BASE_DIR, "kasper_chats.json")
LEGACY_DATA_FILE = os.path.join(BASE_DIR, "claude_chats.json")
ICON_FILE = os.path.join(BASE_DIR, "mascot.ico")
HTML_FILE = os.path.join(BUNDLE_DIR, "index.html")
SESSION_TOKEN = secrets.token_hex(24)
STATE_LOCK = threading.Lock()
_CACHED_STATE = None
_CACHED_MTIME_NS = None
_CACHED_PATH = None

MASCOT_PALETTE = {
    ".": (0, 0, 0, 0),
    "O": (15, 11, 36, 255),
    "D": (33, 24, 71, 255),
    "P": (47, 35, 96, 255),
    "L": (64, 49, 128, 255),
    "H": (84, 66, 163, 255),
    "Y": (245, 166, 35, 255),
    "G": (255, 214, 68, 255),
    "W": (255, 248, 200, 255),
    "M": (214, 30, 122, 255),
    "K": (255, 82, 172, 255),
    "B": (24, 168, 240, 255),
    "C": (88, 228, 255, 255),
    "I": (214, 251, 255, 255),
    "E": (13, 10, 30, 255),
}

MASCOT_GRID = [
    "............................",
    "............................",
    "..........GGG...............",
    ".........GWWYG..............",
    ".........GYYYG.......Y......",
    "..........YYY.......Y.......",
    "...........YY......Y........",
    "............YY....Y.........",
    ".............YYYYY..........",
    "..............YY............",
    "...........OOOOOO...........",
    ".........OOHHHHHHOO.........",
    "...K....OHHLLLLLLHHO........",
    "...KK..OHLLPPPPOOOOO........",
    "...KMK.OLPPPPPOBBBBBO.......",
    "....KMKOLPPPPOBIIIIBBO......",
    ".....KMOLPPPPOBIIIEEBBO.....",
    "......MOLPPPPOBIIIEWBBO.....",
    "......OLPPPPPOBIIIEEBBO.....",
    "......ODPPPPPOBIIIIBBO......",
    ".......ODDPPPPOBBBBBO.......",
    ".....OOODDDPPPPOOOOO........",
    "..OOOPDOODDDPPPPPO..........",
    "..OOOO...OOOOOOOO...........",
    "..........OPDO...OPDO.......",
    ".........OPDO...OPDO........",
    ".........OOO....OOO.........",
    "............................",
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
        png56 = render_mascot_png(scale=2)
        png112 = render_mascot_png(scale=4)
        images = [(56, png56), (112, png112)]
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
        "ru_thinking": True,
        "enable_screenshot": True,
        "enable_gui_control": False,
        "enable_backups": True,
        "enable_clipboard_watcher": False,
        "enable_web": True,
        "enable_telegram": False,
        "tg_token": "",
        "tg_chat_id": "",
        "enable_offline_fallback": False,
        "enable_emotions": True,
        "theme": "amber",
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
            {
                "id": "local",
                "name": "Local (Ollama / LM Studio)",
                "base_url": "http://127.0.0.1:11434/v1",
                "api_key": "ollama",
                "selected_model": "gemma4:e4b",
                "models": ["gemma4:e4b", "qwen3:8b"],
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
        fn_schema("powershell", "Выполнить команду PowerShell в Windows.", {"command": {"type": "string"}}, ["command"]),
        fn_schema("read_file", "Прочитать текстовый файл.", {"path": {"type": "string"}}, ["path"]),
        fn_schema(
            "write_file",
            "Создать или перезаписать файл с авто-бэкапом.",
            {"path": {"type": "string"}, "content": {"type": "string"}},
            ["path", "content"],
        ),
        fn_schema("list_dir", "Показать список файлов и папок в директории.", {"path": {"type": "string"}}, ["path"]),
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
    return tools


def load_data() -> dict:
    global _CACHED_STATE, _CACHED_MTIME_NS, _CACHED_PATH
    with STATE_LOCK:
        for path in (DATA_FILE, LEGACY_DATA_FILE):
            if os.path.exists(path):
                try:
                    st_ns = os.stat(path).st_mtime_ns
                    if _CACHED_STATE is not None and _CACHED_PATH == path and _CACHED_MTIME_NS == st_ns:
                        return _CACHED_STATE
                    with open(path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                        if isinstance(data, dict) and isinstance(data.get("providers"), list) and data["providers"]:
                            if "access_mode" not in data:
                                data["access_mode"] = "ask"
                            merged = default_settings()
                            merged.update(data.get("settings", {}))
                            data["settings"] = merged
                            if "macros" not in data:
                                data["macros"] = default_state()["macros"]
                            _CACHED_STATE = data
                            _CACHED_MTIME_NS = st_ns
                            _CACHED_PATH = path
                            return data
                except (OSError, json.JSONDecodeError):
                    pass
        fresh = default_state()
        _CACHED_STATE = fresh
        _CACHED_MTIME_NS = None
        _CACHED_PATH = None
        return fresh


def save_data(data: dict) -> None:
    global _CACHED_STATE, _CACHED_MTIME_NS, _CACHED_PATH
    with STATE_LOCK:
        tmp_path = DATA_FILE + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, DATA_FILE)
        _CACHED_STATE = data
        _CACHED_MTIME_NS = os.stat(DATA_FILE).st_mtime_ns
        _CACHED_PATH = DATA_FILE


def build_html() -> bytes:
    with open(HTML_FILE, "r", encoding="utf-8") as f:
        tpl = f.read()
    escaped_dir = BASE_DIR.replace("\\", "\\\\")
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

        if not self._authorized():
            self.send_json({"error": "Unauthorized local request"}, status=403)
            return

        if self.path == "/api/state":
            self.send_json(load_data())
        elif self.path == "/api/clipboard":
            self.send_json({"text": read_clipboard_text()})
        elif self.path == "/api/memory":
            self.send_json({"text": read_memory_text()})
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

        elif self.path == "/api/index_search":
            if not current_settings.get("enable_smart_index", True):
                self.send_json({"ok": False, "output": "Локальный поиск отключён в настройках"})
                return
            self.send_json(index_and_search_local(body.get("folder", BASE_DIR), body.get("query", "")))

        elif self.path == "/api/folder":
            self.send_json({"tree": build_folder_tree(body.get("path", BASE_DIR))})

        elif self.path == "/api/restore":
            if not current_settings.get("enable_backups", True):
                self.send_json({"ok": False, "error": "Бэкапы отключены в настройках"})
                return
            bp = resolve_user_path(body.get("backup_path", ""))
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
            headers = {"User-Agent": "KasperCodeAgent/3.4"}
            if api_key:
                headers["Authorization"] = f"Bearer {api_key}"
            req = urllib.request.Request(f"{base_url}/models", headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=20) as resp:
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
            offline_fallback = bool(body.get("offline_fallback", False))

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
                    "User-Agent": "KasperCodeAgent/3.4",
                }
                if target_key:
                    headers["Authorization"] = f"Bearer {target_key}"
                req = urllib.request.Request(f"{target_url}/chat/completions", data=req_payload, headers=headers, method="POST")
                tool_calls_acc = {}

                with urllib.request.urlopen(req, timeout=180) as resp:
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
                    first_tc = sorted(tool_calls_acc.items(), key=lambda x: x[0])[0][1]
                    if first_tc["name"]:
                        try:
                            parsed_args = json.loads(first_tc["arguments"]) if first_tc["arguments"].strip() else {}
                        except Exception:
                            parsed_args = {}
                        tc_xml = (
                            "\n<tool_call>\n"
                            + json.dumps({"tool": first_tc["name"], "args": parsed_args}, ensure_ascii=False)
                            + "\n</tool_call>"
                        )
                        send_sse({"content": tc_xml})

            try:
                try:
                    stream_from(base_url, api_key, model, use_effort=True, use_tools=wants_tools)
                except urllib.error.HTTPError as e400:
                    if e400.code == 400 and (reasoning_level or wants_tools):
                        stream_from(base_url, api_key, model, use_effort=False, use_tools=False)
                    else:
                        raise
            except Exception as primary_err:
                if client_gone:
                    return
                if offline_fallback and "127.0.0.1" not in base_url:
                    try:
                        fallback_note = f"[Офлайн-резерв: {primary_err} — переключение на локальную Ollama]\n"
                        if not send_sse({"reasoning": fallback_note}):
                            return
                        stream_from("http://127.0.0.1:11434/v1", "ollama", "gemma4:e4b", use_effort=False, use_tools=False)
                        return
                    except Exception as local_err:
                        if client_gone:
                            return
                        primary_err = f"Облако: {primary_err} | Ollama: {local_err}"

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
    try:
        import webview
    except Exception as e:
        show_native_error(f"Не найден модуль pywebview ({e}).")
        return

    try:
        cw_kwargs = {"width": 1320, "height": 860, "background_color": "#1B1B1E"}
        if "icon" in inspect.signature(webview.create_window).parameters and os.path.exists(icon_path):
            cw_kwargs["icon"] = icon_path
        webview.create_window("Kasper Code", url, **cw_kwargs)

        start_kwargs = {"gui": "edgechromium"}
        if "icon" in inspect.signature(webview.start).parameters and os.path.exists(icon_path):
            start_kwargs["icon"] = icon_path
        webview.start(**start_kwargs)
    except Exception as e:
        show_native_error(f"Ошибка при открытии окна Kasper Code:\n{e}")


if __name__ == "__main__":
    os.makedirs(PLUGINS_DIR, exist_ok=True)
    icon_file = ensure_mascot_icon()
    tg_bridge = TelegramBridge(load_data)
    tg_bridge.start()
    port = find_free_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), KasperHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        start_native_window(f"http://127.0.0.1:{port}", icon_file)
    finally:
        tg_bridge.running = False
        server.shutdown()