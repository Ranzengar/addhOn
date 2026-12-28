# SPDX-License-Identifier: AGPL-3.0-or-later
"""Casa: experimental WD dosing choices, staged only via the native start buffer.

This module cannot transmit commands.  The two integrations with switch.py and
button.py are deliberately model-specific and fail closed on missing evidence.
The ordinary start/stop and other program options are not changed.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import hashlib
import math
import re
import time
import weakref

from homeassistant.exceptions import HomeAssistantError

from .casa_wd_locale import casa_wd_text
from .const import APPLIANCE_WD, PROGRAM_PENDING_OPTIONS, PROGRAM_PENDING_STORE
from .client.engine.attributes import HonAttribute
from .client.engine.parameter.fixed import HonParameterFixed
from .client.engine.parameter.range import HonParameterRange
from .program_options import startprogram_command

CASA_WD_MODEL = "HWD100BD1499U1NI"
CASA_WD_AUTODOSE_FIELDS = frozenset({"autoDetergentStatus", "autoSoftenerStatus"})
CASA_WD_CONTEXT_MAX_AGE = 120.0
# Experimental choices expire. A newly staged action always requires a fresh
# normal context read; the staged proof is memory-only and never authorizes
# a physical send on its own.
CASA_WD_STAGE_MAX_AGE = 600.0
CASA_WD_STAGE_STORE = "addhon_casa_wd_autodose_stage_v2"
_RULE_NODE_LIMIT = 4000
_RULE_DEPTH_LIMIT = 16
_RULE_WRAPPER_KEYS = frozenset({"category", "mandatory", "typology", "fixedValue", "enumValues"})
_RULE_META_KEYS = frozenset({"category", "mandatory", "typology"})
_RULE_FIXED_KEYS = _RULE_META_KEYS | {"fixedValue"}
_RULE_ENUM_KEYS = _RULE_META_KEYS | {"enumValues", "defaultValue"}


def _binary(value) -> str | None:
    # HonAttribute.value yields a numeric float/int for a numeric API value.
    # Deliberately do not use bool(), int(), float() or normalize_code(): these
    # turn malformed/ambiguous inputs into a valid looking 0/1.
    if type(value) in (int, float):
        if value == 0:
            return "0"
        if value == 1:
            return "1"
    if type(value) is str and value in ("0", "1", "0.0", "1.0"):
        return value[0]
    return None


def is_casa_wd(data) -> bool:
    if not isinstance(data, dict):
        return False
    app = data.get("appliance")
    return (
        data.get("type") == APPLIANCE_WD
        and data.get("model") == CASA_WD_MODEL
        and getattr(app, "appliance_type", None) == APPLIANCE_WD
        and getattr(app, "model_name", None) == CASA_WD_MODEL
    )


def _fixed_one(category, name: str) -> bool:
    """Use the catalogue's fixed declaration, never a live/default fallback."""
    params = getattr(category, "parameters", None)
    param = params.get(name) if isinstance(params, dict) else None
    if not isinstance(param, HonParameterFixed) or param.typology != "fixed":
        return False
    node = param.schema_node
    return (
        isinstance(node, Mapping) and node.get("typology") == "fixed"
        and _binary(node.get("fixedValue")) == "1"
        and _binary(param.value) == "1"
    )


def _freeze_node(value, budget: list[int], depth: int = 0):
    """Bounded immutable representation, used only inside an ephemeral digest.

    No rule evaluation, object setters, stringification of arbitrary objects,
    logging, network calls or retention of raw rule values. Unknown forms fail.
    """
    budget[0] += 1
    if budget[0] > _RULE_NODE_LIMIT or depth > _RULE_DEPTH_LIMIT:
        raise ValueError("rule limit")
    if isinstance(value, Mapping):
        if len(value) > _RULE_NODE_LIMIT or any(
            type(k) is not str or not k or len(k) > 160 for k in value
        ):
            raise ValueError("rule map")
        return ("map", tuple((k, _freeze_node(value[k], budget, depth + 1)) for k in sorted(value)))
    if type(value) is str and len(value) <= 1024:
        return ("str", value)
    if type(value) is bool or value is None:
        return ("scalar", value)
    if type(value) in (int, float) and abs(value) <= 1e100 and math.isfinite(value):
        return ("number", repr(value))
    # The installed rule grammar uses mapping-based expressions, not arbitrary
    # list/array predicates or custom object values. No fallback to their repr.
    raise ValueError("unknown rule shape")


