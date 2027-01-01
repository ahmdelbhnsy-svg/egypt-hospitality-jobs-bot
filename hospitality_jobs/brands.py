"""Job sources: hotel groups' own careers sites.

These are the brands' own pages, no login and no rate limit worth worrying
about, so they come before any aggregator. Each brand is read once per run and
only Egypt roles are kept.
"""
import html
import json
import re
from datetime import datetime, timezone

from .http import FetchError, NotModified, fetch  # noqa: E402
from .http import explain
from .models import Job

UA = {"User-Agent": "Mozilla/5.0 (compatible; EgyptHospitalityJobsBot/1.1)"}

EGYPT = ("egypt", "eg")
EGYPT_CITIES = ("cairo", "giza", "alexandria", "hurghada", "sharm", "marsa alam",
                "el gouna", "ain sokhna", "luxor", "aswan", "tanta", "sahl hasheesh",
                "makadi", "soma bay", "new alamein", "alamein", "north coast",
                "new cairo", "sheikh zayed", "6th of october", "dahab", "taba")


def _egypt(country, city):
    if (country or "").strip().lower() in EGYPT:
        return True
    return any(c in (city or "").lower() for c in EGYPT_CITIES)


# ------------------------------------------------------------------ rotana ---
# Rotana publishes its openings on a public Workable board, one JSON document
# with every property in the group.
ROTANA_URL = ("https://apply.workable.com/api/v1/widget/accounts/"
              "rotana-hotels?details=true")


@explain
def rotana(seen):
    try:
        payload = json.loads(fetch(ROTANA_URL, timeout=45, headers=UA))
    except NotModified:
        rotana.LAST_NOTE = "not modified since the last crawl"
        return []
    except (FetchError, ValueError) as exc:
        rotana.LAST_NOTE = "fetch failed: %s" % str(exc)[:100]
        return []
    jobs = []
    for item in payload.get("jobs") or []:
        country = item.get("country") or ""
        city = item.get("city") or ""
        if not _egypt(country, city):
            continue
        ext = item.get("shortcode") or item.get("code") or item.get("url") or ""
        if not ext or Job("rotana", ext, "", "", "", "").uid in seen:
            continue
        jobs.append(Job(
            source="rotana",
            external_id=str(ext),
            title=(item.get("title") or "")[:90],
            employer="Rotana",
            city=city or "Egypt",
            url=item.get("url") or item.get("shortlink") or "",
            posted_at=(item.get("published_on") or item.get("created_at") or None),
            employment_type=(item.get("employment_type") or "").title() or "Full-Time",
            country="EG",
        ))
    return jobs


# ----------------------------------------------------------------- sunrise ---
# SUNRISE Resorts & Cruises lists its openings as job cards on its own careers
# page: title, posted date, location, department and type.
SUNRISE_URL = "https://careers.sunrise-resorts.com/"
SUNRISE_BASE = "https://careers.sunrise-resorts.com"

_CARD = re.compile(r'<a class="job-card" href="(/jobs/[^"]+)"(.*?)</a>', re.S)
_TITLE = re.compile(r'class="job-card-title">(.*?)</h3>', re.S)
_DATE = re.compile(r'class="job-card-date">\s*Posted\s*(?:<!--\s*-->)?\s*([0-9]{1,2}/[0-9]{1,2}/[0-9]{4})', re.S)
_BADGE = re.compile(r'<span class="job-badge">(.*?)</span>', re.S)


def _clean(raw):
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw or ""))).strip()


@explain
def sunrise(seen):
    try:
        page = fetch(SUNRISE_URL, timeout=45, headers=UA)
    except NotModified:
        sunrise.LAST_NOTE = "not modified since the last crawl"
        return []
    except FetchError as exc:
        sunrise.LAST_NOTE = "fetch failed: %s" % str(exc)[:100]
        return []
    jobs = []
    for href, block in _CARD.findall(page):
        title = _TITLE.search(block)
        if not title:
            continue
        badges = [_clean(b) for b in _BADGE.findall(block)]
        city = badges[0] if badges else ""
        if not _egypt("", city):
            continue
        posted = None
        when = _DATE.search(block)
        if when:
            try:
                posted = datetime.strptime(when.group(1), "%m/%d/%Y").replace(
                    tzinfo=timezone.utc).isoformat()
            except ValueError:
                posted = None
        ext = href.rsplit("/", 1)[-1]
        if Job("sunrise", ext, "", "", "", "").uid in seen:
            continue
        jobs.append(Job(
            source="sunrise",
            external_id=ext,
            title=_clean(title.group(1))[:90],
            employer="SUNRISE Resorts & Cruises",
            city=city or "Egypt",
            url=SUNRISE_BASE + href,
            posted_at=posted,
            employment_type="Full-Time",
            country="EG",
        ))
    return jobs


