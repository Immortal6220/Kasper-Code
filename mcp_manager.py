from collections import deque
import json
import os
import shutil
import subprocess
import threading
import time


class _MCPServerSession:
    """Persistent stdio JSON-RPC session with dedicated stdout/stderr reader threads."""

    def __init__(self, server_name: str, server_cfg: dict):
        self.server_name = server_name
        self.server_cfg = server_cfg
        self.proc: subprocess.Popen | None = None
        self._start_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._pending: dict[int, tuple[threading.Event, list]] = {}
        self._next_id = 1
        self._initialized = False
        self._closed = False
        self._disposed = False
        self._stderr_tail: deque[str] = deque(maxlen=30)
        self.last_used = time.time()
        self._tools_cache: tuple[float, list[dict], bool] | None = None

    def is_disposed(self) -> bool:
        with self._state_lock:
            return self._disposed

    def is_alive(self) -> bool:
        proc = self.proc
        return proc is not None and proc.poll() is None and not self._closed

    def _stderr_loop(self, pipe):
        try:
            for line in pipe:
                clean = line.strip()
                if clean:
                    with self._state_lock:
                        self._stderr_tail.append(clean[:300])
        except Exception:
            pass

    def _stdout_loop(self, pipe):
        try:
            for raw_line in pipe:
                line = raw_line.strip()
                if not line or not line.startswith("{"):
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                req_id = obj.get("id")
                if req_id is None:
                    continue
                with self._state_lock:
                    waiter = self._pending.get(req_id)
                if waiter is not None:
                    ev, box = waiter
                    box.append(obj)
                    ev.set()
        except Exception:
            pass
        finally:
            self._fail_all_pending("MCP-сервер неожиданно завершил работу")

    def _fail_all_pending(self, reason: str):
        with self._state_lock:
            for ev, box in self._pending.values():
                box.append({"error": reason})
                ev.set()
            self._pending.clear()
            self._initialized = False

    def _send_raw(self, payload: dict) -> None:
        proc = self.proc
        if proc is None or proc.stdin is None:
            raise RuntimeError("MCP stdin недоступен")
        line = json.dumps(payload, ensure_ascii=False) + "\n"
        with self._write_lock:
            proc.stdin.write(line)
            proc.stdin.flush()

    def _rpc_once(self, method: str, params: dict | None, timeout: float) -> tuple[bool, dict | str]:
        with self._state_lock:
            req_id = self._next_id
            self._next_id += 1
            ev = threading.Event()
            box: list = []
            self._pending[req_id] = (ev, box)

        try:
            self._send_raw({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}})
        except Exception as e:
            with self._state_lock:
                self._pending.pop(req_id, None)
            return False, f"Ошибка отправки в MCP ({self.server_name}): {e}"

        finished = ev.wait(timeout=max(1.0, float(timeout)))
        with self._state_lock:
            self._pending.pop(req_id, None)

        if not finished or not box:
            return False, f"Таймаут ответа MCP ({self.server_name}) на {method}"

        resp = box[0]
        if "error" in resp:
            return False, f"MCP error: {resp['error']}"
        return True, resp.get("result") or {}

    def ensure_started(self, timeout: float = 15.0) -> tuple[bool, str]:
        with self._state_lock:
            if self._disposed:
                return False, "MCP-сессия закрыта"
            if self.is_alive() and self._initialized:
                self.last_used = time.time()
                return True, ""

        # Serialize cold starts so concurrent callers never spawn duplicate MCP processes
        with self._start_lock:
            with self._state_lock:
                if self._disposed:
                    return False, "MCP-сессия закрыта"
                if self.is_alive() and self._initialized:
                    self.last_used = time.time()
                    return True, ""

            self._close_unlocked()

            raw_cmd = str(self.server_cfg.get("command", "")).strip()
            if not raw_cmd:
                return False, "Не указана команда запуска MCP-сервера"
            resolved_cmd = shutil.which(raw_cmd) or raw_cmd
            args = [str(a) for a in (self.server_cfg.get("args") or [])]
            env = os.environ.copy()
            if isinstance(self.server_cfg.get("env"), dict):
                for k, v in self.server_cfg["env"].items():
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

            with self._state_lock:
                self.proc = proc
                self._closed = False
                self._initialized = False
                self._stderr_tail.clear()

            threading.Thread(target=self._stdout_loop, args=(proc.stdout,), daemon=True).start()
            threading.Thread(target=self._stderr_loop, args=(proc.stderr,), daemon=True).start()

            ok, res = self._rpc_once(
                "initialize",
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "KasperCode", "version": "4.2"},
                },
                timeout=timeout,
            )
            if not ok:
                with self._state_lock:
                    tail = " | ".join(list(self._stderr_tail)[-4:])
                self._close_unlocked()
                return False, f"Ошибка MCP initialize ({self.server_name}): {res}" + (f" [{tail}]" if tail else "")

            try:
                self._send_raw({"jsonrpc": "2.0", "method": "notifications/initialized"})
            except Exception:
                pass

            with self._state_lock:
                self._initialized = True
                self.last_used = time.time()
            return True, ""

    def list_tools(self, ttl: float = 120.0, fail_ttl: float = 45.0, timeout: float = 15.0) -> list[dict]:
        now = time.time()
        with self._state_lock:
            if self._tools_cache:
                ts, cached_tools, ok_cached = self._tools_cache
                if ok_cached and (now - ts) < ttl and self.is_alive():
                    self.last_used = now
                    return list(cached_tools)
                if not ok_cached and (now - ts) < fail_ttl:
                    return []

        ok, _ = self.ensure_started(timeout=timeout)
        if not ok:
            with self._state_lock:
                self._tools_cache = (time.time(), [], False)
            return []

        ok_list, res = self._rpc_once("tools/list", {}, timeout=timeout)
        if not ok_list or not isinstance(res, dict):
            with self._state_lock:
                self._tools_cache = (time.time(), [], False)
            return []
        tools = res.get("tools", []) if isinstance(res.get("tools"), list) else []
        with self._state_lock:
            self._tools_cache = (time.time(), tools, True)
            self.last_used = time.time()
        return list(tools)

    def call_tool(self, tool_name: str, arguments: dict, timeout: float = 30.0) -> tuple[bool, dict | str]:
        ok, err = self.ensure_started(timeout=15.0)
        if not ok:
            return False, err

        ok_call, res = self._rpc_once("tools/call", {"name": tool_name, "arguments": arguments}, timeout=timeout)
        self.last_used = time.time()
        if not ok_call and not self.is_alive():
            # One transparent retry if the server died while idle
            ok2, err2 = self.ensure_started(timeout=15.0)
            if not ok2:
                return False, err2
            ok_call, res = self._rpc_once("tools/call", {"name": tool_name, "arguments": arguments}, timeout=timeout)
            self.last_used = time.time()
        return ok_call, res

    def _close_unlocked(self) -> None:
        with self._state_lock:
            self._closed = True
            self._initialized = False
            self._tools_cache = None
            proc = self.proc
            self.proc = None

        self._fail_all_pending("MCP-сессия закрыта")
        if proc is not None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def dispose(self) -> None:
        with self._start_lock:
            with self._state_lock:
                self._disposed = True
            self._close_unlocked()