def _ordinary_rule_token(value) -> bool:
    return type(value) is str and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,159}", value) is not None


def _scalar_rule_value(value) -> bool:
    return (
        (type(value) is str and len(value) <= 1024 and "\x00" not in value)
        or (type(value) in (int, float) and abs(value) <= 1e100 and math.isfinite(value))
    )


def _extract_rule_tree(node):
    if not isinstance(node, Mapping):
        raise ValueError("invalid rule node")
    if set(node).intersection(_RULE_WRAPPER_KEYS):
        if set(node) - _RULE_WRAPPER_KEYS or node.get("category") not in (None, "rule"):
            raise ValueError("unknown wrapper")
        if "mandatory" in node and _binary(node.get("mandatory")) is None:
            raise ValueError("unknown mandatory")
        branches = [key for key in ("fixedValue", "enumValues") if key in node]
        if len(branches) != 1:
            raise ValueError("unknown wrapper branch")
        key = branches[0]
        if node.get("typology") not in (None, "fixed" if key == "fixedValue" else "enum"):
            raise ValueError("unknown wrapper type")
        if not isinstance(node[key], Mapping):
            raise ValueError("invalid rule tree")
        return node[key]
    # The raw ancillary group can contain the unwrapped shape documented in
    # program_options.has_stain_rules. Inspect even if the engine didn't type it.
    return node


def _rule_references(tree, aliases, known: set[str], field: str):
    """Validate the installed rule grammar; never decide by target-name alone."""
    targets, references = set(), set()
    needles = {field.lower()}

    # Model-level option aliases are applied by HonRuleSet before lookup. A
    # raw alias of an autodose field is equally a dependency, and malformed
    # aliases on a branch are a reason to decline it.
    if not isinstance(aliases, Mapping) or len(aliases) > _RULE_NODE_LIMIT:
        raise ValueError("unknown aliases")
    for raw, mapped in aliases.items():
        if isinstance(mapped, str) and mapped.lower() == field.lower():
            if not _ordinary_rule_token(raw):
                raise ValueError("invalid alias")
            needles.add(raw.lower())

    def seen_text(value):
        if type(value) is str and any(needle in value.lower() for needle in needles):
            raise ValueError("autodose reference")

    def reference(raw, *, trigger=False):
        if type(raw) is not str:
            raise ValueError("invalid reference")
        seen_text(raw)
        if trigger and raw.startswith("$"):
            # Only the static field explicitly supported by this engine.
            if raw != "$installationType":
                raise ValueError("unknown config reference")
            references.add(raw)
            return raw
        key = raw.replace("@", "") if trigger else raw
        if not _ordinary_rule_token(key):
            raise ValueError("unsupported reference")
        name = aliases.get(key, key)
        if not _ordinary_rule_token(name):
            raise ValueError("unknown alias")
        seen_text(name)
        if name not in known:
            # Unknown rules can be silently skipped upstream; that must not
            # count as proof the option is independent.
            raise ValueError("unresolved rule reference")
        references.add(name)
        return name

    def conditions(trigger, values, depth=0):
        if depth > _RULE_DEPTH_LIMIT or not isinstance(values, Mapping) or not values:
            raise ValueError("unknown condition")
        reference(trigger, trigger=True)
        for trigger_value, action in values.items():
            if type(trigger_value) is not str or any(
                not branch or len(branch) > 160 for branch in trigger_value.split("|")
            ):
                raise ValueError("invalid trigger value")
            seen_text(trigger_value)
            if isinstance(action, Mapping):
                if "typology" in action:
                    typology = action["typology"]
                    if typology == "fixed" and not set(action) - _RULE_FIXED_KEYS:
                        if not _scalar_rule_value(action.get("fixedValue")):
                            raise ValueError("invalid fixed action")
                    elif typology == "enum" and not set(action) - _RULE_ENUM_KEYS:
                        enum = action.get("enumValues")
                        if type(enum) is not str or not enum or any(
                            not value for value in enum.split("|")
                        ):
                            raise ValueError("invalid enum action")
                        if "defaultValue" in action and not _scalar_rule_value(action["defaultValue"]):
                            raise ValueError("invalid enum default")
                    else:
                        raise ValueError("unsupported rule action")
                    if "mandatory" in action and _binary(action["mandatory"]) is None:
                        raise ValueError("unknown action mandatory")
                    if "category" in action and not _ordinary_rule_token(action["category"]):
                        raise ValueError("unknown action category")
                    for value in action.values():
                        seen_text(value)
                else:
                    # Nested extra conditions are explicitly supported by
                    # HonRuleSet._parse_conditions. Empty/malformed branches
                    # are not evidence of independence.
                    if not action:
                        raise ValueError("empty nested condition")
                    for extra_key, extra_values in action.items():
                        conditions(extra_key, extra_values, depth + 1)
            elif _scalar_rule_value(action):
                seen_text(action)
            else:
                raise ValueError("unsupported scalar action")

    for raw_target, triggers in tree.items():
        target = reference(raw_target)
        targets.add(target)
        if not isinstance(triggers, Mapping) or not triggers:
            raise ValueError("unknown target branch")
        for trigger, values in triggers.items():
            conditions(trigger, values)
    return targets, references


