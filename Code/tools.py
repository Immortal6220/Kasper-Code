import ast
import base64
import ctypes
from ctypes import wintypes
import importlib.util
import io
import ipaddress
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import xml.etree.ElementTree as ET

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
EXPORT_DIR = os.path.join(BASE_DIR, "exports")
PLUGINS_DIR = os.path.join(BASE_DIR, "plugins")
MEMORY_FILE = os.path.join(BASE_DIR, "MEMORY.md")
INDEX_DB_FILE = os.path.join(BASE_DIR, ".kasper_index_fts5.sqlite")
MANIFEST_FILE = os.path.join(BACKUP_DIR, "manifest.json")

_MANIFEST_LOCK = threading.Lock()
_INDEX_LOCK = threading.Lock()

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
    try:
        c_abs = os.path.abspath(candidate)
        r_abs = os.path.abspath(root)
        return os.path.commonpath([c_abs, r_abs]) == r_abs
    except Exception:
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
    tmp = MANIFEST_FILE + ".tmp"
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
    try:
        work_cwd = cwd or get_projects_dir()
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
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


def run_inline_python(code: str, timeout: int = 20, cwd: str | None = None) -> dict:
    src = str(code or "")
    if not src.strip():
        return {"ok": False, "output": "Пустой код"}
    tmp_file = None
    try:
        work_cwd = cwd or get_projects_dir()
        os.makedirs(TEMP_DIR, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", suffix=".py", dir=TEMP_DIR, delete=False, encoding="utf-8") as tf:
            tf.write(src)
            tmp_file = tf.name
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            [sys.executable, tmp_file],
            cwd=work_cwd,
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
        from PIL import ImageGrab
        img = ImageGrab.grab()
        w, h = img.size
        max_side = 1280
        if max(w, h) > max_side:
            ratio = max_side / float(max(w, h))
            img = img.resize((int(w * ratio), int(h * ratio)))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=78)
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
        elif action == "scroll":
            delta = int(args.get("delta", -300))
            pyautogui.scroll(delta)
            return True, f"GUI scroll {delta}"
        elif action == "type":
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
        elif action == "hotkey":
            keys = [k.strip() for k in str(args.get("keys", "")).split("+") if k.strip()]
            if not keys:
                return False, "Не указаны клавиши для hotkey"
            pyautogui.hotkey(*keys)
            return True, f"GUI hotkey {'+'.join(keys)}"
        return False, f"Неизвестное GUI-действие: {action}"
    except Exception as e:
        return False, f"Ошибка GUI (нужен pyautogui): {e}"


def is_public_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
    except Exception:
        return False
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    host = parsed.hostname.strip().lower()
    if host in ("localhost", "ip6-localhost", "ip6-loopback"):
        return False
    try:
        direct_ip = ipaddress.ip_address(host)
        if getattr(direct_ip, "ipv4_mapped", None):
            direct_ip = direct_ip.ipv4_mapped
        return not (
            direct_ip.is_private
            or direct_ip.is_loopback
            or direct_ip.is_link_local
            or direct_ip.is_reserved
            or direct_ip.is_multicast
            or direct_ip.is_unspecified
        )
    except ValueError:
        pass

    try:
        infos = socket.getaddrinfo(host, None)
        if not infos:
            return False
        for info in infos:
            ip_str = info[4][0].split("%")[0]
            ip_obj = ipaddress.ip_address(ip_str)
            if getattr(ip_obj, "ipv4_mapped", None):
                ip_obj = ip_obj.ipv4_mapped
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_reserved
                or ip_obj.is_multicast
                or ip_obj.is_unspecified
            ):
                return False
        return True
    except OSError:
        return False


def fetch_web_text(url: str) -> tuple[bool, str, bool]:
    u = str(url or "").strip()
    if not u.startswith(("http://", "https://")):
        return False, "Разрешены только ссылки http:// и https://", False
    if not is_public_url(u):
        return False, "Доступ к локальным, приватным или зарезервированным адресам запрещён", False
    try:
        req = urllib.request.Request(u, headers={"User-Agent": "KasperCodeAgent/3.8"})
        with urllib.request.urlopen(req, timeout=15) as resp:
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


