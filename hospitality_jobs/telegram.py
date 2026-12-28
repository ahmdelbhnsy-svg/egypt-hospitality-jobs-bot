"""Minimal Telegram Bot API client (standard library only)."""
import json
import mimetypes
import os
import time
import uuid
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

    def send_photo(self, chat_id, path, caption=None, reply_markup=None,
                   retries=3):
        """Send a PNG with the post text as its caption (Telegram caps it at 1024)."""
        boundary = "----egypt" + uuid.uuid4().hex
        fields = [("chat_id", str(chat_id))]
        if caption:
            fields.append(("caption", caption))
            fields.append(("parse_mode", "HTML"))
        if reply_markup:
            fields.append(("reply_markup", json.dumps(reply_markup)))
        chunks = []
        for name, value in fields:
            chunks.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\""
                           "\r\n\r\n%s\r\n" % (boundary, name, value)).encode("utf-8"))
        kind = mimetypes.guess_type(path)[0] or "image/png"
        chunks.append(("--%s\r\nContent-Disposition: form-data; name=\"photo\";"
                       " filename=\"%s\"\r\nContent-Type: %s\r\n\r\n"
                       % (boundary, os.path.basename(path), kind)).encode("utf-8"))
        with open(path, "rb") as handle:
            chunks.append(handle.read())
        chunks.append(("\r\n--%s--\r\n" % boundary).encode("utf-8"))
        body = b"".join(chunks)
        url = API % (self.token, "sendPhoto")
        for attempt in range(retries + 1):
            request = urllib.request.Request(
                url, data=body,
                headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary})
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
                    retry_after = json.loads(detail).get("parameters", {}).get("retry_after")
                except Exception:  # noqa: BLE001
                    pass
                if exc.code == 429 and attempt < retries:
                    time.sleep(retry_after or 3)
                    continue
                if exc.code >= 500 and attempt < retries:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise TelegramError("sendPhoto -> HTTP %s %s" % (exc.code, detail),
                                    code=exc.code, retry_after=retry_after)
            except urllib.error.URLError as exc:
                if attempt < retries:
                    time.sleep(2 * (attempt + 1))
                    continue
                raise TelegramError("sendPhoto -> %s" % exc)
        raise TelegramError("sendPhoto -> gave up")

    def send_photo_id(self, chat_id, file_id, caption=None, reply_markup=None):
        """Send a photo Telegram already holds, by file id: no upload."""
        payload = {"chat_id": chat_id, "photo": file_id}
        if caption:
            payload["caption"] = caption
            payload["parse_mode"] = "HTML"
        if reply_markup:
            payload["reply_markup"] = reply_markup
        return self.call("sendPhoto", payload)

    def send_poll(self, chat_id, question, options, anonymous=True):
        """A poll collects answers without needing a handler for every tap."""
        payload = {"chat_id": chat_id, "question": question[:300],
                   "options": [str(o)[:100] for o in options[:10]],
                   "is_anonymous": bool(anonymous),
                   "allows_multiple_answers": True}
        return self.call("sendPoll", payload)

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