# ---------------------------------------------------------------- marriott ---
# Marriott's own site renders its Egypt search server-side, and each job page
# carries schema.org data with the real posting date. Only unseen roles get a
# detail fetch, so a run costs one list request plus a handful of pages.
MARRIOTT_URL = "https://careers.marriott.com/ar/jobs?location_name=Egypt&location_type=4"
MARRIOTT_BASE = "https://careers.marriott.com"
MARRIOTT_DETAIL_LIMIT = 5

_M_CARD = re.compile(r'<li class="results-list__item"[^>]*>(.*?)</li>', re.S)
_M_LINK = re.compile(r'<a class="results-list__item-title--link" href="([^"]+)">(.*?)</a>', re.S)
_M_REF = re.compile(r'class="reference[^"]*">([^<]+)</span>', re.S)
_M_STREET = re.compile(r'item-street--label">([^<]+)<', re.S)
_M_OWN = re.compile(r'item-ownership--label">([^<]+)<', re.S)
_M_PROP = re.compile(r'item-location--label">([^<]+)<', re.S)
_M_DATE = re.compile(r'"datePosted"\s*:\s*"([^"]+)"', re.S)
_M_TYPE = re.compile(r'"employmentType"\s*:\s*\[?\s*"([^"]+)"', re.S)


def _detail(url):
    try:
        page = fetch(url, timeout=30, headers=UA)
    except (FetchError, NotModified):
        return None, None
    when = _M_DATE.search(page)
    kind = _M_TYPE.search(page)
    posted = when.group(1) if when else None
    if posted and posted.endswith("Z"):
        posted = posted.replace("Z", "+00:00")
    return posted, (kind.group(1).title().replace("_", "-") if kind else None)


@explain
def marriott(seen):
    try:
        page = fetch(MARRIOTT_URL, timeout=45, headers=UA)
    except NotModified:
        marriott.LAST_NOTE = "not modified since the last crawl"
        return []
    except FetchError as exc:
        marriott.LAST_NOTE = "fetch failed: %s" % str(exc)[:100]
        return []
    jobs = []
    detail_calls = 0
    for block in _M_CARD.findall(page):
        link = _M_LINK.search(block)
        if not link:
            continue
        href = link.group(1)
        title = _clean(link.group(2))
        ref = _M_REF.search(block)
        ext = ref.group(1).strip() if ref else href.rsplit("/", 1)[-1]
        if Job("marriott", ext, "", "", "", "").uid in seen:
            continue
        street = _M_STREET.search(block)
        own = _M_OWN.search(block)
        prop = _M_PROP.search(block)
        city = _city_english(_clean(street.group(1))) if street else "Egypt"
        employer = _clean(prop.group(1)) if prop else (_clean(own.group(1)) if own else "Marriott")
        # No date means no post: stop at the detail budget and pick the rest up
        # on the next run, when these are already known and skipped.
        if detail_calls >= MARRIOTT_DETAIL_LIMIT:
            break
        posted, kind = _detail(MARRIOTT_BASE + href)
        detail_calls += 1
        jobs.append(Job(
            source="marriott",
            external_id=ext,
            title=title[:90],
            employer=employer[:60] or "Marriott",
            city=city,
            url=MARRIOTT_BASE + href,
            posted_at=posted,
            employment_type=kind or "Full-Time",
            country="EG",
        ))
    return jobs


def _city_english(place):
    low = (place or "").lower()
    for name in ("Cairo", "Giza", "Alexandria", "Hurghada", "Sharm El Sheikh",
                 "Marsa Alam", "El Gouna", "Ain Sokhna", "Luxor", "Aswan",
                 "New Cairo", "Sahl Hasheesh", "Makadi", "Soma Bay", "Dahab",
                 "Taba", "New Alamein", "North Coast"):
        if name.lower() in low:
            return name
    first = (place or "").split(",")[0].strip()
    return first or "Egypt"
