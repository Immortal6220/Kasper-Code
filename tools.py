import base64
import ctypes
from ctypes import wintypes
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

from doc_index import index_and_search_local_core, read_document_file_core
from mcp_manager import MCP_POOL
from net_utils import is_public_url, open_smart_request
from plugins_manager import (
    delete_plugin_file_core,
    install_plugin_payload_core,
    list_plugins_core,
    read_claude_skill_core,
)

CODE_DIR = os.path.dirname(os.path.abspath(__file__))
if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    APP_DIR = os.path.dirname(CODE_DIR) if os.path.basename(CODE_DIR).lower() == "code" else CODE_DIR
BASE_DIR = os.path.join(APP_DIR, "KasperData")
DEFAULT_PROJECTS_DIR = os.path.join(BASE_DIR, "projects")
TEMP_DIR = os.path.join(BASE_DIR, ".tmp")
os.makedirs(BASE_DIR, exist_ok=True)
os.makedirs(DEFAULT_PROJECTS_DIR, exist_ok=True)
os.makedirs(TEMP_DIR, exist_ok=True)

# Перенаправляем временные файлы Python и дочерних скриптов с диска C: в KasperData\.tmp
os.environ["TMP"] = TEMP_DIR
os.environ["TEMP"] = TEMP_DIR
tempfile.tempdir = TEMP_DIR

# Одноразовый перенос старых данных из AppData\Local\KasperCode (если они там были)
_OLD_LOCAL_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "KasperCode")
if (
    os.path.abspath(_OLD_LOCAL_DIR) != os.path.abspath(BASE_DIR)
    and os.path.isdir(_OLD_LOCAL_DIR)
    and not os.path.exists(os.path.join(BASE_DIR, "config.json"))
):
    try:
        for _item in os.listdir(_OLD_LOCAL_DIR):
            _src = os.path.join(_OLD_LOCAL_DIR, _item)
            _dst = os.path.join(BASE_DIR, _item)
            if not os.path.exists(_dst):
                shutil.move(_src, _dst)
        shutil.rmtree(_OLD_LOCAL_DIR, ignore_errors=True)
    except Exception:
        pass

BACKUP_DIR = os.path.join(BASE_DIR, ".kasper_backups")
CHATS_STORAGE_DIR = os.path.join(BASE_DIR, "chats")
EXPORT_DIR = os.path.join(BASE_DIR, "exports")
PLUGINS_DIR = os.path.join(BASE_DIR, "plugins")
MEMORY_FILE = os.path.join(BASE_DIR, "MEMORY.md")
INDEX_DB_FILE = os.path.join(BASE_DIR, ".kasper_index_fts5.sqlite")
MANIFEST_FILE = os.path.join(BACKUP_DIR, "manifest.json")

WEBVIEW_DIR = os.path.join(BASE_DIR, ".webview2")

_PROTECTED_FILES = {
    os.path.normcase(os.path.realpath(os.path.join(BASE_DIR, fn)))
    for fn in (
        "config.json",
        "kasper_chats.json",
        "claude_chats.json",
        ".kasper_index_fts5.sqlite",
        ".kasper_index_fts5.sqlite-wal",
        ".kasper_index_fts5.sqlite-shm",
    )
}

_MANIFEST_LOCK = threading.Lock()

BLOCKED_PATTERNS = [
    r"\bFormat-Volume\b",
    r"\bClear-Disk\b",
    r"\bInitialize-Disk\b",
    r"\bStop-Computer\b",
    r"\bRestart-Computer\b",
    r"\bRemove-Item\b(?=[^\n]*(?:-Recurse|-r\b))(?=[^\n]*(?:-Force|-f\b))(?=[^\n]*(?:[A-Za-z]:\\|[A-Za-z]:/|\$env:SystemRoot|\$env:USERPROFILE|\$env:WINDIR))",
    r"\b(?:rm|del|erase)\b[^\n]*(?:/s\b|-Recurse)[^\n]*(?:[A-Za-z]:\\|\$env:SystemRoot|\$env:USERPROFILE)",
    r"\b(?:rd|rmdir)\b[^\n]*(?:/s\b|-Recurse)[^\n]*(?:[A-Za-z]:\\|\$env:SystemRoot|\$env:USERPROFILE)",
    r"(?:^|\s)-(?:e|ec|en|enc|enco|encod|encode|encoded|encodedc|encodedco|encodedcom|encodedcomm|encodedcomma|encodedcomman|encodedcommand)\b",
    r"\breg\s+delete\s+HKLM\b",
    r"\b(?:Invoke-Expression|iex)\b",
    r"\b(?:DownloadString|DownloadFile)\s*\(",
    r"KasperData[/\\](?:config\.json|kasper_chats\.json|claude_chats\.json|\.kasper_backups)",
]


