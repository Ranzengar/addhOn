# SPDX-License-Identifier: AGPL-3.0-or-later
"""Read-only capability projection on real HonParameter source.

Home Assistant boundary and missing enum/command source fields are synthetic
offline fixtures. We never import/run a network client or call a device API.
"""
from pathlib import Path
import copy
import importlib.util
import json
import sys
import types
import unittest
from unittest import mock

from casa_wd_source_harness import SOURCE, load_driver, Harness, DEVICE_ID

BASE = load_driver(SOURCE)

# Isolated test modules to exercise actual relative imports rather than
# patching production helpers or injecting a stand-in dry diagnostics routine.
PACKAGE = "casa_capabilities_offline_test"
for suffix in ("", ".client", ".client.engine", ".client.engine.parameter"):
    name = PACKAGE + suffix
    mod = types.ModuleType(name)
    mod.__path__ = [str(SOURCE)] if not suffix else []
    sys.modules[name] = mod
for name, attrs in {
    ".casa_wd_diagnostics": {"_HonCasaWdDiagnostic": BASE._HonCasaWdDiagnostic},
    ".client.engine.parameter.base": {"HonParameter": BASE.HonParameter},
    ".client.engine.parameter.fixed": {"HonParameterFixed": BASE.HonParameterFixed},
    ".const": {"APPLIANCE_WD": "WD", "PROGRAM_PENDING_STORE": BASE.PROGRAM_PENDING_STORE},
}.items():
    mod = types.ModuleType(PACKAGE + name)
    mod.__dict__.update(attrs)
    sys.modules[mod.__name__] = mod


