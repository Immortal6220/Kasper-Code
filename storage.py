import copy
import hashlib
import json
import os
import re
import shutil
import threading
import time

from net_utils import invalidate_proxy_cache, set_smart_ipv4
from tools import (
    BASE_DIR,
    DEFAULT_PROJECTS_DIR,
    get_mcp_tools_for_server,
    list_plugins,
)

CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
CHATS_DIR = os.path.join(BASE_DIR, "chats")
LEGACY_DATA_FILE = os.path.join(BASE_DIR, "kasper_chats.json")
LEGACY_CLAUDE_FILE = os.path.join(BASE_DIR, "claude_chats.json")

STATE_LOCK = threading.Lock()
_CACHED_STATE: dict | None = None
_CACHED_CONFIG_MTIME_NS: int | None = None
_CACHED_CHAT_HASHES: dict[str, str] = {}
_ON_STATE_SAVED_CB = None


def set_state_saved_hook(cb) -> None:
    global _ON_STATE_SAVED_CB
    _ON_STATE_SAVED_CB = cb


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
        "enable_mini_mode": True,
        "mini_hotkey": "Ctrl+Shift+M",
        "enable_jarvis_ptt": True,
        "jarvis_ptt_hotkey": "Ctrl+Space",
        "jarvis_tts": True,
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
        fn_schema(
            "read_file",
            "Прочитать текстовый файл (можно указать start_line и end_line).",
            {"path": {"type": "string"}, "start_line": {"type": "integer"}, "end_line": {"type": "integer"}},
            ["path"],
        ),
        fn_schema(
            "edit_file",
            "Точечно заменить фрагмент текста в существующем файле (с авто-бэкапом).",
            {
                "path": {"type": "string"},
                "old_text": {"type": "string"},
                "new_text": {"type": "string"},
                "replace_all": {"type": "boolean"},
            },
            ["path", "old_text", "new_text"],
        ),
        fn_schema(
            "write_file",
            "Создать новый файл или полностью перезаписать небольшой файл внутри папки проектов (с авто-бэкапом).",
            {"path": {"type": "string"}, "content": {"type": "string"}},
            ["path", "content"],
        ),
        fn_schema("list_dir", "Показать список файлов и папок в директории проектов.", {"path": {"type": "string"}}, ["path"]),
    ]
    if settings.get("enable_canvas", True):
        tools.append(
            fn_schema(
                "open_canvas",
                "Открыть или обновить интерактивный Live Canvas справа с готовым HTML/CSS/JS или SVG кодом.",
                {"title": {"type": "string"}, "lang": {"type": "string"}, "code": {"type": "string"}},
                ["code"],
            )
        )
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
    if isinstance(raw.get("chat_order"), list):
        base["chat_order"] = [str(cid) for cid in raw["chat_order"] if cid]
    return base


def _write_config_only_locked(state: dict) -> None:
    """Fast atomic write of config.json WITHOUT rewriting or deleting any chat files."""
    global _CACHED_CONFIG_MTIME_NS
    chats = state.get("chats") if isinstance(state.get("chats"), list) else []
    chat_order = state.get("chat_order")
    if not isinstance(chat_order, list):
        chat_order = [str(c.get("id")) for c in chats if isinstance(c, dict) and c.get("id")]
    cfg_payload = {
        "active_provider_id": state.get("active_provider_id", "nvidia"),
        "access_mode": state.get("access_mode", "ask"),
        "settings": state.get("settings", default_settings()),
        "macros": state.get("macros", default_state()["macros"]),
        "providers": state.get("providers", default_state()["providers"]),
        "chat_order": chat_order,
    }
    _write_json_atomic(CONFIG_FILE, cfg_payload)
    set_smart_ipv4(bool(cfg_payload["settings"].get("enable_smart_bypass", True)))
    invalidate_proxy_cache()
    _CACHED_CONFIG_MTIME_NS = os.stat(CONFIG_FILE).st_mtime_ns


def _write_split_storage_locked(data: dict) -> None:
    global _CACHED_STATE, _CACHED_CONFIG_MTIME_NS, _CACHED_CHAT_HASHES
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
    set_smart_ipv4(bool(cfg_payload["settings"].get("enable_smart_bypass", True)))
    invalidate_proxy_cache()
    _CACHED_STATE = copy.deepcopy({**cfg_payload, "chats": chats})
    _CACHED_CONFIG_MTIME_NS = os.stat(CONFIG_FILE).st_mtime_ns


def _migrate_legacy_locked() -> dict | None:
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
                _write_split_storage_locked(cfg)
                try:
                    shutil.copy2(legacy_path, legacy_path + ".migrated.bak")
                except OSError:
                    pass
                return _CACHED_STATE
        except (OSError, json.JSONDecodeError):
            pass
    return None