class MCPServerPool:
    """Thread-safe pool of persistent MCP servers with automatic idle reaping."""

    def __init__(self, idle_ttl_sec: float = 600.0):
        self._lock = threading.Lock()
        self._sessions: dict[str, _MCPServerSession] = {}
        self._idle_ttl = idle_ttl_sec
        self._running = True
        self._stop_event = threading.Event()
        threading.Thread(target=self._reaper_loop, daemon=True).start()

    def _session_key(self, server_name: str, server_cfg: dict) -> str:
        return f"{server_name}:{json.dumps(server_cfg, sort_keys=True, ensure_ascii=False)}"

    def _get_session(self, server_name: str, server_cfg: dict) -> _MCPServerSession:
        key = self._session_key(server_name, server_cfg)
        with self._lock:
            sess = self._sessions.get(key)
            if sess is None or sess.is_disposed():
                sess = _MCPServerSession(server_name, server_cfg)
                self._sessions[key] = sess
            return sess

    def list_tools(self, server_name: str, server_cfg: dict) -> list[dict]:
        return self._get_session(server_name, server_cfg).list_tools()

    def call_tool(self, server_name: str, server_cfg: dict, tool_name: str, arguments: dict, timeout: float = 30.0) -> tuple[bool, dict | str]:
        return self._get_session(server_name, server_cfg).call_tool(tool_name, arguments, timeout=timeout)

    def invalidate_all(self) -> None:
        with self._lock:
            sessions = list(self._sessions.values())
            self._sessions.clear()
        for sess in sessions:
            sess.dispose()

    def shutdown_all(self) -> None:
        self._running = False
        self._stop_event.set()
        self.invalidate_all()

    def _reaper_loop(self) -> None:
        while self._running:
            if self._stop_event.wait(60):
                break
            if not self._running:
                break
            now = time.time()
            to_close: list[_MCPServerSession] = []
            with self._lock:
                for key in list(self._sessions.keys()):
                    sess = self._sessions[key]
                    if (now - sess.last_used) > self._idle_ttl:
                        to_close.append(self._sessions.pop(key))
            for sess in to_close:
                sess.dispose()


MCP_POOL = MCPServerPool()