def _rule_evidence(category, field: str):
    """Prove that all inspectable rule sources omit the option; else raise.

    Includes typed parameters, the raw ancillary group, engine's raw data and
    runtime rule targets. Compare duplicate views instead of trusting one.
    """
    params = category.parameters
    raw_data = category.data
    ancillary = category.ancillary_group
    runtime_targets = category.rule_targets
    if (
        not isinstance(params, dict) or len(params) > 256
        or not isinstance(raw_data, Mapping) or len(raw_data) > 256
        or (ancillary is not None and (not isinstance(ancillary, Mapping) or len(ancillary) > 256))
        or type(runtime_targets) not in (tuple, list, set, frozenset)
        or len(runtime_targets) > 256
        or any(not _ordinary_rule_token(k) for k in runtime_targets)
    ):
        raise ValueError("missing rule evidence")
    if any(field.lower() in target.lower() for target in runtime_targets):
        raise ValueError("autodose rule target")
    raw_groups = (raw_data, ancillary or {})
    known = set(params)
    for group in raw_groups:
        known.update(group)
    if any(not _ordinary_rule_token(k) for k in known):
        raise ValueError("invalid schema key")
    aliases = category.appliance.options  # exact engine surface
    views = {}
    budget = [0]

    def inspect(name, node, *, typed=None):
        if not isinstance(node, Mapping):
            if name == "programRules":
                raise ValueError("invalid programRules")
            return
        if name != "programRules" and node.get("category") != "rule":
            return
        frozen = _freeze_node(node, budget)
        if name in views and views[name][0] != frozen:
            raise ValueError("conflicting raw and typed rules")
        tree = _extract_rule_tree(node)
        targets, references = _rule_references(tree, aliases, known, field)
        if typed is not None:
            # The fixed tree also rides the serializer on this WD; a changed
            # runtime echo is not the independent original catalog proof.
            if isinstance(typed, HonParameterFixed):
                if "fixedValue" not in node or _freeze_node(typed.value, budget) != _freeze_node(node["fixedValue"], budget):
                    raise ValueError("changed rule echo")
            elif getattr(typed, "typology", None) not in ("enum",):
                raise ValueError("unknown typed rule")
        views[name] = frozen, tuple(sorted(targets)), tuple(sorted(references))

    for name, param in params.items():
        node = getattr(param, "schema_node", None)
        if not isinstance(node, Mapping):
            raise ValueError("missing typed schema")
        inspect(name, node, typed=param)
    for group in raw_groups:
        for name, node in group.items():
            inspect(name, node)
    declared_targets = {target for _, targets, _ in views.values() for target in targets}
    if set(runtime_targets) - declared_targets:
        raise ValueError("unaccounted runtime rules")
    return tuple((name, views[name]) for name in sorted(views)), tuple(sorted(runtime_targets))


