import base64
import json
import secrets
import threading
import time
import urllib.parse
import urllib.request
import urllib.error

from tools import capture_screen_data_url, get_projects_dir, run_powershell


class TelegramBridge:
    def __init__(self, state_loader_fn, request_fn=None):
        self.load_state = state_loader_fn
        self.request_fn = request_fn
        self.running = True
        self.offset = 0
        self._started_at = int(time.time())
        self._status_lock = threading.Lock()
        self._status_ok = True
        self._status_text = "Выключено"
        self._verified_token = ""
        self._worker_sem = threading.Semaphore(2)
        self._stop_event = threading.Event()

    def start(self):
        self._started_at = int(time.time())
        threading.Thread(target=self._poll_loop, daemon=True).start()

    def stop(self):
        self.running = False
        self._stop_event.set()

    def get_status(self) -> tuple[bool, str]:
        with self._status_lock:
            return self._status_ok, self._status_text

    def _set_status(self, ok: bool, text: str):
        with self._status_lock:
            self._status_ok = bool(ok)
            self._status_text = str(text)

    def _api(
        self,
        token: str,
        method: str,
        payload: dict | None = None,
        is_photo: bool = False,
        settings: dict | None = None,
    ):
        url = f"https://api.telegram.org/bot{token}/{method}"
        headers: dict[str, str] = {"User-Agent": "KasperCodeAgent/4.2"}
        if is_photo and payload:
            boundary = f"----KasperBoundary{secrets.token_hex(8)}"
            body = bytearray()
            for k, v in payload.items():
                if k == "photo_bytes":
                    continue
                body.extend(
                    f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode("utf-8")
                )
            photo_bytes = payload["photo_bytes"]
            body.extend(
                f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="screen.jpg"\r\n'
                f"Content-Type: image/jpeg\r\n\r\n".encode("utf-8")
                + photo_bytes
                + f"\r\n--{boundary}--\r\n".encode("utf-8")
            )
            data = bytes(body)
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
            http_method = "POST"
        else:
            data = urllib.parse.urlencode(payload or {}).encode("utf-8") if payload is not None else None
            http_method = "POST" if data is not None else "GET"

        try:
            if callable(self.request_fn):
                with self.request_fn(url, data, headers, http_method, timeout=35, settings=settings) as resp:
                    return json.loads(resp.read().decode("utf-8"))

            req = urllib.request.Request(url, data=data, headers=headers, method=http_method)
            with urllib.request.urlopen(req, timeout=35) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                err_body = json.loads(e.read().decode("utf-8", errors="replace"))
                if isinstance(err_body, dict) and "ok" in err_body:
                    return err_body
            except Exception:
                pass
            raise

    def _send_text(self, token: str, chat_id: str, text: str, settings: dict | None = None):
        raw = str(text or "").strip() or "(пусто)"
        chunk_size = 3900
        chunks = [raw[i : i + chunk_size] for i in range(0, min(len(raw), chunk_size * 4), chunk_size)]
        if len(raw) > chunk_size * 4:
            chunks[-1] = chunks[-1][:3840] + "\n... (вывод обрезан)"
        for part in chunks:
            try:
                res = self._api(token, "sendMessage", {"chat_id": chat_id, "text": part}, settings=settings)
                if not res.get("ok"):
                    self._set_status(False, f"Ошибка отправки: {res.get('description', 'error')}")
                    break
            except Exception as e:
                short_err = str(e).splitlines()[0][:80] if str(e) else "ошибка сети"
                self._set_status(False, f"Ошибка отправки: {short_err}")
                break

    def _run_async(self, fn, *args):
        if not self._worker_sem.acquire(blocking=False):
            return False

        def _wrapped():
            try:
                fn(*args)
            finally:
                self._worker_sem.release()

        threading.Thread(target=_wrapped, daemon=True).start()
        return True

    def _handle_screen_task(self, token: str, allowed_id: str, cfg: dict):
        try:
            ok, data_url = capture_screen_data_url()
            if ok and "," in data_url:
                raw_jpg = base64.b64decode(data_url.split(",", 1)[1])
                self._api(
                    token,
                    "sendPhoto",
                    {"chat_id": allowed_id, "caption": "Скриншот ПК", "photo_bytes": raw_jpg},
                    is_photo=True,
                    settings=cfg,
                )
            else:
                self._send_text(token, allowed_id, f"Ошибка скриншота: {data_url}", settings=cfg)
        except Exception as e:
            self._send_text(token, allowed_id, f"Ошибка отправки скриншота: {e}", settings=cfg)

    def _handle_ps_task(self, token: str, allowed_id: str, cmd: str, cfg: dict):
        try:
            _, out = run_powershell(cmd, cwd=get_projects_dir(cfg))
            self._send_text(token, allowed_id, out, settings=cfg)
        except Exception as e:
            self._send_text(token, allowed_id, f"Ошибка выполнения: {e}", settings=cfg)

    def _sleep_interruptible(self, seconds: float):
        if self.running:
            self._stop_event.wait(timeout=max(0.05, float(seconds)))

    def _poll_loop(self):
        backoff = 3.0
        while self.running:
            try:
                st = self.load_state()
                cfg = st.get("settings", {})
                access_mode = st.get("access_mode", "ask")
                if not cfg.get("enable_telegram"):
                    self._verified_token = ""
                    self._set_status(True, "Выключено")
                    self._sleep_interruptible(2.5)
                    continue

                token = str(cfg.get("tg_token", "")).strip()
                allowed_id = str(cfg.get("tg_chat_id", "")).strip()
                if not token or not allowed_id:
                    self._set_status(False, "Укажи Bot Token и Chat ID")
                    self._sleep_interruptible(2.5)
                    continue

                if token != self._verified_token:
                    me = self._api(token, "getMe", None, settings=cfg)
                    if not me.get("ok"):
                        self._set_status(False, f"Ошибка токена: {me.get('description', 'invalid')}")
                        self._sleep_interruptible(backoff)
                        backoff = min(30.0, backoff * 1.8)
                        continue
                    uname = (me.get("result") or {}).get("username") or "bot"
                    self._verified_token = token
                    self._set_status(True, f"Подключён: @{uname}")

                res = self._api(token, "getUpdates", {"offset": self.offset, "timeout": 20}, settings=cfg)
                if not res.get("ok"):
                    self._set_status(False, f"Telegram API: {res.get('description', 'error')}")
                    self._sleep_interruptible(backoff)
                    backoff = min(30.0, backoff * 1.8)
                    continue

                backoff = 3.0
                for upd in res.get("result", []):
                    self.offset = int(upd.get("update_id", 0)) + 1
                    msg = upd.get("message") or {}
                    msg_date = int(msg.get("date") or 0)
                    # Ignore stale queued updates sent before this session started
                    if msg_date and msg_date < self._started_at:
                        continue
                    chat = msg.get("chat") or {}
                    sender_id = str(chat.get("id", ""))
                    if sender_id != allowed_id:
                        continue
                    txt = str(msg.get("text") or "").strip()
                    if not txt:
                        continue

                    if txt == "/screen":
                        if access_mode == "chat" or cfg.get("enable_screenshot", True) is False:
                            self._send_text(
                                token,
                                allowed_id,
                                "Скриншоты отключены в настройках или активен режим «только чат».",
                                settings=cfg,
                            )
                            continue
                        if not self._run_async(self._handle_screen_task, token, allowed_id, dict(cfg)):
                            self._send_text(token, allowed_id, "Сейчас выполняется другая задача, повтори через пару секунд.", settings=cfg)
                    elif txt.startswith("/ps "):
                        if access_mode != "full":
                            mode_lbl = "«только чат»" if access_mode == "chat" else "«со спросом»"
                            self._send_text(
                                token,
                                allowed_id,
                                f"Выполнение PowerShell через Telegram разрешено только в режиме «полный доступ» (сейчас: {mode_lbl}).",
                                settings=cfg,
                            )
                            continue
                        cmd = txt[4:].strip()
                        if not self._run_async(self._handle_ps_task, token, allowed_id, cmd, dict(cfg)):
                            self._send_text(token, allowed_id, "Сейчас выполняется другая задача, повтори через пару секунд.", settings=cfg)
                    else:
                        self._send_text(
                            token,
                            allowed_id,
                            "Kasper Telegram Bridge:\n/screen — снимок экрана\n/ps <команда> — выполнить PowerShell (в режиме полного доступа)",
                            settings=cfg,
                        )
            except Exception as e:
                short_err = str(e).splitlines()[0][:90] if str(e) else "ошибка сети"
                self._set_status(False, f"Нет связи: {short_err}")
                self._sleep_interruptible(backoff)
                backoff = min(30.0, backoff * 1.8)
