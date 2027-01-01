"""Source adapters: each one yields hospitality jobs located in Egypt.

Only sources that publish their listings for public reading are used:
hotel groups' own careers sites, read through the sitemaps and the
schema.org JobPosting data those pages carry for search engines.
"""
import json
import re

from .http import FetchError, NotModified, fetch
from .http import explain
from .models import Job

# ---------------------------------------------------------------- helpers ---

_LD_RE = re.compile(
    r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.S | re.I)


def job_postings(html):
    """Return every schema.org JobPosting found in a page."""
    found = []
    for block in _LD_RE.findall(html):
        try:
            data = json.loads(block.strip())
        except ValueError:
            continue
        stack = [data]
        while stack:
            item = stack.pop()
            if isinstance(item, list):
                stack.extend(item)
            elif isinstance(item, dict):
                if item.get("@type") == "JobPosting":
                    found.append(item)
                for key in ("@graph", "itemListElement"):
                    if key in item:
                        stack.append(item[key])
    return found


def place_parts(job_posting):
    """Return (employer_place, city, country) from a JobPosting location."""
    loc = job_posting.get("jobLocation")
    if isinstance(loc, list):
        loc = loc[0] if loc else {}
    address = (loc or {}).get("address") or {}
    locality = (address.get("addressLocality") or "").strip()
    region = (address.get("addressRegion") or "").strip()
    country = (address.get("addressCountry") or "").strip()
    if isinstance(country, dict):
        country = country.get("name") or country.get("addressCountry") or ""
    parts = [p.strip() for p in locality.split(",") if p.strip()]
    country_from_address = country
    country = ""
    if len(parts) > 1 and ("egypt" in parts[-1].lower() or parts[-1].upper() == "EG"):
        country = parts[-1]
        parts = parts[:-1]
    elif country_from_address:
        country = country_from_address
    city = parts[-1] if parts else region
    place = ", ".join(parts[:-1]) if len(parts) > 1 else ""
    return place, city, country


def employment_type(job_posting):
    et = job_posting.get("employmentType")
    if isinstance(et, list):
        et = et[0] if et else None
    if not et:
        return None
    return str(et).replace("_", " ").title()


def make_uid(source, external_id):
    from .models import Job as _J
    probe = _J(source, external_id, "", "", "", "")
    return probe.uid


_HOTEL_SPLIT = re.compile(r"\s+[-\u2013|]\s+")


def split_title(raw_title):
    """Split 'Role - Hotel Name, Egypt' into (role, hotel name)."""
    text = (raw_title or "").strip()
    parts = _HOTEL_SPLIT.split(text, 1)
    if len(parts) == 1:
        return text, ""
    role, tail = parts[0].strip(), parts[1].strip()
    tail = re.sub(r",?\s*(Egypt|EG)\s*$", "", tail, flags=re.I).strip(" ,")
    if re.search(r"hotel|resort|residences|palace|inn|suites|club|cairo|sharm|"
                 r"hurghada|luxor|alexandria|aswan|hilton|four seasons|waldorf",
                 tail, re.I):
        return role, tail
    return text, ""


# ------------------------------------------------------------------ accor ---
# Accor runs Sofitel, Novotel, Mercure, ibis, Fairmont, Mövenpick, Rixos,
# Swissôtel, Adagio, Tribe and others across Cairo, Sharm, Hurghada, Luxor,
# Alexandria and the Red Sea coast.
ACCOR_SITEMAP = "https://careers.accor.com/vacanciessitemap.xml"


@explain
def accor(seen):
    try:
        xml = fetch(ACCOR_SITEMAP, timeout=60)
    except NotModified:
        accor.LAST_NOTE = "not modified since the last crawl"
        return []
    jobs = []
    for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml):
        low = loc.lower()
        if "-egypt" not in low:
            continue
        match = re.search(r"jid-(\d+)", loc)
        ext = "jid-%s" % match.group(1) if match else loc
        if make_uid("accor", ext) in seen:
            continue
        try:
            page = fetch(loc, timeout=30)
        except FetchError:
            continue
        postings = job_postings(page)
        if not postings:
            continue
        posting = postings[0]
        place, city, country = place_parts(posting)
        if country and "egypt" not in country.lower() and country.upper() != "EG":
            continue
        jobs.append(Job(
            source="accor",
            external_id=ext,
            title=posting.get("title") or "",
            employer=place or "Accor",
            city=city or "Egypt",
            url=loc,
            posted_at=posting.get("datePosted"),
            employment_type=employment_type(posting),
            country="EG",
        ))
    return jobs


# ----------------------------------------------------------- four seasons ---
FS_SITEMAPS = [
    "https://careers.fourseasons.com/us/en/sitemap1.xml",
    "https://careers.fourseasons.com/us/en/sitemap2.xml",
    "https://careers.fourseasons.com/us/en/sitemap3.xml",
    "https://careers.fourseasons.com/us/en/sitemap4.xml",
]