def get_projects_dir(settings: dict | None = None) -> str:
    raw = ""
    if isinstance(settings, dict):
        raw = str(settings.get("projects_dir", "")).strip()
    if not raw:
        cfg_file = os.path.join(BASE_DIR, "config.json")
        if os.path.exists(cfg_file):
            try:
                with open(cfg_file, "r", encoding="utf-8") as f:
                    cfg_data = json.load(f)
                if isinstance(cfg_data, dict) and isinstance(cfg_data.get("settings"), dict):
                    raw = str(cfg_data["settings"].get("projects_dir", "")).strip()
            except Exception:
                pass
    if raw:
        expanded = os.path.abspath(os.path.expandvars(raw))
        try:
            os.makedirs(expanded, exist_ok=True)
            return expanded
        except OSError:
            pass
    os.makedirs(DEFAULT_PROJECTS_DIR, exist_ok=True)
    return DEFAULT_PROJECTS_DIR


def resolve_user_path(path_str: str, root_dir: str | None = None) -> str:
    base = os.path.abspath(root_dir) if root_dir else get_projects_dir()
    raw = os.path.expandvars(str(path_str or "").strip())
    if not raw:
        return base
    if not os.path.isabs(raw):
        raw = os.path.join(base, raw)
    return os.path.abspath(raw)


def is_safe_path_inside(candidate: str, root: str) -> bool:
    """Symlink-safe containment check using os.path.realpath()."""
    try:
        c_real = os.path.realpath(os.path.abspath(candidate))
        r_real = os.path.realpath(os.path.abspath(root))
        return os.path.commonpath([c_real, r_real]) == r_real
    except Exception:
        return False


def is_protected_kasper_path(path_str: str) -> bool:
    """Blocks access to Kasper's own secrets (config.json with API keys, backups, plugins, raw chat store)."""
    try:
        real_p = os.path.normcase(os.path.realpath(os.path.abspath(path_str)))
    except Exception:
        return True
    if real_p in _PROTECTED_FILES:
        return True
    for protected_dir in (BACKUP_DIR, PLUGINS_DIR, CHATS_STORAGE_DIR, WEBVIEW_DIR):
        if is_safe_path_inside(real_p, protected_dir):
            return True
    return False


def _load_manifest() -> dict:
    if not os.path.exists(MANIFEST_FILE):
        return {}
    try:
        with open(MANIFEST_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_manifest(manifest: dict) -> None:
    os.makedirs(BACKUP_DIR, exist_ok=True)
    tmp = f"{MANIFEST_FILE}.{threading.get_ident()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    os.replace(tmp, MANIFEST_FILE)


def get_manifest_target(backup_path: str) -> str:
    b_abs = os.path.abspath(backup_path)
    with _MANIFEST_LOCK:
        manifest = _load_manifest()
        entry = manifest.get(b_abs) or manifest.get(os.path.basename(b_abs))
        if isinstance(entry, dict):
            return os.path.abspath(entry.get("target", ""))
        if isinstance(entry, str):
            return os.path.abspath(entry)
    return ""


def _create_backup(target_path: str) -> str:
    if not os.path.exists(target_path) or not os.path.isfile(target_path):
        return ""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.basename(target_path))
    bpath = os.path.abspath(os.path.join(BACKUP_DIR, f"{stamp}_{safe_name}.bak"))
    shutil.copy2(target_path, bpath)
    with _MANIFEST_LOCK:
        manifest = _load_manifest()
        manifest[bpath] = {"target": os.path.abspath(target_path), "created": time.time()}
        _save_manifest(manifest)
    return bpath