def _read_xlsx_text(path_str: str, limit: int = 10000) -> str:
    ns = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path_str, "r") as zf:
        names = set(zf.namelist())
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in ss_root.findall(".//main:si", ns):
                parts = [t.text or "" for t in si.findall(".//main:t", ns)]
                shared_strings.append("".join(parts))

        sheet_names = sorted(
            n for n in names
            if re.match(r"^xl/worksheets/sheet\d+\.xml$", n)
        )
        if not sheet_names:
            return "(Таблица XLSX не содержит листов)"

        out_lines: list[str] = []
        total_len = 0
        for s_idx, s_name in enumerate(sheet_names, start=1):
            out_lines.append(f"=== Лист {s_idx} ({os.path.basename(s_name)}) ===")
            sh_root = ET.fromstring(zf.read(s_name))
            for row in sh_root.findall(".//main:sheetData/main:row", ns):
                row_vals: list[str] = []
                for cell in row.findall("main:c", ns):
                    c_type = cell.attrib.get("t", "")
                    val_str = ""
                    if c_type == "inlineStr":
                        val_str = "".join(t.text or "" for t in cell.findall(".//main:t", ns))
                    else:
                        v_el = cell.find("main:v", ns)
                        raw_v = (v_el.text or "") if v_el is not None else ""
                        if c_type == "s" and raw_v.isdigit():
                            idx = int(raw_v)
                            val_str = shared_strings[idx] if 0 <= idx < len(shared_strings) else raw_v
                        else:
                            val_str = raw_v
                    row_vals.append(val_str.replace("\n", " ").strip())
                if any(row_vals):
                    line = "\t".join(row_vals)
                    out_lines.append(line)
                    total_len += len(line) + 1
                    if total_len >= limit:
                        return "\n".join(out_lines)[:limit]
        return "\n".join(out_lines)[:limit] or "(Пустая таблица XLSX)"


def read_document_file(path_str: str, root_dir: str | None = None) -> tuple[bool, str]:
    p = resolve_user_path(path_str, root_dir=root_dir)
    if not os.path.exists(p):
        return False, f"Файл не найден: {p}"
    ext = os.path.splitext(p)[1].lower()
    try:
        if ext == ".zip":
            with zipfile.ZipFile(p, "r") as zf:
                names = zf.namelist()[:100]
                return True, "Архив ZIP:\n" + "\n".join(names)
        if ext == ".docx":
            with zipfile.ZipFile(p, "r") as zf:
                xml_bytes = zf.read("word/document.xml")
            root = ET.fromstring(xml_bytes)
            ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
            paras = ["".join(t.text or "" for t in el.findall(".//w:t", ns)) for el in root.findall(".//w:p", ns)]
            return True, "\n".join(x for x in paras if x)[:10000]
        if ext == ".xlsx":
            return True, _read_xlsx_text(p, limit=10000)
        if ext == ".pdf":
            try:
                from pypdf import PdfReader
                reader = PdfReader(p)
                pages = [(pg.extract_text() or "") for pg in reader.pages[:25]]
                return True, "\n\n".join(pages)[:10000]
            except ImportError:
                return False, "Для чтения PDF установи пакет pypdf"
        with open(p, "r", encoding="utf-8", errors="replace") as f:
            return True, f.read(10000)
    except Exception as e:
        return False, f"Ошибка чтения документа: {e}"


def _build_fts5_query(raw_query: str) -> str:
    tokens = re.findall(r"[\w\u0400-\u04FF]+", raw_query)
    if not tokens:
        return ""
    return " AND ".join(f'"{tok}"*' for tok in tokens[:10])


