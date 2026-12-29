"""Egypt hospitality news from publishers' own RSS feeds.

Only public RSS feeds published for reading are used. Items are filtered to
hospitality and tourism subjects, and to Egypt for the international feeds.
"""
import re
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape

from .http import FetchError, NotModified, fetch
from .models import norm

FEEDS = [
    # (source id, url, language, requires_egypt_mention)
    # Egypt first: the tourism tag of an Egyptian daily, then the Arabic
    # business dailies that carry ministry and hotel-opening news.
    # Egypt Independent's tourism tag stopped updating in 2023, so Daily News
    # Egypt takes its place; the two Arabic dailies answer on their bare host
    # now, and the www. address only redirects.
    # The tourism tag is Egypt-only and almost all of it is hospitality: the
    # single best feed here, and what keeps the afternoon news slot fed.
    ("dailynewsegypt-tourism", "https://www.dailynewsegypt.com/tag/tourism/feed/", "en", False),
    ("dailynewsegypt", "https://www.dailynewsegypt.com/feed/", "en", False),
    ("alborsa", "https://alborsaanews.com/feed", "ar", False),
    ("amwalalghad", "https://amwalalghad.com/feed/", "ar", False),
    # Trade press, kept for hotel and tourism context, Egypt-only by filter.
    ("skift", "https://skift.com/feed/", "en", True),
    ("traveldailynews", "https://www.traveldailynews.com/feed/", "en", True),
    ("hospitalitynet", "https://www.hospitalitynet.org/rss/news.xml", "en", True),
    ("travelandtourworld", "https://www.travelandtourworld.com/feed/", "en", True),
]

SOURCE_LABELS = {
    "egyptianstreets": "Egyptian Streets",
    "egyptindependent": "Egypt Independent",
    "alborsa": "البورصة",
    "hapijournal": "حابي",
    "amwalalghad": "أموال الغد",
    "skift": "Skift",
    "traveldailynews": "Travel Daily News",
    "dailynewsegypt-tourism": "Daily News Egypt \u00b7 Tourism",
    "travelandtourworld": "Travel And Tour World",
}

HOSPITALITY_WORDS = [
    # English
    "hotel", "hotels", "hospitality", "resort", "resorts", "tourism",
    "tourist", "tourists", "restaurant", "restaurants", "occupancy",
    "catering", "cruise", "airline", "airlines", "guest",
    "room nights", "residency",
    # Arabic
    "فندق", "فنادق", "فندقية", "الفنادق", "سياحة", "سياحي", "سياحية",
    "السياحة", "ضيافة", "مطعم", "مطاعم", "منتجع", "منتجعات",
    "إشغال", "اشغال", "طيران", "نزلاء", "نزيل", "الفنادق", "فندقية",
]

EGYPT_WORDS = ["egypt", "egyptian", "cairo", "sharm", "hurghada", "luxor",
               "aswan", "alexandria", "red sea", "nile", "giza", "مصر",
               "القاهرة", "شرم", "الغردقة", "الأقصر", "أسوان", "الإسكندرية",
               "البحر الأحمر"]

_ITEM_RE = re.compile(r"<item[\s>].*?</item>", re.S | re.I)
_TAG_RE = re.compile(r"<[^>]+>")


def _text(block, tag):
    match = re.search(r"<%s[^>]*>(.*?)</%s>" % (tag, tag), block, re.S | re.I)
    if not match:
        return ""
    value = match.group(1).strip()
    value = re.sub(r"^<!\[CDATA\[(.*?)\]\]>$", r"\1", value, flags=re.S)
    value = _TAG_RE.sub(" ", value)
    value = unescape(value)
    return re.sub(r"\s+", " ", value).strip()


def _published(block):
    raw = _text(block, "pubDate")
    if raw:
        try:
            return parsedate_to_datetime(raw)
        except (TypeError, ValueError):
            pass
    raw = _text(block, "dc:date") or _text(block, "updated")
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def is_hospitality(text):
    low = (text or "").lower()
    return any(word in low for word in HOSPITALITY_WORDS)


def mentions_egypt(text):
    low = (text or "").lower()
    return any(word in low for word in EGYPT_WORDS)


def parse_feed(source, url, lang, needs_egypt):
    xml = fetch(url, timeout=30)
    items = []
    for block in _ITEM_RE.findall(xml):
        title = _text(block, "title")
        link = _text(block, "link")
        if not title or not link:
            continue
        summary = _text(block, "description")
        if not is_hospitality(title):
            continue
        if needs_egypt and not mentions_egypt(title + " " + summary[:300]):
            continue
        published = _published(block)
        if published and published.tzinfo is None:
            published = published.replace(tzinfo=timezone.utc)
        summary = re.sub(r"\s+", " ", summary).strip()
        if len(summary) > 200:
            # Cut on a word, never mid-word: a broken word reads as a broken bot.
            summary = summary[:200].rsplit(" ", 1)[0].rstrip(" ,.;:-") + "\u2026"
        if summary.lower().startswith(title.lower()[:40]):
            summary = summary[len(title):].strip(" -–|")
        items.append({
            "source": source,
            "external_id": link,
            "title": title,
            "title_ar": title if lang == "ar" else "",
            "title_en": title if lang == "en" else "",
            "summary": summary,
            "url": link,
            "posted_at": published.isoformat() if published else None,
            "source_label": SOURCE_LABELS.get(source, source),
            "fingerprint": norm(title)[:120],
            "kind": "news",
        })
    return items


def collect():
    # One feed failing must never take the others with it. Skift throws a plain
    # HTTP error rather than FetchError, and catching only FetchError meant a bad
    # day at one publisher emptied the news queue for every publisher.
    found = []
    for source, url, lang, needs_egypt in FEEDS:
        try:
            found.extend(parse_feed(source, url, lang, needs_egypt))
        except NotModified:
            # A 304 is the feed saying "nothing new since last time", which is
            # the normal answer for most feeds on most runs. It used to be
            # printed as a failure, which read like an outage that never was.
            continue
        except Exception as exc:  # noqa: BLE001
            print("news feed %s failed: %s" % (source, exc))
    return found
