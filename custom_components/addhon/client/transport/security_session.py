# SPDX-License-Identifier: AGPL-3.0-or-later
"""Isolated anonymous sessions and public-address DNS policy."""
from __future__ import annotations

import ipaddress
from contextlib import asynccontextmanager

import aiohttp
from aiohttp.abc import AbstractResolver

class PublicResolver(AbstractResolver):
    """Filter the actual DNS answers used by aiohttp, not a pre-flight lookup."""

    def __init__(self):
        self._resolver = aiohttp.ThreadedResolver()

    async def resolve(self, host, port=0, family=0):
        addresses = await self._resolver.resolve(host, port, family)
        if not addresses:
            raise OSError("hOn no DNS addresses")
        for answer in addresses:
            try:
                address = ipaddress.ip_address(answer["host"])
                if address.version == 6 and address.ipv4_mapped is not None:
                    address = address.ipv4_mapped
                if not address.is_global or address.is_multicast or address.is_reserved:
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                raise OSError("hOn non-public DNS destination rejected") from None
        return addresses

    async def close(self):
        await self._resolver.close()


@asynccontextmanager
async def isolated_public_session(session):
    """Anonymous catalog traffic has no HA cookies/headers and filtered DNS."""
    if not isinstance(session, aiohttp.ClientSession):
        yield session  # offline transport double
        return
    resolver = PublicResolver()
    try:
        async with aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(resolver=resolver),
            cookie_jar=aiohttp.DummyCookieJar(),
            timeout=session.timeout,
            trust_env=False,
        ) as isolated:
            yield isolated
    finally:
        await resolver.close()