def index_and_search_local(folder: str, query: str, root_dir: str | None = None) -> dict:
    root = resolve_user_path(folder or "", root_dir=root_dir)
    q = str(query or "").strip()
    if not os.path.exists(root):
        return {"ok": False, "output": f"Папка не найдена: {root}"}

    exts = {".py", ".js", ".html", ".css", ".json", ".md", ".txt", ".ini", ".cfg", ".toml", ".ps1"}
    with _INDEX_LOCK:
        try:
            conn = sqlite3.connect(INDEX_DB_FILE)
            cur = conn.cursor()
            cur.execute("CREATE TABLE IF NOT EXISTS file_meta (path TEXT PRIMARY KEY, mtime REAL, size INTEGER)")
            has_fts5 = True
            try:
                cur.execute("CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(path, content)")
            except sqlite3.OperationalError:
                has_fts5 = False
                cur.execute("CREATE TABLE IF NOT EXISTS docs_plain (path TEXT PRIMARY KEY, content TEXT)")

            existing_meta = {
                row[0]: (row[1], row[2])
                for row in cur.execute("SELECT path, mtime, size FROM file_meta").fetchall()
            }
            seen_paths: set[str] = set()
            updated_count = 0

            for cur_r, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("__pycache__", ".git", "node_modules")]
                for fn in files:
                    if os.path.splitext(fn)[1].lower() not in exts:
                        continue
                    fp = os.path.abspath(os.path.join(cur_r, fn))
                    try:
                        st = os.stat(fp)
                        if st.st_size > 512000:
                            continue
                        seen_paths.add(fp)
                        prev = existing_meta.get(fp)
                        if prev and prev[0] == st.st_mtime and prev[1] == st.st_size:
                            continue
                        with open(fp, "r", encoding="utf-8", errors="replace") as f:
                            body = f.read()
                        cur.execute("INSERT OR REPLACE INTO file_meta VALUES (?, ?, ?)", (fp, st.st_mtime, st.st_size))
                        if has_fts5:
                            cur.execute("DELETE FROM docs_fts WHERE path = ?", (fp,))
                            cur.execute("INSERT INTO docs_fts (path, content) VALUES (?, ?)", (fp, body))
                        else:
                            cur.execute("INSERT OR REPLACE INTO docs_plain VALUES (?, ?)", (fp, body))
                        updated_count += 1
                    except OSError:
                        pass

            stale_paths = [
                p for p in existing_meta
                if is_safe_path_inside(p, root) and p not in seen_paths
            ]
            for sp in stale_paths:
                cur.execute("DELETE FROM file_meta WHERE path = ?", (sp,))
                if has_fts5:
                    cur.execute("DELETE FROM docs_fts WHERE path = ?", (sp,))
                else:
                    cur.execute("DELETE FROM docs_plain WHERE path = ?", (sp,))

            conn.commit()

            if not q:
                cnt = len(seen_paths)
                conn.close()
                mode_lbl = "FTS5" if has_fts5 else "SQLite"
                return {
                    "ok": True,
                    "output": f"Индекс ({mode_lbl}) актуален: {cnt} файлов в {root} (обновлено: {updated_count}, удалено: {len(stale_paths)})",
                }

            rows = []
            if has_fts5:
                fts_q = _build_fts5_query(q)
                if fts_q:
                    try:
                        rows = cur.execute(
                            "SELECT path, content FROM docs_fts WHERE docs_fts MATCH ? ORDER BY rank LIMIT 20",
                            (fts_q,),
                        ).fetchall()
                    except sqlite3.OperationalError:
                        rows = []
            if not rows:
                tbl = "docs_fts" if has_fts5 else "docs_plain"
                rows = cur.execute(
                    f"SELECT path, content FROM {tbl} WHERE content LIKE ? LIMIT 20",
                    (f"%{q}%",),
                ).fetchall()

            conn.close()

            filtered_rows = [(p, txt) for p, txt in rows if is_safe_path_inside(p, root)][:15]
            if not filtered_rows:
                return {"ok": True, "output": f"Совпадений по «{q}» не найдено."}
            out = []
            q_lower = q.lower()
            for path, txt in filtered_rows:
                idx = txt.lower().find(q_lower)
                if idx == -1:
                    first_tok = next(iter(re.findall(r"[\w\u0400-\u04FF]+", q_lower)), "")
                    idx = txt.lower().find(first_tok) if first_tok else 0
                idx = max(0, idx)
                snippet = txt[max(0, idx - 80): idx + 140].replace("\n", " ")
                out.append(f"- {path}\n  ...{snippet}...")
            return {"ok": True, "output": "\n".join(out)}
        except Exception as e:
            return {"ok": False, "output": f"Ошибка индекса: {e}"}


_MCP_TOOLS_CACHE: dict[str, tuple[float, list[dict]]] = {}
_MCP_CACHE_LOCK = threading.Lock()


def _sanitize_plugin_stem(raw_name: str) -> str:
    stem = os.path.splitext(os.path.basename(raw_name))[0]
    stem = re.sub(r"-(?:main|master)$", "", stem, flags=re.I)
    clean = re.sub(r"[^A-Za-z0-9_]", "_", stem).strip("_")
    if not clean:
        clean = f"plugin_{int(time.time())}"
    if clean[0].isdigit():
        clean = "p_" + clean
    return clean[:50]


def _parse_frontmatter(md_text: str) -> tuple[dict, str]:
    text = md_text.lstrip("\ufeff")
    m = re.match(r"^---\s*\r?\n([\s\S]*?)\r?\n---\s*\r?\n?([\s\S]*)$", text)
    if not m:
        return {}, text
    meta_raw, body = m.group(1), m.group(2)
    meta: dict[str, str] = {}
    cur_key = None
    for line in meta_raw.splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue
        kv = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
        if kv:
            cur_key = kv.group(1).strip().lower()
            val = kv.group(2).strip().strip('"').strip("'")
            meta[cur_key] = val
        elif cur_key and line.startswith((" ", "\t")):
            meta[cur_key] = (meta.get(cur_key, "") + " " + line.strip()).strip()
    return meta, body


