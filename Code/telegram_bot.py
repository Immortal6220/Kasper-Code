import base64
import json
import threading
import time
import urllib.parse
import urllib.request

from tools import capture_screen_data_url, run_powershell


class TelegramBridge:
    def __init__(self, state_loader_fn):
        self.load_state = state_loader_fn
        self.running = True
        self.offset = 0

    def start(self):
        threading.Thread(target=self._poll_loop, daemon=True).start()

    def _api(self, token: str, method: str, payload: dict | None = None, is_photo: bool = False):
        url = f"https://api.telegram.org/bot{token}/{method}"
        if is_photo and payload:
            boundary = "----KasperBoundary7MA4YWxkTrZu0gW"
            body = bytearray()
            for k, v in payload.items():
                if k == "photo_bytes":
                    continue
                body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode("utf-8"))
            photo_bytes = payload["photo_bytes"]
            body.extend(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"screen.jpg\"\r\nContent-Type: image/jpeg\r\n\r\n".encode("utf-8")
                + photo_bytes
                + f"\r\n--{boundary}--\r\n".encode("utf-8")
            )
            req = urllib.request.Request(
                url,
                data=bytes(body),
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
                method="POST",
            )
        else:
            data = urllib.parse.urlencode(payload or {}).encode("utf-8") if payload is not None else None
            req = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET")

        with urllib.request.urlopen(req, timeout=35) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _send_text(self, token: str, chat_id: str, text: str):
        try:
            self._api(token, "sendMessage", {"chat_id": chat_id, "text": text[:4000]})
        except Exception:
            pass

    def _poll_loop(self):
        while self.running:
            try:
                st = self.load_state()
                cfg = st.get("settings", {})
                access_mode = st.get("access_mode", "ask")
                if not cfg.get("enable_telegram"):
                    time.sleep(3)
                    continue
                token = str(cfg.get("tg_token", "")).strip()
                allowed_id = str(cfg.get("tg_chat_id", "")).strip()
                if not token or not allowed_id:
                    time.sleep(3)
                    continue

                res = self._api(token, "getUpdates", {"offset": self.offset, "timeout": 20})
                for upd in res.get("result", []):
                    self.offset = int(upd.get("update_id", 0)) + 1
                    msg = upd.get("message") or {}
                    chat = msg.get("chat") or {}
                    sender_id = str(chat.get("id", ""))
                    if sender_id != allowed_id:
                        continue
                    txt = str(msg.get("text") or "").strip()
                    if not txt:
                        continue

                    if txt == "/screen":
                        if access_mode == "chat" or cfg.get("enable_screenshot", True) is False:
                            self._send_text(token, allowed_id, "Скриншоты отключены в настройках или активен режим «только чат».")
                            continue
                        ok, data_url = capture_screen_data_url()
                        if ok and "," in data_url:
                            raw_jpg = base64.b64decode(data_url.split(",", 1)[1])
                            self._api(
                                token,
                                "sendPhoto",
                                {"chat_id": allowed_id, "caption": "Скриншот ПК", "photo_bytes": raw_jpg},
                                is_photo=True,
                            )
                        else:
                            self._send_text(token, allowed_id, f"Ошибка скриншота: {data_url}")
                    elif txt.startswith("/ps "):
                        if access_mode == "chat":
                            self._send_text(token, allowed_id, "Режим «только чат» активен — выполнение PowerShell отключено.")
                            continue
                        cmd = txt[4:].strip()
                        _, out = run_powershell(cmd)
                        self._send_text(token, allowed_id, out)
                    else:
                        self._send_text(
                            token,
                            allowed_id,
                            "Kasper Telegram Bridge:\n/screen — снимок экрана\n/ps <команда> — выполнить PowerShell",
                        )
            except Exception:
                time.sleep(4)
