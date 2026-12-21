"""Read Tokai Kisen GTFS feeds without exposing ODPT keys or signed URLs."""

from contextlib import suppress
from datetime import date
from http.client import HTTPException, HTTPSConnection
from urllib.parse import quote, unquote, urljoin, urlsplit

_API = "api.odpt.org"
_ALERTS = "/api/v4/gtfs/realtime/odpt_TokaiKisen_AllLines_alert?"
_TIMETABLE = "/api/v4/files/odpt/TokaiKisen/AllLines.zip?"
_MAX_BYTES = 10_000_000
_STORAGE_SUFFIXES = (
    ".odpt.org",
    ".amazonaws.com",
    ".cloudfront.net",
    ".blob.core.windows.net",
    ".storage.googleapis.com",
)


class OdptError(RuntimeError):
    """A feed is unavailable. The message is safe to log."""


def _get(host, path):
    conn = HTTPSConnection(host, timeout=5)
    try:
        conn.request("GET", path, headers={"Accept-Encoding": "identity"})
        res = conn.getresponse()
        if res.status != 200:
            return res.status, b"", res.getheader("Location")
        length = res.getheader("Content-Length")
        if length is not None and not 0 < int(length) <= _MAX_BYTES:
            raise OdptError("Invalid ODPT content length")
        data = res.read(_MAX_BYTES + 1)
        if (
            not data
            or len(data) > _MAX_BYTES
            or (length is not None and len(data) != int(length))
        ):
            raise OdptError("Invalid ODPT response size")
        return res.status, data, None
    finally:
        conn.close()


def _download_target(location, key):
    # Resolve against the API origin only, never against the keyed request.
    url = urlsplit(urljoin(f"https://{_API}/", location))
    host = url.hostname or ""
    decoded = unquote(unquote(location))
    if (
        url.scheme != "https"
        or url.port not in (None, 443)
        or url.username is not None
        or url.password is not None
        or not host.isascii()
        or not (host.endswith(_STORAGE_SUFFIXES) or host == "storage.googleapis.com")
        or key in location
        or key in decoded
        or "consumerkey" in decoded.casefold()
    ):
        raise OdptError("Unexpected timetable redirect")
    return host, (url.path or "/") + ("?" + url.query if url.query else "")


def _fetch(endpoint, key, *, departure=None):
    if not key or not key.strip():
        raise OdptError("ODPT key unavailable")
    key = key.strip()
    # Transport and parsing exceptions can include keyed URLs or headers.
    # Raise outside the handler to discard the original exception chain.
    with suppress(OSError, HTTPException, ValueError):
        path = endpoint
        if departure is not None:
            month = ((departure.month - 1) // 3) * 3 + 1
            quarter = departure.replace(month=month, day=1)
            path += f"date={quarter:%Y%m%d}&"
        status, data, location = _get(
            _API, path + "acl:consumerKey=" + quote(key, safe="")
        )
        if endpoint == _TIMETABLE and status in (301, 302, 303, 307, 308) and location:
            # A separate HTTPS connection, no cookies, no second redirect.
            status, data, _ = _get(*_download_target(location, key))
        if status == 200:
            return data
    raise OdptError("Could not download the ODPT feed")


def fetch_alerts(key: str) -> bytes:
    return _fetch(_ALERTS, key)


def fetch_timetable(key: str, departure: date) -> bytes:
    return _fetch(_TIMETABLE, key, departure=departure)