def _extract_plugin_meta(pfile: str, fallback_name: str) -> tuple[str, str]:
    title = fallback_name
    desc = "Пользовательский Python-плагин"
    try:
        with open(pfile, "r", encoding="utf-8", errors="replace") as f:
            src = f.read(16000)
        tree = ast.parse(src)
        doc = ast.get_docstring(tree)
        if doc:
            lines = [ln.strip() for ln in doc.strip().splitlines() if ln.strip()]
            if lines:
                desc = lines[0][:180]
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        if target.id in ("PLUGIN_NAME", "NAME", "TITLE") and node.value.value.strip():
                            title = node.value.value.strip()[:60]
                        elif target.id in ("PLUGIN_DESCRIPTION", "DESCRIPTION", "DESC") and node.value.value.strip():
                            desc = node.value.value.strip()[:180]
    except Exception:
        pass
    return title, desc


def _inspect_claude_dir(pdir: str, fallback_id: str) -> dict:
    title = fallback_id
    desc = "Плагин / навык Claude Code"
    skills: list[dict] = []
    commands: list[dict] = []
    mcp_servers: dict[str, dict] = {}

    for pj in (os.path.join(pdir, ".claude-plugin", "plugin.json"), os.path.join(pdir, "plugin.json")):
        if os.path.isfile(pj):
            try:
                with open(pj, "r", encoding="utf-8", errors="replace") as f:
                    pdata = json.load(f)
                if isinstance(pdata, dict):
                    if pdata.get("name"):
                        title = str(pdata["name"]).strip()[:60]
                    if pdata.get("description"):
                        desc = str(pdata["description"]).strip()[:200]
            except Exception:
                pass
            break

    root_skill = os.path.join(pdir, "SKILL.md")
    if os.path.isfile(root_skill):
        try:
            with open(root_skill, "r", encoding="utf-8", errors="replace") as f:
                fm, body = _parse_frontmatter(f.read(24000))
            s_name = fm.get("name") or title
            s_desc = fm.get("description") or next((ln.strip("# ").strip() for ln in body.splitlines() if ln.strip()), desc)
            if title == fallback_id and fm.get("name"):
                title = fm["name"][:60]
            if desc == "Плагин / навык Claude Code" and s_desc:
                desc = s_desc[:200]
            skills.append({"name": s_name, "description": s_desc[:220], "rel_path": "SKILL.md"})
        except Exception:
            pass

    skills_sub = os.path.join(pdir, "skills")
    if os.path.isdir(skills_sub):
        for sub in sorted(os.listdir(skills_sub)):
            sm = os.path.join(skills_sub, sub, "SKILL.md")
            if os.path.isfile(sm):
                try:
                    with open(sm, "r", encoding="utf-8", errors="replace") as f:
                        fm, body = _parse_frontmatter(f.read(24000))
                    s_name = fm.get("name") or sub
                    s_desc = fm.get("description") or next((ln.strip("# ").strip() for ln in body.splitlines() if ln.strip()), "Навык Claude")
                    skills.append({"name": s_name, "description": s_desc[:220], "rel_path": f"skills/{sub}/SKILL.md"})
                except Exception:
                    pass

    cmds_sub = os.path.join(pdir, "commands")
    if os.path.isdir(cmds_sub):
        for cfn in sorted(os.listdir(cmds_sub)):
            if not cfn.endswith(".md"):
                continue
            cpath = os.path.join(cmds_sub, cfn)
            if not os.path.isfile(cpath):
                continue
            try:
                with open(cpath, "r", encoding="utf-8", errors="replace") as f:
                    fm, body = _parse_frontmatter(f.read(24000))
                cname = re.sub(r"[^A-Za-z0-9_-]", "-", os.path.splitext(cfn)[0]).strip("-").lower()
                cdesc = fm.get("description") or next((ln.strip("# ").strip() for ln in body.splitlines() if ln.strip()), f"Команда /{cname}")
                if cname:
                    commands.append({"cmd": f"/{cname}", "description": cdesc[:120], "template": body.strip()})
            except Exception:
                pass

    agents_sub = os.path.join(pdir, "agents")
    if os.path.isdir(agents_sub):
        for afn in sorted(os.listdir(agents_sub)):
            if not afn.endswith(".md"):
                continue
            apath = os.path.join(agents_sub, afn)
            if not os.path.isfile(apath):
                continue
            try:
                with open(apath, "r", encoding="utf-8", errors="replace") as f:
                    fm, body = _parse_frontmatter(f.read(24000))
                aname = fm.get("name") or os.path.splitext(afn)[0]
                adesc = fm.get("description") or next((ln.strip("# ").strip() for ln in body.splitlines() if ln.strip()), "Субагент Claude")
                skills.append({"name": f"agent:{aname}", "description": adesc[:220], "rel_path": f"agents/{afn}"})
            except Exception:
                pass

    for mfn in (".mcp.json", "mcp.json"):
        mpath = os.path.join(pdir, mfn)
        if os.path.isfile(mpath):
            try:
                with open(mpath, "r", encoding="utf-8", errors="replace") as f:
                    mdata = json.load(f)
                srvs = mdata.get("mcpServers") if isinstance(mdata.get("mcpServers"), dict) else (mdata if isinstance(mdata, dict) else {})
                for sname, scfg in srvs.items():
                    if isinstance(scfg, dict) and scfg.get("command"):
                        mcp_servers[sname] = scfg
            except Exception:
                pass

    if desc == "Плагин / навык Claude Code" and (skills or commands or mcp_servers):
        parts = []
        if skills:
            parts.append(f"навыков: {len(skills)}")
        if commands:
            parts.append(f"команд: {len(commands)}")
        if mcp_servers:
            parts.append(f"MCP: {len(mcp_servers)}")
        desc = f"Claude Code плагин ({', '.join(parts)})"

    return {
        "title": title,
        "description": desc,
        "skills": skills,
        "commands": commands,
        "mcp_servers": mcp_servers,
    }