def _rules_mention_field(category, field: str) -> bool:
    """Fail closed: a dependency OR inability to prove the rule grammar."""
    try:
        _rule_evidence(category, field)
        return False
    except Exception:  # noqa: BLE001 - malformed/mutating schema refutes capability
        return True


def _casa_wd_autodose_binary_param(category, param_name: str):
    """Exact per-program 0..1/1 RANGE parameter, only a remotely visible category.

    Never accept the native merged superset or malformed/non-binary bounds.
    Only the range form audited on this model is accepted (not guessed enums).
    """
    if param_name not in CASA_WD_AUTODOSE_FIELDS or category is None:
        return None
    if getattr(category, "is_favourite", False):
        return None
    if not _fixed_one(category, "remoteVisible") or not _fixed_one(category, "remoteActionable"):
        return None
    params = getattr(category, "parameters", None)
    p = params.get(param_name) if isinstance(params, dict) else None
    if not isinstance(p, HonParameterRange) or p.typology != "range":
        return None
    if p.group != "parameters":
        return None
    node = getattr(p, "schema_node", None)
    if not isinstance(node, Mapping) or node.get("typology") != "range":
        return None
    # No mixed fixed/range declarations and no fabricated/non-binary default.
    if "fixedValue" in node or ("defaultValue" in node and _binary(node["defaultValue"]) is None):
        return None
    # param_range() intentionally normalizes a step of 0 to 1; inappropriate here.
    if tuple(_binary(node.get(k)) for k in ("minimumValue", "maximumValue", "incrementValue")) != ("0", "1", "1"):
        return None
    if tuple(_binary(getattr(p, k, None)) for k in ("min", "max", "step", "_step")) != ("0", "1", "1", "1"):
        return None
    if p.triggers or _rules_mention_field(category, param_name):
        return None
    return p


def selected_category(appliance, program_code: str | None):
    if not isinstance(program_code, str) or not program_code or program_code == "_":
        return None
    command = startprogram_command(appliance)
    categories = getattr(command, "categories", None) if command is not None else None
    return categories.get(program_code) if isinstance(categories, dict) else None


def supports_autodose(data, field: str) -> bool:
    """One demonstrably valid category is enough to register a disabled-default entity."""
    try:
        if not is_casa_wd(data):
            return False
        command = startprogram_command(data["appliance"])
        categories = getattr(command, "categories", None)
        if not isinstance(categories, dict):
            return False
        for code, category in categories.items():
            try:
                if isinstance(code, str) and code and code != "_" and _casa_wd_autodose_binary_param(category, field) is not None:
                    return True
            except Exception:  # noqa: BLE001 - malformed category cannot authorize anything
                continue
        return False
    except Exception:  # noqa: BLE001 - malformed/raising evidence refutes capability
        return False


