# SPDX-License-Identifier: AGPL-3.0-or-later
"""Bounded response decoding; cap bytes and JSON nesting before parsing."""
from __future__ import annotations

import json
import aiohttp

from .security_origin import TransportPolicyError

MAX_API_BYTES = 16 * 1024 * 1024
MAX_AUTH_BYTES = 8 * 1024 * 1024
MAX_MQTT_BYTES = 256 * 1024
MAX_JSON_DEPTH = 64
def json_depth_guard(text: str, max_depth: int = MAX_JSON_DEPTH) -> None:
    """Linear pre-decode depth bound, respecting JSON string escapes."""
    depth = 0
    quoted = escaped = False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "[{":
            depth += 1
            if depth > max_depth:
                raise TransportPolicyError("hOn JSON nesting limit exceeded")
        elif char in "]}":
            depth -= 1
    # Malformed documents are rejected by the JSON parser.


def bounded_json_text(text: str):
    if len(text) > MAX_API_BYTES:
        raise TransportPolicyError("hOn JSON text size limit exceeded")
    json_depth_guard(text)
    return json.loads(text)


class BoundedResponse:
    """Stream decompressed bytes up to a cap; cache once for repeated JSON reads."""

    def __init__(self, response: aiohttp.ClientResponse, limit: int):
        self._response = response
        self._limit = limit
        self._body = None
        self._decoded = None
        self._has_json = False

    def __getattr__(self, name):
        return getattr(self._response, name)

    async def read(self) -> bytes:
        if self._body is None:
            length = self._response.content_length
            if length is not None and length > self._limit:
                raise TransportPolicyError("hOn HTTP response size limit exceeded")
            buffer = bytearray()
            async for chunk in self._response.content.iter_chunked(64 * 1024):
                if len(buffer) + len(chunk) > self._limit:
                    raise TransportPolicyError("hOn HTTP response size limit exceeded")
                buffer.extend(chunk)
            self._body = bytes(buffer)
        return self._body

    async def text(self, encoding=None, errors="strict") -> str:
        body = await self.read()
        return body.decode(encoding or self._response.charset or "utf-8-sig", errors=errors)

    async def json(self, *, encoding=None, content_type=None, **_):
        if not self._has_json:
            body = await self.read()
            # json.detect_encoding recognizes BOM/UTF16/UTF32 independently of HTTP
            # content-type. Explicit encoding (if supplied) keeps the caller contract.
            text = body.decode(encoding or json.detect_encoding(body))
            self._decoded = bounded_json_text(text)
            self._has_json = True
        return self._decoded


def bounded_response(response, limit=MAX_API_BYTES):
    # Only the actual network response needs streaming. Duck-typed offline fixtures
    # have already provided parsed bodies, not bytes from the network.
    return BoundedResponse(response, limit) if isinstance(response, aiohttp.ClientResponse) else response


