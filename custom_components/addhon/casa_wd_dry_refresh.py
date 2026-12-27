# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read-only WD drying/i-Refresh presentation and an offline tuple prototype.

This module has no HA, command, buffer, builder, or transport imports.  The
diagnostic consumes the *per-category* sanitised catalogue projection; it never
presents a manual duration as a verified remote value.  The separate preview
accepts explicit, schema-bound OFF/AU/timer evidence from an offline fixture.
There are deliberately NO production mappings, setters or calls to start.

A valid offline tuple is not a validated physical option.  The installed
addhOn builder coordinates dryLevel/dryTime/dryTimeMM/dryProgFlag differently
for WD vs TD, and programRules may change the domains.  Replay of rule-driven
categories on a detached engine, evidence from a physical machine, and a
separate integration/authorization review remain necessary before any write.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import hashlib
import json
import re
from collections.abc import Mapping

from .casa_wd_locale import casa_wd_text
CASA_DRY_MODEL = "HWD100BD1499U1NI"
_MANUAL_TIMES = (30, 60, 90, 120, 150, 180, 210)
# Only two reviewed pilot category layouts; the actual mixed category has
# rules, so it remains blocked until there is a verified offline replay.
_PILOTS = {"hqd_dry", "hqd_cottons"}
_CORE_DRY_FIELDS = frozenset({"dryLevel", "dryTime", "dryTimeMM"})
_DRY_FIELDS = _CORE_DRY_FIELDS | {"dryOption", "dryProgFlag", "programType"}
_REFRESH_LABELS = {
    "h1": (casa_wd_text("refresh.label.h1", "H1 - Wool"), 38),
    "h2": (casa_wd_text("refresh.label.h2", "H2 - Shirts"), 38),
    "h3": (casa_wd_text("refresh.label.h3", "H3 - Cotton"), 48),
}
_NUMBER = re.compile(r"[0-9]{1,16}(?:\.[0-9]{1,12})?\Z")
_SLUG = re.compile(r"(?:hqd|iot)_[a-z0-9_]{1,80}\Z")


def _scope(data, projection) -> bool:
    """Only the exact appliance and the catalogue's affirmative remote metadata.

    The latter is NOT actual remote authorization; this module never tests
    authorization or allows a remote operation. No favourite or merged union
    schema can act as a substitute for the audited category projection.
    """
    if not isinstance(data, Mapping) or not isinstance(projection, Mapping):
        return False
    category = projection.get("category")
    return (
        data.get("model") == CASA_DRY_MODEL
        and data.get("type") == "WD"
        and projection.get("platform") == "HQD"
        and type(category) is str
        and _SLUG.fullmatch(category) is not None
        and projection.get("remote_visible") is True
        and projection.get("remote_actionable") is True
        and isinstance(projection.get("parameters"), Mapping)
    )


def _node(params, field):
    p = params.get(field)
    return p if isinstance(p, Mapping) else {}


def _decimal(value):
    """Bounded, exact non-negative schema numerics; never bool(), float() coercion."""
    if type(value) not in (str, int, float):
        return None
    s = str(value)
    if not _NUMBER.fullmatch(s):
        return None
    n = Decimal(s)
    return n if n.is_finite() else None


def _settable(node):
    if (
        node.get("group") != "parameters"
        or node.get("settable") is not True
        or node.get("domain_complete") is not True
    ):
        return False
    if node.get("typology") == "enum":
        values = node.get("enum")
        return (
            type(values) is list and 2 <= len(values) <= 128
            and all(type(v) in (str, int, float) for v in values)
            and all(type(v) is not str or 0 < len(v) <= 40 for v in values)
            and len({str(v) for v in values}) == len(values)
        )
    if node.get("typology") == "range":
        lo, hi, step = (_decimal(node.get(k)) for k in ("min", "max", "step"))
        return (
            None not in (lo, hi, step)
            and step > 0
            and hi >= lo + step
        )
    return False


def _numeric_settable(node):
    if not _settable(node):
        return False
    if node.get("typology") == "enum":
        values = [_decimal(v) for v in node["enum"]]
        return all(v is not None for v in values) and len(set(values)) >= 2
    return True


def _accepts(node, value: str) -> bool:
    """Check a canonical numeric fixture value on the declared/rule-safe domain."""
    n = _decimal(value)
    if type(value) is not str or n is None or not _numeric_settable(node):
        return False
    if node["typology"] == "enum":
        values = node["enum"]
        return value in {str(v) for v in values}
    lo, hi, step = (_decimal(node[k]) for k in ("min", "max", "step"))
    return lo <= n <= hi and (n - lo) % step == 0


