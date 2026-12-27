# SPDX-License-Identifier: AGPL-3.0-or-later
"""Localized compatibility text for the Casa WD extension.

Existing entities and diagnostic exports used the same localized labels
regardless of the Home Assistant language. Retain those values so existing
names and consumers do not change during a source migration. This dedicated
resource is nested under translations/ to keep it separate from the native
Home Assistant locale files. Protocol fields and entity IDs are not translated.

Load the small, packaged resource once at module import. Never perform file I/O
from an entity property or use a device/user supplied path. If packaging is
incomplete, prefer retaining integration functionality with English fallback
text and an explicit log warning over disabling the entire appliance.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from types import MappingProxyType

_LOGGER = logging.getLogger(__name__)
_MAX_RESOURCE_BYTES = 64 * 1024
_MAX_TEXT_LENGTH = 1024
_RESOURCE = Path(__file__).parent / "translations" / "casa_wd" / "it.json"


def _read_compatibility_texts():
    try:
        with _RESOURCE.open("rb") as handle:
            data = handle.read(_MAX_RESOURCE_BYTES + 1)
        if len(data) > _MAX_RESOURCE_BYTES:
            raise ValueError("Packaged WD translations exceed the size limit")
        texts = json.loads(data)
        if not isinstance(texts, dict) or not texts or any(
            type(key) is not str or not key or not key.isascii() or len(key) > 96
            or type(value) is not str or not value or len(value) > _MAX_TEXT_LENGTH
            for key, value in texts.items()
        ):
            raise ValueError("Packaged WD translations have an invalid format")
        return MappingProxyType(texts)
    except (OSError, ValueError, UnicodeError):
        _LOGGER.warning("Casa WD translations unavailable; using English fallback labels")
        return MappingProxyType({})


_COMPATIBILITY_TEXTS = _read_compatibility_texts()


def casa_wd_text(key: str, fallback: str) -> str:
    """Return a packaged localized label or the explicit English fallback."""
    return _COMPATIBILITY_TEXTS.get(key, fallback)