def list_plugins(settings: dict | None = None) -> list[dict]:
    os.makedirs(PLUGINS_DIR, exist_ok=True)
    cfg = settings or {}
    disabled = set(str(x) for x in (cfg.get("disabled_plugins") or []))
    result: list[dict] = []

    for entry in sorted(os.listdir(PLUGINS_DIR)):
        if entry.startswith("_"):
            continue
        full = os.path.join(PLUGINS_DIR, entry)

        if os.path.isdir(full):
            pid = _sanitize_plugin_stem(entry)
            meta = _inspect_claude_dir(full, pid)
            result.append({
                "id": pid,
                "kind": "claude",
                "badge": "Claude",
                "filename": entry + "/",
                "title": meta["title"],
                "description": meta["description"],
                "enabled": pid not in disabled,
                "skills": meta["skills"],
                "commands": meta["commands"],
                "mcp_servers": meta["mcp_servers"],
            })
            continue

        if entry.startswith("mcp_") and entry.endswith(".json") and os.path.isfile(full):
            pid = _sanitize_plugin_stem(entry)
            try:
                with open(full, "r", encoding="utf-8", errors="replace") as f:
                    scfg = json.load(f)
                srv_name = scfg.get("name") or pid[4:]
                cmd_preview = f"{scfg.get('command', '')} {' '.join(scfg.get('args') or [])}".strip()
                result.append({
                    "id": pid,
                    "kind": "mcp",
                    "badge": "MCP",
                    "filename": entry,
                    "title": f"MCP: {srv_name}",
                    "description": cmd_preview[:180] or "Claude MCP сервер",
                    "enabled": pid not in disabled,
                    "mcp_servers": {srv_name: scfg},
                })
            except Exception:
                pass
            continue

        if entry.endswith(".py") and os.path.isfile(full):
            pid = _sanitize_plugin_stem(entry)
            title, desc = _extract_plugin_meta(full, pid)
            result.append({
                "id": pid,
                "kind": "python",
                "badge": "Python",
                "filename": entry,
                "title": title,
                "description": desc,
                "enabled": pid not in disabled,
            })

    return result


def _is_claude_dir(folder: str) -> bool:
    if os.path.isfile(os.path.join(folder, ".claude-plugin", "plugin.json")):
        return True
    if os.path.isfile(os.path.join(folder, "plugin.json")):
        return True
    if os.path.isfile(os.path.join(folder, "SKILL.md")):
        return True
    for sub in ("skills", "commands", "agents"):
        if os.path.isdir(os.path.join(folder, sub)):
            return True
    for mfn in (".mcp.json", "mcp.json"):
        if os.path.isfile(os.path.join(folder, mfn)):
            return True
    return False