def _shadow_binary(parameters: Mapping, name: str) -> str | None:
    """Read the engine's own shadow parameter, not merged stats/settings/defaults."""
    attr = parameters.get(name)
    # `received_at` marks changed-value receipt, not the last successful context
    # read. Do not expire a legitimately unchanged door/lock value on that clock.
    # Require explicit provenance (known cloud receipt), no local write shield.
    if not isinstance(attr, HonAttribute) or attr.lock is not False:
        return None
    # The exact installed HonAttribute tracks original received value separately
    # from .value, which can be mutated locally. Reject optimistic overrides.
    received = getattr(attr, "_received_value", None)
    raw = getattr(attr, "_value", None)
    if received is None or type(received) is not type(raw) or received != raw:
        return None
    stamp = getattr(attr, "received_at", None)
    if not isinstance(stamp, datetime) or stamp.tzinfo is None or stamp.utcoffset() is None:
        return None
    if stamp > datetime.now(timezone.utc) or getattr(attr, "received_via", None) not in ("rest", "mqtt"):
        return None
    # HonAttribute.value uses a converter that can truncate a fractional float.
    # Require the original raw value itself to be an unambiguous binary token.
    value = _binary(raw)
    return value if value is not None and _binary(attr.value) == value else None


def safe_context(data, coordinator) -> bool:
    """Confirm fresh context, network, physical remote, idle and benign locks."""
    try:
        if not is_casa_wd(data) or getattr(coordinator, "last_update_success", None) is not True:
            return False
        app = data["appliance"]
        merged = data.get("attributes")
        attrs = getattr(app, "attributes", None)
        if not isinstance(merged, Mapping) or not isinstance(attrs, Mapping):
            return False
        if getattr(app, "connection", None) is not True or merged.get("available") is not True or attrs.get("available") is not True:
            return False
        verified = getattr(app, "casa_wd_start_permitted", None)
        if callable(verified):
            return verified() is True
        fresh = getattr(app, "context_read_within", None)
        if not callable(fresh) or fresh(CASA_WD_CONTEXT_MAX_AGE) is not True:
            return False
        parameters = attrs.get("parameters")
        if not isinstance(parameters, Mapping):
            return False
        return (
            _shadow_binary(parameters, "remoteCtrValid") == "1"
            and _shadow_binary(parameters, "machMode") in ("0", "1")
            and _shadow_binary(parameters, "doorStatus") == "0"
            and _shadow_binary(parameters, "doorLockStatus") == "0"
            and _shadow_binary(parameters, "lockStatus") == "0"
        )
    except Exception:  # noqa: BLE001 - malformed/raising evidence refutes capability
        return False


def pending_choice_allowed(data, coordinator, program_code: str | None, field: str) -> bool:
    try:
        app_id = _appliance_entry_key(data, coordinator)
        programs = getattr(coordinator, PROGRAM_PENDING_STORE, None)
        return (
            app_id is not None and isinstance(programs, dict)
            and programs.get(app_id) == program_code
            and safe_context(data, coordinator)
            and _casa_wd_autodose_binary_param(selected_category(data["appliance"], program_code), field) is not None
        )
    except Exception:  # noqa: BLE001 - malformed/raising evidence refutes capability
        return False


def _appliance_entry_key(data, coordinator):
    entries = getattr(coordinator, "data", None)
    if not isinstance(entries, Mapping):
        return None
    matches = [key for key, entry in entries.items() if entry is data]
    return matches[0] if len(matches) == 1 else None


def _schema_digest(category, field: str):
    """Hash only relevant declared nodes and the validated rule evidence."""
    params = category.parameters
    budget = [0]
    nodes = tuple(
        (name, _freeze_node(params[name].schema_node, budget))
        for name in ("remoteVisible", "remoteActionable", field)
    )
    evidence = _rule_evidence(category, field)
    # The repr is of bounded immutable primitives created by our own parser.
    # A digest only, rather than a raw category/command body, is kept in memory.
    return hashlib.sha256(repr((nodes, evidence)).encode("utf-8")).hexdigest()


