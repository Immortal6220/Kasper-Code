import base64
import importlib.util
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import xml.etree.ElementTree as ET

CODE_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "KasperCode")
os.makedirs(BASE_DIR, exist_ok=True)
BACKUP_DIR = os.path.join(BASE_DIR, ".kasper_backups")
EXPORT_DIR = os.path.join(BASE_DIR, "exports")
PLUGINS_DIR = os.path.join(BASE_DIR, "plugins")
MEMORY_FILE = os.path.join(BASE_DIR, "MEMORY.md")
INDEX_DB_FILE = os.path.join(BASE_DIR, ".kasper_index.sqlite")
MANIFEST_FILE = os.path.join(BACKUP_DIR, "manifest.json")

_MANIFEST_LOCK = __import__("threading").Lock()

BLOCKED_PATTERNS = [
    r"\bFormat-Volume\b",
    r"\bClear-Disk\b",
    r"\bInitialize-Disk\b",
    r"\bStop-Computer\b",
    r"\bRestart-Computer\b",
    r"\bRemove-Item\b[^\n]*-Recurse[^\n]*-Force[^\n]*(C:\\|C:/|\$env:SystemRoot|\$env:USERPROFILE)",
    r"\bdel\s+/s\s+/q\s+C:\\",
    r"\brd\s+/s\s+/q\s+C:\\",
]


def resolve_user_path(path_str: str) -> str:
    raw = os.path.expandvars(str(path_str or "").strip())
    if not raw:
        return BASE_DIR
    if not os.path.isabs(raw):
        raw = os.path.join(BASE_DIR, raw)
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


def read_clipboard_text() -> str:
    try:
        import tkinter as tk
        r = tk.Tk()
        r.withdraw()
        txt = r.clipboard_get()
        r.destroy()
        return str(txt)
    except Exception:
        pass
    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
            capture_output=True, text=True, timeout=5,
        )
        return (proc.stdout or "").strip()
    except Exception:
        return ""


def build_folder_tree(folder_path: str, max_depth: int = 3, max_entries: int = 120) -> str:
    root = resolve_user_path(folder_path)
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


def run_powershell(command: str, timeout: int = 45) -> tuple[bool, str]:
    cmd = str(command or "").strip()
    if not cmd:
        return False, "Пустая команда PowerShell"
    for pat in BLOCKED_PATTERNS:
        if re.search(pat, cmd, flags=re.IGNORECASE):
            return False, f"Команда заблокирована фильтром безопасности: {pat}"
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
            cwd=BASE_DIR,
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


def run_inline_python(code: str, timeout: int = 20) -> tuple[dict | None, str]:
    src = str(code or "")
    if not src.strip():
        return {"ok": False, "output": "Пустой код"}, ""
    tmp_file = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as tf:
            tf.write(src)
            tmp_file = tf.name
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            [sys.executable, tmp_file],
            cwd=BASE_DIR,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=creationflags,
        )
        out = (proc.stdout or "") + (("\n[STDERR]\n" + proc.stderr) if proc.stderr else "")
        out = out.strip() or "(Готово, вывода нет)"
        return {"ok": proc.returncode == 0, "output": out[:8000]}, ""
    except Exception as e:
        return {"ok": False, "output": f"Ошибка запуска Python: {e}"}, ""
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
    except Exception as e:
        return False, f"Ошибка создания скриншота (нужен Pillow): {e}"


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
            pyautogui.write(txt, interval=0.02)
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


