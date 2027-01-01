"""Renders jobs and news in Egypt Hospitality's house style.

Each block is an emoji-led Arabic line with the same line in English directly
under it. The subscriber's language choice decides which of the two survives:
'ar' keeps the Arabic line only, 'en' the English one, 'both' keeps the pair.
The channel always gets 'both'.
"""
import re
from datetime import datetime, timezone
from html import escape

from .arabic import arabic_date, city_ar, days_ago, role_ar

CONTACT_EMAIL = "connect@egypthospitality.org"
WHATSAPP = "https://wa.me/201055829008"

BASE_TAGS = ["#EgyptHospitality", "#Hotelier", "#Hiring"]

ROLE_EMOJI = [
    ("chef", "\U0001F468\u200D\U0001F373"),
    ("cook", "\U0001F468\u200D\U0001F373"),
    ("kitchen", "\U0001F468\u200D\U0001F373"),
    ("pastry", "\U0001F468\u200D\U0001F373"),
    ("commis", "\U0001F468\u200D\U0001F373"),
    ("waiter", "\U0001F935"),
    ("waitress", "\U0001F935"),
    ("server", "\U0001F935"),
    ("bartender", "\U0001F378"),
    ("barista", "\u2615"),
    ("reception", "\U0001F6CE"),
    ("front desk", "\U0001F6CE"),
    ("front office", "\U0001F6CE"),
    ("guest relation", "\U0001F91D"),
    ("concierge", "\U0001F6CE"),
    ("housekeep", "\U0001F9F9"),
    ("room attendant", "\U0001F9F9"),
    ("laundry", "\U0001F9FA"),
    ("cleaner", "\U0001F9F9"),
    ("spa", "\U0001F486"),
    ("massage", "\U0001F486"),
    ("lifeguard", "\U0001F3CA"),
    ("animator", "\U0001F3AD"),
    ("security", "\U0001F6E1"),
    ("maintenance", "\U0001F527"),
    ("technician", "\U0001F527"),
    ("engineering", "\U0001F527"),
    ("sales", "\U0001F4C8"),
    ("revenue", "\U0001F4C8"),
    ("marketing", "\U0001F4C8"),
    ("reservation", "\U0001F4C5"),
    ("banquet", "\U0001F37D"),
    ("food", "\U0001F37D"),
    ("beverage", "\U0001F37D"),
    ("f&b", "\U0001F37D"),
    ("steward", "\U0001F37D"),
    ("store", "\U0001F4E6"),
    ("purchas", "\U0001F4E6"),
    ("finance", "\U0001F4B0"),
    ("account", "\U0001F4B0"),
    ("manager", "\U0001F454"),
    ("director", "\U0001F454"),
    ("supervisor", "\U0001F454"),
    ("trainee", "\U0001F393"),
    ("intern", "\U0001F393"),
]
DEFAULT_EMOJI = "\U0001F3E8"

CITY_TAG = {
    "cairo": "Cairo", "new cairo": "NewCairo", "giza": "Giza",
    "sharm el sheikh": "SharmElSheikh", "sharm": "SharmElSheikh",
    "hurghada": "Hurghada", "alexandria": "Alexandria", "luxor": "Luxor",
    "aswan": "Aswan", "marsa alam": "MarsaAlam", "el gouna": "ElGouna",
    "makadi": "Makadi", "sahl hasheesh": "SahlHasheesh", "soma bay": "SomaBay",
    "ain sokhna": "AinSokhna", "taba": "Taba", "dahab": "Dahab",
    "safaga": "Safaga", "marsa matrouh": "MarsaMatrouh",
}

TYPE_EN = {"full time": "Full-time", "part time": "Part-time",
           "temporary": "Temporary", "seasonal": "Seasonal",
           "contract": "Contract"}

CONTACT_AR = "للتواصل معانا"
CONTACT_EN = "Get in touch with us"
APPLY_AR = "\U0001F4E9 للتقديم، افتح لينك الوظيفة وقدّم الـ CV من الموقع."
APPLY_EN = "\U0001F4E9 To apply, open the job link and submit your CV there."
LINK_AR = "\U0001F517 لينك الوظيفة / Job link"
LINK_EN = "\U0001F517 Job link"
LINK_LABEL = {"ar": "\U0001F517 لينك الوظيفة", "en": LINK_EN, "both": LINK_AR}
LINK_MARKER = "@@LINK@@"