def install_plugin_payload(filename: str, content_b64: str) -> tuple[bool, str, list[str]]:
    os.makedirs(PLUGINS_DIR, exist_ok=True)
    fname = os.path.basename(str(filename or "").strip())
    ext = os.path.splitext(fname)[1].lower()
    if ext not in (".py", ".zip", ".md", ".json"):
        return False, "Поддерживаются .zip (плагины Claude/GitHub), .md (SKILL.md), .json (MCP) и .py", []

    try:
        raw_b64 = content_b64.split(",", 1)[1] if "," in content_b64 else content_b64
        raw_bytes = base64.b64decode(raw_b64)
    except Exception as e:
        return False, f"Ошибка декодирования файла: {e}", []

    with _MCP_CACHE_LOCK:
        _MCP_TOOLS_CACHE.clear()

    if ext == ".py":
        try:
            text = raw_bytes.decode("utf-8")
            ast.parse(text)
        except Exception as e:
            return False, f"Файл {fname} не является корректным Python-скриптом ({e})", []
        pname = _sanitize_plugin_stem(fname)
        with open(os.path.join(PLUGINS_DIR, f"{pname}.py"), "w", encoding="utf-8") as f:
            f.write(text)
        return True, f"Python-плагин «{pname}.py» установлен", [pname]

    if ext == ".md":
        text = raw_bytes.decode("utf-8", errors="replace")
        fm, _ = _parse_frontmatter(text)
        pid = _sanitize_plugin_stem(fm.get("name") or fname)
        pdir = os.path.join(PLUGINS_DIR, pid)
        os.makedirs(pdir, exist_ok=True)
        with open(os.path.join(pdir, "SKILL.md"), "w", encoding="utf-8") as f:
            f.write(text)
        return True, f"Навык Claude «{pid}» установлен", [pid]

    if ext == ".json":
        try:
            data = json.loads(raw_bytes.decode("utf-8"))
        except Exception as e:
            return False, f"Некорректный JSON: {e}", []
        srvs = data.get("mcpServers") if isinstance(data.get("mcpServers"), dict) else (data if isinstance(data, dict) else {})
        installed_mcp: list[str] = []
        for sname, scfg in srvs.items():
            if isinstance(scfg, dict) and scfg.get("command"):
                pid = "mcp_" + _sanitize_plugin_stem(sname)
                payload = {**scfg, "name": sname}
                with open(os.path.join(PLUGINS_DIR, f"{pid}.json"), "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False, indent=2)
                installed_mcp.append(pid)
        if not installed_mcp:
            return False, "В JSON не найден блок mcpServers с полем command", []
        return True, f"Установлено MCP-серверов Claude: {len(installed_mcp)}", installed_mcp

    tmp_dir = tempfile.mkdtemp(dir=PLUGINS_DIR, prefix="_tmp_")
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            for member in zf.infolist():
                target = os.path.abspath(os.path.join(tmp_dir, member.filename))
                if not is_safe_path_inside(target, tmp_dir):
                    continue
                if member.is_dir():
                    os.makedirs(target, exist_ok=True)
                else:
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    with open(target, "wb") as out_f:
                        out_f.write(zf.read(member.filename))

        top_entries = [e for e in os.listdir(tmp_dir) if not e.startswith(".") and e != "__MACOSX"]
        src_root = os.path.join(tmp_dir, top_entries[0]) if (len(top_entries) == 1 and os.path.isdir(os.path.join(tmp_dir, top_entries[0]))) else tmp_dir

        if _is_claude_dir(src_root):
            has_root_manifest = (
                os.path.isfile(os.path.join(src_root, ".claude-plugin", "plugin.json"))
                or os.path.isfile(os.path.join(src_root, "plugin.json"))
                or os.path.isfile(os.path.join(src_root, "SKILL.md"))
            )
            skills_sub = os.path.join(src_root, "skills")
            if not has_root_manifest and os.path.isdir(skills_sub):
                sub_skills = [
                    d for d in sorted(os.listdir(skills_sub))
                    if os.path.isfile(os.path.join(skills_sub, d, "SKILL.md"))
                ]
                if sub_skills:
                    installed_ids: list[str] = []
                    for d in sub_skills:
                        pid = _sanitize_plugin_stem(d)
                        dst = os.path.join(PLUGINS_DIR, pid)
                        if os.path.exists(dst):
                            shutil.rmtree(dst, ignore_errors=True)
                        shutil.copytree(os.path.join(skills_sub, d), dst)
                        installed_ids.append(pid)
                    return True, f"Установлено навыков Claude из архива: {len(installed_ids)}", installed_ids

            pid = _sanitize_plugin_stem(fname)
            dst = os.path.join(PLUGINS_DIR, pid)
            if os.path.exists(dst):
                shutil.rmtree(dst, ignore_errors=True)
            shutil.copytree(src_root, dst)
            return True, f"Плагин Claude «{pid}» установлен", [pid]

        installed_py: list[str] = []
        for cur_r, dirs, files in os.walk(src_root):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__"]
            for fn in files:
                if not fn.endswith(".py") or fn.startswith("_") or fn in ("setup.py", "conftest.py"):
                    continue
                fp = os.path.join(cur_r, fn)
                try:
                    with open(fp, "r", encoding="utf-8") as f:
                        text = f.read()
                    ast.parse(text)
                except Exception:
                    continue
                pname = _sanitize_plugin_stem(fn)
                with open(os.path.join(PLUGINS_DIR, f"{pname}.py"), "w", encoding="utf-8") as out_f:
                    out_f.write(text)
                installed_py.append(pname)

        if installed_py:
            return True, f"Установлено Python-плагинов: {len(installed_py)}", installed_py
        return False, "В архиве не найдено плагинов Claude (SKILL.md / plugin.json / .mcp.json) или .py модулей", []
    except Exception as e:
        return False, f"Ошибка распаковки архива: {e}", []
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def delete_plugin_file(plugin_id: str) -> tuple[bool, str]:
    pname = re.sub(r"[^A-Za-z0-9_]", "", str(plugin_id or ""))
    if not pname:
        return False, "Некорректное имя плагина"
    with _MCP_CACHE_LOCK:
        _MCP_TOOLS_CACHE.clear()
    for candidate in (
        os.path.join(PLUGINS_DIR, pname),
        os.path.join(PLUGINS_DIR, f"{pname}.py"),
        os.path.join(PLUGINS_DIR, f"{pname}.json"),
    ):
        c_abs = os.path.abspath(candidate)
        if is_safe_path_inside(c_abs, PLUGINS_DIR) and os.path.exists(c_abs):
            try:
                if os.path.isdir(c_abs):
                    shutil.rmtree(c_abs)
                else:
                    os.remove(c_abs)
                return True, f"Плагин «{pname}» удалён"
            except OSError as e:
                return False, f"Ошибка удаления: {e}"
    return False, "Плагин не найден"


def _mcp_stdio_rpc(server_cfg: dict, method: str, params: dict | None = None, timeout: int = 20) -> tuple[bool, dict | str]:
    raw_cmd = str(server_cfg.get("command", "")).strip()
    if not raw_cmd:
        return False, "Не указана команда запуска MCP-сервера"
    resolved_cmd = shutil.which(raw_cmd) or raw_cmd
    args = [str(a) for a in (server_cfg.get("args") or [])]
    env = os.environ.copy()
    if isinstance(server_cfg.get("env"), dict):
        for k, v in server_cfg["env"].items():
            env[str(k)] = str(v)

    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.Popen(
            [resolved_cmd, *args],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            creationflags=creationflags,
        )
    except Exception as e:
        return False, f"Не удалось запустить MCP ({raw_cmd}): {e}"

    def _send(msg: dict):
        assert proc.stdin is not None
        proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    def _recv_id(target_id: int, deadline: float) -> dict | None:
        assert proc.stdout is not None
        while time.time() < deadline:
            line = proc.stdout.readline()
            if not line:
                if proc.poll() is not None:
                    return None
                time.sleep(0.02)
                continue
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
                if obj.get("id") == target_id:
                    return obj
            except Exception:
                continue
        return None

    try:
        deadline = time.time() + timeout
        _send({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "KasperCode", "version": "3.8"},
            },
        })
        init_res = _recv_id(1, deadline)
        if not init_res or "error" in init_res:
            err_txt = (init_res or {}).get("error") or (proc.stderr.read()[:400] if proc.stderr else "таймаут инициализации")
            return False, f"Ошибка MCP initialize: {err_txt}"

        _send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        _send({"jsonrpc": "2.0", "id": 2, "method": method, "params": params or {}})
        call_res = _recv_id(2, deadline)
        if not call_res:
            return False, f"Таймаут ответа MCP на {method}"
        if "error" in call_res:
            return False, f"MCP error: {call_res['error']}"
        return True, call_res.get("result") or {}
    finally:
        try:
            proc.terminate()
            proc.wait(timeout=2)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def get_mcp_tools_for_server(server_name: str, server_cfg: dict) -> list[dict]:
    cache_key = f"{server_name}:{json.dumps(server_cfg, sort_keys=True)}"
    now = time.time()
    with _MCP_CACHE_LOCK:
        cached = _MCP_TOOLS_CACHE.get(cache_key)
        if cached and (now - cached[0]) < 90:
            return cached[1]
    ok, res = _mcp_stdio_rpc(server_cfg, "tools/list", {}, timeout=12)
    tools = res.get("tools", []) if (ok and isinstance(res, dict) and isinstance(res.get("tools"), list)) else []
    with _MCP_CACHE_LOCK:
        _MCP_TOOLS_CACHE[cache_key] = (now, tools)
    return tools


