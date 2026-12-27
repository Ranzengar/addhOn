# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read-only local schema diagnostics for audited Haier WD/addhOn 5.32.0.

No calls to cloud, setters, rule execution, or pending buffer mutation. Schema
values are not live readings or authorization. One optional native entity has
size-bounded attributes to avoid flooding Recorder.
"""
from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
import json
import re

from .casa_wd_locale import casa_wd_text
from .casa_wd_diagnostics import _HonCasaWdDiagnostic
from .client.engine.parameter.base import HonParameter
from .client.engine.parameter.fixed import HonParameterFixed
from .const import APPLIANCE_WD, PROGRAM_PENDING_STORE

MODEL = "HWD100BD1499U1NI"
PROJECTION_VERSION = "0.2.1"

# Exact audited catalogue allowlists; no custom names or favourite IDs.
AUDITED_CATEGORIES = frozenset((
    'hqd_20_degrees',
    'hqd_autoclean',
    'hqd_babycare',
    'hqd_checkup',
    'hqd_cottons',
    'hqd_delicate',
    'hqd_dry',
    'hqd_duvet',
    'hqd_eco_40_60_degrees',
    'hqd_handwash_wool',
    'hqd_i_refresh',
    'hqd_mix',
    'hqd_quick_15',
    'hqd_rapid_wash_and_dry',
    'hqd_rinse',
    'hqd_shirts',
    'hqd_smart',
    'hqd_spin',
    'hqd_sport',
    'hqd_super_fast',
    'hqd_synthetic_and_coloured',
    'iot_dry_cotton_dry',
    'iot_wash_anti_mites',
    'iot_wash_anti_odor',
    'iot_wash_ariel_clean_cycle',
    'iot_wash_ariel_cold_cycle',
    'iot_wash_ariel_fresh_cycle',
    'iot_wash_baby_sanitizer',
    'iot_wash_backpacks',
    'iot_wash_bathrobe',
    'iot_wash_bed_linen',
    'iot_wash_bleaching',
    'iot_wash_blood_stains',
    'iot_wash_cashmere',
    'iot_wash_chocolate_stains',
    'iot_wash_cold_wash',
    'iot_wash_colored',
    'iot_wash_colored_anti_stain',
    'iot_wash_colored_delicate',
    'iot_wash_coloured',
    'iot_wash_cotton',
    'iot_wash_cuddly_toys',
    'iot_wash_curtains',
    'iot_wash_dark',
    'iot_wash_dash_clean_cycle',
    'iot_wash_dash_cold_cycle',
    'iot_wash_dash_fresh_cycle',
    'iot_wash_delicate',
    'iot_wash_delicate_antiallergy',
    'iot_wash_delicate_colors',
    'iot_wash_delicate_dark',
    'iot_wash_delicate_tablecloths',
    'iot_wash_delicate_whites',
    'iot_wash_denim_jeans',
    'iot_wash_diving_suits',
    'iot_wash_down_jackets',
    'iot_wash_fruit_stains',
    'iot_wash_handwash',
    'iot_wash_handwash_colored',
    'iot_wash_handwash_dark',
    'iot_wash_lingerie',
    'iot_wash_masks_refresh',
    'iot_wash_masks_sanification',
    'iot_wash_mats',
    'iot_wash_men_s_trousers',
    'iot_wash_mixed',
    'iot_wash_new_clothes',
    'iot_wash_perfect_white',
    'iot_wash_pets',
    'iot_wash_pets_hair_removal',
    'iot_wash_pets_odours_stains_removal',
    'iot_wash_quick_drum_cleaner',
    'iot_wash_rapid_14',
    'iot_wash_rapid_30',
    'iot_wash_rapid_44',
    'iot_wash_rapid_59',
    'iot_wash_resistant_colored',
    'iot_wash_resistant_dark',
    'iot_wash_resistant_whites',
    'iot_wash_rinse',
    'iot_wash_silk',
    'iot_wash_ski_suit',
    'iot_wash_spin',
    'iot_wash_sport',
    'iot_wash_swimsuits_and_bikinis',
    'iot_wash_synthetic',
    'iot_wash_tablecloths',
    'iot_wash_technical_fabrics',
    'iot_wash_technical_jackets',
    'iot_wash_tennis_tie_break',
    'iot_wash_trainers',
    'iot_wash_whites',
    'iot_wash_wine_stains',
    'iot_wash_wool',
))

AUDITED_FIELDS = frozenset((
    'airWashPara1',
    'airWashPara10',
    'airWashPara11',
    'airWashPara12',
    'airWashPara13',
    'airWashPara14',
    'airWashPara15',
    'airWashPara16',
    'airWashPara17',
    'airWashPara18',
    'airWashPara19',
    'airWashPara2',
    'airWashPara20',
    'airWashPara21',
    'airWashPara22',
    'airWashPara23',
    'airWashPara24',
    'airWashPara25',
    'airWashPara26',
    'airWashPara27',
    'airWashPara28',
    'airWashPara29',
    'airWashPara3',
    'airWashPara30',
    'airWashPara31',
    'airWashPara32',
    'airWashPara33',
    'airWashPara34',
    'airWashPara35',
    'airWashPara36',
    'airWashPara37',
    'airWashPara38',
    'airWashPara39',
    'airWashPara4',
    'airWashPara40',
    'airWashPara5',
    'airWashPara6',
    'airWashPara7',
    'airWashPara8',
    'airWashPara9',
    'antiAllergyStatus',
    'antiWrinkle',
    'autoDetergentStatus',
    'autoDisinfectantStatus',
    'autoSoftenerStatus',
    'cloudProgId',
    'cloudProgSrc',
    'creaseResistSoakStatus',
    'delayStatus',
    'delayTime',
    'detergentBStatus',
    'dryLevel',
    'dryOption',
    'dryProgFlag',
    'dryTime',
    'dryTimeMM',
    'dryType',
    'energyLabel',
    'energySavingStatus',
    'haier_ConstantTempStatus',
    'haier_MainWashRotateTime',
    'haier_MainWashSpeed',
    'haier_MainWashStopTime',
    'haier_MainWashWaterLevel',
    'haier_RinseRotateTime',
    'haier_RinseSpeed',
    'haier_RinseStopTime',
    'haier_SoakPrewashRotateTime',
    'haier_SoakPrewashSelection',
    'haier_SoakPrewashSpeed',
    'haier_SoakPrewashStopTime',
    'haier_SoakPrewashTemperature',
    'haier_SoakPrewashTime',
    'highWaterLevelStatus',
    'intelligenceStatus',
    'liquidDetergentDose',
    'lockStatus',
    'mainWashTime',
    'nightWashStatus',
    'operationName',
    'permanentPressStatus',
    'powderDetergentDose',
    'prCode',
    'prPosition',
    'programCluster',
    'programFamily',
    'programIntensity',
    'programRules',
    'programType',
    'purifiedWashStatus',
    'remainingTime',
    'remoteActionable',
    'remoteVisible',
    'rinseIterationTime',
    'rinseIterations',
    'soakWashStatus',
    'speedUpStatus',
    'spinSpeed',
    'steamType',
    'strongStatus',
    'suggestedLoadD',
    'suggestedLoadW',
    'suggestedLoadWD',
    'temp',
    'tempContribution',
    'texture',
    'uvSterilizationStatus',
    'voiceStatus',
    'washerDryIntensity',
    'weight',
))

_STANDARD_FIELDS = frozenset({
    "temp", "spinSpeed", "mainWashTime", "rinseIterations", "delayTime",
    "dryLevel", "haier_SoakPrewashSelection",
})
_AUTODOSE_FIELDS = frozenset({"autoDetergentStatus", "autoSoftenerStatus"})
_COUPLED_FIELDS = frozenset({"delayStatus", "dryOption", "dryProgFlag", "dryTime", "dryTimeMM"})
_METADATA_FIELDS = frozenset({
    "energyLabel", "programCluster", "programFamily", "remainingTime",
    "cloudProgId", "cloudProgSrc", "prCode", "prPosition", "operationName",
    "programType", "remoteVisible", "remoteActionable", "programRules",
})
_WITHHELD_DOMAINS = frozenset({
    "cloudProgId", "cloudProgSrc", "prCode", "prPosition", "operationName",
    "programCluster", "programFamily", "programRules",
})
_GROUPS = frozenset({"parameters", "ancillaryParameters", "remainingTimes"})
_SEMANTIC_CODES = {
    "dryLevel": frozenset({"h1", "h2", "h3"}),
    "programType": frozenset({"D", "W", "WD", "W+D", "W+D+S", "W+S", "S"}),
}
# The model manual documents the H1/H2/H3 labels. Recognise only the exact
# upper-case variants in the i-Refresh category; their presence, spelling and
# admissibility must still come from the raw schema. Never case-fold the wire
# values or interpret a timer programme's arbitrary tokens as i-Refresh.
_REFRESH_LEVEL_LABEL_CODES = {
    "h1": "h1", "h2": "h2", "h3": "h3",
    "H1": "h1", "H2": "h2", "H3": "h3",
}
_NUMERIC = re.compile(r"[+-]?[0-9]{1,7}(?:\.[0-9]{1,6})?\Z")
_MAX_NUMBER = Decimal("1000000")
_MAX_ENUM = 128
_MAX_ENUM_TEXT = 2048
_MAX_SCHEMA_NODES = 256
_MAX_RULE_VISITS = 2500
_MAX_RULE_BRANCHES = 256
_MAX_RULE_DEPTH = 8
_MAX_STATE_BYTES = 14500
_MAX_EXPORT_BYTES = 2_500_000
_CORE_OPTIONS = (
    "autoDetergentStatus", "autoSoftenerStatus", "dryLevel", "dryTime", "dryTimeMM",
    "dryOption", "dryProgFlag", "delayTime", "delayStatus",
)


def supports_capabilities(data):
    """Check exact model and type in both HA snapshot and appliance."""
    try:
        if not isinstance(data, Mapping):
            return False
        app = data.get("appliance")
        return (
            data.get("type") == APPLIANCE_WD
            and data.get("model") == MODEL
            and getattr(app, "appliance_type", None) == APPLIANCE_WD
            and getattr(app, "model_name", None) == MODEL
        )
    except Exception:  # noqa: BLE001
        return False


def _catalog(data):
    if not supports_capabilities(data):
        return None, {}
    commands = getattr(data["appliance"], "commands", None)
    if not isinstance(commands, dict):
        return None, {}
    command = commands.get("startProgram")
    categories = getattr(command, "categories", None)
    if not isinstance(categories, dict) or len(categories) > _MAX_SCHEMA_NODES:
        return None, {}
    return command, categories


def _get_category(categories, code):
    if not isinstance(code, str) or code not in AUDITED_CATEGORIES:
        return None
    category = categories.get(code)
    # No saved favourites, even if they somehow share a catalogue slug.
    if category is None or getattr(category, "is_favourite", None) is not False:
        return None
    params = getattr(category, "parameters", None)
    if not isinstance(params, dict) or len(params) > _MAX_SCHEMA_NODES:
        return None
    return category


def _numeric(value):
    """Finite bounded Decimal without implicit coercion."""
    if type(value) not in (str, int, float):
        return None
    if isinstance(value, str) and len(value) > 16:
        return None
    if isinstance(value, int) and not (-1000000 <= value <= 1000000):
        return None
    text = str(value)
    if not _NUMERIC.fullmatch(text):
        return None
    n = Decimal(text)
    return n if abs(n) <= _MAX_NUMBER else None


def _decimal_json(value):
    return int(value) if value == value.to_integral_value() else float(value)


def _token(field, value, *, category=None):
    """Raw enum/fixed token: audited bounded numerics or explicit codes only."""
    if field in _WITHHELD_DOMAINS or type(value) not in (str, int, float):
        return None
    if type(value) is str and len(value) > 16:
        return None
    if isinstance(value, str) and value in _SEMANTIC_CODES.get(field, ()):
        return value
    if category == "hqd_i_refresh" and field == "dryLevel" and type(value) is str:
        if value in _REFRESH_LEVEL_LABEL_CODES:
            return value
    return str(value) if _numeric(value) is not None else None


def _binary_flag(value):
    n = _numeric(value)
    return bool(n) if n in (Decimal(0), Decimal(1)) else None


def _metadata_flag(category, field):
    p = category.parameters.get(field)
    if not isinstance(p, HonParameterFixed) or p.typology != "fixed" or p.group not in _GROUPS:
        return None
    node = p.schema_node
    if not isinstance(node, Mapping) or node.get("typology") != "fixed":
        return None
    flag = _binary_flag(node.get("fixedValue"))
    ancillary = getattr(category, "ancillary_group", None)
    if isinstance(ancillary, Mapping) and field in ancillary:
        other = ancillary[field]
        if (
            p.group != "ancillaryParameters" or not isinstance(other, Mapping)
            or other.get("typology") != "fixed"
            or _binary_flag(other.get("fixedValue")) is not flag
        ):
            return None
    return flag


def _role(field):
    if field in _STANDARD_FIELDS:
        return "native"
    if field in _AUTODOSE_FIELDS:
        return "staged_autodose_unverified"
    if field in _COUPLED_FIELDS:
        return "coupled_read_only"
    if field in _METADATA_FIELDS:
        return "metadata_read_only"
    if field.startswith("airWashPara"):
        return "irefresh_internal_read_only"
    return "internal_read_only"


def _enum_format(value):
    # Only emit labels for these exact, boundedly inspected container shapes.
    return {str: "pipe", list: "list", tuple: "tuple"}.get(type(value), "unsupported")


def _enum_values(field, value, *, category=None):
    """Read a declared scalar enum, preserving raw order and token spelling.

    The installed engine's schema reads lists as well as (rare) pipe strings
    (commands.py:_energy_label, HonParameter.schema_node). A tuple is accepted
    as a local sequence representation. Do not iterate arbitrary containers,
    append a missing default, split a token inside a native list or infer a
    range. Preserve the existing diagnostic string-token contract; callers can
    use the associated scalar type metadata to distinguish raw number/string.
    """
    if type(value) is str:
        if len(value) > _MAX_ENUM_TEXT:
            return None
        pieces = value.split("|")
    elif type(value) in (list, tuple):
        pieces = value
    else:
        return None
    if len(pieces) > _MAX_ENUM or not pieces:
        return None
    cleaned = [_token(field, v, category=category) for v in pieces]
    # Match the old total text bound for arrays as well, including delimiters.
    # Reject the entire enum on any invalid/private value; no partial choices.
    if any(v is None for v in cleaned) or sum(map(len, cleaned)) + len(cleaned) - 1 > _MAX_ENUM_TEXT:
        return None
    # The engine uses string tokens, and its enum setter may compare on
    # normalized casing (rules.py:_apply_enum). Do not advertise potentially
    # ambiguous duplicates (1 and '1', h1 and H1) as distinct choices.
    identities = [
        _REFRESH_LEVEL_LABEL_CODES.get(v, v) if category == "hqd_i_refresh"
        and field == "dryLevel" else v for v in cleaned
    ]
    if len(set(identities)) != len(identities):
        return None
    return cleaned


def _domain(field, node, typology, *, category=None):
    result = {"typology": typology, "domain_complete": False}
    if field in _WITHHELD_DOMAINS:
        return {**result, "withheld": True}
    if typology == "fixed":
        value = _token(field, node.get("fixedValue"), category=category)
        result["fixed_value"] = value
        result["domain_complete"] = value is not None and node.get("defaultValue") in (None, "")
    elif typology == "enum":
        raw_values = node.get("enumValues")
        result["enum_format"] = _enum_format(raw_values)
        values = _enum_values(field, raw_values, category=category)
        default = node.get("defaultValue")
        safe_default = _token(field, default, category=category)
        result["default"] = safe_default
        if safe_default is not None:
            result["default_value_type"] = type(default).__name__
        if values is not None:
            result["enum"] = values
            if type(raw_values) in (list, tuple):
                # All entries passed the exact scalar type allowlist in _token.
                result["enum_value_types"] = [type(v).__name__ for v in raw_values]
            if category == "hqd_i_refresh" and field == "dryLevel":
                result["enum_label_codes"] = [_REFRESH_LEVEL_LABEL_CODES.get(v) for v in values]
            # Engine may append missing default; flag instead of inventing choices.
            result["domain_complete"] = (
                (default in (None, "") or safe_default in values)
                and node.get("fixedValue") in (None, "")
            )
    elif typology == "range":
        lo, hi, step = (_numeric(node.get(k)) for k in (
            "minimumValue", "maximumValue", "incrementValue",
        ))
        default = node.get("defaultValue")
        safe_default = _numeric(default)
        result["default"] = _decimal_json(safe_default) if safe_default is not None else None
        if lo is not None and hi is not None and step is not None and lo <= hi and step > 0:
            result.update(min=_decimal_json(lo), max=_decimal_json(hi), step=_decimal_json(step))
            result["domain_complete"] = (
                node.get("fixedValue") in (None, "")
                and (
                    default in (None, "") or safe_default is not None
                    and lo <= safe_default <= hi and (safe_default - lo) % step == 0
                )
            )
    return result


def _parameter(field, param, *, category=None):
    # Raw schema_node, NOT mutable values/min/max or fallback zero.
    bad = {"role": _role(field), "typology": "unknown", "settable": None,
           "domain_complete": False, "group": None}
    if not isinstance(param, HonParameter):
        return bad
    group, typology, node = param.group, param.typology, param.schema_node
    if (
        group not in _GROUPS or typology not in ("fixed", "range", "enum")
        or not isinstance(node, Mapping) or node.get("typology") != typology
    ):
        return bad
    row = _domain(field, node, typology, category=category)
    row.update(role=_role(field), group=group, settable=typology in ("range", "enum"))
    return row


def _rule_sources(category):
    """Collect typed AND typology-less rules (not only parsed rule_targets)."""
    result, complete = [], True
    for field, p in category.parameters.items():
        if isinstance(p, HonParameter) and p.category == "rule":
            if field == "programRules":
                result.append(p.schema_node)
            else:
                complete = False
        elif field == "programRules":
            complete = False
            if isinstance(p, HonParameter):
                result.append(p.schema_node)
    raw_data = getattr(category, "data", None)
    ancillary = getattr(category, "ancillary_group", None)
    if not isinstance(raw_data, Mapping):
        complete = False
    if ancillary is not None and not isinstance(ancillary, Mapping):
        complete = False
    for container in (raw_data, ancillary):
        if not isinstance(container, Mapping):
            continue
        if len(container) > _MAX_SCHEMA_NODES:
            complete = False
            continue
        for key, node in container.items():
            if key == "programRules":
                if isinstance(node, Mapping):
                    result.append(node)
                else:
                    complete = False
            elif isinstance(node, Mapping) and node.get("category") == "rule":
                complete = False
    return result, complete


class _RuleProjector:
    """Bounded raw branch parser mirroring HonRuleSet structure, never execute."""
    def __init__(self, category=None):
        self.category = category
        self.complete = True
        self.targets = set()
        self.triggers = set()
        self.branches = {}
        self.visits = 0

    def _visit(self, depth):
        self.visits += 1
        if self.visits > _MAX_RULE_VISITS or depth > _MAX_RULE_DEPTH:
            self.complete = False
            return False
        return True

    def _field(self, key, *, trigger=False):
        if type(key) is not str:
            self.complete = False
            return None
        if trigger and key.startswith("@"):
            key = key[1:]
        if key not in AUDITED_FIELDS:
            self.complete = False
            return None
        return key

    def _add_branch(self, target, conditions, raw):
        if len(self.branches) >= _MAX_RULE_BRANCHES:
            self.complete = False
            return
        if isinstance(raw, Mapping):
            allowed = {
                "typology", "category", "mandatory", "fixedValue", "defaultValue",
                "enumValues", "minimumValue", "maximumValue", "incrementValue",
            }
            if len(raw) > len(allowed) or any(k not in allowed for k in raw):
                self.complete = False
            typology = raw.get("typology")
            if typology not in ("fixed", "enum", "range"):
                self.complete = False
                return
            effect = _domain(target, raw, typology, category=self.category)
            # Unlike a catalogue descriptor, the installed rule engine applies
            # enum actions via enum_values.split('|') (rules.py:_apply_enum).
            # The raw choices may be readable, but a sequence rule is NOT a
            # complete/executable effective domain in this driver revision.
            if typology == "enum" and type(raw.get("enumValues")) in (list, tuple):
                effect["engine_shape_supported"] = False
                effect["domain_complete"] = False
        else:
            effect = _domain(target, {"fixedValue": raw}, "fixed", category=self.category)
        if not effect["domain_complete"]:
            self.complete = False
        row = {"target": target, "conditions": conditions, "effect": effect}
        key = json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
        self.branches.setdefault(key, row)

    def _conditions(self, target, node, conditions, depth):
        if not self._visit(depth):
            return
        if not isinstance(node, Mapping) or not node or len(node) > _MAX_SCHEMA_NODES:
            self.complete = False
            return
        for raw_field, cases in node.items():
            if not self._visit(depth):
                return
            field = self._field(raw_field, trigger=True)
            if field is None:
                continue
            self.triggers.add(field)
            if not isinstance(cases, Mapping) or not cases or len(cases) > _MAX_SCHEMA_NODES:
                self.complete = False
                continue
            for tokens, effect in cases.items():
                if not self._visit(depth):
                    return
                if type(tokens) is not str or len(tokens) > _MAX_ENUM_TEXT:
                    self.complete = False
                    continue
                choices = tokens.split("|")
                if len(choices) > _MAX_ENUM:
                    self.complete = False
                    continue
                for token in choices:
                    if not self._visit(depth):
                        return
                    value = _token(field, token, category=self.category)
                    if value is None:
                        self.complete = False
                    branch = [*conditions, {"field": field, "value": value}]
                    if isinstance(effect, Mapping) and "typology" not in effect:
                        self._conditions(target, effect, branch, depth + 1)
                    else:
                        self._add_branch(target, branch, effect)

    def read(self, source):
        if not self._visit(0):
            return
        if not isinstance(source, Mapping) or len(source) > _MAX_SCHEMA_NODES:
            self.complete = False
            return
        if source.get("category") != "rule":
            self.complete = False
            return
        if "fixedValue" in source and "enumValues" in source:
            self.complete = False
        raw = source.get("fixedValue") if "fixedValue" in source else source.get("enumValues")
        if not isinstance(raw, Mapping) or len(raw) > _MAX_SCHEMA_NODES:
            self.complete = False
            return
        for key, value in raw.items():
            if not self._visit(1):
                return
            target = self._field(key)
            if target is not None:
                self.targets.add(target)
                self._conditions(target, value, [], 2)

    def result(self, engine_targets):
        # Cross-check raw against the engine; missing/unmatched = inconclusive.
        if not isinstance(engine_targets, (set, frozenset, tuple, list)) or len(engine_targets) > _MAX_SCHEMA_NODES:
            self.complete = False
            engine_targets = ()
        known = set()
        for field in engine_targets:
            name = self._field(field)
            if name is not None:
                known.add(name)
        if known != self.targets:
            self.complete = False
        return {
            "complete": self.complete, "targets": sorted(self.targets | known),
            "triggers": sorted(self.triggers), "branches": list(self.branches.values()),
        }


def _project_rules(category, code=None):
    parser = _RuleProjector(code)
    sources, complete = _rule_sources(category)
    parser.complete = complete
    first = None
    for source in sources:
        # Distinct representations of programRules must agree. Parsing each
        # separately permits equality checks ONLY on sanitized branches and
        # metadata, never equality/serialization of an arbitrary raw object.
        one = _RuleProjector(code)
        one.read(source)
        signature = (one.targets, one.triggers, set(one.branches))
        if first is None:
            first = signature
        elif first != signature:
            parser.complete = False
        parser.complete &= one.complete
        parser.targets |= one.targets
        parser.triggers |= one.triggers
        for key, branch in one.branches.items():
            if key not in parser.branches and len(parser.branches) >= _MAX_RULE_BRANCHES:
                parser.complete = False
                break
            parser.branches.setdefault(key, branch)
    return parser.result(getattr(category, "rule_targets", None))


def project_category(data, code):
    """Detailed bounded schema projection for ONE exact audited category.

    A diagnostic, not permission gate or payload builder. None if unsupported.
    """
    try:
        _, categories = _catalog(data)
        category = _get_category(categories, code)
        if category is None:
            return None
        params = category.parameters
        result = {
            field: _parameter(field, params[field], category=code)
            for field in sorted(AUDITED_FIELDS) if field in params
        }
        ancillary = getattr(category, "ancillary_group", None)
        if isinstance(ancillary, Mapping) and len(ancillary) <= _MAX_SCHEMA_NODES:
            for field in AUDITED_FIELDS:
                node = ancillary.get(field)
                if field in result:
                    # Same name in two groups is ambiguous.
                    if node is not None:
                        row = result[field]
                        if (
                            row["group"] != "ancillaryParameters" or not isinstance(node, Mapping)
                            or node.get("typology") != row["typology"]
                            or any(row.get(k) != v for k, v in _domain(
                                field, node, row["typology"], category=code
                            ).items())
                        ):
                            row["domain_complete"] = False
                elif isinstance(node, Mapping):
                    result[field] = {
                        "typology": "unknown" if "typology" in node else "descriptor",
                        "group": "ancillaryParameters",
                        "settable": None if "typology" in node else False,
                        "domain_complete": False, "role": _role(field),
                    }
        model_attributes = getattr(data["appliance"], "model_attributes", None)
        platform = model_attributes.get("platform") if isinstance(model_attributes, Mapping) else None
        return {
            "category": code,
            "platform": "HQD" if type(platform) is str and platform.upper() == "HQD" else None,
            "remote_visible": _metadata_flag(category, "remoteVisible"),
            "remote_actionable": _metadata_flag(category, "remoteActionable"),
            "parameters": result, "rules": _project_rules(category, code),
        }
    except Exception:  # noqa: BLE001
        return None


def project_catalog_summary(data):
    """Compact inventory of declared option presence, not physical support."""
    try:
        _, categories = _catalog(data)
        summary = {}
        for code in sorted(AUDITED_CATEGORIES):
            c = _get_category(categories, code)
            if c is None:
                continue
            settable = {
                name for name, p in c.parameters.items()
                if name in AUDITED_FIELDS and isinstance(p, HonParameter)
                and p.typology in ("range", "enum") and p.group in _GROUPS
                and isinstance(p.schema_node, Mapping) and p.schema_node.get("typology") == p.typology
            }
            summary[code] = [
                _metadata_flag(c, "remoteVisible"), _metadata_flag(c, "remoteActionable"),
                len(settable), [field for field in _CORE_OPTIONS if field in settable],
            ]
        return summary
    except Exception:  # noqa: BLE001
        return {}


def _selected_projection(data, coordinator, appliance_id):
    """Staged HA option if exact catalogue key; else current cached command.

    Current cached command is NOT asserted to be running. Never expose pending
    option values, user titles or favourite IDs. Do not select/swap commands.
    """
    try:
        command, categories = _catalog(data)
        store = getattr(coordinator, PROGRAM_PENDING_STORE, None)
        pending = store.get(appliance_id) if isinstance(store, Mapping) else None
        if _get_category(categories, pending) is not None:
            return project_category(data, pending), "pending_ha"
        for code in sorted(AUDITED_CATEGORIES):
            if categories.get(code) is command and _get_category(categories, code) is not None:
                return project_category(data, code), "cached_command"
    except Exception:  # noqa: BLE001
        pass
    return None, None


def _encoded_size(data):
    return len(json.dumps(data, ensure_ascii=True, separators=(",", ":")).encode("ascii"))


def _with_dry_summary(data, projection):
    from .casa_wd_dry_refresh import dry_refresh_diagnostics
    return {**projection, "dry_refresh": dry_refresh_diagnostics(data, projection)}


def export_program_capabilities(data):
    """On-demand diagnostics: all exact categories, bounded and sanitized."""
    if not supports_capabilities(data):
        return None
    try:
        _, categories = _catalog(data)
        result = {
            "source": casa_wd_text("capability.source.export", "hOn cached catalogue (read only)"),
            "projection_version": PROJECTION_VERSION,
            "audited_count": len(AUDITED_CATEGORIES),
            "present_count": sum(code in categories for code in AUDITED_CATEGORIES),
            "exported_count": 0, "omitted_count": 0,
            "truncated": False, "programs": {},
        }
        size = _encoded_size(result)
        for code in sorted(AUDITED_CATEGORIES):
            detail = project_category(data, code)
            if detail is None:
                continue
            detail = _with_dry_summary(data, detail)
            added = _encoded_size(detail) + len(code) + 8
            if size + added > _MAX_EXPORT_BYTES - 128:
                result["truncated"] = True
                break
            result["programs"][code] = detail
            size += added
        result["exported_count"] = len(result["programs"])
        result["omitted_count"] = result["present_count"] - result["exported_count"]
        return result
    except Exception:  # noqa: BLE001
        return None


def _bounded_attributes(data, coordinator, appliance_id):
    summary = project_catalog_summary(data)
    detail, source = _selected_projection(data, coordinator, appliance_id)
    attributes = {
        "source": casa_wd_text("capability.source.entity", "hOn cached catalogue (read only; not physical state)"),
        "projection_version": PROJECTION_VERSION,
        "scope": casa_wd_text("capability.scope", "Audited model and categories; no write authorization"),
        "catalog_count": len(summary),
        "catalog_columns": ["remote_visible", "remote_actionable", "settable_count", "core_settable_fields"],
        "catalog": {}, "selected_source": source, "selected": None,
        "catalog_truncated": False, "selected_truncated": False,
    }
    if detail is not None:
        detail = _with_dry_summary(data, detail)
        attributes["selected"] = detail
        if _encoded_size(attributes) > _MAX_STATE_BYTES:
            attributes["selected_truncated"] = True
            rules = detail["rules"]
            rules["complete"] = False
            rules["omitted_branches"] = len(rules["branches"])
            rules["branches"] = []
            # The summary was calculated from complete branches; don't imply
            # those still present in the truncated state can support the claim.
            detail.pop("dry_refresh", None)
        if _encoded_size(attributes) > _MAX_STATE_BYTES:
            attributes["selected"] = {
                "category": detail["category"], "parameters_omitted": True,
                "rules": {"complete": False},
            }
            attributes["selected_truncated"] = True
    for key, row in summary.items():
        attributes["catalog"][key] = row
        if _encoded_size(attributes) > _MAX_STATE_BYTES - 64:
            attributes["catalog"].pop(key)
            attributes["catalog_truncated"] = True
            break
    return attributes


class HonCasaWdCapabilitySensor(_HonCasaWdDiagnostic):
    """Opt-in native capability inspector; no service or control methods."""
    def __init__(self, coordinator, appliance_id):
        super().__init__(
            coordinator, appliance_id, "catalogue_capabilities",
            casa_wd_text("name.catalogue_capabilities", "Programme capabilities (diagnostic)"), "mdi:list-box-outline", False,
        )

    @property
    def available(self):
        return supports_capabilities(self._appliance_data) and super().available

    @property
    def native_value(self):
        if not self.available:
            return None
        return len(project_catalog_summary(self._appliance_data))

    @property
    def extra_state_attributes(self):
        if not self.available:
            return {}
        try:
            return _bounded_attributes(self._appliance_data, self.coordinator, self._appliance_id)
        except Exception:  # noqa: BLE001
            return {}


def create_casa_wd_capability_sensors(coordinator, appliance_id, data):
    if not supports_capabilities(data):
        return []
    return [HonCasaWdCapabilitySensor(coordinator, appliance_id)]
