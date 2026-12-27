"""Shared data shapes."""
import hashlib
import re
import unicodedata


class Job:
    __slots__ = ("source", "external_id", "title", "title_ar", "employer",
                 "city", "city_ar", "country", "url", "posted_at",
                 "employment_type", "department", "raw_title")

    def __init__(self, source, external_id, title, employer, city, url,
                 posted_at=None, employment_type=None, country="EG",
                 department=None, title_ar=None, city_ar=None):
        self.source = source
        self.external_id = str(external_id)
        self.title = clean_title(title)
        self.raw_title = title
        self.title_ar = title_ar
        self.employer = (employer or "").strip()
        self.city = (city or "").strip()
        self.city_ar = city_ar
        self.country = country
        self.url = url
        self.posted_at = posted_at
        self.employment_type = employment_type
        self.department = department

    @property
    def uid(self):
        """Stable identity used for de-duplication."""
        raw = "%s:%s" % (self.source, self.external_id)
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]

    @property
    def fingerprint(self):
        """Content fingerprint, used to spot cross-source duplicates."""
        parts = [norm(self.title), norm(self.employer), norm(self.city)]
        raw = "|".join(parts)
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]

    def to_row(self):
        return {
            "uid": self.uid,
            "source": self.source,
            "external_id": self.external_id,
            "title": self.title,
            "title_ar": self.title_ar,
            "employer": self.employer,
            "city": self.city,
            "city_ar": self.city_ar,
            "country": self.country,
            "url": self.url,
            "posted_at": self.posted_at,
            "employment_type": self.employment_type,
            "department": self.department,
            "fingerprint": self.fingerprint,
        }


_GENDER_MARKS = re.compile(
    r"\s*[\(\[]?\s*\b[fmwdx](?:\s*/\s*[fmwdx]){1,3}\b\s*[\)\]]?", re.I)
_MULTISPACE = re.compile(r"\s+")


def clean_title(title):
    if not title:
        return ""
    t = title.replace("\u2013", "-").replace("\u2014", "-")
    t = _GENDER_MARKS.sub(" ", t)
    t = _MULTISPACE.sub(" ", t).strip(" -")
    return t


def norm(value):
    if not value:
        return ""
    v = unicodedata.normalize("NFKD", str(value)).lower()
    v = re.sub(r"[^a-z0-9\u0600-\u06FF ]+", " ", v)
    return _MULTISPACE.sub(" ", v).strip()