def read_claude_skill(skill_query: str, settings: dict) -> tuple[bool, str]:
    if settings.get("enable_plugins", True) is False:
        return False, "Плагины выключены в настройках"
    needle = str(skill_query or "").strip().lower()
    if not needle:
        return False, "Укажи имя навыка Claude (skill_name)"

    for pl in list_plugins(settings):
        if pl.get("kind") != "claude" or not pl.get("enabled"):
            continue
        pdir = os.path.join(PLUGINS_DIR, pl["id"])
        for sk in pl.get("skills") or []:
            if sk["name"].lower() == needle or needle in sk["name"].lower() or pl["id"].lower() == needle:
                sfile = os.path.abspath(os.path.join(pdir, sk["rel_path"]))
                if not is_safe_path_inside(sfile, pdir) or not os.path.isfile(sfile):
                    continue
                with open(sfile, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read(14000)
                bundled: list[str] = []
                for cur_r, dirs, files in os.walk(pdir):
                    dirs[:] = [d for d in dirs if not d.startswith(".")]
                    for fn in files:
                        rel = os.path.relpath(os.path.join(cur_r, fn), pdir)
                        if rel != sk["rel_path"]:
                            bundled.append(os.path.join(pdir, rel))
                extra = ("\n\n[Файлы внутри плагина]\n" + "\n".join(bundled[:25])) if bundled else ""
                return True, f"=== Claude Skill: {sk['name']} ===\n{content}{extra}"

    return False, f"Активный навык Claude «{skill_query}» не найден"


def create_project_folder(project_name: str, files: dict | None, settings: dict) -> dict:
    proj_root = get_projects_dir(settings)
    raw_name = os.path.basename(str(project_name or "").strip().rstrip("\\/"))
    safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", raw_name).strip(". ")
    if not safe_name:
        safe_name = f"project_{time.strftime('%Y%m%d_%H%M%S')}"
    proj_dir = os.path.abspath(os.path.join(proj_root, safe_name))
    if not is_safe_path_inside(proj_dir, proj_root) or proj_dir == proj_root:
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
                if not is_safe_path_inside(target, proj_dir):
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
        p = resolve_user_path(args.get("path", ""), root_dir=proj_root)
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
                return {"ok": True, "output": f.read(12000)}
        except Exception as e:
            return {"ok": False, "output": f"Ошибка чтения: {e}"}

    if t == "write_file":
        p = resolve_user_path(args.get("path", ""), root_dir=proj_root)
        if is_safe_path_inside(p, PLUGINS_DIR) or is_safe_path_inside(p, BACKUP_DIR):
            return {"ok": False, "output": "Запись в защищённые директории plugins и backups запрещена"}
        if os.path.basename(p).lower() in ("config.json", "kasper_chats.json", "claude_chats.json"):
            return {"ok": False, "output": "Прямая перезапись системного файла конфигурации запрещена"}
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

    if t == "list_dir":
        return {"ok": True, "output": build_folder_tree(args.get("path", ""), root_dir=proj_root)}

    if t == "screenshot":
        if settings.get("enable_screenshot", True) is False:
            return {"ok": False, "output": "Скриншоты отключены в настройках"}
        ok, data_url = capture_screen_data_url()
        if ok:
            return {"ok": True, "output": "Скриншот сделан.", "image_data_url": data_url}
        return {"ok": False, "output": data_url}

    if t == "gui_input":
        if not settings.get("enable_gui_control", False):
            return {"ok": False, "output": "GUI-управление выключено в настройках"}
        ok, out = gui_input_action(args)
        return {"ok": ok, "output": out}

    if t == "fetch_url":
        if settings.get("enable_web", True) is False:
            return {"ok": False, "output": "Выход в интернет выключен в настройках"}
        ok, out, from_web = fetch_web_text(args.get("url", ""))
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
        target_cfg = None
        for pl in list_plugins(settings):
            if not pl.get("enabled"):
                continue
            for sname, scfg in (pl.get("mcp_servers") or {}).items():
                if (re.sub(r"[^A-Za-z0-9_]", "_", sname).strip("_") or "srv") == srv_key:
                    target_cfg = scfg
                    break
            if target_cfg:
                break
        if not target_cfg:
            return {"ok": False, "output": f"MCP-сервер «{srv_key}» не найден или выключен"}
        ok, res = _mcp_stdio_rpc(target_cfg, "tools/call", {"name": mcp_tool_name, "arguments": args}, timeout=30)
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
