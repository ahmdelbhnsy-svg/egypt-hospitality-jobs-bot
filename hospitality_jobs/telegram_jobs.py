"""Job source: public Telegram channels.

Telegram publishes every public channel at https://t.me/s/<username> as plain
HTML, about twenty posts a page, no login and no API key. Channels that have
turned the web preview off return only a join card, so they simply yield
nothing here.

Only posts that read like a hospitality job in Egypt are kept: a hiring verb,
a hospitality venue or role, and no sign of a course, a paid ad or a property
sales pitch.
"""
import html
import re
from datetime import datetime, timezone

from .http import FetchError, NotModified, fetch
from .http import explain
from .models import Job


def make_uid(source, external_id):
    return Job(source, external_id, "", "", "", "").uid

CHANNELS = [
    ("hurghada_job", "وظائف مطاعم وبارات الغردقة"),
    ("bta3sho8l", "بتاع شغل"),
    ("hurghada_jobs1", "وظائف الغردقة"),
    ("tantajobsat", "وظائف طنطا"),
    ("tawzefclubeg", "Tawzef Club"),
    ("jobsforegyptian", "وظايف يوميا"),
]

_POST = re.compile(r'data-post="([^"]+)"(.*?)(?=data-post="|\Z)', re.S)
_TEXT = re.compile(r'class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', re.S)
_TIME = re.compile(r'<time[^>]*datetime="([^"]+)"', re.S)

HIRING = re.compile(
    r"مطلوب|مطلوبين|مطلوبـ|نبحث عن|تعلن|وظيف[ةه]|وظائف|فرص[ةه] عمل|فرص وظيفية|"
    r"شغل|توظيف|التعيين|للتعيين|hiring|looking for|vacanc|we are recruiting|"
    r"join our team|apply now|job opportunity",
    re.I)

# The venue has to be named, in the opening of the post where a job ad puts it.
VENUE = re.compile(
    r"فندق|فنادق|هوتيل|منتجع|ريزورت|resort|hotel|مطعم|مطاعم|restaurant|كافيه|كافي|"
    r"كوفي|cafe|coffee shop|سلسلة مطاعم|ضيافة|hospitality|شاليه|لاونج|lounge|"
    r"بيتش|beach bar|رووف|rooftop",
    re.I)

EXCLUDE = re.compile(
    r"كورس|كورسات|دورة تدريبية|دورات|سيارة للبيع|عقار|عقاري|real estate|"
    r"تمويل|قرض|قروض|كول سنتر|call center|تلي سيلز|tele sales|بيتكوين|كريبتو|"
    r"crypto|ربح من الانترنت|فوركس|forex|فودافون|فوداfone|اتصالات|أورنج|اورنج|"
    r"فوري|موبايل|أجهزة|اجهزة|مستحضرات|بيوتي|تجميل|ملابس|أحذية|احذية",
    re.I)

# Arabic name as it appears in a post -> the English name the post will carry.
CITIES = [
    ("القاهرة", "Cairo"), ("الجيزة", "Giza"), ("الإسكندرية", "Alexandria"),
    ("الاسكندرية", "Alexandria"), ("الغردقة", "Hurghada"), ("شرم الشيخ", "Sharm El Sheikh"),
    ("مرسى علم", "Marsa Alam"), ("الساحل الشمالي", "North Coast"),
    ("العين السخنة", "Ain Sokhna"), ("الجونة", "El Gouna"), ("الأقصر", "Luxor"),
    ("أسوان", "Aswan"), ("طنطا", "Tanta"), ("المنصورة", "Mansoura"),
    ("بورسعيد", "Port Said"), ("الإسماعيلية", "Ismailia"),
    ("العاصمة الإدارية", "New Administrative Capital"), ("مدينة نصر", "Nasr City"),
    ("المعادي", "Maadi"), ("التجمع", "New Cairo"), ("6 أكتوبر", "6th of October"),
    ("الشيخ زايد", "Sheikh Zayed"), ("المحلة", "Mahalla"), ("دمياط", "Damietta"),
    ("الفيوم", "Fayoum"),
    ("Cairo", "Cairo"), ("Giza", "Giza"), ("Alexandria", "Alexandria"),
    ("Hurghada", "Hurghada"), ("Sharm", "Sharm El Sheikh"), ("Marsa Alam", "Marsa Alam"),
    ("El Gouna", "El Gouna"), ("Ain Sokhna", "Ain Sokhna"), ("Luxor", "Luxor"),
    ("Aswan", "Aswan"), ("Tanta", "Tanta"), ("Mansoura", "Mansoura"),
]

EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u2B00-\u2BFF]+")