def read_memory_text() -> str:
    if not os.path.exists(MEMORY_FILE):
        return ""
    try:
        with open(MEMORY_FILE, "r", encoding="utf-8") as f:
            return f.read()[-6000:]
    except OSError:
        return ""


def save_memory_note(note: str) -> tuple[bool, str]:
    clean = str(note or "").strip()
    if not clean:
        return False, "Пустая заметка"
    try:
        line = f"- [{time.strftime('%Y-%m-%d %H:%M')}] {clean}\n"
        with open(MEMORY_FILE, "a", encoding="utf-8") as f:
            f.write(line)
        return True, f"Сохранено в MEMORY.md: {clean}"
    except OSError as e:
        return False, f"Ошибка записи MEMORY.md: {e}"


def _read_clipboard_win32() -> str | None:
    if os.name != "nt":
        return None
    CF_UNICODETEXT = 13
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL

    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL

    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return ""
    if not user32.OpenClipboard(None):
        return None
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def _write_clipboard_win32(text: str) -> bool:
    if os.name != "nt":
        return False
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL

    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL

    raw = (text + "\x00").encode("utf-16-le")
    h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(raw))
    if not h_mem:
        return False
    ptr = kernel32.GlobalLock(h_mem)
    if not ptr:
        kernel32.GlobalFree(h_mem)
        return False
    ctypes.memmove(ptr, raw, len(raw))
    kernel32.GlobalUnlock(h_mem)

    if not user32.OpenClipboard(None):
        kernel32.GlobalFree(h_mem)
        return False
    try:
        user32.EmptyClipboard()
        if not user32.SetClipboardData(CF_UNICODETEXT, h_mem):
            kernel32.GlobalFree(h_mem)
            return False
        return True
    finally:
        user32.CloseClipboard()


def read_clipboard_text() -> str:
    try:
        win_txt = _read_clipboard_win32()
        if win_txt is not None:
            return win_txt
    except Exception:
        pass
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            creationflags=creationflags,
        )
        return (proc.stdout or "").strip()
    except Exception:
        return ""


def build_folder_tree(folder_path: str, max_depth: int = 3, max_entries: int = 120, root_dir: str | None = None) -> str:
    root = resolve_user_path(folder_path, root_dir=root_dir)
    if not os.path.exists(root):
        return f"Путь не найден: {root}"
    if os.path.isfile(root):
        return root
    lines = [root]
    count = 0
    for cur_root, dirs, files in os.walk(root):
        dirs[:] = [d for d in sorted(dirs) if not d.startswith(".") and d not in ("__pycache__", "node_modules", ".git")]
        rel = os.path.relpath(cur_root, root)
        depth = 0 if rel == "." else len(rel.split(os.sep))
        if depth > max_depth:
            dirs[:] = []
            continue
        indent = "  " * depth
        if rel != ".":
            lines.append(f"{indent}{os.path.basename(cur_root)}/")
            count += 1
        for fname in sorted(files):
            if count >= max_entries:
                lines.append("  ... (обрезано)")
                return "\n".join(lines)
            lines.append(f"{indent}  {fname}")
            count += 1
    return "\n".join(lines)


def run_powershell(command: str, timeout: int = 45, cwd: str | None = None) -> tuple[bool, str]:
    cmd = str(command or "").strip()
    if not cmd:
        return False, "Пустая команда PowerShell"
    for pat in BLOCKED_PATTERNS:
        if re.search(pat, cmd, flags=re.IGNORECASE):
            return False, f"Команда заблокирована фильтром безопасности: {pat}"
    utf8_cmd = "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; $OutputEncoding = [System.Text.Encoding]::UTF8; " + cmd
    try:
        work_cwd = cwd or get_projects_dir()
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", utf8_cmd],
            cwd=work_cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=creationflags,
        )
        out = (proc.stdout or "") + (("\n[STDERR]\n" + proc.stderr) if proc.stderr else "")
        out = out.strip() or "(Команда выполнена без вывода)"
        if len(out) > 12000:
            out = out[:12000] + "\n... (вывод обрезан)"
        return proc.returncode == 0, out
    except subprocess.TimeoutExpired:
        return False, f"Таймаут выполнения ({timeout}с)"
    except Exception as e:
        return False, f"Ошибка PowerShell: {e}"


