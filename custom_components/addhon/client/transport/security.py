# SPDX-License-Identifier: AGPL-3.0-or-later
"""Transport trust boundary: origin policy, response caps and redirect handling."""
from __future__ import annotations

from contextlib import asynccontextmanager
from urllib.parse import urljoin, urlsplit

from .values import AUTH_API
from .security_origin import (CATALOG_ORIGIN, TransportPolicyError, CommandAuthorizationError,
                              require_origin, auth_url, is_oauth_callback)
from .security_body import (MAX_API_BYTES, MAX_AUTH_BYTES, MAX_MQTT_BYTES, MAX_JSON_DEPTH,
                            BoundedResponse, bounded_response, bounded_json_text, json_depth_guard)
from .security_session import PublicResolver, isolated_public_session

_MAX_HOPS = 5
_REDIRECTS = frozenset({301, 302, 303, 307, 308})


class _OAuthCallbackResponse:
    """A trusted auth-origin Location handed to the parser, not fetched."""

    status = 200
    headers = {}

    def __init__(self, source, callback):
        self.url = source
        self._callback = callback

    async def text(self):
        return f"href='{self._callback}'"


def refuse_redirect(response) -> None:
    if 300 <= response.status < 400:
        raise TransportPolicyError("hOn unexpected HTTP redirect blocked")


@asynccontextmanager
async def guarded_request(session, method: str, url, *, origin: str,
                          follow_get: bool = False, follow_post_get: bool = False,
                          manual: bool = False, allow_callback: bool = False, limit: int = MAX_AUTH_BYTES, **kwargs):
    """Same-origin, bounded redirect handling; never forward a POST body to a hop.

    Manual mode returns the immediate response for the existing OAuth browser-flow
    parser. Each subsequent request is independently validated. Only GET redirects
    and explicitly permitted POST->GET transitions can be followed.
    """
    method = method.upper()
    if method not in {"GET", "POST"}:
        raise TransportPolicyError("hOn unsupported HTTP method")
    for hop in range(_MAX_HOPS + 1):
        require_origin(url, origin)
        # No caller may opt back into redirects, change TLS or override the origin.
        kwargs["allow_redirects"] = False
        if any(key in kwargs for key in ("ssl", "proxy", "server_hostname", "auth")) or any(str(k).lower() == "host" for k in kwargs.get("headers", {})):
            raise TransportPolicyError("hOn unsafe request options")
        send = getattr(session, method.lower())
        async with send(url, **kwargs) as raw:
            response = bounded_response(raw, limit)
            if manual or raw.status not in _REDIRECTS:
                if not manual:
                    refuse_redirect(raw)
                yield response
                return
            location = raw.headers.get("Location")
            if not isinstance(location, str) or not location or hop >= _MAX_HOPS:
                raise TransportPolicyError("hOn invalid or excessive HTTP redirects")
            if allow_callback and method == "GET" and origin == AUTH_API and is_oauth_callback(location):
                yield _OAuthCallbackResponse(url, location)
                return
            if location.startswith("///") or location != location.strip() or any(ord(c) < 32 or ord(c) == 127 for c in location) or "\\" in location:
                raise TransportPolicyError("hOn invalid HTTP redirect")
            try:
                next_url = urljoin(str(url), location)
                supplied = urlsplit(location)
            except ValueError:
                raise TransportPolicyError("hOn invalid HTTP redirect") from None
            # Validate BEFORE exiting and certainly before making the next request.
            # Explicit absolute malformed references must not be normalized to safe.
            if supplied.scheme or supplied.netloc:
                require_origin(location if supplied.scheme else f"https:{location}", origin)
            require_origin(next_url, origin)
            if method == "GET" and follow_get:
                kwargs.pop("params", None)
            elif method == "POST" and follow_post_get and raw.status in {301, 302, 303}:
                method = "GET"
                # Never carry OTP, password, ViewState, URL parameters or headers
                # from a secret-bearing POST into a redirect.
                headers = kwargs.get("headers", {})
                kwargs = {"headers": {k: v for k, v in headers.items() if k.lower() == "user-agent"}}
                follow_get = True
            else:
                raise TransportPolicyError("hOn unexpected HTTP redirect blocked")
            url = next_url
    raise TransportPolicyError("hOn HTTP redirect limit exceeded")
