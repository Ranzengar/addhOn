# SPDX-License-Identifier: AGPL-3.0-or-later
"""Offline-only tests for the running source, not a physical Haier mapping.

All numeric pairings below are synthetic. They test complete tuple validation,
mode logic derived from software, and refusal paths without network or HA.
"""
from pathlib import Path
import ast
import copy
from dataclasses import replace
import importlib.util
import sys
import types
import unittest

from casa_wd_source_harness import SOURCE

PATH = SOURCE / "casa_wd_dry_refresh.py"
PACKAGE = "casa_dry_refresh_offline_test"
package = types.ModuleType(PACKAGE)
package.__path__ = [str(SOURCE)]
sys.modules[PACKAGE] = package
SPEC = importlib.util.spec_from_file_location(f"{PACKAGE}.casa_wd_dry_refresh", PATH)
M = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = M
SPEC.loader.exec_module(M)

DATA = {"type": "WD", "model": M.CASA_DRY_MODEL}


def enum(*values):
    return {
        "group": "parameters", "typology": "enum", "settable": True,
        "domain_complete": True, "enum": list(values), "default": values[0],
    }


def rng(minimum="0", maximum="10", step="1"):
    return {
        "group": "parameters", "typology": "range", "settable": True,
        "domain_complete": True, "min": minimum, "max": maximum, "step": step,
    }


def fixed(v, group="parameters"):
    return {
        "group": group, "typology": "fixed", "settable": False,
        "domain_complete": True, "fixed_value": v,
    }


def projection(category="hqd_dry"):
    params = {
        "dryLevel": enum("0", "2"),
        "dryTime": rng(),
        "dryTimeMM": rng(),
        "programType": fixed("D", "ancillaryParameters"),
        "dryProgFlag": fixed("1"),
    }
    if category == "hqd_cottons":
        params.update(
            dryOption=enum("0", "1"), dryProgFlag=enum("0", "1"),
            programType=fixed("WD", "ancillaryParameters"),
        )
    elif category == "hqd_i_refresh":
        params = {
            "dryLevel": enum("h1", "h3"),
            "dryProgFlag": fixed("1"),
            "remainingTime": rng("20", "60", "1"),
        }
    return {
        "category": category, "platform": "HQD",
        "remote_visible": True, "remote_actionable": True,
        "parameters": params,
        "rules": {"complete": True, "targets": [], "triggers": [], "branches": []},
    }


def case(mode, minutes, level, time, time_mm, option=None):
    v = [("dryLevel", level), ("dryTime", time), ("dryTimeMM", time_mm)]
    if option is not None:
        v.append(("dryOption", option))
    return M.DryCase(mode, minutes, tuple(v))


def fixture(proj, *cases):
    return M.OfflineDryMapping(
        model=M.CASA_DRY_MODEL, category=proj["category"],
        fingerprint=M.drying_schema_fingerprint(DATA, proj),
        evidence_ref="SYNTHETIC_OFFLINE_TEST_NOT_HAIER_EVIDENCE", cases=tuple(cases),
    )


