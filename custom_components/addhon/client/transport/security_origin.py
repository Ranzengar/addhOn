# SPDX-License-Identifier: AGPL-3.0-or-later
"""Strict URL-origin and callback validation shared by HTTP clients."""
from __future__ import annotations

from urllib.parse import urljoin, urlsplit
from yarl import URL

from .values import AUTH_API, APP

CATALOG_ORIGIN = "https://assets.he-cdn.services"
class TransportPolicyError(RuntimeError):
    """A trust boundary refused a request or response; never include the URL/body."""


class CommandAuthorizationError(TransportPolicyError):
    """An explicit command needs new authorization; no automatic replay."""


def require_origin(url, origin: str):
    """Validate the exact HTTPS origin with both parsers; preserve encoded URLs."""
    try:
        raw = str(url)
        if raw != raw.strip() or any(ord(c) < 32 or ord(c) == 127 for c in raw) or "\\" in raw:
            raise ValueError
        parsed = urlsplit(raw)
        allowed = urlsplit(origin)
        target = URL(raw, encoded=True)
        if (
            parsed.scheme.lower() != "https"
            or parsed.netloc.lower() not in {allowed.hostname, f"{allowed.hostname}:443"}
            or target.scheme != "https"
            or target.raw_host != allowed.hostname
            or target.port != 443 or target.user is not None or target.password is not None
        ):
            raise ValueError
    except (ValueError, TypeError, UnicodeError, AttributeError):
        raise TransportPolicyError("hOn destination rejected by HTTPS origin policy") from None
    return url


def auth_url(href: str) -> str:
    """Resolve a relative login link; never promote an untrusted absolute link."""
    if not isinstance(href, str) or href.startswith("///") or href != href.strip() or any(ord(c) < 32 or ord(c) == 127 for c in href) or "\\" in href:
        raise TransportPolicyError("hOn invalid login destination")
    # urljoin normalizes even malformed absolute references (e.g. https:foo).
    try:
        supplied = urlsplit(href)
        if supplied.scheme or supplied.netloc:
            require_origin(href if supplied.scheme else f"https:{href}", AUTH_API)
        return require_origin(urljoin(AUTH_API, href), AUTH_API)
    except ValueError:
        raise TransportPolicyError("hOn invalid login destination") from None



def is_oauth_callback(url: str) -> bool:
    """Recognize the app's local callback only; it is never an HTTP destination."""
    if not isinstance(url, str) or any(ord(c) < 32 or ord(c) == 127 for c in url):
        return False
    try:
        parts = urlsplit(url)
        return (parts.scheme == APP and parts.netloc == "mobilesdk"
                and parts.path == "/detect/oauth/done" and not parts.query
                and bool(parts.fragment))
    except ValueError:
        return False