def _clean(text):
    text = html.unescape(re.sub(r"<br\s*/?>", "\n", text))
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("\u200f", "").replace("\u200e", "")
    return re.sub(r"[ \t]+", " ", text).strip()


def _city(text):
    for name, english in CITIES:
        if name in text:
            return english
    return "Egypt"


ROLE = re.compile(
    r"شيف|chef|sous|commis|ويتر|waitress|waiter|باريستا|barista|بارتندر|bartender|"
    r"هاوس|housekeep|استقبال|ريسبشن|reception|front office|كاشير|cashier|"
    r"ستيوارت|steward|مضيف|مضيفة|hostess|كونسيرج|concierge|مدير|manager|"
    r"سوبرفايزر|supervisor|عضو فريق|team member|مطبخ|kitchen|جاردن|life ?guard|"
    r"سائق|محاسب|امن|أمن|security|صيانة|maintenance|باريستا|شيف حلوانى|"
    r"فنى|فني|technician|laundry|لاندري|هاوس مان|runner|مخازن|storekeeper",
    re.I)


def _title(text):
    lines = []
    for line in text.split("\n"):
        line = EMOJI.sub(" ", line).strip(" :-–—|•\u200f")
        line = re.sub(r"\s+", " ", line)
        line = re.sub(r"^(مطلوب|مطلوبين|وظيفة|وظائف|فرصة عمل|تعلن|نبحث عن|للعمل)\s*", "", line).strip()
        if len(line) >= 6:
            if len(line) > 58:
                cut = line[:58]
                if " " in cut:
                    cut = cut[:cut.rindex(" ")]
                line = cut.strip()
            lines.append(line)
    if not lines:
        return ""
    # a line naming the role beats a line about the salary
    for line in lines[:6]:
        if ROLE.search(line) and not re.match(r"^[\d\s,.+٬]+(ج|جنيه|EGP)", line):
            return line[:90]
    for line in lines[:4]:
        if not re.match(r"^[\d\s,.+٬]+(ج|جنيه|EGP)", line) and "الراتب" not in line:
            return line[:90]
    return lines[0][:90]


def _employer(text, channel_title):
    brand = re.search(r"تعلن\s+([^\n،.:]{3,60}?)\s+عن", text)
    if brand:
        return brand.group(1).strip()
    hotel = re.search(r"(فندق|منتجع|مطعم|كافيه|سلسلة)\s+([^\n،.:]{2,40})", text)
    if hotel:
        return (hotel.group(1) + " " + hotel.group(2)).strip()[:60]
    eng = re.search(r"\b([A-Z][A-Za-z&'.]+(?:\s+[A-Z][A-Za-z&'.]+){0,3})\s+(?:Hotel|Resort|Restaurant|Cafe|Group)\b", text)
    if eng:
        return eng.group(0)[:60]
    return channel_title


def channel_jobs(channel, channel_title, seen):
    """Return hospitality job posts from one public channel."""
    url = "https://t.me/s/" + channel
    try:
        page = fetch(url, timeout=45, headers={"User-Agent": "egypt-hospitality-bot/1.0"})
    except NotModified:
        telegram.LAST_NOTE = "not modified since the last crawl"
        return []
    except FetchError as exc:
        telegram.LAST_NOTE = "fetch failed: %s" % str(exc)[:100]
        return []
    jobs = []
    for post_id, block in _POST.findall(page):
        text_match = _TEXT.search(block)
        if not text_match:
            continue
        text = _clean(text_match.group(1))
        if len(text) < 30 or len(text) > 1200:
            continue
        head = text[:260]
        if not HIRING.search(text) or not VENUE.search(head) or EXCLUDE.search(text):
            continue
        post_number = post_id.split("/")[-1]
        ext = "%s-%s" % (channel, post_number)
        if make_uid("telegram", ext) in seen:
            continue
        title = _title(text)
        if not title:
            continue
        when = _TIME.search(block)
        posted_at = None
        if when:
            try:
                posted_at = datetime.fromisoformat(when.group(1).replace("Z", "+00:00")).isoformat()
            except ValueError:
                posted_at = None
        if posted_at and not posted_at.endswith("+00:00"):
            posted_at = posted_at
        jobs.append(Job(
            source="telegram",
            external_id=ext,
            title=title,
            employer=_employer(text, channel_title),
            city=_city(text),
            url="https://t.me/%s/%s" % (channel, post_number),
            posted_at=posted_at,
            employment_type="Full-Time",
            country="EG",
        ))
    return jobs


@explain
def telegram(seen):
    jobs = []
    for channel, title in CHANNELS:
        try:
            jobs.extend(channel_jobs(channel, title, seen))
        except Exception:
            continue
    return jobs