class DryRefreshPreviewTests(unittest.TestCase):
    def assert_rejected(self, outcome, status=None):
        if status:
            self.assertEqual(outcome["status"], status)
        self.assertNotEqual(outcome["status"], "offline_tuple_only")
        self.assertIs(outcome["physical_write_enabled"], False)
        self.assertNotIn("modeled_fields", outcome)

    def test_no_production_mapping(self):
        for category in ("hqd_dry", "hqd_cottons"):
            p = projection(category)
            info = M.dry_refresh_diagnostics(DATA, p)
            self.assertTrue(info["schema_candidate"])
            self.assertEqual(info["status"], "mapping_required")
            self.assertFalse(info["mapping_verified"])
            self.assertFalse(info["physical_write_enabled"])
            self.assert_rejected(M.preview_drying(DATA, p, "timed", 30), "mapping_required")

    def test_scope_and_remote_category_metadata_are_strict(self):
        p = projection()
        for data in (
            {"type": "TD", "model": M.CASA_DRY_MODEL},
            {"type": "WM", "model": M.CASA_DRY_MODEL},
            {"type": "WD", "model": "other-model"},
            {"type": "WD"},
            None,
        ):
            self.assertIsNone(M.dry_refresh_diagnostics(data, p))
            self.assert_rejected(M.preview_drying(data, p, "timed", 30), "outside_scope")
        for key, value in (
            ("category", "_"), ("category", "custom/favourite"),
            ("platform", "CHG"), ("platform", None),
            ("remote_visible", 1), ("remote_actionable", False),
        ):
            altered = dict(p, **{key: value})
            self.assertIsNone(M.dry_refresh_diagnostics(DATA, altered))
            self.assert_rejected(M.preview_drying(DATA, altered, "timed", 30), "outside_scope")

    def test_dry_only_preserves_fixed_flag_no_off(self):
        p = projection()
        m = fixture(
            p,
            case("automatic", None, "2", "0", "0"),
            # Intentionally synthetic: no assumption about minutes vs index.
            case("timed", 30, "2", "3", "7"),
        )
        out = M.preview_drying(DATA, p, "timed", 30, m)
        self.assertEqual(out["status"], "offline_tuple_only")
        self.assertEqual(out["modeled_fields"], {"dryLevel": "2", "dryTime": "3", "dryTimeMM": "7"})
        self.assertEqual(out["expected_builder_flag"], "1")
        self.assertFalse(out["physical_write_enabled"])
        self.assertNotIn("dryProgFlag", out["modeled_fields"])
        self.assert_rejected(M.preview_drying(DATA, p, "off", mapping=m), "choice_not_correlated")
        m_off = fixture(p, case("off", None, "0", "0", "0"))
        self.assert_rejected(M.preview_drying(DATA, p, "off", mapping=m_off), "tuple_unconfirmed")
        p["parameters"]["dryProgFlag"]["fixed_value"] = "0"
        self.assert_rejected(M.preview_drying(DATA, p, "timed", 30, m), "fixed_flag_unconfirmed")

    def test_mixed_mode_transitions_are_complete_and_do_not_mutate(self):
        p = projection("hqd_cottons")  # deliberately no-rule synthetic pilot
        original = copy.deepcopy(p)
        original_data = copy.deepcopy(DATA)
        m = fixture(
            p,
            case("off", None, "0", "0", "0", "0"),
            case("automatic", None, "2", "0", "0", "0"),
            case("timed", 30, "0", "4", "8", "1"),
        )
        for mode, minutes, expected in (
            ("off", None, "0"), ("timed", 30, "1"),
            ("automatic", None, "1"), ("off", None, "0"),
        ):
            out = M.preview_drying(DATA, p, mode, minutes, m)
            self.assertEqual(out["status"], "offline_tuple_only")
            self.assertEqual(out["expected_builder_flag"], expected)
            self.assertEqual(set(out["modeled_fields"]), {"dryLevel", "dryTime", "dryTimeMM", "dryOption"})
            self.assertFalse(out["physical_write_enabled"])
        self.assertEqual(p, original)
        self.assertEqual(DATA, original_data)
        self.assertEqual(m.cases[2].fields, case("timed", 30, "0", "4", "8", "1").fields)

    def test_mixed_tuple_conflicts_serializer_rewrite(self):
        p = projection("hqd_cottons")
        m = fixture(p, case("timed", 30, "2", "3", "8", "1"))
        self.assert_rejected(M.preview_drying(DATA, p, "timed", 30, m), "tuple_unconfirmed")

    def test_rule_ambiguity_fails_closed_even_if_fixture_available(self):
        p = projection("hqd_cottons")
        m = fixture(p, case("timed", 30, "0", "3", "8", "1"))
        for rules in (
            {"complete": False, "targets": [], "triggers": [], "branches": []},
            {"complete": True, "targets": ["dryTime"], "triggers": [], "branches": []},
            {"complete": True, "targets": [], "triggers": ["dryLevel"], "branches": []},
            {"complete": True, "targets": [], "triggers": [], "branches": [{"target": "dryTime"}]},
            {"complete": True, "targets": [], "triggers": []},
        ):
            changed = dict(p, rules=rules)
            self.assert_rejected(M.preview_drying(DATA, changed, "timed", 30, m), "rules_require_replay")
            self.assertIsNone(M.drying_schema_fingerprint(DATA, changed))

    def test_fixed_missing_ancillary_or_unverified_dependency(self):
        p = projection()
        m = fixture(p, case("timed", 30, "2", "3", "8"))
        variants = [
            {"typology": "fixed", "group": "parameters", "fixed_value": "0"},
            dict(rng(), group="ancillaryParameters"),
            dict(rng(), domain_complete=False),
            rng(maximum="1", step="0"),
            rng(maximum=float("nan")),
            rng(minimum=True),
            None,
        ]
        for change in variants:
            test = copy.deepcopy(p)
            if change is not None:
                test["parameters"]["dryTimeMM"] = change
            else:
                test["parameters"].pop("dryTimeMM")
            self.assert_rejected(M.preview_drying(DATA, test, "timed", 30, m), "dependency_domain_unconfirmed")
            info = M.dry_refresh_diagnostics(DATA, test)
            self.assertFalse(info["schema_candidate"])
        p["parameters"]["programType"] = fixed("WD")
        self.assert_rejected(M.preview_drying(DATA, p, "timed", 30, m), "category_schema_changed")

    def test_fixture_schema_drift_and_category_mismatch(self):
        p = projection()
        m = fixture(p, case("timed", 30, "2", "3", "8"))
        p["parameters"]["dryTimeMM"]["max"] = "12"
        self.assert_rejected(M.preview_drying(DATA, p, "timed", 30, m), "mapping_mismatch")
        self.assert_rejected(
            M.preview_drying(DATA, projection("hqd_cottons"), "timed", 30, m),
            "mapping_mismatch",
        )

    def test_tuple_validation_exact_domains_and_fields(self):
        p = projection()
        invalid = [
            case("timed", 30, "2", "99", "8"),
            case("timed", 30, "99", "3", "8"),
            case("timed", 30, "2", "3.5", "8"),
            case("timed", 30, "2", "0", "8"),
            case("automatic", None, "2", "0", "8"),
            case("timed", 30, True, "3", "8"),
            M.DryCase("timed", 30, (("dryLevel", "2"), ("dryTime", "3"))),
            M.DryCase("timed", 30, (("dryLevel", "2"), ("dryTime", "3"), ("dryTime", "8"))),
            M.DryCase("timed", 30, (("dryLevel", "2"), ("dryTime", "3"), ("dryProgFlag", "1"))),
            M.DryCase("timed", 30, (("dryLevel", "2"), ("dryTime", "3"), ("airWashPara1", "8"))),
        ]
        for bad in invalid:
            m = fixture(p, bad)
            self.assert_rejected(M.preview_drying(DATA, p, bad.mode, bad.minutes, m), "tuple_unconfirmed")

    def test_ambiguous_or_missing_correlations(self):
        p = projection()
        c = case("timed", 30, "2", "3", "8")
        for cases in ((c, c), (c, replace(c, minutes=60))):
            self.assert_rejected(
                M.preview_drying(DATA, p, "timed", 30, fixture(p, *cases)),
                "ambiguous_mapping",
            )
        m = fixture(p, c)
        self.assert_rejected(M.preview_drying(DATA, p, "timed", 60, m), "choice_not_correlated")
        for mode, minutes in (("timer", 30), ("timed", "30"), ("timed", 30.0), ("timed", True), ("timed", 33), ("off", 0)):
            self.assert_rejected(M.preview_drying(DATA, p, mode, minutes, m), "invalid_human_choice")

    def test_i_refresh_only_admitted_schema_labels_not_timer(self):
        p = projection("hqd_i_refresh")
        p["rules"] = {
            "complete": False, "targets": ["airWashPara1", "remainingTime"],
            "triggers": ["dryLevel"], "branches": [],
        }
        original = copy.deepcopy(p)
        info = M.dry_refresh_diagnostics(DATA, p)
        self.assertEqual(info["kind"], "i_refresh")
        self.assertEqual([x["catalogue_value"] for x in info["level_labels"]], ["h1", "h3"])
        self.assertEqual([x["manual_nominal_minutes"] for x in info["level_labels"]], [38, 48])
        self.assertFalse(info["duration_mapping_verified"])
        self.assertFalse(info["physical_write_enabled"])
        self.assert_rejected(M.preview_drying(DATA, p, "timed", 30), "not_pilot_category")
        self.assertEqual(p, original)
        p["parameters"]["dryLevel"]["domain_complete"] = False
        info = M.dry_refresh_diagnostics(DATA, p)
        self.assertEqual(info["level_labels"], [])
        self.assertEqual(info["status"], "domain_unconfirmed")
        p["parameters"]["dryLevel"] = enum("0", "1", "2")
        self.assertEqual(M.dry_refresh_diagnostics(DATA, p)["level_labels"], [])

    def test_module_cannot_reach_network_or_command_imports(self):
        tree = ast.parse(PATH.read_text(encoding="utf-8"))
        imports = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                imports.update(x.name for x in n.names)
            elif isinstance(n, ast.ImportFrom):
                imports.add(n.module)
        self.assertEqual(
            imports,
            {"__future__", "dataclasses", "decimal", "hashlib", "json", "re", "collections.abc", "casa_wd_locale"},
        )
        locale = ast.parse((SOURCE / "casa_wd_locale.py").read_text(encoding="utf-8"))
        helper_imports = set()
        for n in ast.walk(locale):
            if isinstance(n, ast.Import):
                helper_imports.update(x.name for x in n.names)
            elif isinstance(n, ast.ImportFrom):
                helper_imports.add(n.module)
        self.assertEqual(helper_imports, {"__future__", "json", "logging", "pathlib", "types"})


if __name__ == "__main__":
    unittest.main()