def _resolve_python_cmd() -> list[str] | None:
    """Return a real Python interpreter command even when running inside a PyInstaller .exe."""
    if not getattr(sys, "frozen", False):
        return [sys.executable]
    for name in ("python", "python3"):
        found = shutil.which(name)
        if found:
            return [found]
    py_launcher = shutil.which("py")
    if py_launcher:
        return [py_launcher, "-3"]
    return None


def run_inline_python(code: str, timeout: int = 20, cwd: str | None = None) -> dict:
    src = str(code or "")
    if not src.strip():
        return {"ok": False, "output": "Пустой код"}
    py_cmd = _resolve_python_cmd()
    if not py_cmd:
        return {
            "ok": False,
            "output": "Системный Python не найден в PATH. Установи Python 3 (с галочкой Add to PATH), чтобы запускать код из .exe.",
        }
    tmp_file = None
    try:
        work_cwd = cwd or get_projects_dir()
        os.makedirs(TEMP_DIR, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", suffix=".py", dir=TEMP_DIR, delete=False, encoding="utf-8") as tf:
            tf.write(src)
            tmp_file = tf.name
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        py_env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
        proc = subprocess.run(
            [*py_cmd, tmp_file],
            cwd=work_cwd,
            env=py_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=creationflags,
        )
        out = (proc.stdout or "") + (("\n[STDERR]\n" + proc.stderr) if proc.stderr else "")
        out = out.strip() or "(Готово, вывода нет)"
        return {"ok": proc.returncode == 0, "output": out[:8000]}
    except subprocess.TimeoutExpired:
        return {"ok": False, "output": f"Таймаут выполнения Python ({timeout}с)"}
    except Exception as e:
        return {"ok": False, "output": f"Ошибка запуска Python: {e}"}
    finally:
        if tmp_file and os.path.exists(tmp_file):
            try:
                os.remove(tmp_file)
            except OSError:
                pass


def capture_screen_data_url() -> tuple[bool, str]:
    try:
        from PIL import Image, ImageGrab
        img = ImageGrab.grab()
        w, h = img.size
        max_side = 1280
        if max(w, h) > max_side:
            ratio = max_side / float(max(w, h))
            resample = getattr(Image, "Resampling", Image).LANCZOS
            img = img.resize((int(w * ratio), int(h * ratio)), resample)
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=78)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return True, f"data:image/jpeg;base64,{b64}"
    except Exception:
        pass

    ps_script = (
        "Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
        "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
        "$bmp=New-Object System.Drawing.Bitmap($b.Width,$b.Height); "
        "$g=[System.Drawing.Graphics]::FromImage($bmp); "
        "$g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size); "
        "$ms=New-Object System.IO.MemoryStream; "
        "$bmp.Save($ms,[System.Drawing.Imaging.ImageFormat]::Jpeg); "
        "[Convert]::ToBase64String($ms.ToArray()); "
        "$g.Dispose(); $bmp.Dispose(); $ms.Dispose()"
    )
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=creationflags,
        )
        b64 = (proc.stdout or "").strip()
        if proc.returncode == 0 and b64:
            return True, f"data:image/jpeg;base64,{b64}"
        err = (proc.stderr or "").strip() or "пустой вывод PowerShell"
        return False, f"Ошибка создания скриншота: {err}"
    except Exception as e:
        return False, f"Ошибка создания скриншота: {e}"


