import ast
import base64
import io
import json
import os
import re
import shutil
import tempfile
import time
import zipfile

from mcp_manager import MCP_POOL


def sanitize_plugin_stem(raw_name: str) -> str:
    stem = os.path.splitext(os.path.basename(raw_name))[0]
    stem = re.sub(r"-(?:main|master)$", "", stem, flags=re.I)
    clean = re.sub(r"[^A-Za-z0-9_]", "_", stem).strip("_")
    if not clean:
        clean = f"plugin_{int(time.time())}"
    if clean[0].isdigit():
        clean = "p_" + clean
    return clean[:50]


def parse_frontmatter(md_text: str) -> tuple[dict, str]:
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
                fm, body = parse_frontmatter(f.read(24000))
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
                        fm, body = parse_frontmatter(f.read(24000))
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
                    fm, body = parse_frontmatter(f.read(24000))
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
                    fm, body = parse_frontmatter(f.read(24000))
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


def list_plugins_core(plugins_dir: str, settings: dict | None = None) -> list[dict]:
    os.makedirs(plugins_dir, exist_ok=True)
    cfg = settings or {}
    disabled = set(str(x) for x in (cfg.get("disabled_plugins") or []))
    result: list[dict] = []

    for entry in sorted(os.listdir(plugins_dir)):
        if entry.startswith("_"):
            continue
        full = os.path.join(plugins_dir, entry)

        if os.path.isdir(full):
            pid = sanitize_plugin_stem(entry)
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
            pid = sanitize_plugin_stem(entry)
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
            pid = sanitize_plugin_stem(entry)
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


def install_plugin_payload_core(
    plugins_dir: str,
    filename: str,
    content_b64: str,
    is_safe_inside_fn,
) -> tuple[bool, str, list[str]]:
    os.makedirs(plugins_dir, exist_ok=True)
    fname = os.path.basename(str(filename or "").strip())
    ext = os.path.splitext(fname)[1].lower()
    if ext not in (".py", ".zip", ".md", ".json"):
        return False, "Поддерживаются .zip (плагины Claude/GitHub), .md (SKILL.md), .json (MCP) и .py", []

    try:
        raw_b64 = content_b64.split(",", 1)[1] if "," in content_b64 else content_b64
        raw_bytes = base64.b64decode(raw_b64)
    except Exception as e:
        return False, f"Ошибка декодирования файла: {e}", []

    MCP_POOL.invalidate_all()

    if ext == ".py":
        try:
            text = raw_bytes.decode("utf-8")
            ast.parse(text)
        except Exception as e:
            return False, f"Файл {fname} не является корректным Python-скриптом ({e})", []
        pname = sanitize_plugin_stem(fname)
        with open(os.path.join(plugins_dir, f"{pname}.py"), "w", encoding="utf-8") as f:
            f.write(text)
        return True, f"Python-плагин «{pname}.py» установлен", [pname]

    if ext == ".md":
        text = raw_bytes.decode("utf-8", errors="replace")
        fm, _ = parse_frontmatter(text)
        pid = sanitize_plugin_stem(fm.get("name") or fname)
        pdir = os.path.join(plugins_dir, pid)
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
                pid = "mcp_" + sanitize_plugin_stem(sname)
                payload = {**scfg, "name": sname}
                with open(os.path.join(plugins_dir, f"{pid}.json"), "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False, indent=2)
                installed_mcp.append(pid)
        if not installed_mcp:
            return False, "В JSON не найден блок mcpServers с полем command", []
        return True, f"Установлено MCP-серверов Claude: {len(installed_mcp)}", installed_mcp

    tmp_dir = tempfile.mkdtemp(dir=plugins_dir, prefix="_tmp_")
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            for member in zf.infolist():
                target = os.path.abspath(os.path.join(tmp_dir, member.filename))
                if not is_safe_inside_fn(target, tmp_dir):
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
                        pid = sanitize_plugin_stem(d)
                        dst = os.path.join(plugins_dir, pid)
                        if os.path.exists(dst):
                            shutil.rmtree(dst, ignore_errors=True)
                        shutil.copytree(os.path.join(skills_sub, d), dst)
                        installed_ids.append(pid)
                    return True, f"Установлено навыков Claude из архива: {len(installed_ids)}", installed_ids

            pid = sanitize_plugin_stem(fname)
            dst = os.path.join(plugins_dir, pid)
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
                pname = sanitize_plugin_stem(fn)
                with open(os.path.join(plugins_dir, f"{pname}.py"), "w", encoding="utf-8") as out_f:
                    out_f.write(text)
                installed_py.append(pname)

        if installed_py:
            return True, f"Установлено Python-плагинов: {len(installed_py)}", installed_py
        return False, "В архиве не найдено плагинов Claude (SKILL.md / plugin.json / .mcp.json) или .py модулей", []
    except Exception as e:
        return False, f"Ошибка распаковки архива: {e}", []
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def delete_plugin_file_core(plugins_dir: str, plugin_id: str, is_safe_inside_fn) -> tuple[bool, str]:
    pname = re.sub(r"[^A-Za-z0-9_]", "", str(plugin_id or ""))
    if not pname:
        return False, "Некорректное имя плагина"
    MCP_POOL.invalidate_all()
    if os.path.isdir(plugins_dir):
        for entry in sorted(os.listdir(plugins_dir)):
            if entry.startswith(("_", ".")):
                continue
            if sanitize_plugin_stem(entry) != pname:
                continue
            c_abs = os.path.abspath(os.path.join(plugins_dir, entry))
            if is_safe_inside_fn(c_abs, plugins_dir) and os.path.exists(c_abs):
                try:
                    if os.path.isdir(c_abs):
                        shutil.rmtree(c_abs)
                    else:
                        os.remove(c_abs)
                    return True, f"Плагин «{pname}» удалён"
                except OSError as e:
                    return False, f"Ошибка удаления: {e}"
    return False, "Плагин не найден"


def read_claude_skill_core(plugins_dir: str, skill_query: str, settings: dict, is_safe_inside_fn) -> tuple[bool, str]:
    if settings.get("enable_plugins", True) is False:
        return False, "Плагины выключены в настройках"
    needle = str(skill_query or "").strip().lower()
    if not needle:
        return False, "Укажи имя навыка Claude (skill_name)"

    for pl in list_plugins_core(plugins_dir, settings):
        if pl.get("kind") != "claude" or not pl.get("enabled"):
            continue
        disk_name = str(pl.get("filename") or pl["id"]).rstrip("/\\")
        pdir = os.path.join(plugins_dir, disk_name)
        for sk in pl.get("skills") or []:
            if sk["name"].lower() == needle or needle in sk["name"].lower() or pl["id"].lower() == needle:
                sfile = os.path.abspath(os.path.join(pdir, sk["rel_path"]))
                if not is_safe_inside_fn(sfile, pdir) or not os.path.isfile(sfile):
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
