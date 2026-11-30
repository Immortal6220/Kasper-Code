import base64
import json
import re
import threading
import time
import urllib.request

from tools import BASE_DIR, capture_screen_data_url, execute_pc_tool

ALLOWED_TELEGRAM_TOOLS = {"powershell", "read_file", "list_dir", "screenshot", "fetch_url", "read_doc"}


class TelegramBridge:
    def __init__(self, state_getter):
        self.state_getter = state_getter
        self.offset = 0
        self.running = True

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def _tg_call(self, token: str, method: str, data=None):
        url = f"https://api.telegram.org/bot{token}/{method}"
        if data is not None:
            payload = json.dumps(data).encode("utf-8")
            req = urllib.request.Request(
                url,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
        else:
            req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=35) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _send_photo_bytes(self, token: str, chat_id: str, jpg_bytes: bytes, caption: str = ""):
        boundary = "----KasperBoundary7MA4YWxkTrZu0gW"
        body = bytearray()
        body.extend(
            f'--{boundary}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{chat_id}\r\n'.encode("utf-8")
        )
        if caption:
            body.extend(
                f'--{boundary}\r\nContent-Disposition: form-data; name="caption"\r\n\r\n{caption}\r\n'.encode("utf-8")
            )
        body.extend(
            f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="screen.jpg"\r\nContent-Type: image/jpeg\r\n\r\n'.encode("utf-8")
        )
        body.extend(jpg_bytes)
        body.extend(f"\r\n--{boundary}--\r\n".encode("utf-8"))
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendPhoto",
            data=bytes(body),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            resp.read()

    def _ask_llm_once(self, state: dict, prompt_text: str) -> str:
        prov = next(
            (p for p in state.get("providers", []) if p.get("id") == state.get("active_provider_id")),
            state["providers"][0],
        )
        sys_msg = (
            f"Ты — Kasper, ИИ-ассистент управления ПК через Telegram. Рабочая папка: {BASE_DIR}. "
            "Отвечай кратко на русском. Доступные инструменты: powershell, read_file, list_dir, screenshot, fetch_url, read_doc. "
            'Вызов: <tool_call>{"tool": "powershell", "args": {"command": "..."}}</tool_call>.'
        )
        msgs = [{"role": "system", "content": sys_msg}, {"role": "user", "content": prompt_text}]
        st = state.get("settings", {})
        saw_external_data = False

        for _ in range(3):
            payload = json.dumps(
                {"model": prov.get("selected_model", ""), "messages": msgs, "stream": False}
            ).encode("utf-8")
            headers = {"Content-Type": "application/json"}
            if prov.get("api_key"):
                headers["Authorization"] = f"Bearer {prov['api_key']}"
            req = urllib.request.Request(
                f"{prov['base_url'].rstrip('/')}/chat/completions",
                data=payload,
                headers=headers,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=90) as resp:
                res = json.loads(resp.read().decode("utf-8"))
                reply = res["choices"][0]["message"]["content"]
            m = re.search(r"<tool_call>\s*([\s\S]*?)\s*</tool_call>", reply, re.I)
            if not m:
                return reply
            clean = reply.replace(m.group(0), "").strip()
            try:
                tc = json.loads(m.group(1))
                tool_name = str(tc.get("tool", ""))
                if tool_name not in ALLOWED_TELEGRAM_TOOLS:
                    return f"Инструмент '{tool_name}' недоступен в Telegram-мосте."
                if tool_name == "powershell" and saw_external_data:
                    return "Выполнение PowerShell после fetch_url или read_doc через Telegram заблокировано."
                out = execute_pc_tool(tool_name, tc.get("args", {}), st)
                if tool_name in ("fetch_url", "read_doc") and out.get("ok"):
                    saw_external_data = True
                msgs.append({"role": "assistant", "content": reply})
                msgs.append({"role": "user", "content": f"<tool_result>{out.get('output', '')}</tool_result>"})
            except Exception as e:
                return clean or str(e)
        return "Задача выполнена."

    def _loop(self):
        while self.running:
            try:
                state = self.state_getter()
                st = state.get("settings", {})
                token = str(st.get("tg_token", "")).strip()
                allowed_id = str(st.get("tg_chat_id", "")).strip()
                if not st.get("enable_telegram") or not token:
                    time.sleep(3)
                    continue

                updates = self._tg_call(token, f"getUpdates?timeout=20&offset={self.offset}")
                for item in updates.get("result", []):
                    self.offset = item["update_id"] + 1
                    msg = item.get("message", {})
                    chat_id = str(msg.get("chat", {}).get("id", "")).strip()
                    from_id = str(msg.get("from", {}).get("id", "")).strip()
                    text = (msg.get("text") or "").strip()
                    if not chat_id or not text:
                        continue

                    if not allowed_id:
                        if text.lower() in ("/start", "/id"):
                            self._tg_call(
                                token,
                                "sendMessage",
                                {
                                    "chat_id": chat_id,
                                    "text": f"Твой ID: {from_id or chat_id}\nУкажи его в Настройках -> Сеть и Telegram.",
                                },
                            )
                        continue

                    if chat_id != allowed_id and from_id != allowed_id:
                        continue

                    if text.lower() in ("/start", "/id"):
                        self._tg_call(
                            token,
                            "sendMessage",
                            {
                                "chat_id": chat_id,
                                "text": "Kasper Code активен.\nКоманды: /screen или любой текст.",
                            },
                        )
                    elif text.lower() == "/screen":
                        ok, data_url = capture_screen_data_url()
                        if ok:
                            jpg = base64.b64decode(data_url.split(",", 1)[1])
                            self._send_photo_bytes(token, chat_id, jpg, "Текущий экран ПК")
                        else:
                            self._tg_call(token, "sendMessage", {"chat_id": chat_id, "text": f"Ошибка скрина: {data_url}"})
                    else:
                        self._tg_call(token, "sendChatAction", {"chat_id": chat_id, "action": "typing"})
                        try:
                            answer = self._ask_llm_once(state, text)
                        except Exception as e:
                            answer = f"Ошибка ИИ: {e}"
                        self._tg_call(token, "sendMessage", {"chat_id": chat_id, "text": answer[:4000]})
            except Exception:
                time.sleep(4)