def gui_input_action(args: dict) -> tuple[bool, str]:
    action = str(args.get("action", "")).lower().strip()
    try:
        import pyautogui
        pyautogui.FAILSAFE = True
        if action in ("click", "double_click", "right_click", "move"):
            x = int(args.get("x", 0))
            y = int(args.get("y", 0))
            pyautogui.moveTo(x, y, duration=0.1)
            if action == "click":
                pyautogui.click(x, y)
            elif action == "double_click":
                pyautogui.doubleClick(x, y)
            elif action == "right_click":
                pyautogui.rightClick(x, y)
            return True, f"GUI {action} -> ({x}, {y})"
        if action == "scroll":
            delta = int(args.get("delta", -300))
            pyautogui.scroll(delta)
            return True, f"GUI scroll {delta}"
        if action == "type":
            txt = str(args.get("text", ""))
            if txt.isascii():
                pyautogui.write(txt, interval=0.02)
            else:
                prev_clip = read_clipboard_text()
                if not _write_clipboard_win32(txt):
                    return False, "Не удалось поместить Unicode-текст в буфер обмена"
                time.sleep(0.03)
                pyautogui.hotkey("ctrl", "v")
                time.sleep(0.05)
                if prev_clip:
                    _write_clipboard_win32(prev_clip)
            return True, f"GUI typed ({len(txt)} симв.)"
        if action == "hotkey":
            keys = [k.strip() for k in str(args.get("keys", "")).split("+") if k.strip()]
            if not keys:
                return False, "Не указаны клавиши для hotkey"
            pyautogui.hotkey(*keys)
            return True, f"GUI hotkey {'+'.join(keys)}"
        return False, f"Неизвестное GUI-действие: {action}"
    except Exception as e:
        return False, f"Ошибка GUI (нужен pyautogui): {e}"


def fetch_web_text(url: str, settings: dict | None = None) -> tuple[bool, str, bool]:
    u = str(url or "").strip()
    if not u.startswith(("http://", "https://")):
        return False, "Разрешены только ссылки http:// и https://", False
    if not is_public_url(u):
        return False, "Доступ к локальным, приватным или зарезервированным адресам запрещён", False
    try:
        headers = {"User-Agent": "KasperCodeAgent/4.2"}
        with open_smart_request(u, None, headers, "GET", timeout=18, settings=settings, enforce_public=True) as resp:
            final_url = resp.geturl()
            if final_url and not is_public_url(final_url):
                return False, "Редирект на локальный/приватный адрес заблокирован", False
            raw = resp.read(200000).decode("utf-8", errors="replace")
            text = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", raw, flags=re.I)
            text = re.sub(r"<[^>]+>", " ", text)
            text = re.sub(r"\s+", " ", text).strip()
            return True, text[:10000] or "(Пустая страница)", True
    except Exception as e:
        return False, f"Ошибка загрузки URL: {e}", False


# ==================== Re-exported modular facades ====================
def read_document_file(path_str: str, root_dir: str | None = None) -> tuple[bool, str]:
    return read_document_file_core(path_str, resolve_user_path, is_protected_kasper_path, root_dir=root_dir)


def index_and_search_local(folder: str, query: str, root_dir: str | None = None) -> dict:
    return index_and_search_local_core(
        folder,
        query,
        INDEX_DB_FILE,
        resolve_user_path,
        is_safe_path_inside,
        is_protected_kasper_path,
        root_dir=root_dir,
    )


def list_plugins(settings: dict | None = None) -> list[dict]:
    return list_plugins_core(PLUGINS_DIR, settings)


def install_plugin_payload(filename: str, content_b64: str) -> tuple[bool, str, list[str]]:
    return install_plugin_payload_core(PLUGINS_DIR, filename, content_b64, is_safe_path_inside)


def delete_plugin_file(plugin_id: str) -> tuple[bool, str]:
    return delete_plugin_file_core(PLUGINS_DIR, plugin_id, is_safe_path_inside)


def get_mcp_tools_for_server(server_name: str, server_cfg: dict) -> list[dict]:
    return MCP_POOL.list_tools(server_name, server_cfg)


def read_claude_skill(skill_query: str, settings: dict) -> tuple[bool, str]:
    return read_claude_skill_core(PLUGINS_DIR, skill_query, settings, is_safe_path_inside)


