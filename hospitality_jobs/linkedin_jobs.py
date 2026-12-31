"""Job source: LinkedIn's public guest job search.

The guest endpoint serves the same job cards the logged-out site shows, with no
login, no cookies and no session, so nothing here touches anyone's LinkedIn
account. It is a public page read with no identity attached.

It is also the source most likely to push back, so it is deliberately timid:
at most MAX_SEARCHES requests, never more often than INTERVAL_MINUTES, one
attempt per request with no retry, and on the first 429 or 999 the whole source
is switched off for the rest of the day.
"""
import html
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from .models import Job

SEARCH_URL = ("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings"
              "/search?keywords={kw}&location=Egypt&start=0")
KEYWORDS = ["hotel", "restaurant", "hospitality"]
MAX_SEARCHES = 1   # one search a run; the endpoint pushes back fast
INTERVAL_MINUTES = 60
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/122.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-US,en;q=0.9",
}

_CARD = re.compile(r"<li>(.*?)</li>", re.S)
_TITLE = re.compile(r'class="base-search-card__title"[^>]*>(.*?)</h3>', re.S)
_COMPANY = re.compile(r'class="base-search-card__subtitle"[^>]*>(.*?)</h4>', re.S)
_PLACE = re.compile(r'class="job-search-card__location"[^>]*>(.*?)</span>', re.S)
_LINK = re.compile(r'href="(https://[a-z]{2}\.linkedin\.com/jobs/view/[^"?]+)', re.I)
_TIME = re.compile(r'<time[^>]*datetime="([^"]+)"', re.S)
_ID = re.compile(r"-(\d{6,})(?:$|\?)")


def _text(raw):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw))).strip()


def _get(url):
    """One attempt, no retry. Returns (status, body)."""
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except Exception:
        return 0, ""


def _cards(body):
    jobs = []
    for block in _CARD.findall(body):
        title = _TITLE.search(block)
        link = _LINK.search(block)
        if not title or not link:
            continue
        url = link.group(1)
        ident = _ID.search(url)
        company = _COMPANY.search(block)
        place = _PLACE.search(block)
        when = _TIME.search(block)
        jobs.append(Job(
            source="linkedin",
            external_id=ident.group(1) if ident else url,
            title=_text(title.group(1))[:90],
            employer=_text(company.group(1))[:60] if company else "LinkedIn",
            city=_city(_text(place.group(1)) if place else ""),
            url=url,
            posted_at=(when.group(1) if when else None),
            employment_type="Full-Time",
            country="EG",
        ))
    return jobs


def _city(place):
    place = place or ""
    for name in ("Cairo", "Giza", "Alexandria", "Hurghada", "Sharm El Sheikh",
                 "Marsa Alam", "El Gouna", "Ain Sokhna", "Luxor", "Aswan",
                 "Tanta", "Mansoura", "New Cairo", "Sheikh Zayed"):
        if name.lower() in place.lower():
            return name
    return "Egypt"


def linkedin(seen):
    from . import sources  # imported here: sources imports this module

    store = getattr(sources, "STORE", None)
    linkedin.LAST_NOTE = ""
    if store is None:
        linkedin.LAST_NOTE = "no store"
        return []
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if store.get_state("linkedin_blocked_on") == today:
        # A run that never left the house must not read as "0 new": say why.
        stamp = store.get_state("linkedin_blocked_at") or ""
        if len(stamp) >= 16:
            linkedin.LAST_NOTE = "skipped: rate limited at %s, off until tomorrow" % stamp[11:16]
        else:
            linkedin.LAST_NOTE = "skipped: rate limited earlier today, off until tomorrow"
        return []
    last = store.get_state("linkedin_last_at") or ""
    if last:
        try:
            gap = (datetime.now(timezone.utc)
                   - datetime.fromisoformat(last)).total_seconds() / 60.0
            if gap < INTERVAL_MINUTES:
                linkedin.LAST_NOTE = "skipped: next search in %d min" % (INTERVAL_MINUTES - gap)
                return []
        except ValueError:
            pass

    store.set_state("linkedin_last_at", datetime.now(timezone.utc).isoformat(timespec="seconds"))
    # Rotate the keyword by day so each day gets one useful search instead of
    # three on day one and two dead days after the rate limit lands.
    day_number = datetime.now(timezone.utc).toordinal()
    start = day_number % len(KEYWORDS)
    ordered = KEYWORDS[start:] + KEYWORDS[:start]
    jobs = []
    for keyword in ordered[:MAX_SEARCHES]:
        status, body = _get(SEARCH_URL.format(kw=urllib.parse.quote(keyword)))
        if status in (429, 999):
            # Back off for the rest of the day rather than push harder.
            store.set_state("linkedin_blocked_on", today)
            store.set_state("linkedin_blocked_at",
                            datetime.now(timezone.utc).isoformat(timespec="seconds"))
            linkedin.LAST_NOTE = "HTTP %s for keyword %s, off until tomorrow" % (status, keyword)
            break
        if status != 200 or not body:
            linkedin.LAST_NOTE = "HTTP %s for keyword %s" % (status or "no answer", keyword)
            break
        linkedin.LAST_NOTE = "HTTP %s, %d cards for keyword %s" % (
            status, len(_cards(body)), keyword)
        for job in _cards(body):
            from . import sources as src
            if src.make_uid("linkedin", job.external_id) in seen:
                continue
            jobs.append(job)
    return jobs
