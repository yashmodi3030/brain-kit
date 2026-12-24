"""Save a local copy of a linked page."""
from __future__ import annotations

import http.client
import ipaddress
import os
import socket
import urllib.error
import urllib.request
from urllib.parse import urlsplit

from .extract import html_text

MAX_BYTES = 10 * 1024 * 1024
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (compatible; brain-kit)"
LOGIN_HINTS = ("log in to", "sign in to", "please log in", "please sign in", "enable javascript", "verify you are human",
               "checking your browser")


class CannotFetch(Exception):
    pass


def check_url(url: str) -> None:
    """Only public http(s) addresses: a dropped file must not make us probe the home network."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise CannotFetch("only http and https links are supported")
    if os.environ.get("BRAIN_ALLOW_LOCAL_URLS") == "1":  # used by the tests
        return
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or 443, type=socket.SOCK_STREAM)
    except OSError as e:
        raise CannotFetch("site not found, or no internet connection") from e
    if any(not ipaddress.ip_address(i[4][0].split("%")[0]).is_global for i in infos):
        raise CannotFetch("link points to a private network address")


class _Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url: str) -> dict:
    """Return {'text': ...} or {'pdf': bytes}. Raises CannotFetch with a plain reason."""
    check_url(url)
    opener = urllib.request.build_opener(_Redirects())
    try:
        with opener.open(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=25) as r:
            kind = r.headers.get_content_type()
            charset = r.headers.get_content_charset() or "utf-8"
            data = r.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        raise CannotFetch({401: "page needs a login", 403: "site blocked automatic access",
                           404: "page not found", 429: "site is limiting requests"}.get(e.code, f"site answered with error {e.code}")) from e
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise CannotFetch(f"could not connect ({type(e).__name__})") from e
    if len(data) > MAX_BYTES:
        raise CannotFetch("page is too large")
    if kind == "application/pdf" or data.startswith(b"%PDF-"):
        return {"pdf": data}
    if not (kind.startswith("text/") or kind in ("application/json", "application/xhtml+xml")):
        raise CannotFetch(f"unsupported content ({kind})")
    try:
        body = data.decode(charset, "replace")
    except LookupError:
        body = data.decode("utf-8", "replace")
    try:
        text = html_text(body) if "html" in kind else body
    except RecursionError as e:
        raise CannotFetch("page is too complex to read") from e
    if len(text) < 1500 and any(h in text.lower() for h in LOGIN_HINTS):
        raise CannotFetch("page needs a login or a real browser")
    if len(text.strip()) < 80:
        raise CannotFetch("page has almost no readable text")
    return {"text": text}