@explain
def fourseasons(seen):
    jobs = []
    for sitemap in FS_SITEMAPS:
        try:
            xml = fetch(sitemap, timeout=45)
        except NotModified:
            fourseasons.LAST_NOTE = "not modified since the last crawl"
            continue
        except FetchError as exc:
            fourseasons.LAST_NOTE = "fetch failed: %s" % str(exc)[:100]
            continue
        for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml):
            if "egypt" not in loc.lower():
                continue
            match = re.search(r"/(REQ\d+)/", loc)
            ext = match.group(1) if match else loc
            if make_uid("fourseasons", ext) in seen:
                continue
            try:
                page = fetch(loc, timeout=30)
            except FetchError:
                continue
            postings = job_postings(page)
            if not postings:
                continue
            posting = postings[0]
            place, city, country = place_parts(posting)
            if country and "egypt" not in country.lower():
                continue
            raw_title = posting.get("title") or ""
            title, hotel = split_title(raw_title)
            jobs.append(Job(
                source="fourseasons",
                external_id=ext,
                title=title,
                employer=hotel or place or "Four Seasons",
                city=city or "Egypt",
                url=loc,
                posted_at=posting.get("datePosted"),
                employment_type=employment_type(posting),
            ))
    return jobs


# ----------------------------------------------------------------- hilton ---
# Hilton's public Oracle Recruiting Cloud API. Egypt coverage is thin because
# many Egyptian Hilton properties are operated by local partners, so the
# search runs per city instead of once per country.
HILTON_API = ("https://efet.fa.us2.oraclecloud.com/hcmRestApi/resources/latest"
              "/recruitingCEJobRequisitions")
HILTON_FINDER = ("findReqs;siteNumber=CX_1,facetsList=LOCATIONS%3B"
                 "WORK_LOCATIONS%3BTITLES%3BCATEGORIES%3BORGANIZATIONS%3B"
                 "POSTING_DATES,limit=50,keyword={kw},"
                 "sortBy=POSTING_DATES_DESC")
HILTON_EXPAND = "expand=requisitionList.secondaryLocations,flexFieldsFacet.values"
HILTON_JOB_URL = ("https://efet.fa.us2.oraclecloud.com/hcmUI/CandidateExperience"
                  "/en/sites/CX_1009/job/%s")
HILTON_CITIES = ["Cairo", "Giza", "Sharm El Sheikh", "Hurghada", "Alexandria",
                 "Luxor", "Aswan", "Marsa Alam", "El Gouna", "Ain Sokhna",
                 "Taba", "Dahab"]


@explain
def hilton(seen):
    jobs = []
    seen_ids = set()
    for city in HILTON_CITIES:
        url = "%s?onlyData=true&%s&finder=%s" % (
            HILTON_API, HILTON_EXPAND,
            HILTON_FINDER.format(kw=city.replace(" ", "%20")))
        try:
            data = json.loads(fetch(url, timeout=40,
                                    headers={"Accept": "application/json"}))
        except NotModified:
            hilton.LAST_NOTE = "not modified since the last crawl"
            continue
        except (FetchError, ValueError) as exc:
            hilton.LAST_NOTE = "fetch failed: %s" % str(exc)[:100]
            continue
        for item in data.get("items") or []:
            for req in item.get("requisitionList") or []:
                if (req.get("PrimaryLocationCountry") or "").upper() != "EG":
                    continue
                ext = str(req.get("Id") or "")
                if not ext or ext in seen_ids or make_uid("hilton", ext) in seen:
                    continue
                seen_ids.add(ext)
                location = req.get("PrimaryLocation") or ""
                title, hotel = split_title(req.get("Title") or "")
                jobs.append(Job(
                    source="hilton",
                    external_id=ext,
                    title=title,
                    employer=hotel or "Hilton",
                    city=location.split(",")[0].strip() or city,
                    url=HILTON_JOB_URL % ext,
                    posted_at=req.get("PostedDate"),
                ))
    return jobs


SOURCES = [
    ("accor", accor),
    ("fourseasons", fourseasons),
    ("hilton", hilton),
]


# Telegram public channels. Imported last so this module's helpers exist first.
from .telegram_jobs import telegram as telegram_channels  # noqa: E402

SOURCES.append(("telegram", telegram_channels))


# LinkedIn's public guest job search, kept timid and switched off for the day
# at the first sign of a rate limit.
from .linkedin_jobs import linkedin as linkedin_guest  # noqa: E402

SOURCES.append(("linkedin", linkedin_guest))


# The brands' own careers sites: no login, no rate limit worth fearing, so they
# sit ahead of any aggregator in priority order.
from .brands import (marriott as marriott_careers, rotana as rotana_careers,  # noqa: E402
                     sunrise as sunrise_careers)

SOURCES.insert(3, ("rotana", rotana_careers))
SOURCES.insert(4, ("sunrise", sunrise_careers))
SOURCES.insert(5, ("marriott", marriott_careers))