def _stage_error():
    return HomeAssistantError(
        casa_wd_text("autodose.stage_error", "Casa: auto-dose choice not confirmed or conditions changed. Reselect the programme and check remote control, idle machine and door/locks. No start sent.")
    )


def record_autodose_stage(data, coordinator, program_code, field, value, *, buffer):
    """Validate and wrap the existing native buffer action, never an appliance IO.

    The caller passes only HonCasaWdAutoDoseSwitch._buffer. A proof is recorded
    after the synchronous buffer succeeded and the expected value is present.
    On a failing buffer the previous field is restored; old proof is invalidated,
    so a partial/failed staging cannot authorize a later Start.
    """
    if type(field) is not str or field not in CASA_WD_AUTODOSE_FIELDS or not callable(buffer):
        raise _stage_error()
    app_id = _appliance_entry_key(data, coordinator)
    recorded = getattr(coordinator, CASA_WD_STAGE_STORE, None)
    if not isinstance(recorded, dict):
        recorded = {}
        setattr(coordinator, CASA_WD_STAGE_STORE, recorded)
    per = recorded.get(app_id)
    if not isinstance(per, dict):
        per = {}
        if app_id is not None:
            recorded[app_id] = per
    per.pop(field, None)
    try:
        if type(value) is not str or value not in ("0", "1") or not pending_choice_allowed(data, coordinator, program_code, field):
            raise ValueError("invalid choice")
        appliance = data["appliance"]
        category = selected_category(appliance, program_code)
        digest = _schema_digest(category, field)
        followed = appliance.followed_starts
        if type(followed) is not int or followed < 0:
            raise ValueError("unknown followed context")
        native_store = getattr(coordinator, PROGRAM_PENDING_OPTIONS, None)
        if native_store is not None and not isinstance(native_store, dict):
            raise ValueError("invalid pending store")
        before_map = native_store.get(app_id) if isinstance(native_store, dict) else None
        if before_map is not None and not isinstance(before_map, dict):
            raise ValueError("invalid pending map")
        before_value = before_map.get(field) if isinstance(before_map, dict) else None
        before_had_field = isinstance(before_map, dict) and field in before_map
        # The existing native staging function only writes the local buffer.
        # It runs synchronously on the HA event loop and never sends here.
        try:
            buffer(value)
            current_store = getattr(coordinator, PROGRAM_PENDING_OPTIONS, None)
            current = current_store.get(app_id) if isinstance(current_store, dict) else None
            if (
                not isinstance(current, dict) or type(current.get(field)) is not str or current[field] != value
                or not pending_choice_allowed(data, coordinator, program_code, field)
                or selected_category(appliance, program_code) is not category
                or _schema_digest(category, field) != digest
                or appliance.followed_starts != followed
            ):
                raise ValueError("changed staged choice")
            # Keep at most two refs to native pending maps per appliance
            # (the original map, not a copied payload or serialized data).
            # A bare Python id could be REUSED after native clear/recreate.
            # Weak refs avoid retaining a stale client/appliance/category.
            per[field] = (
                program_code, value, weakref.ref(appliance), weakref.ref(category),
                current, followed, digest, time.monotonic(),
            )
        except Exception:
            # Only this newly added field is restored. Do not roll back other
            # native options or mutate the engine. A failed stage has no proof.
            current_store = getattr(coordinator, PROGRAM_PENDING_OPTIONS, None)
            current = current_store.get(app_id) if isinstance(current_store, dict) else None
            if isinstance(current, dict) and current.get(field) == value:
                if before_had_field:
                    current[field] = before_value
                else:
                    current.pop(field, None)
                    if not current:
                        current_store.pop(app_id, None)
            raise
    except Exception:  # noqa: BLE001 - malformed/mutating evidence is a refusal
        per.pop(field, None)
        raise _stage_error() from None