def _load(name):
    fullname = f"{PACKAGE}.{name}"
    spec = importlib.util.spec_from_file_location(fullname, SOURCE / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[fullname] = mod
    spec.loader.exec_module(mod)
    return mod


_load("casa_wd_dry_refresh")
M = _load("casa_wd_capabilities")


def fixed(field, val, group="ancillaryParameters"):
    return BASE.HonParameterFixed(field, {"typology": "fixed", "fixedValue": val}, group)


def enum(field, vals, default=None, group="parameters"):
    raw = {"typology": "enum", "enumValues": vals}
    if default is not None:
        raw["defaultValue"] = default
    # Use the real base class raw schema contract, not live enum state.
    return BASE.HonParameter(field, raw, group)


def rng(field, lo=0, hi=10, step=1, default=0, group="parameters"):
    raw = {
        "typology": "range", "minimumValue": lo, "maximumValue": hi,
        "incrementValue": step, "defaultValue": default,
    }
    # Base class fixture tolerates malformed schema for fail-closed tests.
    return BASE.HonParameter(field, raw, group)


def rule_node(branches):
    return {"category": "rule", "fixedValue": branches}


class Category:
    def __init__(self, parameters, *, visible="1", actionable="1", favourite=False):
        self.parameters = {
            "remoteVisible": fixed("remoteVisible", visible),
            "remoteActionable": fixed("remoteActionable", actionable),
            **parameters,
        }
        self.data = {}
        self.ancillary_group = {}
        self.rule_targets = set()
        self.is_favourite = favourite
        self.categories = {}
    def send(self, *args, **kwargs):
        raise AssertionError("Unexpected device command")
    def rebuild_from_schema(self):
        raise AssertionError("Unexpected program mutation")


def setup():
    h = Harness(BASE)
    dry = Category({
        "dryLevel": enum("dryLevel", "0|2", "2"),
        "dryTime": rng("dryTime"),
        "dryTimeMM": rng("dryTimeMM"),
        "dryProgFlag": fixed("dryProgFlag", "1", "parameters"),
        "programType": fixed("programType", "D"),
    })
    refresh = Category({
        "dryLevel": enum("dryLevel", "h1|h3", "h3"),
        "airWashPara2": rng("airWashPara2"),
        "remainingTime": rng("remainingTime", 30, 50, 1, 48),
    })
    dry.categories = {"hqd_dry": dry, "hqd_i_refresh": refresh}
    h.appliance.commands["startProgram"] = dry
    h.appliance.model_attributes = {"platform": "HQD"}
    h.selected("hqd_dry")
    return h, dry, refresh


class CapabilityProjectionTests(unittest.TestCase):
    def test_exact_model_gate_favourites_and_ids(self):
        h, dry, refresh = setup()
        self.assertEqual(len(M.AUDITED_CATEGORIES), 94)
        self.assertEqual(len(M.AUDITED_FIELDS), 110)
        dry.categories["private@example.test"] = refresh
        self.assertIsNone(M.project_category(h.data, "private@example.test"))
        refresh.is_favourite = True
        self.assertIsNone(M.project_category(h.data, "hqd_i_refresh"))
        self.assertEqual(set(M.project_catalog_summary(h.data)), {"hqd_dry"})
        self.assertEqual(len(M.create_casa_wd_capability_sensors(h.coordinator, DEVICE_ID, h.data)), 1)
        h.appliance.model_name = "OTHER"
        self.assertIsNone(M.project_category(h.data, "hqd_dry"))
        self.assertEqual(M.project_catalog_summary(h.data), {})
        self.assertIsNone(M.export_program_capabilities(h.data))
        self.assertEqual(M.create_casa_wd_capability_sensors(h.coordinator, DEVICE_ID, h.data), [])

    def test_domains_use_only_raw_schema(self):
        h, dry, _ = setup()
        # Real base setter alters current state, not schema. It must not be read.
        p = dry.parameters["dryLevel"]
        p.value = "private@example.test"
        proj = M.project_category(h.data, "hqd_dry")
        self.assertEqual(proj["parameters"]["dryLevel"]["enum"], ["0", "2"])
        self.assertEqual(proj["parameters"]["dryLevel"]["default"], "2")
        self.assertEqual(proj["parameters"]["dryTime"]["min"], 0)
        self.assertEqual(proj["parameters"]["dryTime"]["max"], 10)
        self.assertEqual(proj["parameters"]["dryTime"]["step"], 1)
        self.assertEqual(proj["parameters"]["dryProgFlag"]["fixed_value"], "1")
        self.assertEqual(proj["parameters"]["programType"]["fixed_value"], "D")
        self.assertTrue(proj["remote_visible"])
        self.assertTrue(proj["remote_actionable"])
        self.assertTrue(proj["rules"]["complete"])
        self.assertEqual(proj["rules"]["branches"], [])
        self.assertNotIn("private@example.test", json.dumps(proj))
        self.assertEqual(p.value, "private@example.test")

    def test_malformed_and_oversize_domains_are_incomplete(self):
        h, dry, _ = setup()
        for bad in (
            rng("dryTime", lo=0, hi=10, step=0),
            rng("dryTime", lo=9, hi=1, step=1),
            rng("dryTime", lo=0, hi=10, step=1, default=0.5),
            rng("dryTime", lo=0, hi="99999999999999999999999", step=1),
            enum("dryTime", "0|999999999999999999999999"),
            enum("dryTime", "0|0"),
            enum("dryTime", "0|1", "2"),
            enum("dryTime", "|".join(str(x) for x in range(129))),
            enum("dryTime", "0|private@example.test"),
        ):
            with self.subTest(node=bad.schema_node):
                dry.parameters["dryTime"] = bad
                row = M.project_category(h.data, "hqd_dry")["parameters"]["dryTime"]
                self.assertFalse(row["domain_complete"])
                self.assertNotIn("private@example.test", json.dumps(row))

    def test_v021_declared_enum_array_tuple_and_pipe_preserve_token_order(self):
        h, dry, _ = setup()
        cases = (
            (["2", 0, 1.5], "list", ["str", "int", "float"], "0"),
            ((2, "0", 1.5), "tuple", ["int", "str", "float"], 2),
            ("2|0|1.5", "pipe", None, "1.5"),
        )
        for raw, fmt, types, default in cases:
            with self.subTest(format=fmt):
                p = enum("dryLevel", raw, default)
                dry.parameters["dryLevel"] = p
                before = copy.deepcopy(dict(p.schema_node))
                row = M.project_category(h.data, "hqd_dry")["parameters"]["dryLevel"]
                self.assertEqual(row["enum"], ["2", "0", "1.5"])
                self.assertTrue(row["domain_complete"])
                self.assertEqual(row["enum_format"], fmt)
                self.assertEqual(row.get("enum_value_types"), types)
                self.assertEqual(row["default"], str(default))
                self.assertEqual(row["default_value_type"], type(default).__name__)
                self.assertEqual(p.schema_node, before)
                self.assertEqual(h.coordinator.traffic, [])

    def test_v021_invalid_enums_do_not_emit_partial_domains_or_types(self):
        invalid = (
            [], (), True, 12, {"0": "1"}, {"0", "1"},
            ["0", True], ["0", None], [0, "0"], ["1", "1"],
            ["0", ["1"]], ["0", {"value": "1"}], ["0|1"], ["0", " "],
            ["0", "PRIVATE-FIXTURE"], ["0", "https://private.example.test"],
            ["0", float("nan")], ["0", float("inf")], ["0", -float("inf")],
            ["0", 10 ** 5000], ["0", "9" * 17], ["0", "1000001"],
            list(range(M._MAX_ENUM + 1)), "0|1|", "0||1",
        )
        for raw in invalid:
            # Call the projection directly: the driver may refuse malformed
            # raw objects before an HonParameter can even be constructed.
            with self.subTest(kind=type(raw).__name__):
                row = M._domain("dryLevel", {"enumValues": raw}, "enum", category="hqd_dry")
                self.assertFalse(row["domain_complete"])
                self.assertNotIn("enum", row)
                self.assertNotIn("enum_value_types", row)
                self.assertNotIn("PRIVATE-FIXTURE", json.dumps(row))
                self.assertNotIn("private.example.test", json.dumps(row))

    def test_v021_container_and_total_text_bounds(self):
        accepted = list(range(M._MAX_ENUM))
        row = M._domain("dryLevel", {"enumValues": accepted}, "enum")
        self.assertTrue(row["domain_complete"])
        self.assertEqual(len(row["enum"]), M._MAX_ENUM)
        for raw in (["0", "1", "2"], ("0", "1", "2"), "0|1|2"):
            with self.subTest(kind=type(raw).__name__):
                with mock.patch.object(M, "_MAX_ENUM_TEXT", 4):
                    self.assertIsNone(M._enum_values("dryLevel", raw))
                with mock.patch.object(M, "_MAX_ENUM_TEXT", 5):
                    self.assertEqual(M._enum_values("dryLevel", raw), ["0", "1", "2"])
        class ArbitraryList(list):
            def __iter__(self):
                raise AssertionError("Unexpected iteration of untrusted subclass")
        self.assertIsNone(M._enum_values("dryLevel", ArbitraryList(["0", "1"])))

    def test_v021_redaction_and_invalid_default_keep_raw_choices_unexpanded(self):
        h, dry, _ = setup()
        for default in ("PRIVATE-FIXTURE", "3", True):
            with self.subTest(default=default):
                dry.parameters["dryLevel"] = enum("dryLevel", [0, "2"], default)
                row = M.project_category(h.data, "hqd_dry")["parameters"]["dryLevel"]
                self.assertFalse(row["domain_complete"])
                self.assertEqual(row["enum"], ["0", "2"])
                self.assertNotIn("PRIVATE-FIXTURE", json.dumps(row))
        dry.parameters["cloudProgId"] = enum("cloudProgId", ["PRIVATE-FIXTURE"], "PRIVATE-FIXTURE")
        row = M.project_category(h.data, "hqd_dry")["parameters"]["cloudProgId"]
        self.assertTrue(row["withheld"])
        self.assertFalse(row["domain_complete"])
        self.assertNotIn("enum", row)
        self.assertNotIn("enum_format", row)
        self.assertNotIn("default", row)
        self.assertNotIn("PRIVATE-FIXTURE", json.dumps(row))

    def test_v021_uppercase_refresh_levels_are_scoped_and_not_normalized(self):
        h, dry, refresh = setup()
        raw = ["H1", "h2", "H3"]
        refresh.parameters["dryLevel"] = enum("dryLevel", raw, "H3")
        row = M.project_category(h.data, "hqd_i_refresh")["parameters"]["dryLevel"]
        self.assertTrue(row["domain_complete"])
        self.assertEqual(row["enum"], raw)
        self.assertEqual(row["default"], "H3")
        self.assertEqual(row["enum_label_codes"], ["h1", "h2", "h3"])
        dry.parameters["dryLevel"] = enum("dryLevel", raw, "H3")
        denied = M.project_category(h.data, "hqd_dry")["parameters"]["dryLevel"]
        self.assertFalse(denied["domain_complete"])
        self.assertNotIn("enum", denied)
        for duplicates in (["h1", "H1"], ["H2", "h2"]):
            refresh.parameters["dryLevel"] = enum("dryLevel", duplicates)
            row = M.project_category(h.data, "hqd_i_refresh")["parameters"]["dryLevel"]
            self.assertFalse(row["domain_complete"])
            self.assertNotIn("enum", row)

    def test_v021_declared_rule_enum_sequence_not_executable_by_engine(self):
        h, dry, _ = setup()
        for raw, complete in (("0|2", True), ([0, 2], False), ((0, 2), False)):
            with self.subTest(kind=type(raw).__name__):
                dry.ancillary_group["programRules"] = rule_node({
                    "dryLevel": {"delayStatus": {
                        "1": {"typology": "enum", "enumValues": raw}
                    }},
                })
                dry.rule_targets = {"dryLevel"}
                rules = M.project_category(h.data, "hqd_dry")["rules"]
                self.assertEqual(rules["complete"], complete)
                effect, = [b["effect"] for b in rules["branches"]]
                self.assertEqual(effect["enum"], ["0", "2"])
                self.assertEqual(effect["domain_complete"], complete)
                if not complete:
                    self.assertIs(effect["engine_shape_supported"], False)
                self.assertEqual(h.coordinator.traffic, [])

    def test_v021_projection_version_export_and_recorder(self):
        h, _, _ = setup()
        export = M.export_program_capabilities(h.data)
        self.assertEqual(export["projection_version"], "0.2.1")
        sensor, = M.create_casa_wd_capability_sensors(h.coordinator, DEVICE_ID, h.data)
        self.assertEqual(sensor.extra_state_attributes["projection_version"], "0.2.1")

    def test_raw_ancillary_typed_and_nested_rule_projection(self):
        h, dry, _ = setup()
        rule = rule_node({
            "dryTime": {
                "@dryLevel": {
                    "0|2": {"delayStatus": {"1": {"typology": "fixed", "fixedValue": "0"}}}
                }
            },
        })
        dry.ancillary_group["programRules"] = rule
        dry.data["programRules"] = rule
        dry.parameters["programRules"] = BASE.HonParameter("programRules", rule, "ancillaryParameters")
        dry.parameters["programRules"]._typology = ""
        dry.rule_targets = {"dryTime"}
        proj = M.project_category(h.data, "hqd_dry")["rules"]
        self.assertTrue(proj["complete"])
        self.assertEqual(proj["targets"], ["dryTime"])
        self.assertEqual(set(proj["triggers"]), {"dryLevel", "delayStatus"})
        self.assertEqual(len(proj["branches"]), 2)  # dedup all sources, pipe split and nested
        for branch in proj["branches"]:
            self.assertEqual(branch["effect"]["fixed_value"], "0")
            self.assertEqual(len(branch["conditions"]), 2)

    def test_hidden_rule_source_or_unmatched_targets_downgrade(self):
        h, dry, _ = setup()
        dry.ancillary_group["programRules"] = rule_node({"dryTime": {"dryLevel": {"0": "0"}}})
        dry.rule_targets = set()
        row = M.project_category(h.data, "hqd_dry")["rules"]
        self.assertFalse(row["complete"])
        self.assertIn("dryTime", row["targets"])
        self.assertIn("dryLevel", row["triggers"])
        dry.rule_targets = {"dryTime"}
        dry.data["programRules"] = rule_node({"dryTime": {"dryLevel": {"0": "1"}}})
        row = M.project_category(h.data, "hqd_dry")["rules"]
        self.assertFalse(row["complete"])  # raw declarations disagree
        dry.data = None
        self.assertFalse(M.project_category(h.data, "hqd_dry")["rules"]["complete"])

    def test_rules_and_data_privacy_unknown_shape_and_cycle(self):
        h, dry, _ = setup()
        dry.parameters["cloudProgId"] = fixed("cloudProgId", "123")
        dry.parameters["secret@example.test"] = fixed("secret@example.test", "123")
        dry.parameters["dryOption"] = enum("dryOption", "0|https://private.example.test")
        dry.rule_targets = {"dryTime", "cloudProgId", "private@example.test"}
        cyclic = {}
        cyclic["dryLevel"] = {"0": cyclic}
        dry.ancillary_group["programRules"] = rule_node({
            "dryTime": cyclic, "cloudProgId": {"dryLevel": {"2": "123"}},
            "private@example.test": {"dryLevel": {"2": "PRIVATE"}},
        })
        proj = M.project_category(h.data, "hqd_dry")
        dumped = json.dumps(proj)
        for secret in ("123", "secret@example.test", "private@example.test", "private.example.test", "PRIVATE"):
            self.assertNotIn(secret, dumped)
        self.assertIn("cloudProgId", proj["parameters"])
        self.assertTrue(proj["parameters"]["cloudProgId"]["withheld"])
        self.assertFalse(proj["rules"]["complete"])
        self.assertLess(len(dumped), 20000)

    def test_export_and_diagnostic_sensor_read_only(self):
        h, dry, refresh = setup()
        h.selected("hqd_i_refresh")
        before = copy.deepcopy(refresh.parameters["dryLevel"]._attributes)
        export = M.export_program_capabilities(h.data)
        self.assertEqual(export["exported_count"], 2)
        self.assertEqual(export["omitted_count"], 0)
        self.assertFalse(export["truncated"])
        self.assertIn("dry_refresh", export["programs"]["hqd_i_refresh"])
        self.assertEqual(export["programs"]["hqd_i_refresh"]["dry_refresh"]["kind"], "i_refresh")
        sensor, = M.create_casa_wd_capability_sensors(h.coordinator, DEVICE_ID, h.data)
        self.assertFalse(sensor._attr_entity_registry_enabled_default)
        self.assertEqual(sensor._attr_entity_category, "diagnostic")
        self.assertEqual(sensor.native_value, 2)
        attrs = sensor.extra_state_attributes
        self.assertEqual(attrs["selected_source"], "pending_ha")
        self.assertEqual(attrs["selected"]["category"], "hqd_i_refresh")
        self.assertLessEqual(M._encoded_size(attrs), M._MAX_STATE_BYTES)
        self.assertEqual(refresh.parameters["dryLevel"]._attributes, before)
        self.assertEqual(h.coordinator.traffic, [])
        self.assertEqual(h.pending(), {"delayTime": "0"})
        self.assertIs(h.appliance.commands["startProgram"], dry)
        self.assertFalse(hasattr(sensor, "async_turn_on"))
        self.assertFalse(hasattr(sensor, "async_set_native_value"))
        h.set_shadow("available", False)
        self.assertIsNone(sensor.native_value)
        self.assertEqual(sensor.extra_state_attributes, {})

    def test_export_and_recorder_bounds_with_explicit_omissions(self):
        h, dry, refresh = setup()
        dry.categories = {code: refresh for code in M.AUDITED_CATEGORIES}
        h.selected("hqd_i_refresh")
        for field in M.AUDITED_FIELDS:
            if field.startswith("airWashPara"):
                refresh.parameters[field] = enum(field, "|".join(str(i) for i in range(128)), "0")
        sensor, = M.create_casa_wd_capability_sensors(h.coordinator, DEVICE_ID, h.data)
        saved = M._MAX_EXPORT_BYTES
        try:
            M._MAX_EXPORT_BYTES = 50000
            export = M.export_program_capabilities(h.data)
            self.assertTrue(export["truncated"])
            self.assertGreater(export["omitted_count"], 0)
            self.assertLessEqual(M._encoded_size(export), M._MAX_EXPORT_BYTES)
        finally:
            M._MAX_EXPORT_BYTES = saved
        attrs = sensor.extra_state_attributes
        self.assertTrue(attrs["selected_truncated"])
        self.assertFalse(attrs["selected"]["rules"]["complete"])
        self.assertLessEqual(M._encoded_size(attrs), M._MAX_STATE_BYTES)


if __name__ == "__main__":
    unittest.main()
