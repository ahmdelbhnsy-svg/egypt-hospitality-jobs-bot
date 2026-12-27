"""Minimal Telegram Bot API client (standard library only)."""
import json
import time
import urllib.error
import urllib.request

API = "https://api.telegram.org/bot%s/%s"


class TelegramError(Exception):
    def __init__(self, message, code=None, retry_after=None):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


class Telegram:
    def __init__(self, token, timeout=30):
        self.token = token
        self.timeout = timeout

    def call(self, method, payload=None, retries=3):
        url = API % (self.token, method)
        body = json.dumps(payload or {}).encode("utf-8")
        for attempt in range(retries + 1):
            request = urllib.request.Request(
                url, data=body,
                headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                if not data.get("ok"):
                    raise TelegramError(str(data.get("description")),
                                        code=data.get("error_code"))
                return data.get("result")
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", "replace")
                except Exception:  # noqa: BLE001
                    pass
                retry_after = None
                try:
                    retry_after = json.loads(detail).get("parameters", {}).get(
                        "retry_after")
                except Exception:  # noqa: BLE001
                    pass
                if exc.code == 429 and attempt < retries:
                    time.sleep(retry_after or 3)
                    continue
                if exc.code >= 500 and attempt < retries:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise TelegramError("%s -> HTTP %s %s" % (method, exc.code, detail),
                                    code=exc.code, retry_after=retry_after)
            except urllib.error.URLError as exc:
                if attempt < retries:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise TelegramError("%s -> %s" % (method, exc))
        raise TelegramError("%s -> gave up" % method)

    # -- convenience --------------------------------------------------------
    def send(self, chat_id, text, preview=False, reply_markup=None):
        payload = {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": not preview,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return self.call("sendMessage", payload)

    def updates(self, offset=None, limit=50, timeout=0):
        payload = {"limit": limit, "timeout": timeout,
                   "allowed_updates": ["message", "callback_query"]}
        if offset is not None:
            payload["offset"] = offset
        return self.call("getUpdates", payload) or []

    def me(self):
        return self.call("getMe")

    def delete_webhook(self):
        return self.call("deleteWebhook", {"drop_pending_updates": False})
