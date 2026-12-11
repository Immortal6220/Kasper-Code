import os
import re
import sqlite3
import threading
import zipfile
import xml.etree.ElementTree as ET

_INDEX_LOCK = threading.Lock()
_INDEXABLE_EXTS = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".json",
    ".md", ".txt", ".ini", ".cfg", ".toml", ".ps1", ".yaml", ".yml",
}
_MAX_XML_MEMBER_BYTES = 15 * 1024 * 1024  # 15 MB


def _read_zip_member_limited(zf: zipfile.ZipFile, member_name: str, max_bytes: int = _MAX_XML_MEMBER_BYTES) -> bytes:
    info = zf.getinfo(member_name)
    if info.file_size > max_bytes:
        raise ValueError(f"XML-файл внутри архива слишком большой ({info.file_size // (1024 * 1024)} МБ)")
    with zf.open(info, "r") as fp:
        data = fp.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError("Превышен лимит распаковки XML-файла")
    return data

def _read_xlsx_text(path_str: str, limit: int = 10000) -> str:
    ns = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(path_str, "r") as zf:
        names = set(zf.namelist())
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_root = ET.fromstring(_read_zip_member_limited(zf, "xl/sharedStrings.xml"))
            for si in ss_root.findall(".//main:si", ns):
                parts = [t.text or "" for t in si.findall(".//main:t", ns)]
                shared_strings.append("".join(parts))

        sheet_names = sorted(n for n in names if re.match(r"^xl/worksheets/sheet\d+\.xml$", n))
        if not sheet_names:
            return "(Таблица XLSX не содержит листов)"

        out_lines: list[str] = []
        total_len = 0
        for s_idx, s_name in enumerate(sheet_names, start=1):
            out_lines.append(f"=== Лист {s_idx} ({os.path.basename(s_name)}) ===")
            sh_root = ET.fromstring(_read_zip_member_limited(zf, s_name))
            for row in sh_root.findall(".//main:sheetData/main:row", ns):
                row_vals: list[str] = []
                for cell in row.findall("main:c", ns):
                    c_type = cell.attrib.get("t", "")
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


def read_document_file_core(
    path_str: str,
    resolve_fn,
    is_protected_fn,
    root_dir: str | None = None,
) -> tuple[bool, str]:
    p = resolve_fn(path_str, root_dir=root_dir)
    if is_protected_fn(p):
        return False, "Чтение защищённых системных файлов KasperData запрещено"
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
                xml_bytes = _read_zip_member_limited(zf, "word/document.xml")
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


def _sql_like_escape(val: str) -> str:
    return val.replace("!", "!!").replace("%", "!%").replace("_", "!_")


def index_and_search_local_core(
    folder: str,
    query: str,
    index_db_file: str,
    resolve_fn,
    is_safe_inside_fn,
    is_protected_fn,
    root_dir: str | None = None,
) -> dict:
    root = os.path.abspath(resolve_fn(folder or "", root_dir=root_dir))
    q = str(query or "").strip()
    if not os.path.exists(root):
        return {"ok": False, "output": f"Папка не найдена: {root}"}

    root_prefix = root if root.endswith(os.sep) else (root + os.sep)
    path_like_pattern = _sql_like_escape(root_prefix) + "%"

    with _INDEX_LOCK:
        conn = None
        try:
            conn = sqlite3.connect(index_db_file, timeout=10.0)
            cur = conn.cursor()
            cur.execute("PRAGMA busy_timeout = 5000")
            cur.execute("CREATE TABLE IF NOT EXISTS file_meta (path TEXT PRIMARY KEY, mtime REAL, size INTEGER, fts_rowid INTEGER)")
            try:
                cur.execute("ALTER TABLE file_meta ADD COLUMN fts_rowid INTEGER")
            except sqlite3.OperationalError:
                pass
            has_fts5 = True
            try:
                cur.execute("CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5(path, content)")
            except sqlite3.OperationalError:
                has_fts5 = False
                cur.execute("CREATE TABLE IF NOT EXISTS docs_plain (path TEXT PRIMARY KEY, content TEXT)")

            existing_meta = {
                row[0]: (row[1], row[2], row[3])
                for row in cur.execute("SELECT path, mtime, size, fts_rowid FROM file_meta").fetchall()
            }
            seen_paths: set[str] = set()
            updated_count = 0

            for cur_r, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if not d.startswith(".") and d not in ("__pycache__", ".git", "node_modules")]
                for fn in files:
                    if os.path.splitext(fn)[1].lower() not in _INDEXABLE_EXTS:
                        continue
                    fp = os.path.abspath(os.path.join(cur_r, fn))
                    if is_protected_fn(fp):
                        continue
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
                        cur.execute("INSERT OR REPLACE INTO file_meta (path, mtime, size) VALUES (?, ?, ?)", (fp, st.st_mtime, st.st_size))
                        if has_fts5:
                            cur.execute("DELETE FROM docs_fts WHERE path = ?", (fp,))
                            cur.execute("INSERT INTO docs_fts (path, content) VALUES (?, ?)", (fp, body))
                        else:
                            cur.execute("INSERT OR REPLACE INTO docs_plain VALUES (?, ?)", (fp, body))
                        updated_count += 1
                    except OSError:
                        pass

            stale_paths = [p for p in existing_meta if is_safe_inside_fn(p, root) and p not in seen_paths]
            for sp in stale_paths:
                cur.execute("DELETE FROM file_meta WHERE path = ?", (sp,))
                if has_fts5:
                    cur.execute("DELETE FROM docs_fts WHERE path = ?", (sp,))
                else:
                    cur.execute("DELETE FROM docs_plain WHERE path = ?", (sp,))

            conn.commit()

            if not q:
                cnt = len(seen_paths)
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
                            "SELECT path, content FROM docs_fts "
                            "WHERE docs_fts MATCH ? AND (path = ? OR path LIKE ? ESCAPE '!') "
                            "ORDER BY rank LIMIT 20",
                            (fts_q, root, path_like_pattern),
                        ).fetchall()
                    except sqlite3.OperationalError:
                        rows = []
            if not rows:
                tbl = "docs_fts" if has_fts5 else "docs_plain"
                rows = cur.execute(
                    f"SELECT path, content FROM {tbl} "
                    f"WHERE (path = ? OR path LIKE ? ESCAPE '!') AND content LIKE ? LIMIT 20",
                    (root, path_like_pattern, f"%{q}%"),
                ).fetchall()

            filtered_rows = [
                (p, txt) for p, txt in rows
                if is_safe_inside_fn(p, root) and not is_protected_fn(p)
            ][:15]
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
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