def create_project_folder(project_name: str, files: dict | None, settings: dict) -> dict:
    proj_root = get_projects_dir(settings)
    raw_name = os.path.basename(str(project_name or "").strip().rstrip("\\/"))
    safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw_name).strip(". ")
    if not safe_name:
        safe_name = f"project_{time.strftime('%Y%m%d_%H%M%S')}"
    proj_dir = os.path.abspath(os.path.join(proj_root, safe_name))
    if not is_safe_path_inside(proj_dir, proj_root) or os.path.realpath(proj_dir) == os.path.realpath(proj_root):
        return {"ok": False, "output": "Некорректное имя папки проекта"}
    try:
        os.makedirs(proj_dir, exist_ok=True)
        created_files: list[str] = []
        if isinstance(files, dict):
            for rel_path, content in files.items():
                rel_clean = str(rel_path or "").strip().lstrip("\\/")
                if not rel_clean:
                    continue
                target = os.path.abspath(os.path.join(proj_dir, rel_clean))
                if not is_safe_path_inside(target, proj_dir) or is_protected_kasper_path(target):
                    continue
                if settings.get("enable_backups", True) and os.path.exists(target):
                    _create_backup(target)
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "w", encoding="utf-8") as f:
                    f.write(str(content or ""))
                created_files.append(rel_clean)
        extra = f"\nСозданы файлы: {', '.join(created_files)}" if created_files else ""
        return {
            "ok": True,
            "output": f"Папка проекта готова: {proj_dir}{extra}",
            "project_dir": proj_dir,
        }
    except Exception as e:
        return {"ok": False, "output": f"Ошибка создания папки проекта: {e}"}


def _tool_read_file(args: dict, proj_root: str) -> dict:
    p = resolve_user_path(args.get("path", ""), root_dir=proj_root)
    if is_protected_kasper_path(p):
        return {"ok": False, "output": "Чтение защищённых системных файлов KasperData запрещено"}
    if not os.path.exists(p):
        return {"ok": False, "output": f"Файл не найден: {p}"}
    if os.path.isdir(p):
        return {"ok": False, "output": f"Это папка, а не файл: {p} (используй list_dir)"}
    try:
        with open(p, "rb") as fb:
            head = fb.read(1024)
        if b"\x00" in head:
            size_kb = round(os.path.getsize(p) / 1024, 1)
            return {"ok": False, "output": f"Файл бинарный ({size_kb} КБ) и не может быть прочитан как текст: {p}"}
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            full_txt = f.read()
        lines = full_txt.splitlines()
        total_lines = len(lines)
        start_line = args.get("start_line")
        end_line = args.get("end_line")
        if start_line is not None or end_line is not None:
            s_idx = max(1, int(start_line or 1))
            e_idx = min(total_lines, int(end_line or (s_idx + 250)))
            sliced = lines[s_idx - 1 : e_idx]
            numbered = "\n".join(f"{s_idx + i}: {ln}" for i, ln in enumerate(sliced))
            if len(numbered) > 20000:
                numbered = numbered[:20000] + "\n... (обрезано, сузь диапазон строк)"
            return {
                "ok": True,
                "output": f"[Файл: {p} | строки {s_idx}-{e_idx} из {total_lines}]\n{numbered}",
            }
        if len(full_txt) <= 22000:
            return {"ok": True, "output": full_txt}
        numbered_head = "\n".join(f"{i + 1}: {ln}" for i, ln in enumerate(lines[:300]))
        return {
            "ok": True,
            "output": (
                f"[Файл большой: {len(full_txt)} симв., {total_lines} строк. Показаны строки 1-300. "
                f"Для чтения остальных используй read_file с start_line и end_line]\n{numbered_head[:20000]}"
            ),
        }
    except Exception as e:
        return {"ok": False, "output": f"Ошибка чтения: {e}"}


def _tool_edit_file(args: dict, proj_root: str, settings: dict) -> dict:
    p = resolve_user_path(args.get("path", ""), root_dir=proj_root)
    if not is_safe_path_inside(p, proj_root):
        return {"ok": False, "output": f"Изменение файлов за пределы папки проектов запрещено: {p}"}
    if is_protected_kasper_path(p):
        return {"ok": False, "output": "Изменение защищённых системных файлов KasperData запрещено"}
    if not os.path.isfile(p):
        return {"ok": False, "output": f"Файл не найден для редактирования: {p}"}
    old_text = str(args.get("old_text", ""))
    new_text = str(args.get("new_text", ""))
    if not old_text:
        return {"ok": False, "output": "Параметр old_text не может быть пустым"}
    try:
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            src = f.read()
        norm_src = src.replace("\r\n", "\n")
        norm_old = old_text.replace("\r\n", "\n")
        norm_new = new_text.replace("\r\n", "\n")
        count = norm_src.count(norm_old)
        if count == 0:
            return {
                "ok": False,
                "output": "Фрагмент old_text не найден в файле. Прочитай нужные строки через read_file и передай точный фрагмент.",
            }
        if count > 1 and not bool(args.get("replace_all", False)):
            return {
                "ok": False,
                "output": f"Фрагмент old_text встречается в файле {count} раз(а). Укажи больше окружающих строк в old_text, чтобы место было уникальным.",
            }
        backup_path = _create_backup(p) if settings.get("enable_backups", True) else ""
        updated = norm_src.replace(norm_old, norm_new) if bool(args.get("replace_all", False)) else norm_src.replace(norm_old, norm_new, 1)
        if "\r\n" in src:
            updated = updated.replace("\n", "\r\n")
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(updated)
        res = {"ok": True, "output": f"Файл обновлён (edit_file): {p} (замен: {count if args.get('replace_all') else 1})"}
        if backup_path:
            res["backup_path"] = backup_path
        return res
    except Exception as e:
        return {"ok": False, "output": f"Ошибка редактирования файла: {e}"}


