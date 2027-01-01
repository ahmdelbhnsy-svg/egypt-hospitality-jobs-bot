"""Tiny HTTP helper built on the standard library only.

Politeness and resilience, borrowed from how the public job aggregators do it:
a small delay between calls to the same host, conditional requests so an
unchanged feed costs a 304 instead of a megabyte, Retry-After honoured, and
exponential backoff with jitter on errors.
"""
import functools
import gzip
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

UA = ("Mozilla/5.0 (compatible; EgyptHospitalityJobsBot/1.1; "
      "+https://egypthospitality.org)")

DEFAULT_HEADERS = {
    "User-Agent": UA,
    "Accept-Language": "en,ar;q=0.8",
    "Accept-Encoding": "gzip, deflate",
}

MIN_HOST_GAP = 1.0          # seconds between two requests to the same host
_LAST_HIT = {}
_ETAGS = {}


class FetchError(Exception):
    pass


class NotModified(Exception):
    """The server says our cached copy is still current."""


def explain(fn):
    """Give a source a one-line reason when it comes back with nothing.

    The crawler prints LAST_NOTE next to "0 new". Without it a 304 and a dead
    endpoint read the same in the log (31 Dec: every LinkedIn line said
    "0 new (0s)" and the real cause - HTTP 429 - was invisible).
    """
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        wrapper.LAST_NOTE = ""
        try:
            out = fn(*args, **kwargs)
        except NotModified:
            wrapper.LAST_NOTE = "not modified since the last crawl"
            return []
        except FetchError as exc:
            wrapper.LAST_NOTE = "fetch failed: %s" % str(exc)[:100]
            return []
        if not out and not wrapper.LAST_NOTE:
            wrapper.LAST_NOTE = "fetched, nothing new for Egypt"
        return out
    wrapper.LAST_NOTE = ""
    return wrapper


def configure_etags(cache):
    """Give the helper the dict that holds url -> etag between runs."""
    global _ETAGS
    _ETAGS = cache if cache is not None else {}


def etag_cache():
    return _ETAGS


def _throttle(url):
    host = urllib.parse.urlsplit(url).netloc
    last = _LAST_HIT.get(host)
    if last is not None:
        wait = MIN_HOST_GAP - (time.time() - last)
        if wait > 0:
            time.sleep(wait)
    _LAST_HIT[host] = time.time()


def fetch(url, timeout=30, retries=2, headers=None, data=None, method=None,
          conditional=True):
    """GET (or POST when data is given) a URL and return decoded text."""
    hdrs = dict(DEFAULT_HEADERS)
    if headers:
        hdrs.update(headers)
    if conditional and data is None:
        etag = _ETAGS.get(url)
        if etag:
            hdrs["If-None-Match"] = etag
    last_err = None
    for attempt in range(retries + 1):
        _throttle(url)
        try:
            req = urllib.request.Request(url, data=data, headers=hdrs,
                                         method=method)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                enc = (resp.headers.get("Content-Encoding") or "").lower()
                if enc == "gzip":
                    raw = gzip.decompress(raw)
                elif enc == "deflate":
                    try:
                        raw = zlib.decompress(raw)
                    except zlib.error:
                        raw = zlib.decompress(raw, -zlib.MAX_WBITS)
                new_etag = resp.headers.get("ETag")
                if new_etag:
                    _ETAGS[url] = new_etag
                charset = resp.headers.get_content_charset() or "utf-8"
                return raw.decode(charset, "replace")
        except urllib.error.HTTPError as exc:
            if exc.code == 304:
                raise NotModified(url)
            last_err = FetchError("%s -> HTTP %s" % (url, exc.code))
            if exc.code == 429 or exc.code >= 500:
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                try:
                    delay = float(retry_after)
                except (TypeError, ValueError):
                    delay = 2.0 * (attempt + 1) + random.uniform(0, 1.0)
                if attempt < retries:
                    time.sleep(min(delay, 30))
                    continue
            if 400 <= exc.code < 500 and exc.code != 429:
                raise last_err
        except Exception as exc:  # noqa: BLE001 - network errors vary
            last_err = FetchError("%s -> %s" % (url, exc))
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1) + random.uniform(0, 0.8))
    raise last_err or FetchError("%s -> unknown error" % url)


def fetch_json(url, **kwargs):
    return json.loads(fetch(url, **kwargs))