def _fixed_value(node):
    if (
        node.get("typology") != "fixed"
        or node.get("settable") is not False
        or node.get("domain_complete") is not True
        or node.get("group") not in {"parameters", "ancillaryParameters"}
    ):
        return None
    return node.get("fixed_value")


def _rules_empty(projection) -> bool:
    """Conservative pilot. Any rule, even an apparently unrelated one, needs replay.

    A digest of target names alone is NOT equivalent to an empty rule set.
    """
    rules = projection.get("rules")
    return isinstance(rules, Mapping) and rules.get("complete") is True and all(
        type(rules.get(key)) is list and not rules[key]
        for key in ("targets", "triggers", "branches")
    )


def _pilot_status(data, projection) -> str:
    if not _scope(data, projection):
        return "outside_scope"
    category = projection["category"]
    if category not in _PILOTS:
        return "not_pilot_category"
    params = projection["parameters"]
    if not all(_numeric_settable(_node(params, k)) for k in _CORE_DRY_FIELDS):
        return "dependency_domain_unconfirmed"
    # This agrees with the observed dry-only and cotton schema shapes.
    ptype = _fixed_value(_node(params, "programType"))
    flag = _node(params, "dryProgFlag")
    if category == "hqd_dry":
        if ptype != "D" or "dryOption" in params:
            return "category_schema_changed"
        if _decimal(_fixed_value(flag)) != Decimal(1):
            return "fixed_flag_unconfirmed"
    else:
        if ptype not in ("W", "WD", "W+D", "W+D+S"):
            return "category_schema_changed"
        if not all(_numeric_settable(_node(params, k)) for k in ("dryOption", "dryProgFlag")):
            return "dependency_domain_unconfirmed"
        if not all(_accepts(flag, code) for code in ("0", "1")):
            return "derived_flag_domain_unconfirmed"
    if not _rules_empty(projection):
        return "rules_require_replay"
    return "mapping_required"


def dry_refresh_diagnostics(data, projection):
    """A bounded user-facing, read-only category summary, or None outside scope.

    Catalogue-domain labels are not new choices: the existing native select
    remains the only control. They are the intersection with actual admitted
    h1/h2/h3 and do not claim remote authorization or duration write support.
    """
    if not _scope(data, projection):
        return None
    params = projection["parameters"]
    if projection["category"] == "hqd_i_refresh":
        level = _node(params, "dryLevel")
        choices = []
        if _settable(level) and level.get("typology") == "enum":
            actual = level["enum"]
            # Keep actual codes, never append a manual-only option.
            for code, (label, minutes) in _REFRESH_LABELS.items():
                if code in actual:
                    choices.append(
                        {"catalogue_value": code, "label": label, "manual_nominal_minutes": minutes}
                    )
        return {
            "kind": "i_refresh",
            "level_labels": choices,
            "status": "catalogue_labels_only" if choices else "domain_unconfirmed",
            "duration_mapping_verified": False,
            "physical_write_enabled": False,
        }
    candidate = all(_numeric_settable(_node(params, k)) for k in _CORE_DRY_FIELDS)
    return {
        "kind": "drying",
        "schema_candidate": candidate,
        "manual_device_timer_minutes": list(_MANUAL_TIMES) if candidate else [],
        "manual_device_modes": ["off", "automatic", "timed"] if candidate else [],
        "status": _pilot_status(data, projection),
        "mapping_verified": False,
        "physical_write_enabled": False,
    }