def role_emoji(title):
    low = (title or "").lower()
    for keyword, emoji in ROLE_EMOJI:
        if keyword in low:
            return emoji
    return DEFAULT_EMOJI


def _type_ar(value):
    if not value:
        return ""
    v = value.lower()
    if "full" in v:
        return "دوام كامل"
    if "part" in v:
        return "دوام جزئي"
    if "temp" in v or "season" in v:
        return "شغل موسمي"
    if "contract" in v:
        return "بعقد"
    return ""


def _type_en(value):
    if not value:
        return ""
    return TYPE_EN.get(value.lower().replace("-", " ").strip(), value)


def _age_days(value):
    """Days between the posting date and today, by calendar date."""
    ago = days_ago(value)
    if ago is None:
        return None
    try:
        posted = str(value)[:10]
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if posted == today:
            return 0
        if ago == 0:
            return 1
    except (TypeError, ValueError):
        pass
    return ago


def _posted_ar(value):
    ago = _age_days(value)
    if ago is None:
        return ""
    if ago == 0:
        return "نُشرت النهارده %s" % arabic_date(value)
    if ago == 1:
        return "نُشرت إمبارح %s" % arabic_date(value)
    if ago <= 21:
        return "نُشرت من %s · %s" % (_days_ar(ago), arabic_date(value))
    return "نُشرت %s" % arabic_date(value)


def _days_ar(days):
    if days == 1:
        return "يوم"
    if days == 2:
        return "يومين"
    if 3 <= days <= 10:
        return "%d أيام" % days
    return "%d يوم" % days


def _posted_en(value):
    ago = _age_days(value)
    if ago is None:
        return ""
    if ago == 0:
        return "posted today, %s" % str(value)[:10]
    if ago == 1:
        return "posted yesterday, %s" % str(value)[:10]
    if ago <= 21:
        return "posted %d days ago, %s" % (ago, str(value)[:10])
    return "posted %s" % str(value)[:10]


def city_tag(city):
    key = re.sub(r"\s+", " ", (city or "").strip().lower())
    return CITY_TAG.get(key, "Egypt")


CONTACT_BUTTON = {"text": "\U0001F4AC واتساب / WhatsApp", "url": WHATSAPP}


def contact_line():
    return "\u2709\ufe0f %s" % CONTACT_EMAIL


BOT_URL = "https://t.me/egypthospitality_bot"
# Every channel post sends people to the bot with a payload, so a press is a
# number the next morning instead of a guess.
BOT_URL_POST = BOT_URL + "?start=ch"
BOT_BUTTON = {"text": "\U0001F916 \u0627\u0641\u062a\u062d \u0627\u0644\u0628\u0648\u062a / Open the bot",
              "url": BOT_URL_POST}


def contact_keyboard(bot_button=False):
    """Two boxes at the end of a post: the email as a copy button, then WhatsApp.
    Stacked, because the address is long and would be cut short side by side.
    On a channel post the bot gets its own row: anyone reading the channel has
    to be able to reach the bot from the post itself."""
    copy = {"text": "\u2709\ufe0f %s" % CONTACT_EMAIL,
            "copy_text": {"text": CONTACT_EMAIL}}
    rows = [[copy], [dict(CONTACT_BUTTON)]]
    if bot_button:
        rows.append([dict(BOT_BUTTON)])
    return {"inline_keyboard": rows}


def news_hashtags():
    """Short set for a news item: no #Hiring, that belongs to a role."""
    tags = [t for t in BASE_TAGS if t != "#Hiring"]
    return " ".join(tags)


def hashtag_line(city=None):
    tags = list(BASE_TAGS)
    tag = city_tag(city)
    if tag and tag != "Egypt":
        tags.append("#" + tag)
    return " ".join(tags)


def _employer_ok(employer):
    return bool(employer) and employer.strip().lower() not in (
        "accor", "hilton", "four seasons", "marriott", "egypt")


