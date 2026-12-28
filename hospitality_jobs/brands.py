"""Job sources: hotel groups' own careers sites.

These are the brands' own pages, no login and no rate limit worth worrying
about, so they come before any aggregator. Each brand is read once per run and
only Egypt roles are kept.
"""
import html
import json
import re
from datetime import datetime, timezone

from .http import FetchError, NotModified, fetch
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


def rotana(seen):
    try:
        payload = json.loads(fetch(ROTANA_URL, timeout=45, headers=UA))
    except (FetchError, NotModified, ValueError):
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


def sunrise(seen):
    try:
        page = fetch(SUNRISE_URL, timeout=45, headers=UA)
    except (FetchError, NotModified):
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