def drying_schema_fingerprint(data, projection) -> str | None:
    """Bind the offline fixture to the exact dry-related schema.

    No security claim is made for a fingerprint or caller-supplied evidence. It
    only prevents silently reusing examples after a schema changes. The input
    is the allowlisted capability projection, never a raw cloud payload.
    """
    if _pilot_status(data, projection) != "mapping_required":
        return None
    try:
        # Validate/serialize only relevant descriptor keys, not live values;
        # the capability helper strips unbounded or non-scalar schema content.
        fields = {}
        for k in sorted(_DRY_FIELDS):
            node = _node(projection["parameters"], k)
            if node:
                fields[k] = {
                    n: node[n] for n in (
                        "group", "typology", "settable", "domain_complete", "enum",
                        "min", "max", "step", "default", "fixed_value",
                    ) if n in node
                }
        encoded = json.dumps(
            [CASA_DRY_MODEL, "WD", projection["platform"], projection["category"], fields],
            sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode()
        if len(encoded) > 24_000:
            return None
        return hashlib.sha256(encoded).hexdigest()
    except (TypeError, ValueError, RecursionError, OverflowError):
        return None


@dataclass(frozen=True)
class DryCase:
    """One explicit, whole-mode tuple from a detached fixture; never auto-generated."""
    mode: str
    minutes: int | None
    fields: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class OfflineDryMapping:
    """Caller-supplied evidence for a simulation, not physical authorization.

    No instance is provided in production. Synthetic cases in tests are
    labelled and cannot be interpreted as measured Haier mappings.
    """
    model: str
    category: str
    fingerprint: str
    evidence_ref: str
    cases: tuple[DryCase, ...]


def _choice(mode, minutes):
    return type(mode) is str and (
        (mode in ("off", "automatic") and minutes is None)
        or (mode == "timed" and type(minutes) is int and minutes in _MANUAL_TIMES)
    )


def _validate_case(projection, case):
    if type(case) is not DryCase or not _choice(case.mode, case.minutes):
        return None
    params = projection["parameters"]
    drying_only = projection["category"] == "hqd_dry"
    required = _CORE_DRY_FIELDS if drying_only else _CORE_DRY_FIELDS | {"dryOption"}
    if (
        type(case.fields) is not tuple
        or len(case.fields) != len(required)
        or any(
            type(pair) is not tuple or len(pair) != 2
            or type(pair[0]) is not str or type(pair[1]) is not str
            for pair in case.fields
        )
    ):
        return None
    values = dict(case.fields)
    # This rejects duplicate, missing, arbitrary and derived flag fields alike.
    if set(values) != required or not all(
        _accepts(_node(params, k), v) for k, v in values.items()
    ):
        return None
    level, time, time_mm = (_decimal(values[k]) for k in ("dryLevel", "dryTime", "dryTimeMM"))
    # Constraints proven by this version's software serializer, not a duration
    # mapping.  We never equate the raw time/MM with the human duration.
    if case.mode == "off":
        if drying_only or any(v != 0 for v in (level, time, time_mm)):
            return None
    elif case.mode == "automatic":
        if level <= 0 or time != 0 or time_mm != 0:
            return None
    elif time <= 0 or (not drying_only and level > 0):
        # Non-D _apply_dry_mode would rewrite a positive time+level pair to AU.
        return None

    # Computed by addhOn on HQD WD, not a parameter that the preview would stage.
    expected_flag = "1" if (level > 0 or time > 0) else "0"
    flag = _node(params, "dryProgFlag")
    if drying_only:
        if _decimal(_fixed_value(flag)) != _decimal(expected_flag):
            return None
    elif not _accepts(flag, expected_flag):
        return None
    return values, expected_flag


def preview_drying(data, projection, mode, minutes=None, mapping=None):
    """Validate a complete *hypothetical* tuple offline, never apply it.

    No values are returned for unknown, stale, malformed, mismatched, partial
    or rule-driven inputs. Success is a local simulation, not 'supported' or
    'available' in HA. No function in this module accepts a command or entity.
    """
    def reject(why):
        return {"status": why, "physical_write_enabled": False}

    status = _pilot_status(data, projection)
    if status != "mapping_required":
        return reject(status)
    if not _choice(mode, minutes):
        return reject("invalid_human_choice")
    fingerprint = drying_schema_fingerprint(data, projection)
    if fingerprint is None:
        return reject("schema_unusable")
    if mapping is None:
        return reject("mapping_required")
    if (
        type(mapping) is not OfflineDryMapping
        or mapping.model != CASA_DRY_MODEL
        or mapping.category != projection["category"]
        or mapping.fingerprint != fingerprint
        or type(mapping.evidence_ref) is not str
        or not 1 <= len(mapping.evidence_ref.strip()) <= 160
        or type(mapping.cases) is not tuple
        or not 1 <= len(mapping.cases) <= len(_MANUAL_TIMES) + 2
    ):
        return reject("mapping_mismatch")
    cases = {}
    seen_values = set()
    for case in mapping.cases:
        validated = _validate_case(projection, case)
        if validated is None:
            return reject("tuple_unconfirmed")
        values, flag = validated
        key = (case.mode, case.minutes)
        value_key = tuple(sorted(values.items()))
        if key in cases or value_key in seen_values:
            return reject("ambiguous_mapping")
        seen_values.add(value_key)
        cases[key] = (values, flag)
    selected = cases.get((mode, minutes))
    if selected is None:
        return reject("choice_not_correlated")
    values, flag = selected
    return {
        "status": "offline_tuple_only",
        "mode": mode,
        "minutes": minutes,
        "modeled_fields": dict(values),
        "expected_builder_flag": flag,
        "physical_write_enabled": False,
    }