def _blocks_to_text(blocks, lang):
    """blocks: list of (arabic, english) or (text, None) pairs."""
    out = []
    for ar, en in blocks:
        if ar is None and en is None:
            out.append("")
            continue
        if lang == "ar":
            out.append(ar or en or "")
        elif lang == "en":
            out.append(en or ar or "")
        else:
            if ar and en and ar != en:
                out.append(ar)
                out.append(en)
            else:
                out.append(ar or en or "")
    return "\n".join(out)


def tidy_title(title):
    """Clean the employer's own job title for display.

    Hotel career sites hand over strings like "Dir-Food & Beverage-C" or
    "Asst Dir-Finance", which read badly in a post. Only the shapes we have seen
    are rewritten; anything else is left exactly as the employer wrote it.
    """
    t = (title or "").strip()
    t = re.sub(r"^(EN|AR|FR|DE|RU)\s*-\s*", "", t, flags=re.I)
    t = re.sub(r"-\s*[A-Z]$", "", t).strip()
    m = re.match(r"^Asst\s*Dir\s*-\s*(.+)$", t, flags=re.I)
    if m:
        return "Assistant Director of " + m.group(1).strip()
    m = re.match(r"^Dir\s*-\s*(.+)$", t, flags=re.I)
    if m:
        return "Director of " + m.group(1).strip()
    m = re.match(r"^Mgr\s*-\s*(.+)$", t, flags=re.I)
    if m:
        return m.group(1).strip() + " Manager"
    m = re.match(r"^Exec\s*-\s*(.+)$", t, flags=re.I)
    if m:
        return "Executive " + m.group(1).strip()
    return t


def render_job(job, lang="both", contact=True):
    """One role, one message. Short: head, place and date on one line, apply, tags."""
    title = tidy_title(job.get("title") or "")
    employer = (job.get("employer") or "").strip()
    city = (job.get("city") or "").strip()
    city_a = city_ar(city) or "مصر"
    role_a = role_ar(title)
    emoji = role_emoji(title)

    ar_head = "%s مطلوب %s في %s" % (emoji, role_a or title, city_a)

    latin_title = bool(re.search(r"[A-Za-z]{2,}", title))
    if latin_title:
        en_head = "%s %s" % (emoji, title)
        if _employer_ok(employer) and re.search(r"[A-Za-z]{2,}", employer):
            en_head += " at %s" % employer
    else:
        en_head = "%s New hospitality role" % emoji
        if _employer_ok(employer) and re.search(r"[A-Za-z]{2,}", employer):
            en_head += " at %s" % employer
    city_en = city if re.search(r"[A-Za-z]{2,}", city or "") else (city_tag(city) if city_tag(city) != "Egypt" else "")
    if city_en:
        en_head += " — %s" % city_en

    posted_ar = _posted_ar(job.get("posted_at"))
    posted_en = _posted_en(job.get("posted_at"))
    # city and date share one line, in each language
    place_ar = " · ".join(x for x in (city_a, posted_ar) if x)
    place_en = " · ".join(x for x in (city_en or "Egypt", posted_en) if x)

    url = (job.get("url") or "").strip()
    email = (job.get("apply_email") or "").strip()
    subject = (job.get("apply_subject") or "").strip()
    depts_ar = (job.get("depts_ar") or "").strip()
    depts_en = (job.get("depts_en") or "").strip()

    if email:
        # A post that takes CVs by email: the address is the application route,
        # so it is written out, not hidden behind a link.
        apply_ar = "\U0001F4E9 \u0627\u0628\u0639\u062a \u0627\u0644\u0640CV \u0639\u0644\u0649 %s" % email
        apply_en = "\U0001F4E9 Email your CV to %s" % email
        if subject:
            apply_ar += " \u2014 \u0627\u0644\u0645\u0648\u0636\u0648\u0639: %s" % subject
            apply_en += " \u2014 subject: %s" % subject
    else:
        apply_ar, apply_en = APPLY_AR, APPLY_EN
    link_ar = ('\U0001F517 <a href="%s">\u0642\u062f\u0651\u0645 \u0645\u0646 \u0647\u0646\u0627</a>' % escape(url)) if url else None
    link_en = ('\U0001F517 <a href="%s">Apply here</a>' % escape(url)) if url else None
    blocks = [
        (ar_head, en_head),
        (None, None),
        ("\U0001F4CD %s" % place_ar, "\U0001F4CD %s" % place_en),
    ]
    if depts_ar or depts_en:
        blocks += [(None, None),
                   ("\U0001F3F7\ufe0f %s" % (depts_ar or depts_en),
                    "\U0001F3F7\ufe0f %s" % (depts_en or depts_ar))]
    note_ar = (job.get("note_ar") or "").strip()
    note_en = (job.get("note_en") or "").strip()
    if note_ar or note_en:
        blocks += [(None, None), (escape(note_ar or note_en, quote=False),
                                  escape(note_en or note_ar, quote=False))]
    blocks += [
        (None, None),
        (apply_ar, apply_en),
        (link_ar, link_en),
        (None, None),
        (hashtag_line(city), None),
    ]
    # The email rides in a copy button on the keyboard, not a line of text.
    return _blocks_to_text(blocks, lang)


