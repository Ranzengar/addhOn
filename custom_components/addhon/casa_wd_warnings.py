# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read-only evidence for semantic validation of Haier WD warning candidates.

No warning polarity has been verified on the exact model. No binary problem
sensor, notification or write is enabled by this module. The code only exposes
bounded scalars with the same cloud provenance gate as the v1 raw readings.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from types import MappingProxyType

from .casa_wd_locale import casa_wd_text
from .casa_wd_diagnostics import (
    _HonCasaWdDiagnostic,
    _timestamp,
    _number,
    observed_attribute,
    supports_model,
)

WARNING_CANDIDATES = ("detWarn", "softWarn")
# A recent receipt is a useful correlation sample, NOT a liveness guarantee.
# HonAttribute.received_at advances when the value changes, not each poll.
# This conservative window applies only to prospective derived warnings, never
# to v1 telemetry. It must not be increased to turn stale data into "OK".
CORRELATION_WINDOW = timedelta(minutes=15)
# Deliberately empty and immutable. A future release must include evidence of
# both normal/problem states on this model before adding a mapping here.
VALIDATED_WARNING_CODES = MappingProxyType({})


def warning_evidence(data, field, now=None):
    """Last confirmed receipt and suitability for a correlation observation.

    Does not treat an unchanged old reading as fresh or lack of a receipt as
    "no warning". No polling, history buffers or unbounded state attributes.
    """
    if field not in WARNING_CANDIDATES or not supports_model(data):
        return {"status": "not_observed"}
    value, at, via = observed_attribute(data, field)
    # For potential semantic decoding insist on the original nested shadow
    # value as well: some driver conversions normalize numeric tokens.
    # A missing nested value remains unknown here; the v1 raw sensor still has
    # its existing flattened fallback.
    attributes = data.get("attributes")
    parameters = attributes.get("parameters") if isinstance(attributes, Mapping) else None
    attribute = parameters.get(field) if isinstance(parameters, Mapping) else None
    original = _number(getattr(attribute, "_value", None))
    if original is None or value is None or original != _number(value):
        return {"status": "not_observed"}
    if observed_attribute(data, field) != (value, at, via):
        return {"status": "not_observed"}
    value = original
    stamp = _timestamp(at)
    now = datetime.now(timezone.utc) if now is None else _timestamp(now)
    if value is None or stamp is None:
        return {"status": "not_observed"}
    # A clock moving backwards is not proof of a recent observation.
    if now is None or stamp > now:
        status = "clock_unverified"
    elif now - stamp > CORRELATION_WINDOW:
        status = "historical"
    else:
        status = "recent_change"
    return {"status": status, "raw": value, "received_at": at, "received_via": via}


def _decode_verified_sample(sample, codes):
    """Pure future behavior, tested using synthetic mappings only.

    Require an explicit known normal and problem mapping with genuine bool
    values. Do not silently coerce arbitrary numerics or fill missing values.
    """
    if not isinstance(sample, Mapping) or sample.get("status") != "recent_change":
        return None
    if not isinstance(codes, Mapping) or not codes:
        return None
    if any(type(key) is not int or type(value) is not bool for key, value in codes.items()):
        return None
    if set(codes.values()) != {False, True}:
        return None
    raw = sample.get("raw")
    # HonAttribute converts numeric codes to floats. Only exact whole values
    # matching this field's validated map can be interpreted.
    if type(raw) not in (int, float) or raw not in codes:
        return None
    return codes[raw]


def verified_warning(data, field, now=None):
    """Unknown until a future version supplies exact model-specific proof."""
    if field not in WARNING_CANDIDATES or not supports_model(data):
        return None
    return _decode_verified_sample(warning_evidence(data, field, now), VALIDATED_WARNING_CODES.get(field))


class HonCasaWdWarningEvidenceSensor(_HonCasaWdDiagnostic):
    """Observational diagnostic, not a sensor indicating a real problem."""

    def __init__(self, coordinator, appliance_id):
        super().__init__(
            coordinator, appliance_id, "warning_evidence",
            casa_wd_text("name.warning_evidence", "Dosing warning verification"), "mdi:clipboard-pulse-outline", True,
        )

    @property
    def native_value(self):
        if not self.available:
            return None
        # The state is about the integration, not the contents of the reservoir.
        return casa_wd_text("warning.state.unverified", "mapping_unverified") if not VALIDATED_WARNING_CODES else casa_wd_text("warning.state.partial", "mapping_partial")

    @property
    def extra_state_attributes(self):
        if not self.available:
            return {}
        now = datetime.now(timezone.utc)
        return {
            "interpretation": casa_wd_text("warning.interpretation", "Raw codes, not reservoir levels; no active warning inferred"),
            "correlation_window_minutes": int(CORRELATION_WINDOW.total_seconds() // 60),
            "receipt_meaning": casa_wd_text("warning.receipt_meaning", "Last change received from cloud, not last poll"),
            "candidates": {
                field: {
                    **warning_evidence(self._appliance_data, field, now),
                    "mapping_verified": field in VALIDATED_WARNING_CODES,
                    "problem": verified_warning(self._appliance_data, field, now),
                }
                for field in WARNING_CANDIDATES
            },
        }


def create_casa_wd_warning_sensors(coordinator, appliance_id, data):
    return [HonCasaWdWarningEvidenceSensor(coordinator, appliance_id)] if supports_model(data) else []
