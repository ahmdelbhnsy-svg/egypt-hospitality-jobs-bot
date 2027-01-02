"""One run of the Egypt Hospitality bot.

  1. answers /start, /stop, /settings, language and feed button taps,
  2. crawls jobs and news when a crawl is due,
  3. publishes new items to the channel (always bilingual) and DMs each
     subscriber in their own language,
  4. records state so the next run continues where this one stopped.

Short-lived by design: every run can die and the next picks up, because all
state lives in the store.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import http, news, render, sources
from .arabic import days_ago
from .store import open_store
from .telegram import Telegram, TelegramError

MAX_JOBS_PER_RUN = 6
MAX_NEWS_PER_RUN = 4
# Pacing for the channel: at most CHANNEL_DAILY_CAP posts a day in total, of
# which at most CHANNEL_BACKLOG_PER_DAY may be older roles, and backlog posts
# are spaced at least CHANNEL_BACKLOG_GAP_MINUTES apart so they trickle through
# the day instead of arriving in a burst. Newly found roles always go first.
# The repo the Worker reads the welcome pack from, over plain HTTPS.
REPO_SLUG = "ahmdelbhnsy-svg/egypt-hospitality-jobs-bot"
RAW_BASE = "https://raw.githubusercontent.com/%s/main/" % REPO_SLUG

# Subscriber DMs follow the channel, not a smaller number: every channel post
# must reach every subscriber whose switch is on, and the channel can carry up
# to CHANNEL_DAILY_CAP organic posts plus the four fixed plan slots (13:30 news,
# 15:30 jobs, 18:00 tips, 20:00 jobs+poll) that ignore that cap. A cap of 9 let
# a busy day reach the channel and stop at the subscribers.
# The owner's rule, 29 Dec: three roles a day on the channel, at most eight in
# anyone's private chat. Everything else stays in the pool and is sent on ask.
JOBS_CHANNEL_DAILY_CAP = 3
# A planned jobs slot only ever carries a role that never went out, and only
# while the posting is this fresh. Owner's rule, 1 January: repeating a role is
# worse than carrying an older one, so the empty-slot repost is gone and the
# last slot of the day may take the best role that never went out, up to this.
JOBS_SLOT_MAX_AGE_DAYS = 30
DM_JOBS_DAILY_CAP = 8
DM_DAILY_CAP = 13
DM_GAP_MINUTES = 30
# The ceiling has to sit above the day's plan, not under it: three roles plus
# the four slots is seven, and an instant news item can add two more. At nine
# the ceiling started cancelling the evening slots on a busy day (29 Dec: five
# roles from before the three-a-day rule used up the room and the 15:30 market
# slot had none), so it moves to eleven.
CHANNEL_DAILY_CAP = 11
CHANNEL_BACKLOG_PER_DAY = 5
CHANNEL_BACKLOG_GAP_MINUTES = 90
# New items jump the queue but still keep their distance: without this, three
# separate runs posted three new roles within three minutes. 75 minutes spreads
# the day's nine posts from the morning to the evening; at 45 the whole day was
# out before noon and the channel was silent for the rest of it.
CHANNEL_NEW_GAP_MINUTES = 30
# Candidate-facing posts: one a day at most, in the evening when the day's jobs
# are already out, and only when at least this many fresh roles are waiting so a
# tip never takes a job's slot. The ratio is 7 jobs + 1 news + 1 tip at the cap.
# Nothing is published to the channel or to subscribers overnight: the crawl
# runs around the clock, so without this the day's whole budget went out between
# midnight and noon (on 28 Dec the posts landed at 01:30, 03:05, 04:41 ... 11:05).
CHANNEL_FIRST_HOUR = 8
CHANNEL_LAST_HOUR = 22
# News does not wait for the channel's nine-a-day queue: a story that just
# landed goes out now, in its own small budget, so the channel reacts to the day
# instead of to a counter.
NEWS_NOW_CAP = 4
MARKET_NOW_CAP = 3
NEWS_NOW_MIN_GAP = 30
# A market story is a news item about the business of hotels: an opening, an
# expansion, a deal, or a number. Those get the aubergine card and their own
# budget; everything else keeps the sapphire one.
MARKET_RE = re.compile(
    r"افتتاح|افتتح|توسع|استحواذ|صفقة|استثمار|غرف|إشغال|اشغال|عائد|اتفاقية|"
    r"\bopening\b|\bopens?\b|\bexpansion\b|\bacquisition\b|\bdeal\b|"
    r"\binvestment\b|\brooms\b|\boccupancy\b|revpar|\bsigning\b|\bportfolio\b|"
    r"\bdevelopment\b|\brenovation\b|\bmillion\b|\bbillion\b", re.I)
TIP_HOUR = 18
TIP_MIN_JOBS_WAITING = 4
# One channel slot is held back for the tip until TIP_HOUR, so a busy morning
# cannot spend the slot the evening post was meant to have.
# Cards: a picture card for the first channel post of the day and for
# department-head roles, plain text for everything else. Telegram caps a photo
# caption at 1024 characters and a job post is around 435, so the card carries
# the whole post and its buttons in one message.
CARD_CAPTION_LIMIT = 1024
# One band colour per message type: same card, same type system, colour is the
# only difference. The owner picked these four on 28 December.
TYPE_BANDS = {"jobs": "#8C1D18", "news": "#1B2F4E", "tips": "#14402F",
              "market": "#3B1C36"}
CARD_KINDS = ("jobs", "news", "tips")
CARD_TIMEOUT_SECONDS = 180
DEPT_HEAD_RE = re.compile(
    r"\b(director|head|chief|general manager|gm|vp|vice president|"
    r"executive assistant manager)\b|مدير|رئيس", re.I)
BRAND_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "brand")
MAX_ITEM_AGE_DAYS = 7
# Egyptian tourism press publishes in bursts: a tourism-tag story can be ten days
# old and still be the newest thing about the sector. News keeps a wider window
# than a job ad, and the date is printed on every post either way.
NEWS_MAX_AGE_DAYS = 14
# Hotel groups leave a role open for weeks, so a brand's own site gets a longer
# window than news feeds and aggregators.
BRAND_MAX_AGE_DAYS = 30
BRAND_SOURCES = ("accor", "hilton", "fourseasons", "rotana", "sunrise", "marriott")
LANGS = ("ar", "en", "both")


def log(message):
    stamp = datetime.now(timezone.utc).strftime("%H:%M:%S")
    print("[%s] %s" % (stamp, message), flush=True)


class Config:
    def __init__(self):
        self.token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        self.mode = os.environ.get("MODE", "live").strip().lower()
        self.owner = os.environ.get("OWNER_CHAT_ID", "").strip()
        self.channel = os.environ.get("CHANNEL_ID", "").strip()
        self.dry_run = os.environ.get("DRY_RUN", "").strip() in ("1", "true", "yes")
        self.crawl_minutes = int(os.environ.get("CRAWL_INTERVAL_MINUTES", "30"))
        self.force_crawl = os.environ.get("FORCE_CRAWL", "").strip() in ("1", "true")
        self.updates_only = os.environ.get("UPDATES_ONLY", "").strip() in ("1", "true")
        self.feeds = [f.strip() for f in
                      os.environ.get("FEEDS", "jobs,news").split(",") if f.strip()]
        # The Cloudflare Worker owns the Telegram webhook, so this run must not
        # touch it: deleting the webhook would cut the bot off from the people
        # pressing its buttons. Subscribers live in the Worker's KV store and
        # are pulled in before anything is sent.
        self.webhook_mode = os.environ.get("WEBHOOK_MODE", "1").strip() in ("1", "true", "yes")
        self.worker_url = os.environ.get("WORKER_URL", "").strip()
        self.worker_secret = os.environ.get("SHARED_SECRET", "").strip()


def sync_worker_subscribers(bot, store, config):
    """Pull the subscriber list the Worker keeps in KV into this run's store."""
    if not (config.worker_url and config.worker_secret):
        log("subscriber sync skipped: no WORKER_URL/SHARED_SECRET")
        return
    url = config.worker_url.rstrip("/") + "/subs"
    try:
        request = urllib.request.Request(url, headers={"x-bot-secret": config.worker_secret,
                                                      "User-Agent": "egypt-hospitality-bot/1.0"})
        with urllib.request.urlopen(request, timeout=30) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception as exc:  # never block a run on the sync
        log("subscriber sync failed: %s" % exc)
        return
    live = {}
    # People the Worker had to park because KV refused the write are not in the
    # list above, but they are real subscribers: keep them live here so they get
    # DMs from this run instead of waiting for the KV budget to reset.
    parked_path = os.path.join(getattr(store, "path", "data"), "pending_subs.json")
    if os.path.exists(parked_path):
        try:
            with open(parked_path, encoding="utf-8") as handle:
                for row in json.load(handle) or []:
                    chat_id = str(row.get("chat_id") or "")
                    if chat_id:
                        live[chat_id] = {"chat_id": chat_id, "lang": row.get("lang"),
                                         "jobs_on": row.get("jobs_on", True),
                                         "news_on": row.get("news_on", True),
                                         "tips_on": row.get("tips_on", True),
                                         "market_on": row.get("market_on", True)}
        except (OSError, ValueError):
            pass
    for entry in payload.get("subscribers") or []:
        chat_id = str(entry.get("chat_id") or "")
        if not chat_id:
            continue
        live[chat_id] = entry
        store.upsert_subscriber(chat_id)
        if entry.get("lang"):
            store.set_lang(chat_id, entry["lang"])
        store.set_preference(chat_id, "jobs", entry.get("jobs_on", True))
        store.set_preference(chat_id, "news", entry.get("news_on", True))
        store.set_preference(chat_id, "tips", entry.get("tips_on", True))
        store.set_preference(chat_id, "market", entry.get("market_on", True))
    local = getattr(store, "subs", None)
    if isinstance(local, dict):
        for chat_id in list(local.keys()):
            if chat_id not in live:
                store.deactivate(chat_id)
    # The merged list is the one place a human can read who is subscribed: KV
    # first, the parked queue after, one row per person, newest first.
    try:
        rows = []
        for chat_id, entry in live.items():
            rows.append({
                "chat_id": str(chat_id),
                "name": (entry.get("first_name") or "").strip(),
                "username": entry.get("username") or "",
                "lang": entry.get("lang") or "both",
                "jobs": entry.get("jobs_on", True) is not False,
                "news": entry.get("news_on", True) is not False,
                "tips": entry.get("tips_on", True) is not False,
                "market": entry.get("market_on", True) is not False,
                "joined": entry.get("subscribed_at") or "",
                "status": "active" if entry.get("active", True) is not False else "stopped",
                "source": "parked" if entry.get("parked") else "kv",
            })
        rows.sort(key=lambda r: r.get("joined") or "", reverse=True)
        with open(os.path.join(getattr(store, "path", "data"), "subscriber_list.json"), "w",
                  encoding="utf-8") as handle:
            json.dump({"updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                       "count": len(rows), "subscribers": rows}, handle,
                      ensure_ascii=False, indent=1)
    except (OSError, ValueError) as exc:
        log("subscriber list write failed: %s" % exc)

    pacing = {}
    for entry in payload.get("subscribers") or []:
        if entry.get("next_at"):
            pacing[str(entry.get("chat_id"))] = entry["next_at"]
    # The welcome queue in the repo knows the gaps of people whose KV record the
    # Worker could not write, so it is the fuller picture of the two.
    queue_path = os.path.join(getattr(store, "path", "data"), "welcome_queue.json")
    if os.path.exists(queue_path):
        try:
            with open(queue_path, encoding="utf-8") as handle:
                doc = json.load(handle) or {}
            for chat_id, iso in (doc.get("pacing") or {}).items():
                pacing[str(chat_id)] = iso
        except (OSError, ValueError):
            pass
    store.set_state("welcome_pacing", json.dumps(pacing))
    log("subscribers synced from worker: %d (%d still in a welcome gap)" % (len(live), len(pacing)))


def newest_open(store, kind, limit):
    """Newest stored items of a kind, open or not - the chat must never be empty."""
    rows = [r for r in store.items.values() if r.get("kind") == kind]
    rows.sort(key=lambda r: r.get("posted_at") or "", reverse=True)
    return rows[:limit]


def sync_admin_state(store, config):
    """Read the admin pause flag from the Worker so a /pause stops the channel."""
    if not (config.worker_url and config.worker_secret):
        return
    try:
        request = urllib.request.Request(
            config.worker_url.rstrip("/") + "/admin/state",
            headers={"x-bot-secret": config.worker_secret,
                     "User-Agent": "egypt-hospitality-bot/1.0"})
        with urllib.request.urlopen(request, timeout=20) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        log("admin state not read: %s" % exc)
        return
    store.set_state("channel_paused", data.get("paused_at") or "")
    store.set_state("contact_block", "on" if data.get("contact_block", True) else "off")
    log("channel %s" % ("paused since " + str(data.get("paused_at")) if data.get("paused") else "running"))


def flush_parked_subs(store, config):
    """Replay subscribers the Worker had to park in the repo.

    The Worker writes a new subscriber straight to KV. When the daily KV write
    budget is spent, it parks the record in data/pending_subs.json instead and
    tells the person their messages start shortly. This puts them back in as soon
    as KV accepts writes again.
    """
    path = os.path.join(getattr(store, "path", "data"), "pending_subs.json")
    if not os.path.exists(path):
        return 0
    try:
        with open(path, encoding="utf-8") as handle:
            parked = json.load(handle) or []
    except (OSError, ValueError):
        return 0
    if not isinstance(parked, list) or not parked:
        return 0
    if not (config.worker_url and config.worker_secret):
        return 0
    still = []
    moved = 0
    for sub in parked:
        if not sub.get("chat_id"):
            continue
        try:
            request = urllib.request.Request(
                config.worker_url.rstrip("/") + "/subscribe",
                data=json.dumps(sub).encode("utf-8"), method="POST",
                headers={"content-type": "application/json",
                         "x-bot-secret": config.worker_secret,
                         "User-Agent": "egypt-hospitality-bot/1.0"})
            with urllib.request.urlopen(request, timeout=20) as response:
                ok = json.loads(response.read().decode("utf-8")).get("ok")
            if ok:
                moved += 1
            else:
                still.append(sub)
        except Exception:
            still.append(sub)
    try:
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(still, handle, ensure_ascii=False, indent=1)
    except OSError:
        pass
    if moved:
        log("parked subscribers written back: %d" % moved)
    return moved


def publish_welcome_packs(store, config):
    """Render the first-message packs the Worker sends the moment someone joins.

    One item per message: two roles, a closing line, then at most one news item.
    """
    if not (config.worker_url and config.worker_secret):
        return
    jobs = newest_open(store, "jobs", 2)
    news = newest_open(store, "news", 1)
    payload = {}
    for lang in ("ar", "en", "both"):
        for index, job in enumerate(jobs, start=1):
            payload["job:%d:%s" % (index, lang)] = render.render_job(job, lang, contact=False)
            # The Worker sends the freshest role this person has not had yet, so
            # each slot carries its uid as well as its text.
            payload["job:%d:uid" % index] = job.get("uid") or ""
        payload["news:" + lang] = render.render_news(news[0], lang, contact=False) if news else ""
        payload["close:" + lang] = render.render_welcome_close(lang)
    # The cards ride in the repo too, so the Worker sends them from a public URL
    # instead of reading them out of KV.
    cards_dir = os.path.join(getattr(store, "path", "data"), "cards")
    try:
        os.makedirs(cards_dir, exist_ok=True)
    except OSError:
        cards_dir = None
    if cards_dir:
        for index, job in enumerate(jobs, start=1):
            name = "welcome-%d.png" % index
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    image = render_card(job, tmp, "jobs")
                    if image and os.path.exists(image):
                        with open(image, "rb") as src, open(os.path.join(cards_dir, name), "wb") as dst:
                            dst.write(src.read())
                        payload["job:%d:card" % index] = RAW_BASE + "data/cards/" + name
            except Exception as exc:
                log("welcome card %d not rendered: %s" % (index, exc))
        if news:
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    image = render_card(news[0], tmp, "news")
                    if image and os.path.exists(image):
                        with open(image, "rb") as src, open(os.path.join(cards_dir, "welcome-news.png"), "wb") as dst:
                            dst.write(src.read())
                        payload["news:card"] = RAW_BASE + "data/cards/welcome-news.png"
            except Exception as exc:
                log("welcome news card not rendered: %s" % exc)
    # Cloudflare KV allows a thousand writes a day on the free plan, and a run
    # every five minutes republishing ten keys burns that by mid-morning. Publish
    # only when the pack actually changed.
    stamp = "|".join([j.get("uid", "") for j in jobs] + [(news[0].get("uid", "") if news else "")])
    # The pack is a file in the repo now: the Worker reads it over HTTPS, so the
    # content keeps refreshing all day without spending a single KV write. The
    # stamp only saves work once the file is actually there.
    path = os.path.join(getattr(store, "path", "data"), "welcome_pack.json")
    if store.get_state("welcome_pack_stamp") == stamp and os.path.exists(path):
        return
    try:
        payload["generated_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        payload["stamp"] = stamp
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=1)
        store.set_state("welcome_pack_stamp", stamp)
        log("welcome pack written to the repo")
    except OSError as exc:  # never block a run on this
        log("welcome pack write failed: %s" % exc)


def claim_delivery(config, chat_id, url):
    """Reserve one link for one chat before sending it.

    The Worker keeps the record and does the insert in one statement, so two
    paths that both think a role is due cannot both deliver it. A guard that
    cannot answer lets the message through: a missed job is worse than a repeat.
    """
    if not (getattr(config, "worker_url", "") and getattr(config, "worker_secret", "")):
        return True
    try:
        body = json.dumps({"chat_id": str(chat_id), "url": str(url or "")}).encode("utf-8")
        request = urllib.request.Request(
            config.worker_url.rstrip("/") + "/claim", data=body, method="POST",
            headers={"content-type": "application/json",
                     "x-bot-secret": config.worker_secret,
                     "User-Agent": "egypt-hospitality-bot/1.0"})
        with urllib.request.urlopen(request, timeout=8) as response:
            return bool(json.loads(response.read().decode("utf-8")).get("ok"))
    except Exception as exc:  # noqa: BLE001 - the guard never blocks a send
        log("claim failed for %s: %s" % (chat_id, exc))
        return True


def publish_asset(config, key, path):
    """Upload a rendered PNG to the Worker so it can send it by URL."""
    with open(path, "rb") as handle:
        body = handle.read()
    request = urllib.request.Request(
        config.worker_url.rstrip("/") + "/asset?key=" + urllib.parse.quote(key),
        data=body, method="POST",
        headers={"content-type": "image/png", "x-bot-secret": config.worker_secret,
                 "User-Agent": "egypt-hospitality-bot/1.0"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.status


def put_kv(config, key, value):
    request = urllib.request.Request(
        config.worker_url.rstrip("/") + "/kv?key=" + urllib.parse.quote(key),
        data=str(value).encode("utf-8"), method="POST",
        headers={"content-type": "text/plain", "x-bot-secret": config.worker_secret,
                 "User-Agent": "egypt-hospitality-bot/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.status


def publish_jobs_banner(store, config):
    """One card for the /jobs list, so the list never arrives as bare text."""
    if not (config.worker_url and config.worker_secret):
        return
    if store.get_state("jobs_banner") == "v1":
        return
    item = {
        "title": "الوظايف المفتوحة",
        "title_en": "Open roles",
        "employer": "Egypt Hospitality · Careers",
        "city": "",
        "employment_type": "All roles",
        "posted_at": "",
    }
    try:
        with tempfile.TemporaryDirectory() as tmp:
            image = render_card(item, tmp, "list")
            publish_asset(config, "banner-jobs", image)
        store.set_state("jobs_banner", "v1")
        log("jobs banner published")
    except Exception as exc:  # a banner never blocks a run
        log("jobs banner failed: %s" % exc)


def publish_welcome_cards(store, config):
    """Cards for the two roles and the news item inside the welcome pack.

    The pack is sent by the Worker, which cannot render, so the pictures are
    rendered here, uploaded to KV and pointed at by position. Only re-rendered
    when the pack's items change.
    """
    if not (config.worker_url and config.worker_secret):
        return
    jobs = newest_open(store, "jobs", 2)
    news = newest_open(store, "news", 1)
    stamp = "|".join([j.get("uid", "") for j in jobs] + [(news[0].get("uid", "") if news else "")])
    if store.get_state("welcome_cards_stamp") == stamp:
        return
    try:
        with tempfile.TemporaryDirectory() as tmp:
            for index, job in enumerate(jobs, start=1):
                key = "jobcard-" + (job.get("uid") or str(index))
                image = render_card(job, tmp, "jobs")
                publish_asset(config, key, image)
                put_kv(config, "welcome:jobcard:%d" % index, key)
            if news:
                key = "newscard-" + (news[0].get("uid") or "1")
                image = render_card(news[0], tmp, "news")
                publish_asset(config, key, image)
                put_kv(config, "welcome:newscard", key)
        store.set_state("welcome_cards_stamp", stamp)
        log("welcome cards published (%d)" % (len(jobs) + (1 if news else 0)))
    except Exception as exc:  # never block a run on this
        log("welcome cards failed: %s" % exc)


# ------------------------------------------------------------------ replies ---

def reply(bot, config, chat_id, text, keyboard=None):
    if config.dry_run or bot is None:
        log("DRY-RUN reply to %s: %s" % (chat_id, text.replace("\n", " | ")[:100]))
        return
    try:
        bot.send(chat_id, text, reply_markup=keyboard)
    except TelegramError as exc:
        log("reply to %s failed: %s" % (chat_id, exc))


def lang_keyboard():
    return {"inline_keyboard": [[
        {"text": "العربية", "callback_data": "l:ar"},
        {"text": "English", "callback_data": "l:en"},
        {"text": "الاتنين / Both", "callback_data": "l:both"},
    ]]}


def settings_keyboard(subscriber):
    lang = subscriber.get("lang") or "both"
    jobs = subscriber.get("jobs_on", True)
    news_on = subscriber.get("news_on", True)
    lang_buttons = []
    for code, label in (("ar", "العربية"), ("en", "English"),
                        ("both", "الاتنين / Both")):
        lang_buttons.append({
            "text": ("• %s" % label) if code == lang else label,
            "callback_data": "l:%s" % code})
    return {"inline_keyboard": [
        lang_buttons,
        [{"text": ("وظايف ✅" if jobs else "وظايف ❌"), "callback_data": "t:jobs"},
         {"text": ("أخبار ✅" if news_on else "أخبار ❌"), "callback_data": "t:news"}],
    ]}


# ------------------------------------------------------------------ updates ---

def handle_updates(bot, store, config):
    if bot is None:
        return
    offset = store.get_state("telegram_offset")
    offset = int(offset) if offset else None
    updates = bot.updates(offset=offset)
    if not updates:
        return
    for update in updates:
        offset = update["update_id"] + 1
        store.set_state("telegram_offset", offset)

        if update.get("callback_query"):
            query = update["callback_query"]
            message = query.get("message") or {}
            chat_id = (message.get("chat") or {}).get("id")
            data = query.get("data") or ""
            if not chat_id:
                continue
            current = store.get_subscriber(chat_id) or store.upsert_subscriber(chat_id)
            try:
                bot.call("answerCallbackQuery", {"callback_query_id": query["id"]})
            except TelegramError:
                pass
            if data.startswith("l:") and data[2:] in LANGS:
                lang = data[2:]
                store.set_lang(chat_id, lang)
                log("language %s for %s" % (lang, chat_id))
                reply(bot, config, chat_id,
                      render.WELCOME[lang] % store.subscriber_count(),
                      settings_keyboard(store.get_subscriber(chat_id) or current))
            elif data.startswith("t:"):
                feed = data.split(":", 1)[1]
                new_value = not (current or {}).get("%s_on" % feed, True)
                updated = store.set_preference(chat_id, feed, new_value)
                log("preference %s=%s for %s" % (feed, new_value, chat_id))
                try:
                    bot.call("editMessageReplyMarkup", {
                        "chat_id": chat_id,
                        "message_id": message.get("message_id"),
                        "reply_markup": settings_keyboard(updated or current),
                    })
                except TelegramError as exc:
                    log("settings refresh failed: %s" % exc)
            continue

        message = update.get("message") or update.get("edited_message") or {}
        chat = message.get("chat") or {}
        chat_id = chat.get("id")
        text = (message.get("text") or "").strip()
        if not chat_id or not text:
            continue
        command = text.split()[0].split("@")[0].lower()

        if command == "/start":
            subscriber = store.upsert_subscriber(chat_id, chat.get("username"),
                                                 chat.get("first_name"))
            log("subscribed %s (%s)" % (chat_id, chat.get("username")))
            if not (subscriber or {}).get("lang"):
                reply(bot, config, chat_id, render.CHOOSE_LANG, lang_keyboard())
            else:
                lang = subscriber.get("lang") or "both"
                reply(bot, config, chat_id,
                      render.WELCOME[lang] % store.subscriber_count(),
                      settings_keyboard(subscriber))
        elif command in ("/stop", "/unsubscribe"):
            subscriber = store.get_subscriber(chat_id) or {}
            changed = store.unsubscribe(chat_id)
            lang = subscriber.get("lang") or "both"
            text_out = render.STOPPED[lang] if changed else render.STOPPED["both"]
            reply(bot, config, chat_id, text_out)
            log("unsubscribed %s" % chat_id)
        elif command in ("/links", "/channels"):
            subscriber = store.get_subscriber(chat_id) or {}
            lang = subscriber.get("lang") or "both"
            reply(bot, config, chat_id, render.LINKS_TEXT[lang],
                  render.links_keyboard())
        elif command in ("/settings", "/prefs"):
            subscriber = store.get_subscriber(chat_id) or store.upsert_subscriber(
                chat_id, chat.get("username"), chat.get("first_name"))
            lang = subscriber.get("lang") or "both"
            reply(bot, config, chat_id, render.SETTINGS_TEXT[lang],
                  settings_keyboard(subscriber))
        else:
            subscriber = store.get_subscriber(chat_id) or {}
            lang = subscriber.get("lang") or "both"
            reply(bot, config, chat_id, render.HELP[lang])


# ------------------------------------------------------------------ crawling ---

def crawl_due(store, config):
    if config.force_crawl:
        return True
    last = store.get_state("last_crawl_at")
    if not last:
        return True
    try:
        when = datetime.fromisoformat(last)
    except ValueError:
        return True
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - when).total_seconds() / 60 >= config.crawl_minutes


def crawl_jobs(store):
    # Some sources need the run's state (rate limits, back-off days).
    sources.STORE = store
    known = store.known_uids("jobs")
    known_fp = store.known_fingerprints("jobs")
    first_run = not known
    fresh = []
    source_report = {}
    for name, collector in sources.SOURCES:
        started = time.time()
        try:
            found = collector(known)
        except Exception as exc:  # noqa: BLE001 - one source must not stop the rest
            log("source %s failed: %s" % (name, exc))
            source_report[name] = {"state": "error", "found": 0, "picked": 0,
                                   "note": str(exc)[:120]}
            continue
        picked = 0
        for job in found:
            if job.fingerprint in known_fp:
                continue
            age = days_ago(job.posted_at)
            limit_days = BRAND_MAX_AGE_DAYS if name in BRAND_SOURCES else MAX_ITEM_AGE_DAYS
            if age is not None and age > limit_days:
                continue
            known_fp.add(job.fingerprint)
            row = job.to_row()
            row["kind"] = "jobs"
            fresh.append(row)
            picked += 1
        note = getattr(collector, "LAST_NOTE", "") or ""
        if not note and not picked and found:
            # The source answered fine and listed roles; none of them was new
            # or fresh enough. Say that instead of a bare "0 new".
            note = "none new of %d listed" % len(found)
        source_report[name] = {"state": "live", "found": len(found), "picked": picked,
                               "seconds": round(time.time() - started), "note": note[:120]}
        if note:
            log("source %s: %d new (%.0fs) - %s" % (name, picked, time.time() - started, note))
        else:
            log("source %s: %d new (%.0fs)" % (name, picked, time.time() - started))
    try:
        path = os.path.join(os.environ.get("LOCAL_STORE_DIR", "data"), "sources.json")
        with open(path, "w") as handle:
            json.dump({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                       "sources": source_report}, handle, indent=1)
    except OSError as exc:
        log("source report not written: %s" % exc)
    added = store.add_items(fresh) if fresh else []
    if first_run and added:
        uids = [row["uid"] for row in added]
        store.mark_broadcast(uids)
        store.mark_channel(uids)
        log("first run: primed %d existing jobs without sending" % len(added))
    return len(added)


def crawl_news(store):
    known_fp = store.known_fingerprints("news")
    try:
        found = news.collect()
    except Exception as exc:  # noqa: BLE001
        log("news collection failed: %s" % exc)
        return 0
    fresh = []
    for item in found:
        if item["fingerprint"] in known_fp:
            continue
        age = days_ago(item.get("posted_at"))
        if age is not None and age > NEWS_MAX_AGE_DAYS:
            continue
        known_fp.add(item["fingerprint"])
        item["uid"] = hashlib.sha1(
            ("news:%s" % item["external_id"]).encode()).hexdigest()[:20]
        fresh.append(item)
    added = store.add_items(fresh) if fresh else []
    log("news: %d new" % len(added))
    return len(added)


# -------------------------------------------------------------- broadcasting ---

def pacing_clear(store, chat_id):
    """False while this chat is still inside the gap the Worker set after its
    welcome posts, so a broadcast never lands closer than half an hour."""
    raw = store.get_state("welcome_pacing") or ""
    if not raw:
        return True
    try:
        table = json.loads(raw)
    except ValueError:
        return True
    iso = (table or {}).get(str(chat_id)) or ""
    if not iso:
        return True
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")) <= datetime.now(timezone.utc)
    except ValueError:
        return True


def recipients(store, config, feed):
    if config.mode == "test":
        if not config.owner:
            log("MODE=test but OWNER_CHAT_ID empty")
            return []
        return [{"chat_id": int(config.owner), "lang": None}]
    return [p for p in store.active_subscribers(feed) if pacing_clear(store, p.get("chat_id"))]


def channel_budget(store):
    """Return (today, posts left today, backlog posts left, minutes since last post)."""
    today = datetime.now(ZoneInfo("Africa/Cairo")).strftime("%Y-%m-%d")
    count = int(store.get_state("channel_count") or 0)
    backlog = int(store.get_state("channel_backlog_count") or 0)
    if store.get_state("channel_day") != today:
        count = 0
        backlog = 0
    gap = 10 ** 6
    last = store.get_state("channel_last_at") or ""
    if last:
        try:
            gap = (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds() / 60.0
        except ValueError:
            gap = 10 ** 6
    return today, max(0, CHANNEL_DAILY_CAP - count), max(0, CHANNEL_BACKLOG_PER_DAY - backlog), gap


# Who gets picked first when there are more roles than slots: a known group,
# then the freshest posting, then the one that prints pay.
KNOWN_BRANDS = (
    "marriott", "hilton", "accor", "sofitel", "fairmont", "novotel", "movenpick",
    "m\u00f6venpick", "swissotel", "sheraton", "westin", "waldorf", "st. regis",
    "st regis", "four seasons", "ihg", "intercontinental", "crowne plaza",
    "holiday inn", "radisson", "kempinski", "rotana", "rixos", "steigenberger",
    "jaz", "sunrise", "pickalbatros", "travco", "orascom", "iberotel", "hyatt",
    "ritz", "conrad", "le m\u00e9ridien", "le meridien", "emaar",
)
PAY_RE = re.compile(r"(راتب|salary|egp|جنيه|\$|usd|per month|شهري|\bpaid\b)", re.I)


def drop_recent_urls(store, rows, days=14):
    """The owner's rule: the same link never goes out twice inside two weeks.

    A role re-crawled under a slightly different title keeps the same link, so
    the link - not the title - is what decides whether it is new.
    """
    kept = []
    for row in rows:
        try:
            if store.url_posted_recently(row.get("url"), days):
                continue
        except Exception:  # a store that cannot answer never blocks a post
            pass
        kept.append(row)
    return kept


def still_open_line(store, item):
    """A role the channel already carried and shows again says it is still open."""
    try:
        seen = store.url_channel_posted(item.get("url"))
    except Exception:
        seen = False
    return "\U0001F501 \u0644\u0633\u0647 \u0645\u0641\u062a\u0648\u062d\u0629 / Still open\n" if seen else ""


def within_days(value, days):
    """True when a posting is at most `days` old. A missing date passes."""
    age = days_ago(value)
    return age is None or age <= days


def role_rank(item):
    """Known group first, then the newest posting, then one that shows pay."""
    emp = ((item.get("employer") or "") + " " + (item.get("source_label") or "")).lower()
    known = 0 if any(b in emp for b in KNOWN_BRANDS) else 1
    body = (item.get("title") or "") + " " + (item.get("summary") or "")
    pay = 0 if PAY_RE.search(body) else 1
    try:
        ts = -datetime.fromisoformat(item.get("posted_at") or "").timestamp()
    except (TypeError, ValueError):
        ts = 0
    return (known, ts, pay)


def jobs_posted_today(store):
    """How many roles the channel has carried today, from the post log."""
    try:
        recent = json.loads(store.get_state("channel_recent") or "[]")
    except ValueError:
        recent = []
    day = datetime.now(ZoneInfo("Africa/Cairo")).strftime("%Y-%m-%d")
    n = 0
    for row in recent:
        if row.get("kind") != "jobs":
            continue
        try:
            when = datetime.fromisoformat(row.get("at") or "").astimezone(ZoneInfo("Africa/Cairo"))
        except (TypeError, ValueError):
            continue
        if when.strftime("%Y-%m-%d") == day:
            n += 1
    return n


def dm_budget(store, kind=None):
    """Return (today, messages left today, minutes since the last subscriber DM)."""
    today = datetime.now(ZoneInfo("Africa/Cairo")).strftime("%Y-%m-%d")
    count = int(store.get_state("dm_count") or 0)
    if store.get_state("dm_day") != today:
        count = 0
    # One counter for every subscriber DM, two ceilings: the jobs feed stops at
    # DM_JOBS_DAILY_CAP, everything together at DM_DAILY_CAP. The counter is
    # shared, so room is what both ceilings leave.
    cap = min(DM_JOBS_DAILY_CAP if kind == "jobs" else DM_DAILY_CAP, DM_DAILY_CAP)
    gap = 10 ** 6
    last = store.get_state("dm_last_at") or ""
    if last:
        try:
            gap = (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds() / 60.0
        except ValueError:
            gap = 10 ** 6
    return today, max(0, cap - count), gap


def dm_used_today(store, today):
    """How many subscriber DM batches went out today, from the shared counter."""
    count = int(store.get_state("dm_count") or 0)
    return 0 if store.get_state("dm_day") != today else count


def channel_gap_ok(store, minutes):
    """True when the channel has been quiet for at least `minutes`.

    Every path that posts to the channel goes through this: the owner's rule is
    one gap for the whole channel, so a news item that just landed cannot land
    two minutes after a job post.
    """
    last = store.get_state("channel_last_at") or ""
    if not last:
        return True
    try:
        gap = (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds() / 60.0
    except ValueError:
        return True
    return gap >= minutes


def posting_window_open(now=None):
    """True between CHANNEL_FIRST_HOUR and CHANNEL_LAST_HOUR in Cairo."""
    hour = (now or datetime.now(ZoneInfo("Africa/Cairo"))).hour
    return CHANNEL_FIRST_HOUR <= hour < CHANNEL_LAST_HOUR


def is_dept_head(item):
    title = (item.get("title_en") or item.get("title") or "")
    return bool(DEPT_HEAD_RE.search(title))


def card_date(value):
    """28 Dec 2026, from a posted_at timestamp."""
    try:
        return datetime.strptime(str(value)[:10], "%Y-%m-%d").strftime("%-d %b %Y")
    except (TypeError, ValueError):
        return datetime.now(ZoneInfo("Africa/Cairo")).strftime("%-d %b %Y")


def render_card(item, out_dir, kind="jobs"):
    """Render the brand card for one item and return the PNG path.

    Every type shares the layout; only the band colour and the three labels
    change, so a card is recognisable by type at a glance.
    """
    from .arabic import city_ar
    out = os.path.join(out_dir, "card.png")
    city = (item.get("city") or "").strip()
    command = [sys.executable, os.path.join(BRAND_DIR, "make_card.py"),
               "--posted", card_date(item.get("posted_at")),
               "--band", TYPE_BANDS.get(kind, TYPE_BANDS["jobs"]),
               "--city", city or "Egypt",
               "--city-ar", city_ar(city) or "مصر",
               "--out", out]
    if kind == "news":
        command += ["--role", (item.get("title_en") or item.get("title") or "Hospitality news").strip(),
                    "--hotel", (item.get("source_label") or "Egypt Hospitality").strip(),
                    "--eyebrow", "Hospitality news · Egypt",
                    "--city-line", "EGYPT · DAILY",
                    "--employment-type", "News",
                    "--cta", "Read the story",
                    "--ar-eyebrow", "أخبار الضيافة",
                    "--ar-line", "أخبار اليوم في الضيافة"]
    elif kind == "list":
        command += ["--role", (item.get("title_en") or "Open roles").strip(),
                    "--hotel", (item.get("employer") or "Egypt Hospitality · Careers").strip(),
                    "--eyebrow", "Open roles · Egypt",
                    "--city-line", "EGYPT · TODAY",
                    "--employment-type", "All roles",
                    "--cta", "Pick a role below",
                    "--ar-eyebrow", "الوظايف المفتوحة",
                    "--ar-line", "وظايف متاحة دلوقتي"]
    elif kind == "tips":
        command += ["--role", (item.get("title_en") or item.get("title") or "Career tip").strip(),
                    "--hotel", "Egypt Hospitality · Careers",
                    "--eyebrow", "Career tip · Egypt",
                    "--city-line", "FOR CANDIDATES",
                    "--employment-type", "Career tip",
                    "--cta", "Read the tip",
                    "--ar-eyebrow", "نصيحة للمتقدمين",
                    "--ar-line", "نصيحة للمقابلة"]
    else:
        command += ["--role", render.tidy_title(item.get("title_en") or item.get("title") or "Hospitality role"),
                    "--hotel", (item.get("employer") or item.get("source_label") or "Egypt Hospitality").strip(),
                    "--eyebrow", "Now hiring · %s" % (city or "Egypt"),
                    "--city-line", "%s · EGYPT" % (city.upper() or "EGYPT"),
                    "--employment-type", (item.get("employment_type") or "Full-time").strip(),
                    "--cta", (item.get("cta") or "Apply on the hotel careers page"),
                    "--ar-eyebrow", "وظيفة جديدة في الضيافة",
                    "--ar-line", "مطلوب للعمل في %s" % (city_ar(city) or "مصر")]
    subprocess.run(command, check=True, timeout=CARD_TIMEOUT_SECONDS,
                   capture_output=True)
    return out


def remember_card(store, uid, sent):
    """Keep the Telegram file id so subscriber DMs reuse the upload."""
    try:
        photos = (sent or {}).get("photo") or []
        file_id = photos[-1].get("file_id") if photos else None
    except (AttributeError, IndexError, TypeError):
        file_id = None
    if not file_id:
        return
    try:
        files = json.loads(store.get_state("card_files") or "{}")
    except ValueError:
        files = {}
    files[uid] = file_id
    if len(files) > 300:
        files = dict(list(files.items())[-300:])
    store.set_state("card_files", json.dumps(files))


def card_file_id(store, uid):
    try:
        return (json.loads(store.get_state("card_files") or "{}")).get(uid)
    except ValueError:
        return None


def post_fresh_news(bot, store, config):
    """Publish a just-landed news item immediately, channel first then DMs.

    Its own budget, so it never queues behind jobs: at most NEWS_NOW_CAP a day,
    at least NEWS_NOW_MIN_GAP minutes apart, inside the same quiet window. An
    item already marked as posted is never sent again, which is what keeps the
    channel free of duplicates.
    """
    if "news" not in config.feeds or not config.channel:
        return 0
    if not posting_window_open():
        return 0
    if store.get_state("channel_paused"):
        return 0
    now = datetime.now(ZoneInfo("Africa/Cairo"))
    today = now.strftime("%Y-%m-%d")
    cutoff0 = store.get_state("channel_since") or ""
    pend0 = [i for i in store.pending_channel("news", limit=100)
             if cutoff0 and (i.get("first_seen") or "") >= cutoff0]
    pend0.sort(key=lambda i: i.get("posted_at") or "", reverse=True)
    if not pend0:
        return 0
    kind = "market" if MARKET_RE.search(
        (pend0[0].get("title") or "") + " " + (pend0[0].get("summary") or "")) else "news"
    cap = MARKET_NOW_CAP if kind == "market" else NEWS_NOW_CAP
    count = int(store.get_state(kind + "_now_count") or 0)
    if store.get_state(kind + "_now_day") != today:
        store.set_state(kind + "_now_day", today)
        store.set_state(kind + "_now_count", "0")
        count = 0
    if count >= cap:
        return 0
    last = store.get_state("news_now_at") or ""
    if last:
        try:
            minutes = (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds() / 60.0
        except ValueError:
            minutes = 10 ** 6
        if minutes < NEWS_NOW_MIN_GAP:
            return 0
    if not channel_gap_ok(store, NEWS_NOW_MIN_GAP):
        return 0
    cutoff = store.get_state("channel_since") or ""
    pending = store.pending_channel("news", limit=100)
    fresh = [i for i in pending if cutoff and (i.get("first_seen") or "") >= cutoff]
    fresh = drop_recent_urls(store, fresh)
    fresh.sort(key=lambda i: i.get("posted_at") or "", reverse=True)
    if not fresh:
        return 0
    item = fresh[0]
    text = render.render_news(item, "both", contact=store.get_state("contact_block") != "off")
    if kind == "market":
        text = text + "\n\n#EgyptHospitality #HotelMarket"
    if config.dry_run or bot is None:
        log("DRY-RUN news now: %s" % (item.get("title") or "")[:60])
        return 0
    contact = store.get_state("contact_block") != "off"
    markup = render.contact_keyboard(bot_button=True) if contact else None
    text = with_bot_line(text)
    card_kind = "market" if kind == "market" else "news"
    caption = None
    if store.get_state("cards") == "on":
        try:
            caption = with_bot_line(render.card_caption(item, card_kind, "both", contact=contact))
        except Exception as exc:
            log("news now: caption failed, full text instead: %s" % exc)
            caption = None
        if caption and len(caption) > CARD_CAPTION_LIMIT:
            caption = None
    sent = None
    if caption:
        try:
            with tempfile.TemporaryDirectory() as tmp:
                image = render_card(item, tmp, card_kind)
                sent = bot.send_photo(config.channel, image, caption=caption, reply_markup=markup)
            remember_card(store, item["uid"], sent)
        except Exception as exc:
            log("news now: card failed, text instead: %s" % exc)
            sent = None
    if sent is None:
        sent = bot.send(config.channel, text, reply_markup=markup)
    mid = (sent or {}).get("message_id")
    store.mark_channel([item["uid"]])
    store.set_state(kind + "_now_count", str(count + 1))
    store.set_state("news_now_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    store.set_state("last_channel_msg", str(mid or ""))
    store.set_state("channel_last_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    try:
        recent = json.loads(store.get_state("channel_recent") or "[]")
    except ValueError:
        recent = []
    recent.append({"msg": int(mid or 0), "uid": item["uid"], "kind": "news",
                   "title": (item.get("title") or "")[:120],
                   "employer": item.get("source_label") or "",
                   "city": item.get("city") or "",
                   "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    store.set_state("channel_recent", json.dumps(recent[-60:], ensure_ascii=False))
    log("%s now: posted %s (message %s)" % (kind, (item.get("title") or "")[:50], mid))
    # The rule is not a budget: whatever lands on the channel lands in the DMs
    # of everyone who asked for that kind, at the same moment.
    dm_post(bot, store, config, kind, item, item["uid"], render.render_news, contact)
    return 1


def tip_reserved_slot(store):
    """1 while today's tip is still to come, else 0."""
    if store.get_state("tips") != "on":
        return 0
    now = datetime.now(ZoneInfo("Africa/Cairo"))
    if store.get_state("tip_day") == now.strftime("%Y-%m-%d"):
        return 0
    return 1 if now.hour < TIP_HOUR else 0


BOT_LINE_LONG = ("\n\n\U0001F4E5 \u0627\u0644\u0648\u0638\u0627\u064a\u0641 \u062a\u0648\u0635\u0644\u0643 \u0641\u064a \u0627\u0644\u062e\u0627\u0635 \u2014 \u0627\u0634\u062a\u0631\u0643 \u0641\u064a \u0627\u0644\u0628\u0648\u062a\n"
                "Jobs straight to your DMs \u2014 join the bot\n"
                "https://t.me/egypthospitality_bot?start=ch")
BOT_LINE_SHORT = ("\n\n\U0001F4E5 \u0627\u0644\u0648\u0638\u0627\u064a\u0641 \u0641\u064a \u0627\u0644\u062e\u0627\u0635: "
                  "https://t.me/egypthospitality_bot?start=ch")


def with_bot_line(text):
    """Every channel post tells the reader how to get the same jobs in a DM.

    The long form is two lines and a link; when a post is close to the caption
    limit the short form is used instead, so the post keeps its card rather than
    turning into a bare text message.
    """
    for line in (BOT_LINE_LONG, BOT_LINE_SHORT):
        if len(text) + len(line) <= CARD_CAPTION_LIMIT:
            return text + line
    return text


def dm_post(bot, store, config, kind, item, uid, renderer, contact):
    """Send one channel post to every subscriber who wants that kind.

    The owner's rule: anything that lands on the channel lands in the bot too,
    same card, same text, same buttons - and each person's own switches decide
    whether it reaches them. Marked as broadcast here so the paced feed does not
    send the same item a second time.
    """
    if bot is None or config.dry_run or not uid:
        return 0
    people = recipients(store, config, kind)
    if not people:
        log("dm %s: nobody has it switched on" % kind)
        return 0
    markup = render.contact_keyboard() if contact else None
    cards_on = store.get_state("cards") == "on" and kind in CARD_KINDS
    file_id = card_file_id(store, uid) if cards_on else None
    sent = 0
    for person in people:
        lang = person.get("lang") or "both"
        key = item.get("url") or ("uid:" + str(uid))
        if not claim_delivery(config, person.get("chat_id"), key):
            log("dm %s: %s already had this link" % (kind, person.get("chat_id")))
            continue
        try:
            text = renderer(item, lang, contact=contact)
            if kind == "jobs":
                text = still_open_line(store, item) + text
        except Exception as exc:  # a bad item never blocks the rest
            log("dm %s: render failed for %s: %s" % (kind, person.get("chat_id"), exc))
            continue
        caption = None
        if cards_on:
            try:
                caption = render.card_caption(item, kind, lang, contact=contact)
                if kind == "jobs":
                    caption = still_open_line(store, item) + caption
                caption = with_bot_line(caption)
            except Exception as exc:
                log("dm %s: caption failed for %s: %s" % (kind, person.get("chat_id"), exc))
                caption = None
            if caption and len(caption) > CARD_CAPTION_LIMIT:
                caption = None
        fits = caption is not None
        try:
            if fits and file_id:
                bot.send_photo_id(person["chat_id"], file_id, caption=caption, reply_markup=markup)
            elif fits:
                with tempfile.TemporaryDirectory() as tmp:
                    image = render_card(item, tmp, kind)
                    uploaded = bot.send_photo(person["chat_id"], image, caption=caption,
                                              reply_markup=markup)
                remember_card(store, uid, uploaded)
                file_id = card_file_id(store, uid)
            else:
                bot.send(person["chat_id"], text, reply_markup=markup)
            sent += 1
        except TelegramError as exc:
            log("dm %s to %s failed: %s" % (kind, person.get("chat_id"), exc))
    store.mark_broadcast([uid])
    log("dm %s: %d of %d subscribers got %s" % (kind, sent, len(people), uid))
    return sent


def planned_jobs_slot(store, now=None):
    """The first planned jobs slot still to run today, or None.

    Roles are paced by the plan: three a day, at the hours the owner set. When
    the free loop spends the whole allowance in the morning, every slot after
    that has nothing left to post (30 Dec: three roles by 11:45 and the 13:30
    slot skipped), so the free loop leaves roles to the plan.
    """
    now = now or datetime.now(ZoneInfo("Africa/Cairo"))
    today = now.strftime("%Y-%m-%d")
    try:
        plan = json.loads(store.get_state("plan") or "[]")
    except ValueError:
        return None
    for entry in sorted(plan, key=lambda e: str(e.get("at") or "")):
        if entry.get("done") or entry.get("kind") != "jobs":
            continue
        at = str(entry.get("at") or "")
        if not at.startswith(today):
            continue
        return at[11:16]
    return None


def slot_due_soon(store, minutes=10, now=None):
    """The next planned slot inside `minutes`, as (kind, at), or None.

    The free loop used to fire a news item seconds before a slot was due and
    then hold the slot for the whole thirty-minute gap (2 Jan: news at 13:31:22,
    the 13:30 jobs slot pushed to 14:01). Anything due that soon belongs to the
    plan, so the loop waits for it.
    """
    now = now or datetime.now(ZoneInfo("Africa/Cairo"))
    today = now.strftime("%Y-%m-%d")
    best = None
    for entry in plan_entries(store):
        if entry.get("done"):
            continue
        at = str(entry.get("at") or "")
        if not at.startswith(today):
            continue
        try:
            due = datetime.fromisoformat(at)
        except ValueError:
            continue
        if due.tzinfo is None:
            due = due.replace(tzinfo=ZoneInfo("Africa/Cairo"))
        wait = (due - now).total_seconds() / 60.0
        if -1 <= wait <= minutes and (best is None or wait < best[2]):
            best = (entry.get("kind"), at[11:16], wait)
    return (best[0], best[1]) if best else None


def post_channel(bot, store, config, kind, limit, renderer):
    """Publish one item to the channel, paced and capped for the day."""
    if not config.channel:
        return 0
    if store.get_state("channel_paused"):
        log("channel paused by admin since %s" % store.get_state("channel_paused"))
        return 0
    if not posting_window_open():
        log("channel: outside posting hours (%02d:00-%02d:00 Cairo)" % (
            CHANNEL_FIRST_HOUR, CHANNEL_LAST_HOUR))
        return 0
    if kind == "jobs":
        slot = planned_jobs_slot(store)
        if slot:
            log("channel: roles wait for the %s slot" % slot)
            return 0
    soon = slot_due_soon(store)
    if soon:
        log("channel: holding %s, the %s slot is due at %s" % (kind, soon[0], soon[1]))
        return 0
    if kind == "jobs" and jobs_posted_today(store) >= JOBS_CHANNEL_DAILY_CAP:
        log("channel: %d roles today is the ceiling (%d), the rest stays in the pool" % (
            JOBS_CHANNEL_DAILY_CAP, jobs_posted_today(store)))
        return 0
    today, room, backlog_room, gap = channel_budget(store)
    reserve = tip_reserved_slot(store)
    if room - reserve <= 0:
        log("channel: daily cap of %d reached%s" % (
            CHANNEL_DAILY_CAP, " (one slot held for the evening tip)" if reserve else ""))
        return 0
    pending = store.pending_channel(kind, limit=500)
    # Freeze line: everything found before channel_since stays pending in the
    # store but is not published, so an old backlog never floods the channel.
    cutoff = store.get_state("channel_since") or ""
    fresh = [i for i in pending if cutoff and (i.get("first_seen") or "") >= cutoff]
    backlog = [i for i in pending if not (cutoff and (i.get("first_seen") or "") >= cutoff)]
    fresh = drop_recent_urls(store, fresh)
    backlog = drop_recent_urls(store, backlog)
    fresh.sort(key=lambda i: i.get("posted_at") or "", reverse=True)
    backlog.sort(key=lambda i: i.get("posted_at") or "", reverse=True)
    if fresh and gap >= CHANNEL_NEW_GAP_MINUTES:
        chosen, is_backlog = fresh[:1], False
    elif backlog and backlog_room > 0 and gap >= CHANNEL_BACKLOG_GAP_MINUTES:
        chosen, is_backlog = backlog[:1], True
    else:
        return 0
    if config.dry_run or bot is None:
        log("DRY-RUN channel %s: would post %s" % (kind, chosen[0].get("title")))
        return 0
    contact = store.get_state("contact_block") != "off"
    markup = render.contact_keyboard(bot_button=True) if contact else None
    posted = []
    for item in chosen:
        text = renderer(item, "both", contact=contact)
        if kind == "jobs":
            text = still_open_line(store, item) + text
        text = with_bot_line(text)
        # Owner's rule, 29 December: every post on the channel carries the card,
        # not only the first one of the day. The card holds the title, employer
        # and date, so the caption is the short version.
        caption = None
        if kind in CARD_KINDS and store.get_state("cards") == "on":
            try:
                caption = render.card_caption(item, kind, "both", contact=contact)
                if kind == "jobs":
                    caption = still_open_line(store, item) + caption
                caption = with_bot_line(caption)
            except Exception as exc:  # a caption never blocks the post
                log("card caption failed, full text instead: %s" % exc)
                caption = None
            if caption and len(caption) > CARD_CAPTION_LIMIT:
                caption = None
        try:
            if caption:
                try:
                    with tempfile.TemporaryDirectory() as tmp:
                        image = render_card(item, tmp, kind)
                        sent = bot.send_photo(config.channel, image,
                                              caption=caption, reply_markup=markup)
                    remember_card(store, item["uid"], sent)
                    log("channel %s card sent (%s)" % (kind, (item.get("title") or "")[:40]))
                except Exception as exc:  # a card is never worth losing the post
                    log("card failed, sending text: %s" % exc)
                    sent = bot.send(config.channel, text, reply_markup=markup)
            else:
                sent = bot.send(config.channel, text, reply_markup=markup)
            posted.append(item["uid"])
            mid = (sent or {}).get("message_id")
            # The same post goes to the subscribers who asked for this kind.
            dm_post(bot, store, config, kind, item, item["uid"], renderer, contact)
            if mid:
                # Keep the id so a post can be linked and measured later.
                store.set_state("last_channel_msg", str(mid))
                store.set_state("last_channel_uid", item["uid"])
                try:
                    recent = json.loads(store.get_state("channel_recent") or "[]")
                except ValueError:
                    recent = []
                recent.append({"msg": int(mid), "uid": item["uid"], "kind": kind,
                               "title": (item.get("title") or "")[:120],
                               "employer": (item.get("employer") or item.get("source_label") or "")[:80],
                               "city": item.get("city") or "",
                               "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
                store.set_state("channel_recent", json.dumps(recent[-60:], ensure_ascii=False))
                log("channel message id %s (uid %s)" % (mid, item["uid"]))
        except TelegramError as exc:
            log("channel %s post failed: %s" % (kind, exc))
            break
    if not posted:
        return 0
    store.mark_channel(posted)
    store.set_state("channel_day", today)
    store.set_state("channel_count", CHANNEL_DAILY_CAP - room + len(posted))
    store.set_state("channel_backlog_count", CHANNEL_BACKLOG_PER_DAY - backlog_room + (len(posted) if is_backlog else 0))
    store.set_state("channel_last_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    log("channel: %d %s item posted (%s, %d/%d today)" % (
        len(posted), kind, "backlog" if is_backlog else "new",
        CHANNEL_DAILY_CAP - room + len(posted), CHANNEL_DAILY_CAP))
    return len(posted)


def broadcast_feed(bot, store, config, kind, limit, renderer):
    # Subscriber DMs are paced like the channel: one item per run, spaced, and
    # capped for the day, so nobody gets six messages in a row.
    if not posting_window_open():
        log("%s: outside sending hours (%02d:00-%02d:00 Cairo)" % (
            kind, CHANNEL_FIRST_HOUR, CHANNEL_LAST_HOUR))
        return 0
    today, room, gap = dm_budget(store, kind)
    if room <= 0:
        log("%s: dm daily cap reached (%s)" % (kind, DM_JOBS_DAILY_CAP if kind == "jobs" else DM_DAILY_CAP))
        return 0
    if gap < DM_GAP_MINUTES:
        return 0
    pending = store.pending(kind, limit=500)
    pending = drop_recent_urls(store, pending)
    pending.sort(key=role_rank)
    pending = pending[:min(limit, 1)]
    if not pending:
        log("%s: nothing new" % kind)
        return 0
    people = recipients(store, config, kind)
    if not people:
        log("%s: %d waiting, nobody subscribed yet" % (kind, len(pending)))
        return 0

    by_lang = {}
    for person in people:
        by_lang.setdefault(person.get("lang") or "both", []).append(person["chat_id"])

    uids = [item["uid"] for item in pending]
    if config.dry_run or bot is None:
        for item in pending:
            log("DRY-RUN %s message:\n%s\n" % (kind, renderer(item, "both")))
        store.mark_broadcast(uids)
        return len(pending)

    delivered = 0
    contact = store.get_state("contact_block") != "off"
    markup = render.contact_keyboard() if contact else None
    # DMs send the card too. If the channel already uploaded it, the file id is
    # reused; if not (the channel cap was full, say), the first DM uploads it and
    # every other subscriber reuses that upload.
    photos = []
    cards_on = store.get_state("cards") == "on" and kind in CARD_KINDS
    if cards_on:
        photos = [card_file_id(store, item["uid"]) for item in pending]
    for lang, chat_ids in by_lang.items():
        texts = [renderer(item, lang, contact=contact) for item in pending]
        for chat_id in chat_ids:
            try:
                for index, (text, file_id) in enumerate(zip(texts, photos or [None] * len(texts))):
                    if not claim_delivery(config, chat_id,
                                          pending[index].get("url")
                                          or ("uid:" + str(pending[index].get("uid")))):
                        log("%s: %s already had this link" % (kind, chat_id))
                        continue
                    fits = cards_on and len(text) <= CARD_CAPTION_LIMIT
                    if fits and not file_id:
                        # No channel upload to borrow: make one now, then reuse it.
                        try:
                            with tempfile.TemporaryDirectory() as tmp:
                                image = render_card(pending[index], tmp, kind)
                                uploaded = bot.send_photo(chat_id, image, caption=text,
                                                          reply_markup=markup)
                            remember_card(store, pending[index]["uid"], uploaded)
                            photos[index] = card_file_id(store, pending[index]["uid"])
                            log("%s: card uploaded for dm (%s)" % (
                                kind, (pending[index].get("title") or "")[:40]))
                            sent_dm = uploaded
                            fits = False  # already sent, do not send again below
                        except Exception as exc:
                            log("card dm render failed, text instead: %s" % exc)
                            sent_dm = None
                    elif fits:
                        try:
                            sent_dm = bot.send_photo_id(chat_id, file_id, caption=text,
                                                        reply_markup=markup)
                        except TelegramError as exc:
                            log("card dm failed, text instead: %s" % exc)
                            sent_dm = bot.send(chat_id, text, reply_markup=markup)
                        fits = False
                    if not fits and sent_dm is None:
                        sent_dm = bot.send(chat_id, text, reply_markup=markup)
                    if (sent_dm or {}).get("message_id"):
                        store.set_state("last_dm_chat", str(chat_id))
                        store.set_state("last_dm_msg", str(sent_dm["message_id"]))
                        store.set_state("last_dm_kind", kind)
                    time.sleep(0.1)
                delivered += 1
            except TelegramError as exc:
                if exc.code in (400, 403):
                    log("%s: deactivating %s (%s)" % (kind, chat_id, exc))
                    store.deactivate(chat_id)
                else:
                    log("%s: send to %s failed: %s" % (kind, chat_id, exc))
    store.mark_broadcast(uids)
    # Count what actually went out. The old line rebuilt the day's count from
    # the room left under the *total* ceiling even when the jobs ceiling was the
    # one that answered, so two job DMs pushed the counter to 12 of 13 and the
    # feed then sat at "cap reached" for the rest of the day (2 Jan: 08:36).
    used = dm_used_today(store, today)
    store.set_state("dm_day", today)
    store.set_state("dm_count", used + len(pending))
    store.set_state("dm_last_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    log("%s: %d items to %d subscribers" % (kind, len(pending), delivered))
    return len(pending)


def post_tip(bot, store, config):
    """One candidate-facing post a day, out of the same daily budget as jobs.

    Off unless the admin switch is on: a jobs channel earns its audience, so a
    new kind of post goes out only once someone has looked at it.
    """
    if not config.channel or store.get_state("tips") != "on":
        return 0
    if store.get_state("channel_paused"):
        return 0
    today, room, _backlog_room, gap = channel_budget(store)
    if room <= 0 or store.get_state("tip_day") == today:
        return 0
    if gap < CHANNEL_NEW_GAP_MINUTES:
        return 0
    now = datetime.now(ZoneInfo("Africa/Cairo"))
    if now.hour < TIP_HOUR or not posting_window_open(now):
        return 0
    # Never take a job's slot: only post a tip when real roles are waiting.
    cutoff = store.get_state("channel_since") or ""
    waiting = [i for i in store.pending_channel("jobs", limit=200)
               if cutoff and (i.get("first_seen") or "") >= cutoff]
    if len(waiting) < TIP_MIN_JOBS_WAITING:
        log("tip: %d jobs waiting, under the %d needed" % (len(waiting), TIP_MIN_JOBS_WAITING))
        return 0
    path = os.path.join(getattr(store, "path", "data"), "content_bank.json")
    try:
        with open(path, encoding="utf-8") as handle:
            bank = json.load(handle)
    except (OSError, ValueError) as exc:
        log("tip: content bank unreadable: %s" % exc)
        return 0
    if not bank:
        return 0
    index = int(store.get_state("tip_index") or 0) % len(bank)
    item = bank[index]
    if config.dry_run or bot is None:
        log("DRY-RUN tip: %s" % item.get("title_en"))
        return 0
    contact = store.get_state("contact_block") != "off"
    markup = render.contact_keyboard(bot_button=True) if contact else None
    tip_text = with_bot_line(render.render_tip(item, "both", contact=contact))
    tip_caption = None
    if store.get_state("cards") == "on":
        try:
            tip_caption = with_bot_line(render.card_caption(item, "tips", "both", contact=contact))
        except Exception as exc:
            log("tip: caption failed, full text instead: %s" % exc)
            tip_caption = None
        if tip_caption and len(tip_caption) > CARD_CAPTION_LIMIT:
            tip_caption = None
    try:
        sent = None
        if tip_caption:
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    image = render_card(item, tmp, "tips")
                    sent = bot.send_photo(config.channel, image, caption=tip_caption,
                                          reply_markup=markup)
                log("tip card sent (%s)" % (item.get("id") or ""))
            except Exception as exc:  # a card is never worth losing the tip
                log("tip card failed, sending text: %s" % exc)
                sent = None
        if sent is None:
            sent = bot.send(config.channel, tip_text, reply_markup=markup)
    except TelegramError as exc:
        log("tip post failed: %s" % exc)
        return 0
    store.set_state("tip_index", str(index + 1))
    try:
        dm_post(bot, store, config, "tips", item, "tip:%s" % (item.get("id") or index),
                render.render_tip, contact)
    except Exception as exc:
        log("tip dm: %s" % exc)
    store.set_state("tip_day", today)
    store.set_state("channel_day", today)
    store.set_state("channel_count", CHANNEL_DAILY_CAP - room + 1)
    store.set_state("channel_last_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    mid = (sent or {}).get("message_id")
    if mid:
        store.set_state("last_channel_msg", str(mid))
        log("tip message id %s" % mid)
    log("tip: posted %s (%d/%d today)" % (item.get("id"), CHANNEL_DAILY_CAP - room + 1, CHANNEL_DAILY_CAP))
    return 1


def plan_entries(store):
    try:
        plan = json.loads(store.get_state("plan") or "[]")
    except ValueError:
        plan = []
    return plan if isinstance(plan, list) else []


def save_plan(store, plan):
    store.set_state("plan", json.dumps(plan, ensure_ascii=False))


# The owner's rule: news goes out the moment it lands, so the afternoon slot
# carries a role instead of waiting for a story that has already been sent.
PLAN_SLOTS = [("13:30", "jobs"), ("15:30", "jobs"), ("18:00", "tips"), ("20:00", "jobs")]
# One poll a week, on Friday, in the evening slot. If four weeks bring no
# answers, it gets dropped.
POLL_DAY = 4
POLL = {
    "question": "عايز إيه أكتر في القناة؟",
    "options": ["وظايف أكتر", "نصايح CV والمقابلات", "أخبار السوق", "فعاليات وتدريب"],
}
POLL_NOTE = "💬 قولنا في الاستطلاع تحت: عايز إيه أكتر في القناة؟ رأيك هو اللي هيحدد اللي جاي."


def ensure_plan(store):
    """Make sure today's four slots exist before anything looks for them.

    News at 13:30, jobs at 15:30, a tip at 18:00 and jobs again at 20:00. The
    slots were written by hand until now, so a morning that started without
    them meant a silent channel and nothing to report. Older slots are dropped
    after three days so the list stays short.
    """
    now = datetime.now(ZoneInfo("Africa/Cairo"))
    today = now.strftime("%Y-%m-%d")
    keep_from = (now - timedelta(days=3)).strftime("%Y-%m-%d")
    plan = [e for e in plan_entries(store) if str(e.get("at") or "")[:10] >= keep_from]
    have = {str(e.get("at") or "")[:16] for e in plan}
    added = 0
    for hhmm, kind in PLAN_SLOTS:
        at = "%sT%s:00+02:00" % (today, hhmm)
        if at[:16] in have:
            continue
        entry = {"at": at, "kind": kind, "done": False}
        if hhmm == "20:00" and now.weekday() == POLL_DAY:
            entry["poll"] = dict(POLL)
            entry["note"] = POLL_NOTE
        plan.append(entry)
        added += 1
    if added:
        plan.sort(key=lambda e: str(e.get("at") or ""))
        save_plan(store, plan)
        log("plan: added %d slot(s) for %s" % (added, today))
    return added


def run_plan(bot, store, config):
    """Post anything the owner scheduled for a particular hour.

    Planned posts are explicit, so they ignore the daily cap; the normal pacer
    keeps its own budget untouched and cannot double-post on top of them.
    """
    plan = plan_entries(store)
    if not plan:
        return 0
    if not posting_window_open():
        return 0
    now = datetime.now(ZoneInfo("Africa/Cairo"))
    posted = 0
    used = set()
    today = now.strftime("%Y-%m-%d")
    for entry in plan:
        if entry.get("done"):
            continue
        # A slot belongs to its own day. Left open, yesterday's hour fires today
        # at whatever moment content appears (30 Dec: yesterday's 15:30 market
        # posted at midday), so anything older than today is dropped.
        if str(entry.get("at") or "")[:10] != today:
            log("plan: dropping stale slot %s" % entry.get("at"))
            entry["done"] = True
            continue
        try:
            due = datetime.fromisoformat(entry["at"])
        except (KeyError, ValueError):
            entry["done"] = True
            continue
        if due.tzinfo is None:
            due = due.replace(tzinfo=ZoneInfo("Africa/Cairo"))
        if now < due:
            continue
        # The gap is the owner's rule for the channel, but the owner can ask for
        # a particular post now (1 Jan: the Emaar hiring post); that slot says so
        # with no_gap and goes out at once.
        if not entry.get("no_gap") and not channel_gap_ok(store, CHANNEL_NEW_GAP_MINUTES):
            log("plan: %s %s waiting for the channel gap" % (entry.get("at"), entry.get("kind")))
            continue
        kind = entry.get("kind")
        if config.dry_run or bot is None:
            log("DRY-RUN plan %s %s" % (entry.get("at"), kind))
            entry["done"] = True
            continue
        contact = store.get_state("contact_block") != "off"
        markup = render.contact_keyboard(bot_button=True) if contact else None
        if kind == "tips" and store.get_state("tip_day") == today:
            # The pacer's own tip post runs on the same daily rule; on 31 Dec it
            # sent the 18:00 tip at 18:01 and the slot then tried to send a second
            # one 30 minutes later. One tip a day, whichever path gets there first.
            log("plan: %s tips slot skipped, today's tip already went out" % entry.get("at"))
            entry["done"] = True
            continue
        if kind == "tips":
            path = os.path.join(getattr(store, "path", "data"), "content_bank.json")
            try:
                bank = json.load(open(path, encoding="utf-8"))
            except (OSError, ValueError):
                bank = []
            if not bank:
                log("plan: no content bank - slot kept open")
                continue
            index = int(store.get_state("tip_index") or 0) % len(bank)
            item = bank[index]
            text = render.render_tip(item, "both", contact=contact)
            renderer, out_kind = render.render_tip, "tips"
            uid = "tip:%s" % (item.get("id") or index)
        else:
            renderer = render.render_job if kind == "jobs" else render.render_news
            if kind == "jobs" and jobs_posted_today(store) >= JOBS_CHANNEL_DAILY_CAP:
                # The day's allowance is spent, so this slot is over: closing it
                # keeps the state honest (1 Jan: the 20:00 slot sat open all
                # evening and every run said "roles wait for the 20:00 slot").
                log("plan: %s jobs slot skipped, %d roles already on the channel today" % (
                    entry.get("at"), JOBS_CHANNEL_DAILY_CAP))
                entry["done"] = True
                continue
            if kind == "market":
                pending = [i for i in store.pending_channel("news", limit=500)
                           if MARKET_RE.search((i.get("title") or "") + " " + (i.get("summary") or ""))
                           and i.get("uid") not in used]
            else:
                pending = store.pending_channel(kind, limit=500)
                pending = [i for i in pending if (i.get("employer") if kind == "jobs" else i.get("source_label"))
                           and i.get("uid") not in used]
            pending.sort(key=role_rank)
            if not pending and kind == "market":
                pending = [i for i in store.pending_channel("news", limit=500)
                           if i.get("uid") not in used]
                pending = drop_recent_urls(store, pending)
                pending.sort(key=role_rank)
                if pending:
                    log("plan: no market story for %s, sending news instead" % entry.get("at"))
            if kind == "jobs":
                # Never a role older than the brand limit, even if it is the only
                # one left: an old posting on the channel reads as a stale feed.
                kept = [i for i in pending if within_days(i.get("posted_at"), JOBS_SLOT_MAX_AGE_DAYS)]
                if pending and not kept:
                    log("plan: %s every role left is older than %d days"
                        % (entry.get("at"), JOBS_SLOT_MAX_AGE_DAYS))
                pending = kept
            if not pending and kind == "jobs":
                # Owner's rule, 1 January: a role that already went out is never
                # repeated, so an empty slot either takes the best role that
                # never went out (the pool above) or stays open and says so.
                log("plan: %s nothing that never went out is fresh enough - slot kept open"
                    % entry.get("at"))
                continue
            if not pending:
                log("plan: nothing pending for %s at %s - slot kept open" % (kind, entry.get("at")))
                continue
            item = pending[0]
            text = renderer(item, "both", contact=contact)
            if kind == "jobs":
                text = still_open_line(store, item) + text
            out_kind = kind
            uid = item.get("uid")
            used.add(uid)
        text = with_bot_line(text)
        note = (entry.get("note") or "").strip()
        if note:
            text = "%s\n\n%s" % (text, note)
        try:
            sent = None
            if store.get_state("cards") == "on" and len(text) <= CARD_CAPTION_LIMIT:
                try:
                    with tempfile.TemporaryDirectory() as tmp:
                        image = render_card(item, tmp, out_kind)
                        sent = bot.send_photo(config.channel, image, caption=text,
                                              reply_markup=markup)
                    if uid:
                        remember_card(store, uid, sent)
                    log("plan: %s card sent (%s)" % (out_kind, (text or "")[:40]))
                except Exception as exc:
                    log("plan card failed, text instead: %s" % exc)
                    sent = None
            if sent is None:
                sent = bot.send(config.channel, text, reply_markup=markup)
        except TelegramError as exc:
            log("plan: %s post failed: %s" % (kind, exc))
            break
        mid = (sent or {}).get("message_id")
        if kind == "tips":
            store.set_state("tip_index", str(int(store.get_state("tip_index") or 0) + 1))
            store.set_state("tip_day", now.strftime("%Y-%m-%d"))
        elif uid:
            store.mark_channel([uid])
        store.set_state("last_channel_msg", str(mid or ""))
        store.set_state("channel_last_at",
                        datetime.now(timezone.utc).isoformat(timespec="seconds"))
        poll = entry.get("poll")
        if poll and mid:
            try:
                sent_poll = bot.send_poll(config.channel, poll.get("question") or "",
                                          poll.get("options") or [])
                log("plan: poll message id %s" % ((sent_poll or {}).get("message_id")))
            except TelegramError as exc:
                log("plan: poll failed: %s" % exc)
        entry["done"] = True
        entry["message_id"] = mid
        posted += 1
        # The post log is what the daily role allowance counts, so a planned post
        # has to land in it too, or the free loop reads zero and posts three more.
        try:
            recent = json.loads(store.get_state("channel_recent") or "[]")
        except ValueError:
            recent = []
        recent.append({"msg": int(mid or 0), "uid": uid or "", "kind": out_kind,
                       "title": (item.get("title") or "")[:120],
                       "employer": item.get("employer") or item.get("source_label") or "",
                       "city": item.get("city") or "",
                       "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        store.set_state("channel_recent", json.dumps(recent[-60:], ensure_ascii=False))
        log("plan: posted %s for %s (message %s)" % (kind, entry.get("at"), mid))
        # The rule: whatever the channel got, the subscribers get in their DMs.
        try:
            dm_post(bot, store, config, out_kind, item, uid, renderer, contact)
        except Exception as exc:  # a DM failure never unposts the channel
            log("plan dm: %s" % exc)
    save_plan(store, plan)
    return posted


def broadcast(bot, store, config):
    total = 0
    # The tip goes first: it owns the slot it reserved, and after it posts the
    # reservation lifts so the rest of the day's budget is free again.
    try:
        total += post_tip(bot, store, config)
    except Exception as exc:  # a tip is never worth failing a run for
        log("tip: skipped (%s)" % exc)
    if "jobs" in config.feeds:
        post_channel(bot, store, config, "jobs", MAX_JOBS_PER_RUN, render.render_job)
        total += broadcast_feed(bot, store, config, "jobs", MAX_JOBS_PER_RUN,
                                render.render_job)
    if "news" in config.feeds:
        post_channel(bot, store, config, "news", MAX_NEWS_PER_RUN, render.render_news)
        total += broadcast_feed(bot, store, config, "news", MAX_NEWS_PER_RUN,
                                render.render_news)
    return total


# --------------------------------------------------------------------- main ---

OPEN_JOBS_PATH = "data/open_jobs.json"


def publish_open_jobs(store):
    """Write the open roles where the bot can serve them on /jobs.

    The Worker answers a subscriber in milliseconds and cannot render a card, so
    the list is prepared here, in every run, and the Worker only reads it.
    """
    try:
        rows = store.open_jobs(limit=60)
    except Exception as exc:  # a list is never worth failing a run for
        log("open jobs: %s" % exc)
        return 0
    out = []
    for row in rows:
        out.append({
            "uid": row.get("uid"),
            "title": (row.get("title") or "")[:90],
            "title_ar": (row.get("title_ar") or "")[:90],
            "title_en": (row.get("title_en") or "")[:90],
            "employer": (row.get("employer") or "")[:60],
            "city": (row.get("city") or "")[:40],
            "url": row.get("url") or "",
            "posted_at": row.get("posted_at") or "",
        })
    path = os.path.join(getattr(store, "path", "data"), "open_jobs.json")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                       "jobs": out}, fh, ensure_ascii=False, indent=1)
    except OSError as exc:
        log("open jobs: write failed: %s" % exc)
        return 0
    return len(out)


def main():
    config = Config()
    store = open_store()
    etags = store.get_state("http_etags")
    try:
        etags = json.loads(etags) if etags else {}
    except ValueError:
        etags = {}
    http.configure_etags(etags)
    bot = None
    if config.token and not config.dry_run:
        bot = Telegram(config.token)
        try:
            me = bot.me()
            log("bot: @%s" % me.get("username"))
            if not config.webhook_mode:
                bot.delete_webhook()
        except TelegramError as exc:
            log("telegram check failed: %s" % exc)

    if config.webhook_mode:
        sync_worker_subscribers(bot, store, config)
    else:
        handle_updates(bot, store, config)
    if config.updates_only:
        return 0

    if crawl_due(store, config):
        if "jobs" in config.feeds:
            crawl_jobs(store)
        if "news" in config.feeds:
            crawl_news(store)
        store.set_state("last_crawl_at", datetime.now(timezone.utc).isoformat(
            timespec="seconds"))
    else:
        log("crawl not due")

    store.set_state("http_etags", json.dumps(http.etag_cache()))
    sync_admin_state(store, config)
    flush_parked_subs(store, config)
    publish_welcome_packs(store, config)
    publish_welcome_cards(store, config)
    publish_open_jobs(store)
    publish_jobs_banner(store, config)
    ensure_plan(store)
    broadcast(bot, store, config)
    try:
        post_fresh_news(bot, store, config)
    except Exception as exc:  # the instant path must never take a run down
        log("news now: skipped (%s)" % exc)
    try:
        run_plan(bot, store, config)
    except Exception as exc:  # a plan must never take a run down
        log("plan: skipped (%s)" % exc)
    log("subscribers=%d" % store.subscriber_count())
    return 0


if __name__ == "__main__":
    sys.exit(main())