def render_news(item, lang="both", contact=True):
    title_ar = (item.get("title_ar") or "").strip()
    title_en = (item.get("title_en") or item.get("title") or "").strip()
    summary = (item.get("summary") or "").strip()
    url = (item.get("url") or "").strip()
    source = (item.get("source_label") or "").strip()
    blocks = [
        ("\U0001F4F0 %s" % (title_ar or title_en),
         "\U0001F4F0 %s" % (title_en or title_ar)),
        (None, None),
    ]
    if summary:
        blocks.append(("\U0001F4DD %s" % summary, "\U0001F4DD %s" % summary))
        blocks.append((None, None))
    if url:
        label_ar = ("\u0627\u0642\u0631\u0623 \u0627\u0644\u062e\u0628\u0631 \u0645\u0646 %s" % source) if source else "\u0627\u0642\u0631\u0623 \u0627\u0644\u062e\u0628\u0631"
        label_en = ("Read on %s" % source) if source else "Read the story"
        blocks.append(('\U0001F517 <a href="%s">%s</a>' % (escape(url), escape(label_ar)),
                       '\U0001F517 <a href="%s">%s</a>' % (escape(url), escape(label_en))))
        blocks.append((None, None))
    blocks.append((news_hashtags(), None))
    # The email rides in a copy button on the keyboard, not a line of text.
    return _blocks_to_text(blocks, lang)


WELCOME_CLOSE = {
    "ar": ("\U0001F4EC دي أحدث الوظايف المفتوحة دلوقتي. هبعتلك كل جديد أول ما ينزل.\n"
           "• /settings تغيّر اللغة أو توقف أي نوع\n• /links كل قنواتنا"),
    "en": ("\U0001F4EC Those are the newest roles open right now. I will send you new ones as they arrive.\n"
           "• /settings to change the language or pause either feed\n• /links all our channels"),
}


def render_welcome_close(lang="both"):
    if lang == "en":
        return WELCOME_CLOSE["en"]
    if lang == "ar":
        return WELCOME_CLOSE["ar"]
    return WELCOME_CLOSE["ar"] + "\n\n" + WELCOME_CLOSE["en"]


WELCOME = {
    "ar": ("\U0001F3E8 <b>أهلاً بيك في Egypt Hospitality</b>\n\n"
           "هبعتلك وظايف الضيافة الجديدة في مصر، وأخبار القطاع، أول ما تنزل.\n\n"
           "• /settings تغيّر اللغة أو تختار وظايف بس أو أخبار بس\n"
           "• /stop توقف الرسائل، و/start ترجع تشترك\n\n"
           "مشتركين معانا دلوقتي: <b>%d</b>"),
    "en": ("\U0001F3E8 <b>Welcome to Egypt Hospitality</b>\n\n"
           "I will send you new hospitality jobs in Egypt and industry news "
           "as soon as they are published.\n\n"
           "• /settings to change your language, or take jobs only or news only\n"
           "• /stop to pause, /start to join again\n\n"
           "Subscribers so far: <b>%d</b>"),
}
WELCOME["both"] = WELCOME["ar"] + "\n\n" + WELCOME["en"].split("\n", 1)[1]

