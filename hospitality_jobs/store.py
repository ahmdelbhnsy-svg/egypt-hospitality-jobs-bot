"""Storage: Postgres (Neon) in production, plain JSON files for local runs.

Both stores keep the same shape:
  items        - every job and news item ever seen, with a broadcast stamp
  subscribers  - chat id, feed preferences, active flag
  bot_state    - small key/value scratch (telegram offset, last crawl time)
"""
import base64
import hashlib
import hmac
import json
import os
import time
from datetime import datetime, timedelta, timezone


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _keystream(key, nonce, length):
    out = bytearray()
    counter = 0
    while len(out) < length:
        out += hashlib.sha256(key + nonce + counter.to_bytes(4, "big")).digest()
        counter += 1
    return bytes(out[:length])


def encrypt_state(plain, key):
    """Seal the state file so a public repository never holds chat ids."""
    nonce = os.urandom(16)
    cipher = bytes(a ^ b for a, b in zip(plain, _keystream(key, nonce, len(plain))))
    tag = hmac.new(key, nonce + cipher, hashlib.sha256).digest()[:16]
    return base64.b64encode(nonce + tag + cipher)


def decrypt_state(blob, key):
    raw = base64.b64decode(blob)
    nonce, tag, cipher = raw[:16], raw[16:32], raw[32:]
    expected = hmac.new(key, nonce + cipher, hashlib.sha256).digest()[:16]
    if not hmac.compare_digest(tag, expected):
        raise ValueError("state integrity check failed")
    return bytes(a ^ b for a, b in zip(cipher, _keystream(key, nonce, len(cipher))))


ITEM_FIELDS = ("uid", "kind", "source", "external_id", "title", "title_ar",
               "title_en", "employer", "city", "url", "posted_at",
               "employment_type", "summary", "source_label", "fingerprint")


def _clean(row):
    out = {key: row.get(key) for key in ITEM_FIELDS}
    for key, value in list(out.items()):
        if isinstance(value, str):
            out[key] = value.strip()
    return out


