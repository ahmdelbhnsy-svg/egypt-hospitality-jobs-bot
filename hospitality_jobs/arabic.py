"""Arabic presentation helpers: city names, role glosses, dates."""
import re
from datetime import datetime, timezone

CITY_AR = {
    "cairo": "القاهرة",
    "new cairo": "القاهرة الجديدة",
    "giza": "الجيزة",
    "6th of october": "٦ أكتوبر",
    "sharm el sheikh": "شرم الشيخ",
    "sharm": "شرم الشيخ",
    "hurghada": "الغردقة",
    "alexandria": "الإسكندرية",
    "luxor": "الأقصر",
    "aswan": "أسوان",
    "marsa alam": "مرسى علم",
    "el gouna": "الجونة",
    "gouna": "الجونة",
    "makadi": "مكادي",
    "makadi bay": "مكادي",
    "sahl hasheesh": "سهل حشيش",
    "sahl hashish": "سهل حشيش",
    "soma bay": "سوما باي",
    "ain sokhna": "العين السخنة",
    "sokhna": "العين السخنة",
    "taba": "طابا",
    "dahab": "دهب",
    "nuweiba": "نويبع",
    "safaga": "سفاجا",
    "el quseir": "القصير",
    "quseir": "القصير",
    "port ghalib": "بورت غالب",
    "el alamein": "العلمين",
    "new alamein": "العلمين الجديدة",
    "alamein": "العلمين",
    "marsa matrouh": "مرسى مطروح",
    "matrouh": "مرسى مطروح",
    "ismailia": "الإسماعيلية",
    "portsaid": "بورسعيد",
    "port said": "بورسعيد",
    "tanta": "طنطا",
    "assiut": "أسيوط",
    "minya": "المنيا",
    "sohag": "سوهاج",
    "qena": "قنا",
    "zagazig": "الزقازيق",
    "mansoura": "المنصورة",
    "damietta": "دمياط",
    "faiyum": "الفيوم",
    "egypt": "مصر",
}

# Only unambiguous, commonly used role names get an Arabic gloss.
ROLE_AR = {
    "multiple departments": "توظيف بعدة أقسام",
    "all departments": "توظيف بعدة أقسام",
    "waiter": "ويتر",
    "waitress": "ويتر",
    "waiters": "ويتر",
    "commis de rang": "كومي دي رانج",
    "commis chef": "كومي شيف",
    "chef de partie": "شيف دي بارتي",
    "sous chef": "سو شيف",
    "executive sous chef": "سو شيف تنفيذي",
    "executive chef": "شيف تنفيذي",
    "head chef": "شيف رئيسي",
    "pastry chef": "شيف حلويات",
    "demi chef": "ديمي شيف",
    "chef": "شيف",
    "cook": "طاهي",
    "kitchen helper": "مساعد مطبخ",
    "bartender": "بارتندر",
    "barista": "باريستا",
    "hostess": "هوستس",
    "host": "هوست",
    "receptionist": "موظف استقبال",
    "front desk agent": "موظف استقبال",
    "front office agent": "موظف استقبال",
    "guest relation agent": "موظف علاقات نزلاء",
    "guest relations agent": "موظف علاقات نزلاء",
    "guest relation officer": "مسؤول علاقات نزلاء",
    "guest relations officer": "مسؤول علاقات نزلاء",
    "guest experience agent": "موظف تجربة النزيل",
    "concierge": "كونسيرج",
    "bellman": "بيل مان",
    "housekeeper": "هاوس كيبينج",
    "housekeeping attendant": "هاوس كيبينج",
    "room attendant": "عامل غرف",
    "cleaner": "عامل نظافة",
    "laundry attendant": "عامل مغسلة",
    "night auditor": "نايت أوديتور",
    "night manager": "مدير وردية ليلية",
    "duty manager": "مدير مناوبة",
    "front office manager": "مدير مكتب الاستقبال",
    "restaurant manager": "مدير مطعم",
    "food and beverage manager": "مدير الأغذية والمشروبات",
    "f&b manager": "مدير الأغذية والمشروبات",
    "banquet manager": "مدير بانكت",
    "sales manager": "مدير مبيعات",
    "reservations agent": "موظف حجوزات",
    "reservation agent": "موظف حجوزات",
    "lifeguard": "منقذ",
    "animator": "أنيميتور",
    "spa therapist": "ثيرابيست سبا",
    "massage therapist": "ثيرابيست مساج",
    "security guard": "فرد أمن",
    "technician": "فني",
    "maintenance technician": "فني صيانة",
    "storekeeper": "أمين مخزن",
    "steward": "ستيوارت",
    "commis": "كومي",
    "trainee": "متدرب",
    "intern": "متدرب",
}

_MONTHS_AR = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو",
              "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]


def city_ar(city):
    if not city:
        return ""
    key = re.sub(r"\s+", " ", city.strip().lower())
    if key in CITY_AR:
        return CITY_AR[key]
    for name, arabic in CITY_AR.items():
        if len(name) > 4 and name in key:
            return arabic
    return ""


def role_ar(title):
    if not title:
        return ""
    key = re.sub(r"[^a-z& ]+", " ", title.lower())
    key = re.sub(r"\s+", " ", key).strip()
    if key in ROLE_AR:
        return ROLE_AR[key]
    # try the longest known role contained in the title
    for name in sorted(ROLE_AR, key=len, reverse=True):
        if re.search(r"\b%s\b" % re.escape(name), key):
            return ROLE_AR[name]
    return ""


def parse_date(value):
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[:len(text)], fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def arabic_date(value):
    dt = parse_date(value)
    if not dt:
        return ""
    return "%d %s %d" % (dt.day, _MONTHS_AR[dt.month - 1], dt.year)


def days_ago(value):
    dt = parse_date(value)
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    delta = datetime.now(timezone.utc) - dt
    return max(0, delta.days)