CHOOSE_LANG = ("\U0001F30D <b>اختار اللغة / Choose your language</b>\n\n"
               "هبعتلك الرسائل بأي لغة تحب. تقدر تغيّرها في أي وقت من /settings.")

LANG_NAMES = {"ar": "العربية", "en": "English", "both": "الاتنين / Both"}

STOPPED = {"ar": "تم إيقاف الرسائل ✅\nلو عايز ترجع تاني في أي وقت ابعت /start",
           "en": "Messages stopped ✅\nSend /start whenever you want them back.",
           "both": "تم إيقاف الرسائل ✅\nMessages stopped ✅\n\nابعت /start ترجع. Send /start to come back."}

SETTINGS_TEXT = {
    "ar": "⚙️ <b>إعداداتك</b>\nاختار اللغة، وشغّل أو اقفل اللي يوصلك.",
    "en": "⚙️ <b>Your settings</b>\nPick your language, and turn each feed on or off.",
    "both": "⚙️ <b>إعداداتك / Your settings</b>\nاختار اللغة، وشغّل أو اقفل اللي يوصلك.",
}

LINKS_TEXT = {
    "ar": ("\U0001F4E3 <b>قنوات Egypt Hospitality</b>\n"
           "تابعنا في أي مكان تحبه، وكل قناة بتنزل نفس الوظايف والأخبار."),
    "en": ("\U0001F4E3 <b>Egypt Hospitality channels</b>\n"
           "Follow us wherever you like - every channel carries the same jobs and news."),
}
LINKS_TEXT["both"] = LINKS_TEXT["ar"] + "\n\n" + LINKS_TEXT["en"].split("\n", 1)[1]

LINKS = [
    ("LinkedIn", "https://www.linkedin.com/company/egypthospitality/"),
    ("Facebook", "https://www.facebook.com/egypthospitality"),
    ("X", "https://x.com/egyhospitality?s=11"),
    ("Telegram", "https://t.me/EgyptHospitality1"),
    ("WhatsApp Channel", "https://whatsapp.com/channel/0029VaD4MeT0wajoKplCMc02"),
    ("WhatsApp · HR", "https://chat.whatsapp.com/FFo2Savn2LPYKhZIvH3dEqN"),
    ("WhatsApp · Jobs", "https://chat.whatsapp.com/HYmWoV42VPYIzZ47WYAvp2"),
    ("WhatsApp · Community", "https://chat.whatsapp.com/EhPHIbL6YqB0lwioFT2ZRO"),
]


def links_keyboard():
    rows = []
    for start in range(0, len(LINKS), 2):
        rows.append([{"text": label, "url": url}
                     for label, url in LINKS[start:start + 2]])
    return {"inline_keyboard": rows}


HELP = {
    "ar": ("<b>البوت بيعمل إيه؟</b>\n"
           "بيراقب صفحات التوظيف الرسمية للفنادق ومجموعات الضيافة اللي ليها فروع "
           "في مصر، ومواقع الأخبار المصرية، وأول ما ينزل جديد بيبعتهولك هنا.\n\n"
           "<b>الأوامر:</b>\n/start الاشتراك\n/stop إيقاف الرسائل\n"
           "/settings اللغة والاختيارات\n/help المساعدة"),
    "en": ("<b>What this bot does</b>\n"
           "It watches the official careers sites of hotel groups operating in "
           "Egypt and Egyptian news feeds, and sends you anything new here.\n\n"
           "<b>Commands:</b>\n/start subscribe\n/stop stop messages\n"
           "/settings language and feeds\n/help this message"),
}
HELP["both"] = HELP["ar"] + "\n\n" + HELP["en"]