class FileStore:
    def __init__(self, path):
        self.path = path
        os.makedirs(path, exist_ok=True)
        secret = os.environ.get("STATE_KEY", "").strip()
        self.key = secret.encode("utf-8") if secret else None
        self.items = self._load("items.json", {})
        self.subs = self._load("subscribers.json", {})
        self.state = self._load("state.json", {})

    def _load(self, name, default):
        full = os.path.join(self.path, name)
        sealed = full + ".enc"
        if self.key and os.path.exists(sealed):
            with open(sealed, "rb") as handle:
                return json.loads(decrypt_state(handle.read(), self.key).decode("utf-8"))
        if os.path.exists(full):
            with open(full, encoding="utf-8") as handle:
                return json.load(handle)
        return default

    def _save(self, name, data):
        payload = json.dumps(data, ensure_ascii=False, indent=1).encode("utf-8")
        full = os.path.join(self.path, name)
        if self.key:
            with open(full + ".enc", "wb") as handle:
                handle.write(encrypt_state(payload, self.key))
            if os.path.exists(full):
                os.remove(full)
            return
        with open(full, "w", encoding="utf-8") as handle:
            handle.write(payload.decode("utf-8"))

    # -- items --------------------------------------------------------------
    def known_uids(self, kind=None):
        return {uid for uid, row in self.items.items()
                if kind is None or row.get("kind") == kind}

    def known_fingerprints(self, kind=None):
        return {row.get("fingerprint") for row in self.items.values()
                if row.get("fingerprint")
                and (kind is None or row.get("kind") == kind)}

    def add_items(self, rows):
        added = []
        for row in rows:
            if row["uid"] in self.items:
                continue
            record = _clean(row)
            record["first_seen"] = _now()
            record["broadcast_at"] = None
            record["channel_at"] = None
            self.items[row["uid"]] = record
            added.append(record)
        if added:
            self._save("items.json", self.items)
        return added

    def pending(self, kind, limit=10):
        rows = [r for r in self.items.values()
                if r.get("kind") == kind and not r.get("broadcast_at")]
        rows.sort(key=lambda r: r.get("posted_at") or "")
        return rows[:limit]

    def mark_broadcast(self, uids):
        if not uids:
            return
        stamp = _now()
        for uid in uids:
            if uid in self.items:
                self.items[uid]["broadcast_at"] = stamp
        self._save("items.json", self.items)

    def pending_channel(self, kind, limit=10):
        rows = [r for r in self.items.values()
                if r.get("kind") == kind and not r.get("channel_at")]
        rows.sort(key=lambda r: r.get("posted_at") or "")
        return rows[:limit]

    def mark_channel(self, uids):
        if not uids:
            return
        stamp = _now()
        for uid in uids:
            if uid in self.items:
                self.items[uid]["channel_at"] = stamp
        self._save("items.json", self.items)

    def latest_posted(self, kind):
        """The newest item of this kind the channel already carries."""
        rows = [r for r in self.items.values()
                if r.get("kind") == kind and r.get("channel_at")]
        rows.sort(key=lambda r: r.get("channel_at") or "")
        return rows[-1] if rows else None

    def url_posted_recently(self, url, days=14):
        """True when this exact link went out in the last `days`.

        The title is not enough: a role re-crawled with a different title gets a
        new uid and used to come back as if it were new. The link is the one
        thing that does not change.
        """
        if not url:
            return False
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        for r in self.items.values():
            if (r.get("url") or "") != url:
                continue
            for key in ("channel_at", "broadcast_at"):
                at = r.get(key) or ""
                if at and at >= cutoff:
                    return True
        return False

    def url_channel_posted(self, url):
        """True when the channel itself carried this link before.

        A role can reach subscribers by DM long before the channel has a slot
        for it, and the "still open" line belongs only to a role the channel
        already showed (1 Jan: the 13:30 post called a first-time role "still
        open" because its DM had gone out days earlier).
        """
        if not url:
            return False
        for r in self.items.values():
            if (r.get("url") or "") == url and r.get("channel_at"):
                return True
        return False

    def url_last_posted(self, url):
        """When this link last went out, if it ever did."""
        best = ""
        if not url:
            return None
        for r in self.items.values():
            if (r.get("url") or "") != url:
                continue
            for key in ("channel_at", "broadcast_at"):
                at = r.get(key) or ""
                if at > best:
                    best = at
        return best or None

    def open_jobs(self, limit=60):
        """Roles still worth offering: newest first, whatever the channel did."""
        rows = [r for r in self.items.values()
                if r.get("kind") == "jobs" and r.get("active", True)]
        rows.sort(key=lambda r: r.get("posted_at") or "", reverse=True)
        return rows[:limit]

    def prune(self, days=120):
        """Forget items older than this so the state file stays small."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        stale = [uid for uid, row in self.items.items()
                 if (row.get("first_seen") or "") < cutoff
                 and row.get("broadcast_at") and row.get("channel_at")]
        for uid in stale:
            self.items.pop(uid, None)
        if stale:
            self._save("items.json", self.items)
        return len(stale)

    # -- subscribers --------------------------------------------------------
    def upsert_subscriber(self, chat_id, username=None, first_name=None):
        chat_id = str(chat_id)
        record = self.subs.get(chat_id) or {
            "chat_id": chat_id, "joined_at": _now(),
            "jobs_on": True, "news_on": True, "lang": None}
        record.update(active=True, unsubscribed_at=None)
        if username:
            record["username"] = username
        if first_name:
            record["first_name"] = first_name
        self.subs[chat_id] = record
        self._save("subscribers.json", self.subs)
        return record

    def unsubscribe(self, chat_id):
        record = self.subs.get(str(chat_id))
        if not record or not record.get("active"):
            return False
        record["active"] = False
        record["unsubscribed_at"] = _now()
        self._save("subscribers.json", self.subs)
        return True

    def deactivate(self, chat_id):
        self.unsubscribe(chat_id)

    def get_subscriber(self, chat_id):
        return self.subs.get(str(chat_id)) or {}

    def set_lang(self, chat_id, lang):
        record = self.subs.get(str(chat_id))
        if not record:
            record = self.upsert_subscriber(chat_id)
        record["lang"] = lang
        self._save("subscribers.json", self.subs)
        return record

    def set_preference(self, chat_id, feed, value):
        record = self.subs.get(str(chat_id))
        if not record:
            record = self.upsert_subscriber(chat_id)
        record["%s_on" % feed] = bool(value)
        self._save("subscribers.json", self.subs)
        return record

    def active_subscribers(self, feed=None):
        rows = [s for s in self.subs.values() if s.get("active")]
        if feed:
            rows = [s for s in rows if s.get("%s_on" % feed, True)]
        return rows

    def subscriber_count(self):
        return len(self.active_subscribers())

    # -- state --------------------------------------------------------------
    def get_state(self, key, default=None):
        return self.state.get(key, default)

    def set_state(self, key, value):
        self.state[key] = value
        self._save("state.json", self.state)

    def prune(self, days=120):
        self._execute(
            """DELETE FROM items WHERE first_seen < now() - interval '%s days'
               AND broadcast_at IS NOT NULL AND channel_at IS NOT NULL""",
            (days,))
        return 0


class PgStore:
    SCHEMA = """
    CREATE TABLE IF NOT EXISTS items (
        uid TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        source TEXT,
        external_id TEXT,
        title TEXT,
        title_ar TEXT,
        title_en TEXT,
        employer TEXT,
        city TEXT,
        url TEXT,
        posted_at TEXT,
        employment_type TEXT,
        summary TEXT,
        source_label TEXT,
        fingerprint TEXT,
        first_seen TIMESTAMPTZ DEFAULT now(),
        broadcast_at TIMESTAMPTZ,
        channel_at TIMESTAMPTZ,
        active BOOLEAN DEFAULT TRUE
    );
    CREATE TABLE IF NOT EXISTS subscribers (
        chat_id BIGINT PRIMARY KEY,
        username TEXT,
        first_name TEXT,
        joined_at TIMESTAMPTZ DEFAULT now(),
        unsubscribed_at TIMESTAMPTZ,
        active BOOLEAN DEFAULT TRUE,
        jobs_on BOOLEAN DEFAULT TRUE,
        news_on BOOLEAN DEFAULT TRUE
    );
    CREATE TABLE IF NOT EXISTS bot_state (
        key TEXT PRIMARY KEY,
        value TEXT
    );
    CREATE INDEX IF NOT EXISTS items_pending_idx ON items (kind, broadcast_at);
    CREATE INDEX IF NOT EXISTS items_fingerprint_idx ON items (fingerprint);
    """

    def __init__(self, dsn):
        import psycopg2
        self.psycopg2 = psycopg2
        self.dsn = dsn
        self._conn = None
        for statement in filter(None, (s.strip() for s in self.SCHEMA.split(";"))):
            self._execute(statement)

    def _connect(self):
        if self._conn is None or self._conn.closed:
            self._conn = self.psycopg2.connect(self.dsn, connect_timeout=20)
            self._conn.autocommit = True
        return self._conn

    def _execute(self, sql, params=None, fetch=False):
        for attempt in range(3):
            try:
                with self._connect().cursor() as cur:
                    cur.execute(sql, params or ())
                    return cur.fetchall() if fetch else None
            except self.psycopg2.Error:
                try:
                    if self._conn:
                        self._conn.close()
                except Exception:  # noqa: BLE001
                    pass
                self._conn = None
                if attempt == 2:
                    raise
                time.sleep(1 + attempt)
        return None

    # -- items --------------------------------------------------------------
    def known_uids(self, kind=None):
        if kind:
            rows = self._execute("SELECT uid FROM items WHERE kind = %s",
                                 (kind,), fetch=True) or []
        else:
            rows = self._execute("SELECT uid FROM items", fetch=True) or []
        return {r[0] for r in rows}

    def known_fingerprints(self, kind=None):
        if kind:
            rows = self._execute(
                "SELECT fingerprint FROM items WHERE kind = %s AND fingerprint IS NOT NULL",
                (kind,), fetch=True) or []
        else:
            rows = self._execute(
                "SELECT fingerprint FROM items WHERE fingerprint IS NOT NULL",
                fetch=True) or []
        return {r[0] for r in rows}

    def add_items(self, rows):
        added = []
        for row in rows:
            data = _clean(row)
            result = self._execute(
                """INSERT INTO items (uid, kind, source, external_id, title,
                       title_ar, title_en, employer, city, url, posted_at,
                       employment_type, summary, source_label, fingerprint)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                   ON CONFLICT (uid) DO UPDATE SET active = TRUE
                   RETURNING uid""",
                tuple(data[key] for key in ITEM_FIELDS), fetch=True)
            if result:
                added.append(data)
        return added

    def pending(self, kind, limit=10):
        rows = self._execute(
            """SELECT uid, kind, source, external_id, title, title_ar, title_en,
                      employer, city, url, posted_at, employment_type, summary,
                      source_label, fingerprint
               FROM items
               WHERE kind = %s AND broadcast_at IS NULL AND active
               ORDER BY posted_at NULLS LAST, first_seen
               LIMIT %s""", (kind, limit), fetch=True) or []
        return [dict(zip(ITEM_FIELDS, row)) for row in rows]

    def mark_broadcast(self, uids):
        if not uids:
            return
        self._execute("UPDATE items SET broadcast_at = now() WHERE uid = ANY(%s)",
                      (list(uids),))

    def pending_channel(self, kind, limit=10):
        rows = self._execute(
            """SELECT uid, kind, source, external_id, title, title_ar, title_en,
                      employer, city, url, posted_at, employment_type, summary,
                      source_label, fingerprint
               FROM items
               WHERE kind = %s AND channel_at IS NULL AND active
               ORDER BY posted_at NULLS LAST, first_seen
               LIMIT %s""", (kind, limit), fetch=True) or []
        return [dict(zip(ITEM_FIELDS, row)) for row in rows]

    def mark_channel(self, uids):
        if not uids:
            return
        self._execute("UPDATE items SET channel_at = now() WHERE uid = ANY(%s)",
                      (list(uids),))

    def latest_posted(self, kind):
        rows = self._execute(
            """SELECT uid, kind, source, external_id, title, title_ar, title_en,
                      employer, city, url, posted_at, employment_type, summary,
                      source_label, fingerprint
               FROM items
               WHERE kind = %s AND channel_at IS NOT NULL AND active
               ORDER BY channel_at DESC
               LIMIT 1""", (kind,), fetch=True) or []
        return dict(zip(ITEM_FIELDS, rows[0])) if rows else None

    def url_posted_recently(self, url, days=14):
        if not url:
            return False
        rows = self._execute(
            """SELECT 1 FROM items
               WHERE url = %s
                 AND (channel_at >= now() - interval '%s days'
                      OR broadcast_at >= now() - interval '%s days')
               LIMIT 1""", (url, days, days), fetch=True) or []
        return bool(rows)

    def url_channel_posted(self, url):
        if not url:
            return False
        rows = self._execute(
            "SELECT 1 FROM items WHERE url = %s AND channel_at IS NOT NULL LIMIT 1",
            (url,), fetch=True) or []
        return bool(rows)

    def url_last_posted(self, url):
        if not url:
            return None
        rows = self._execute(
            "SELECT greatest(max(channel_at), max(broadcast_at)) AS at FROM items WHERE url = %s",
            (url,), fetch=True) or []
        if not rows or not rows[0] or not rows[0][0]:
            return None
        return rows[0][0].isoformat() if hasattr(rows[0][0], "isoformat") else str(rows[0][0])

    def open_jobs(self, limit=60):
        rows = self._execute(
            """SELECT uid, kind, source, external_id, title, title_ar, title_en,
                      employer, city, url, posted_at, employment_type, summary,
                      source_label, fingerprint
               FROM items
               WHERE kind = 'jobs' AND active
               ORDER BY posted_at DESC NULLS LAST
               LIMIT %s""", (limit,), fetch=True) or []
        return [dict(zip(ITEM_FIELDS, row)) for row in rows]

    # -- subscribers --------------------------------------------------------
    def upsert_subscriber(self, chat_id, username=None, first_name=None):
        rows = self._execute(
            """INSERT INTO subscribers (chat_id, username, first_name)
               VALUES (%s,%s,%s)
               ON CONFLICT (chat_id) DO UPDATE
                 SET active = TRUE, unsubscribed_at = NULL,
                     username = COALESCE(EXCLUDED.username, subscribers.username),
                     first_name = COALESCE(EXCLUDED.first_name, subscribers.first_name)
               RETURNING chat_id""", (chat_id, username, first_name), fetch=True)
        return {"chat_id": rows[0][0]} if rows else {}

    def unsubscribe(self, chat_id):
        rows = self._execute(
            """UPDATE subscribers SET active = FALSE, unsubscribed_at = now()
               WHERE chat_id = %s AND active RETURNING chat_id""",
            (chat_id,), fetch=True)
        return bool(rows)

    def deactivate(self, chat_id):
        self._execute("UPDATE subscribers SET active = FALSE WHERE chat_id = %s",
                      (chat_id,))

    def get_subscriber(self, chat_id):
        rows = self._execute(
            "SELECT chat_id, jobs_on, news_on, active, lang FROM subscribers WHERE chat_id = %s",
            (chat_id,), fetch=True)
        if not rows:
            return {}
        return {"chat_id": rows[0][0], "jobs_on": rows[0][1],
                "news_on": rows[0][2], "active": rows[0][3], "lang": rows[0][4]}

    def set_lang(self, chat_id, lang):
        self._execute("UPDATE subscribers SET lang = %s WHERE chat_id = %s",
                      (lang, chat_id))
        return self.get_subscriber(chat_id)

    def set_preference(self, chat_id, feed, value):
        column = "jobs_on" if feed == "jobs" else "news_on"
        self._execute("UPDATE subscribers SET %s = %%s WHERE chat_id = %%s" % column,
                      (bool(value), chat_id))
        return self.get_subscriber(chat_id)

    def active_subscribers(self, feed=None):
        column = "jobs_on" if feed == "jobs" else "news_on"
        if feed:
            rows = self._execute(
                "SELECT chat_id, lang FROM subscribers WHERE active AND %s" % column,
                fetch=True) or []
        else:
            rows = self._execute(
                "SELECT chat_id, lang FROM subscribers WHERE active", fetch=True) or []
        return [{"chat_id": r[0], "lang": r[1]} for r in rows]

    def subscriber_count(self):
        rows = self._execute(
            "SELECT count(*) FROM subscribers WHERE active", fetch=True)
        return rows[0][0] if rows else 0

    # -- state --------------------------------------------------------------
    def get_state(self, key, default=None):
        rows = self._execute("SELECT value FROM bot_state WHERE key = %s",
                             (key,), fetch=True)
        return rows[0][0] if rows else default

    def set_state(self, key, value):
        self._execute(
            """INSERT INTO bot_state (key, value) VALUES (%s,%s)
               ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value""",
            (key, str(value)))


def open_store():
    dsn = os.environ.get("DATABASE_URL", "").strip()
    if dsn:
        return PgStore(dsn)
    path = os.environ.get("LOCAL_STORE_DIR", "/tmp/hospitality-bot-store")
    return FileStore(path)