def fetch_web_text(url: str) -> tuple[bool, str, bool]:
    u = str(url or "").strip()
    if not u.startswith(("http://", "https://")):
        return False, "Разрешены только ссылки http:// и https://", False
    parsed = urllib.parse.urlparse(u)
    host = (parsed.hostname or "").lower()
    if host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.startswith("192.168.") or host.startswith("10."):
        return False, "Доступ к локальным/приватным адресам запрещён", False
    try:
        req = urllib.request.Request(u, headers={"User-Agent": "KasperCodeAgent/3.7"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read(200000).decode("utf-8", errors="replace")
            text = re.sub(r"<script[\s\S]*?</script>|<style[\s\S]*?</style>", " ", raw, flags=re.I)
            text = re.sub(r"<[^>]+>", " ", text)
            text = re.sub(r"\s+", " ", text).strip()
            return True, text[:10000] or "(Пустая страница)", True
    except Exception as e:
        return False, f"Ошибка загрузки URL: {e}", False


def read_document_file(path_str: str) -> tuple[bool, str]:
    p = resolve_user_path(path_str)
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


def index_and_search_local(folder: str, query: str) -> dict:
    root = resolve_user_path(folder or BASE_DIR)
    q = str(query or "").strip()
    if not os.path.exists(root):
        return {"ok": False, "output": f"Папка не найдена: {root}"}
    try:
        conn = sqlite3.connect(INDEX_DB_FILE)
        cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS docs (path TEXT PRIMARY KEY, content TEXT)")
        cur.execute("DELETE FROM docs")
        exts = {".py", ".js", ".html", ".css", ".json", ".md", ".txt", ".ini", ".cfg", ".toml", ".ps1"}
        for cur_r, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("__pycache__", ".git", "node_modules")]
            for fn in files:
                if os.path.splitext(fn)[1].lower() in exts:
                    fp = os.path.join(cur_r, fn)
                    try:
                        if os.path.getsize(fp) <= 512000:
                            with open(fp, "r", encoding="utf-8", errors="replace") as f:
                                cur.execute("INSERT OR REPLACE INTO docs VALUES (?, ?)", (fp, f.read()))
                    except OSError:
                        pass
        conn.commit()
        if not q:
            cnt = cur.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
            conn.close()
            return {"ok": True, "output": f"Проиндексировано файлов: {cnt} в {root}"}
        rows = cur.execute("SELECT path, content FROM docs WHERE content LIKE ? LIMIT 15", (f"%{q}%",)).fetchall()
        conn.close()
        if not rows:
            return {"ok": True, "output": f"Совпадений по «{q}» не найдено."}
        out = []
        for path, txt in rows:
            idx = txt.lower().find(q.lower())
            snippet = txt[max(0, idx - 80): idx + 140].replace("\n", " ")
            out.append(f"- {path}\n  ...{snippet}...")
        return {"ok": True, "output": "\n".join(out)}
    except Exception as e:
        return {"ok": False, "output": f"Ошибка индекса: {e}"}


def execute_pc_tool(tool_name: str, args: dict, settings: dict) -> dict:
    args = args if isinstance(args, dict) else {}
    t = str(tool_name or "").strip()

    if t == "powershell":
        ok, out = run_powershell(args.get("command", ""))
        return {"ok": ok, "output": out}

    if t == "read_file":
        p = resolve_user_path(args.get("path", ""))
        if not os.path.exists(p):
            return {"ok": False, "output": f"Файл не найден: {p}"}
        try:
            with open(p, "r", encoding="utf-8", errors="replace") as f:
                return {"ok": True, "output": f.read(12000)}
        except Exception as e:
            return {"ok": False, "output": f"Ошибка чтения: {e}"}

    if t == "write_file":
        p = resolve_user_path(args.get("path", ""))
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
        return {"ok": True, "output": build_folder_tree(args.get("path", BASE_DIR))}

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
        ok, out = read_document_file(args.get("path", ""))
        return {"ok": ok, "output": out}

    if t == "search_index":
        if settings.get("enable_smart_index", True) is False:
            return {"ok": False, "output": "Локальный поиск выключен в настройках"}
        return index_and_search_local(args.get("folder", BASE_DIR), args.get("query", ""))

    if t == "save_memory":
        if settings.get("enable_memory", True) is False:
            return {"ok": False, "output": "Долгая память выключена в настройках"}
        ok, out = save_memory_note(args.get("note", ""))
        return {"ok": ok, "output": out}

    if t.startswith("plugin_") and settings.get("enable_plugins", True) is not False:
        pname = re.sub(r"[^A-Za-z0-9_]", "", t[7:])
        pfile = os.path.join(PLUGINS_DIR, f"{pname}.py")
        if os.path.exists(pfile):
            spec = importlib.util.spec_from_file_location(f"kasper_plugin_{pname}", pfile)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if hasattr(mod, "run"):
                return {"ok": True, "output": str(mod.run(args))}
        return {"ok": False, "output": f"Плагин {pname}.py не найден в {PLUGINS_DIR}"}

    return {"ok": False, "output": f"Неизвестный инструмент: {t}"}