def card_caption(item, kind="jobs", lang="both", contact=True):
    """The short caption for a post that carries the card.

    The card already holds the title, the employer and the date, so repeating
    them in the caption only pushes the text under the picture. Two lines: where
    and when, then one link. Owner's rule, 29 December.
    """
    if kind in ("news", "market"):
        line = " ".join(((item.get("summary") or "").strip()).split())
        if len(line) > 200:
            line = line[:197].rstrip() + "\u2026"
        line = escape(line, quote=False)
        blocks = []
        if line:
            blocks.append((line, line))
        url = (item.get("url") or "").strip()
        source = (item.get("source_label") or "").strip()
        if url:
            label_ar = ("\u0627\u0642\u0631\u0623 \u0627\u0644\u062e\u0628\u0631 \u0645\u0646 %s" % source) if source else "\u0627\u0642\u0631\u0623 \u0627\u0644\u062e\u0628\u0631"
            label_en = ("Read on %s" % source) if source else "Read the story"
            blocks.append((None, None))
            blocks.append(('\U0001F517 <a href="%s">%s</a>' % (escape(url), escape(label_ar)),
                           '\U0001F517 <a href="%s">%s</a>' % (escape(url), escape(label_en))))
        return _blocks_to_text(blocks, lang)
    if kind == "tips":
        ar = [l.strip() for l in item.get("lines_ar") or [] if l.strip()]
        en = [l.strip() for l in item.get("lines_en") or [] if l.strip()]
        blocks = []
        for i in range(min(2, max(len(ar), len(en)))):
            blocks.append(("\u2022 %s" % escape(ar[i] if i < len(ar) else en[i], quote=False),
                           "\u2022 %s" % escape(en[i] if i < len(en) else ar[i], quote=False)))
        return _blocks_to_text(blocks, lang)
    city = (item.get("city") or "").strip()
    posted_ar = _posted_ar(item.get("posted_at"))
    posted_en = _posted_en(item.get("posted_at"))
    ar_line = " \u00b7 ".join(x for x in (city_ar(city) or "\u0645\u0635\u0631", posted_ar) if x)
    en_line = " \u00b7 ".join(x for x in (city or "Egypt", posted_en) if x)
    blocks = [("\U0001F4CD %s" % ar_line, "\U0001F4CD %s" % en_line)]
    depts_ar = (item.get("depts_ar") or "").strip()
    depts_en = (item.get("depts_en") or "").strip()
    if depts_ar or depts_en:
        blocks.append((None, None))
        blocks.append(("\U0001F3F7\ufe0f %s" % (depts_ar or depts_en),
                       "\U0001F3F7\ufe0f %s" % (depts_en or depts_ar)))
    note_ar = (item.get("note_ar") or "").strip()
    note_en = (item.get("note_en") or "").strip()
    if note_ar or note_en:
        blocks.append((None, None))
        blocks.append((escape(note_ar or note_en, quote=False),
                       escape(note_en or note_ar, quote=False)))
    email = (item.get("apply_email") or "").strip()
    if email:
        subject = (item.get("apply_subject") or "").strip()
        ar_mail = "\u2709\ufe0f %s" % email
        en_mail = "\u2709\ufe0f %s" % email
        if subject:
            ar_mail += " \u2014 \u0627\u0644\u0645\u0648\u0636\u0648\u0639: %s" % subject
            en_mail += " \u2014 subject: %s" % subject
        blocks.append((None, None))
        blocks.append((ar_mail, en_mail))
    url = (item.get("url") or "").strip()
    if url:
        blocks.append((None, None))
        blocks.append(('\U0001F517 <a href="%s">\u0642\u062f\u0651\u0645 \u0645\u0646 \u0647\u0646\u0627</a>' % escape(url),
                       '\U0001F517 <a href="%s">Apply here</a>' % escape(url)))
    return _blocks_to_text(blocks, lang)


def render_tip(item, lang="both", contact=True):
    """A candidate-facing post: same house style, no apply link, same boxes."""
    title_ar = (item.get("title_ar") or "").strip()
    title_en = (item.get("title_en") or "").strip()
    ar = [l.strip() for l in item.get("lines_ar") or [] if l.strip()]
    en = [l.strip() for l in item.get("lines_en") or [] if l.strip()]
    blocks = [
        ("\U0001F393 %s" % (title_ar or title_en), "\U0001F393 %s" % (title_en or title_ar)),
        (None, None),
    ]
    for i, line in enumerate(ar):
        blocks.append(("\u2022 %s" % line, "\u2022 %s" % (en[i] if i < len(en) else line)))
    for j in range(len(ar), len(en)):
        blocks.append(("\u2022 %s" % en[j], "\u2022 %s" % en[j]))
    blocks.append((None, None))
    blocks.append((news_hashtags(), None))
    return _blocks_to_text(blocks, lang)