def _matches_stage(data, coordinator, app_id, program_code, field, value, category, current):
    proofs = getattr(coordinator, CASA_WD_STAGE_STORE, None)
    per = proofs.get(app_id) if isinstance(proofs, dict) else None
    proof = per.get(field) if isinstance(per, dict) else None
    if type(proof) is not tuple or len(proof) != 8:
        return False
    appliance = data["appliance"]
    followed = appliance.followed_starts
    if type(followed) is not int or followed < 0:
        return False
    stamp = proof[-1]
    if type(stamp) not in (int, float) or not 0 <= time.monotonic() - stamp <= CASA_WD_STAGE_MAX_AGE:
        return False
    return (
        proof[0] == program_code and proof[1] == value
        and isinstance(proof[2], weakref.ReferenceType) and proof[2]() is appliance
        and isinstance(proof[3], weakref.ReferenceType) and proof[3]() is category
        and proof[4] is current and proof[5] == followed
        and proof[6] == _schema_digest(category, field)
    )


def pending_autodose_proof_valid(data, coordinator, program_code, field, value) -> bool:
    """Read-only display gate for an already buffered value; not Start permission.

    The switch remains available for restaging after proof expires. It must not
    show a stale/unproven pending value as a valid next-program choice.
    """
    try:
        if type(value) is not str or value not in ("0", "1") or not pending_choice_allowed(data, coordinator, program_code, field):
            return False
        app_id = _appliance_entry_key(data, coordinator)
        store = getattr(coordinator, PROGRAM_PENDING_OPTIONS, None)
        current = store.get(app_id) if isinstance(store, dict) else None
        category = selected_category(data["appliance"], program_code)
        return (
            isinstance(current, dict) and current.get(field) == value
            and _matches_stage(data, coordinator, app_id, program_code, field, value, category, current)
        )
    except Exception:  # noqa: BLE001 - malformed/mutating evidence is unknown
        return False


def refuse_unless_autodose_choices_valid(
    data, coordinator, program_code, options, *, selected_command=None, require_applied=False, applied=None
) -> None:
    """Only called for explicit native Start; never sends or changes the buffer.

    Category-swapping/rebuilding can alter parameters between Stage and Start.
    Recheck the post-swap command (and immediately before sending). Unverified or
    stale choice rejects Start; do not silently substitute a different dose.
    """
    keys = CASA_WD_AUTODOSE_FIELDS.intersection(options)
    if not keys:
        return
    try:
        expected = selected_category(data["appliance"], program_code) if safe_context(data, coordinator) else None
        valid = expected is not None and (selected_command is None or selected_command is expected)
        # The source button snapshots before dispatch, but another automation/user
        # may change the program or choices while its executor waits. Require the
        # same still-pending selection and values for these *new* choices.
        programs = getattr(coordinator, PROGRAM_PENDING_STORE, None)
        buffered = getattr(coordinator, PROGRAM_PENDING_OPTIONS, None)
        app_id = _appliance_entry_key(data, coordinator)
        current = buffered.get(app_id) if isinstance(buffered, dict) else None
        valid = (valid and app_id is not None and isinstance(programs, dict)
                 and programs.get(app_id) == program_code and isinstance(current, dict)
                 and all(type(current.get(field)) is str and current.get(field) == options[field] for field in keys))
        if valid:
            for field in keys:
                # _buffer writes only exact strings; an unexpected store value must not
                # be silently coerced for a physical command.
                value = options[field]
                param = _casa_wd_autodose_binary_param(expected, field)
                if (
                    type(value) is not str or value not in ("0", "1") or param is None
                    or not _matches_stage(data, coordinator, app_id, program_code, field, value, expected, current)
                ):
                    valid = False
                    break
                # A subsequent catalog rule must not change the explicitly buffered dose.
                if require_applied and (not isinstance(applied, (list, tuple, set, frozenset))
                                        or field not in applied or _binary(param.value) != value):
                    valid = False
                    break
        if valid:
            return
    except Exception:  # noqa: BLE001 - a malformed or changing context is a refusal
        pass
    raise _stage_error()