def _tool_write_file(args: dict, proj_root: str, settings: dict) -> dict:
    p = resolve_user_path(args.get("path", ""), root_dir=proj_root)
    if not is_safe_path_inside(p, proj_root):
        return {"ok": False, "output": f"Запись за пределы папки проектов запрещена: {p}"}
    if is_protected_kasper_path(p):
        return {"ok": False, "output": "Запись в защищённые системные файлы KasperData запрещена"}
    content = str(args.get("content", ""))
    try:
        backup_path = ""
        if settings.get("enable_backups", True) and os.path.exists(p):
            backup_path = _create_backup(p)
        parent = os.path.dirname(p)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(content)
        res = {"ok": True, "output": f"Файл записан: {p} ({len(content)} симв.)"}
        if backup_path:
            res["backup_path"] = backup_path
        return res
    except Exception as e:
        return {"ok": False, "output": f"Ошибка записи файла: {e}"}


def execute_pc_tool(tool_name: str, args: dict, settings: dict) -> dict:
    args = args if isinstance(args, dict) else {}
    t = str(tool_name or "").strip()
    proj_root = get_projects_dir(settings)

    if t == "create_project":
        return create_project_folder(args.get("name", ""), args.get("files"), settings)
    if t == "powershell":
        ok, out = run_powershell(args.get("command", ""), cwd=proj_root)
        return {"ok": ok, "output": out}
    if t == "read_file":
        return _tool_read_file(args, proj_root)
    if t == "edit_file":
        return _tool_edit_file(args, proj_root, settings)
    if t == "write_file":
        return _tool_write_file(args, proj_root, settings)
    if t == "list_dir":
        return {"ok": True, "output": build_folder_tree(args.get("path", ""), root_dir=proj_root)}

    if t == "open_canvas":
        if settings.get("enable_canvas", True) is False:
            return {"ok": False, "output": "Live Canvas выключен в настройках"}
        code = str(args.get("code", ""))
        title = str(args.get("title", "Live Canvas")).strip() or "Live Canvas"
        lang = str(args.get("lang", "html")).strip() or "html"
        if not code.strip():
            return {"ok": False, "output": "Пустой код для Canvas"}
        return {
            "ok": True,
            "output": f"Код открыт в Live Canvas («{title}», {len(code)} симв.).",
            "canvas_payload": {"code": code, "title": title, "lang": lang},
        }

    if t == "screenshot":
        if settings.get("enable_screenshot", True) is False:
            return {"ok": False, "output": "Скриншоты отключены в настройках"}
        ok, data_url = capture_screen_data_url()
        return {"ok": True, "output": "Скриншот сделан.", "image_data_url": data_url} if ok else {"ok": False, "output": data_url}

    if t == "gui_input":
        if not settings.get("enable_gui_control", False):
            return {"ok": False, "output": "GUI-управление выключено в настройках"}
        ok, out = gui_input_action(args)
        return {"ok": ok, "output": out}

    if t == "fetch_url":
        if settings.get("enable_web", True) is False:
            return {"ok": False, "output": "Выход в интернет выключен в настройках"}
        ok, out, from_web = fetch_web_text(args.get("url", ""), settings=settings)
        return {"ok": ok, "output": out, "from_web": from_web}

    if t == "read_doc":
        if settings.get("enable_doc_reader", True) is False:
            return {"ok": False, "output": "Чтение документов выключено в настройках"}
        ok, out = read_document_file(args.get("path", ""), root_dir=proj_root)
        return {"ok": ok, "output": out}

    if t == "search_index":
        if settings.get("enable_smart_index", True) is False:
            return {"ok": False, "output": "Локальный поиск выключен в настройках"}
        return index_and_search_local(args.get("folder", ""), args.get("query", ""), root_dir=proj_root)

    if t == "save_memory":
        if settings.get("enable_memory", True) is False:
            return {"ok": False, "output": "Долгая память выключена в настройках"}
        ok, out = save_memory_note(args.get("note", ""))
        return {"ok": ok, "output": out}

    if t == "read_skill":
        ok, out = read_claude_skill(args.get("skill_name", "") or args.get("name", ""), settings)
        return {"ok": ok, "output": out}

    if t.startswith("mcp__"):
        if settings.get("enable_plugins", True) is False:
            return {"ok": False, "output": "Плагины и MCP выключены в настройках"}
        parts = t.split("__", 2)
        if len(parts) != 3:
            return {"ok": False, "output": f"Некорректное имя MCP-инструмента: {t}"}
        _, srv_key, mcp_tool_name = parts
        target_name = None
        target_cfg = None
        for pl in list_plugins(settings):
            if not pl.get("enabled"):
                continue
            for sname, scfg in (pl.get("mcp_servers") or {}).items():
                if (re.sub(r"[^A-Za-z0-9_]", "_", sname).strip("_") or "srv") == srv_key:
                    target_name = sname
                    target_cfg = scfg
                    break
            if target_cfg:
                break
        if not target_cfg or not target_name:
            return {"ok": False, "output": f"MCP-сервер «{srv_key}» не найден или выключен"}
        ok, res = MCP_POOL.call_tool(target_name, target_cfg, mcp_tool_name, args, timeout=30.0)
        if not ok:
            return {"ok": False, "output": str(res)}
        if isinstance(res, dict) and isinstance(res.get("content"), list):
            chunks = [c.get("text", json.dumps(c, ensure_ascii=False)) for c in res["content"] if isinstance(c, dict)]
            return {"ok": not bool(res.get("isError")), "output": ("\n".join(chunks) or "(Готово)")[:12000]}
        return {"ok": True, "output": json.dumps(res, ensure_ascii=False)[:12000]}

    if t.startswith("plugin_"):
        if settings.get("enable_plugins", True) is False:
            return {"ok": False, "output": "Плагины выключены в настройках"}
        pname = re.sub(r"[^A-Za-z0-9_]", "", t[7:])
        disabled = set(str(x) for x in (settings.get("disabled_plugins") or []))
        if pname in disabled:
            return {"ok": False, "output": f"Плагин «{pname}» выключен в настройках"}
        pfile = os.path.join(PLUGINS_DIR, f"{pname}.py")
        if not os.path.exists(pfile):
            matched = next(
                (pl for pl in list_plugins(settings) if pl.get("kind") == "python" and pl.get("id") == pname),
                None,
            )
            if matched:
                cand = os.path.abspath(os.path.join(PLUGINS_DIR, str(matched.get("filename", ""))))
                if is_safe_path_inside(cand, PLUGINS_DIR):
                    pfile = cand
        if os.path.exists(pfile):
            try:
                spec = importlib.util.spec_from_file_location(f"kasper_plugin_{pname}", pfile)
                mod = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(mod)
                for fn_name in ("run", "main", "execute"):
                    if hasattr(mod, fn_name) and callable(getattr(mod, fn_name)):
                        fn = getattr(mod, fn_name)
                        try:
                            res = fn(args)
                        except TypeError:
                            res = fn()
                        return {"ok": True, "output": str(res if res is not None else "(Выполнено)")}
                return {"ok": False, "output": f"В плагине {pname}.py нет функции run(args), main(args) или execute(args)"}
            except Exception as e:
                return {"ok": False, "output": f"Ошибка выполнения плагина {pname}: {e}"}
        return {"ok": False, "output": f"Плагин {pname}.py не найден в {PLUGINS_DIR}"}

    return {"ok": False, "output": f"Неизвестный инструмент: {t}"}