def _ensure_loaded_locked() -> dict:
    """Guarantees _CACHED_STATE is populated and up-to-date. Caller MUST hold STATE_LOCK."""
    global _CACHED_STATE, _CACHED_CONFIG_MTIME_NS
    migrated = _migrate_legacy_locked()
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
            cfg["chat_order"] = [c["id"] for c in ordered_chats if isinstance(c, dict) and c.get("id")]
            set_smart_ipv4(bool(cfg["settings"].get("enable_smart_bypass", True)))
            _CACHED_STATE = copy.deepcopy(cfg)
            _CACHED_CONFIG_MTIME_NS = st_ns
            return _CACHED_STATE
        except (OSError, json.JSONDecodeError):
            pass

    fresh = default_state()
    _write_split_storage_locked(fresh)
    return _CACHED_STATE


def load_data() -> dict:
    """Full state snapshot including all chats (use get_settings/get_light_state when chats aren't needed)."""
    with STATE_LOCK:
        return copy.deepcopy(_ensure_loaded_locked())


def get_settings() -> dict:
    """Fast O(1) copy of settings ONLY — never deep-copies chat histories or base64 screenshots."""
    with STATE_LOCK:
        st = _ensure_loaded_locked()
        return copy.deepcopy(st.get("settings", default_settings()))


def get_light_state() -> dict:
    """Fast copy of config/providers/settings/access_mode WITHOUT chats (for background loops & HTTP handlers)."""
    with STATE_LOCK:
        st = _ensure_loaded_locked()
        return {
            "active_provider_id": st.get("active_provider_id", "nvidia"),
            "access_mode": st.get("access_mode", "ask"),
            "settings": copy.deepcopy(st.get("settings", default_settings())),
            "providers": copy.deepcopy(st.get("providers", [])),
        }


def save_data(data: dict) -> None:
    with STATE_LOCK:
        normalized = _normalize_config(data)
        normalized["chats"] = data.get("chats", []) if isinstance(data.get("chats"), list) else []
        _write_split_storage_locked(normalized)
        notify_copy = {
            "active_provider_id": normalized["active_provider_id"],
            "access_mode": normalized["access_mode"],
            "settings": copy.deepcopy(normalized["settings"]),
        }
    if callable(_ON_STATE_SAVED_CB):
        _ON_STATE_SAVED_CB(notify_copy)


def save_single_chat(chat: dict) -> None:
    if not isinstance(chat, dict) or not chat.get("id"):
        return
    with STATE_LOCK:
        state = _ensure_loaded_locked()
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

        chat_copy = copy.deepcopy(chat)
        chats = state.setdefault("chats", [])
        idx = next((i for i, c in enumerate(chats) if isinstance(c, dict) and c.get("id") == cid), -1)
        if idx >= 0:
            chats[idx] = chat_copy
        else:
            chats.insert(0, chat_copy)
            order = state.setdefault("chat_order", [])
            if cid not in order:
                order.insert(0, cid)
            _write_config_only_locked(state)


def update_settings(mutator_fn) -> dict:
    """Thread-safe read-modify-write for settings. Never touches or deletes chat files."""
    with STATE_LOCK:
        state = _ensure_loaded_locked()
        settings = state.setdefault("settings", default_settings())
        mutator_fn(settings)
        merged = default_settings()
        merged.update(settings)
        state["settings"] = merged
        _write_config_only_locked(state)
        result_settings = copy.deepcopy(merged)
        notify_copy = {
            "active_provider_id": state.get("active_provider_id", "nvidia"),
            "access_mode": state.get("access_mode", "ask"),
            "settings": copy.deepcopy(merged),
        }

    if callable(_ON_STATE_SAVED_CB):
        _ON_STATE_SAVED_CB(notify_copy)
    return result_settings
def save_config_only(data: dict) -> None:
    """Fast config/providers/settings save WITHOUT rewriting or touching chat files."""
    with STATE_LOCK:
        state = _ensure_loaded_locked()
        normalized = _normalize_config(data)
        state["active_provider_id"] = normalized["active_provider_id"]
        state["access_mode"] = normalized["access_mode"]
        state["settings"] = normalized["settings"]
        state["macros"] = normalized["macros"]
        state["providers"] = normalized["providers"]
        if isinstance(data.get("chat_order"), list):
            state["chat_order"] = [str(cid) for cid in data["chat_order"] if cid]
        _write_config_only_locked(state)
        notify_copy = {
            "active_provider_id": state["active_provider_id"],
            "access_mode": state["access_mode"],
            "settings": copy.deepcopy(state["settings"]),
        }
    if callable(_ON_STATE_SAVED_CB):
        _ON_STATE_SAVED_CB(notify_copy)
