"""Offline regression of the exact native-engine receipt branches.

Extract tested source with AST so tests require neither Home Assistant nor hOn.
No request is made outside the fake API; existing call counts are assertions.
"""
import ast
import concurrent.futures
from copy import deepcopy
import importlib.util
import sys
import types
import asyncio
import logging
import json
import math
import re
import unittest
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import monotonic
from typing import Any, Optional

HERE = Path(__file__).resolve().parent
ENGINE = HERE / "client/engine/appliance.py"
CLIENT = HERE / "hon_client.py"
if not ENGINE.exists():
    ENGINE = HERE.parents[1] / "custom_components/addhon/client/engine/appliance.py"
    CLIENT = HERE.parents[1] / "custom_components/addhon/hon_client.py"


def _extract(path, choices, methods, class_name, names):
    module = ast.parse(path.read_text())
    body = [ast.parse("from __future__ import annotations").body[0]]
    for node in module.body:
        if isinstance(node, ast.FunctionDef) and node.name in choices:
            body.append(node)
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id in choices for t in node.targets
        ):
            body.append(node)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id in choices:
            body.append(node)
        if isinstance(node, ast.ClassDef):
            selected = [
                item for item in node.body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                and item.name in methods
            ]
            if selected:
                node.name = class_name
                node.bases = []
                node.keywords = []
                node.decorator_list = []
                node.body = selected
                body.append(node)
    code = ast.fix_missing_locations(ast.Module(body=body, type_ignores=[]))
    exec(compile(code, str(path), "exec"), names)
    return names[class_name]


class Clock(datetime):
    _current = datetime(2026, 12, 27, tzinfo=timezone.utc)

    @classmethod
    def now(cls, tz=None):
        cls._current += timedelta(seconds=1)
        return cls._current.astimezone(tz)


# Run the actual upstream pure error classifier, with its lazy wrapper
# predicates extracted from the real hon_client (not mocked classifications).
_error_package = "casa_wd_receipt_error_harness"
_error_parent = types.ModuleType(_error_package)
_error_parent.__path__ = []
sys.modules[_error_package] = _error_parent
_error_spec = importlib.util.spec_from_file_location(
    _error_package + ".error_codes", CLIENT.parent / "error_codes.py"
)
_errors = importlib.util.module_from_spec(_error_spec)
sys.modules[_error_spec.name] = _errors
_error_spec.loader.exec_module(_errors)
_error_client = types.ModuleType(_error_package + ".hon_client")
_error_client.__dict__.update(
    asyncio=asyncio, concurrent=concurrent,
    is_rate_limited_text=_errors.is_rate_limited_text,
    is_server_failure_text=_errors.is_server_failure_text,
)
_error_methods = {"_error_text", "_is_auth_error", "_is_retryable_server_error"}
_error_nodes = [
    node for node in ast.parse(CLIENT.read_text()).body
    if isinstance(node, ast.FunctionDef) and node.name in _error_methods
]
exec(compile(ast.Module(body=_error_nodes, type_ignores=[]), str(CLIENT), "exec"), _error_client.__dict__)
sys.modules[_error_client.__name__] = _error_client
_error_symbols = {
    key: getattr(_errors, key) for key in (
        "AUTH_TIMEOUT", "CLIENT_SHUTDOWN", "CONNECTION_REFUSED", "DECODE_ERROR",
        "DNS_FAILURE", "LOOP_TIMEOUT", "NETWORK_TIMEOUT", "RATE_LIMITED",
        "REFRESH_TIMEOUT", "SERVER_ERROR", "TLS_FAILURE", "classify",
    )
}

names = {**globals(), **_error_symbols, "datetime": Clock, "_LOGGER": logging.getLogger(__name__)}
Probe = _extract(
    ENGINE,
    {
        "FOLLOWED_TYPES", "STATISTICS_V2_TYPES", "STATISTICS_KEYS", "_STATISTICS_SHAPES",
        "_STATISTICS_ERROR_KEYS", "_MAINTENANCE_ERROR_KEYS", "STALE_STATISTICS_LIMIT",
        "_CASA_WD_STATISTICS_MODEL", "_CASA_WD_MAINTENANCE_FIELDS",
        "_CASA_WD_STATISTICS_FIELDS", "_statistics_error", "_maintenance_error",
        "_statistics_shaped", "_blank", "_zero", "_as_int", "_casa_wd_retained_receipts",
        "_casa_wd_number", "_casa_wd_statistic_fingerprint", "_casa_wd_statistics_transport_failure",
    },
    {
        "_casa_wd_statistics_supported", "_casa_wd_accepted_receipts",
        "casa_wd_statistics_receipts", "casa_wd_statistics_snapshot", "_statistics_stale", "_read_statistics",
        "_read_maintenance", "_log_rejected", "load_statistics", "_casa_wd_merge_maintenance", "_casa_wd_accept_v1",
    },
    "Probe", names,
)


class API:
    def __init__(self):
        self.v2 = []
        self.v1 = []
        self.maintenance = []
        self.calls = []

    async def _reply(self, key, queue):
        self.calls.append(key)
        value = queue.pop(0)
        if isinstance(value, Exception):
            raise value
        if isinstance(value, asyncio.Future):
            return await value
        return value

    async def load_statistics_v2(self, appliance):
        return await self._reply("v2", self.v2)

    async def load_statistics(self, appliance):
        return await self._reply("v1", self.v1)

    async def load_maintenance(self, appliance):
        return await self._reply("maintenance", self.maintenance)


def probe(model="HWD100BD1499U1NI", connected=False):
    a = Probe()
    a.api = API()
    a.model_name = model
    a.appliance_type = "WD"
    a._attributes = {"available": connected}
    if connected is not None:
        a._attributes["lastConnEvent"] = {"category": "CONNECTED" if connected else "DISCONNECTED"}
    a._last_realtime_local = None
    a._REALTIME_LIVENESS_TTL = 60
    a._cycle_log = None
    a._statistics = {}
    a._statistics_kept = {}
    a._statistics_source = None
    a._statistics_stale_run = 0
    a._statistics_v1_only = False
    a._maintenance_kept = {}
    a._maintenance_rejected = None
    a._maintenance_reads = 0
    a._maintenance_applied = 0
    a._casa_wd_v2_receipts = {}
    a._casa_wd_v1_kept = {}
    a._casa_wd_v1_receipts = {}
    a._casa_wd_maintenance_receipts = {}
    a._casa_wd_receipt_snapshot = (None, {})
    return a


def receipts(a):
    return a.casa_wd_statistics_receipts(dict(a._statistics), a._statistics)


class TestCasaWdReceiptEngine(unittest.IsolatedAsyncioTestCase):
    async def test_offline_good_then_repeated_same_values_no_added_calls(self):
        a = probe()
        for _ in range(2):
            a.api.v2.append({"programsCounter": 4, "temperatureUsage": {"tempUsageStatistics": {"temp40": 50}}})
            a.api.maintenance.append({"drawerCleaning": {"count": 7}})
            await a.load_statistics()
            current = receipts(a)
            self.assertEqual(set(current), {"programsCounter", "temperatureUsage", "drawerCleaning"})
            self.assertTrue(all(row["device_connected"] is False for row in current.values()))
            self.assertTrue(all(row["retained"] is False for row in current.values()))
            if _ == 0:
                initial = current
        self.assertNotEqual(initial["programsCounter"]["received_at"], current["programsCounter"]["received_at"])
        self.assertEqual(current["drawerCleaning"]["source"], "maintenance")
        self.assertEqual(a.api.calls, ["v2", "maintenance", "v2", "maintenance"])
        self.assertTrue(current["programsCounter"]["received_at"].endswith("+00:00"))

    async def test_rejected_stale_empty_and_partial_maintenance(self):
        a = probe()
        a.api.v2.extend([
            {"programsCounter": 4}, {"programsCounter": 1, "errorType": "Error"},
            {"programsCounter": 2}, {"programsCounter": 5},
        ])
        a.api.maintenance.extend([
            {"filterCleaning": {"count": 1}, "drawerCleaning": {"count": 2}},
            {}, {"resultCode": 1, "filterCleaning": {"count": 8}},
            {"drawerCleaning": {"count": 3}},
        ])
        await a.load_statistics()
        before = receipts(a)
        for _ in range(2):
            await a.load_statistics()
            later = receipts(a)
            self.assertEqual(a._statistics["programsCounter"], 4)
            self.assertEqual(a._statistics["filterCleaning"], {"count": 1})
            self.assertTrue(all(row["retained"] for row in later.values()))
            self.assertEqual(
                {key: row["received_at"] for key, row in before.items()},
                {key: row["received_at"] for key, row in later.items()},
            )
        await a.load_statistics()
        later = receipts(a)
        self.assertTrue(later["filterCleaning"]["retained"])
        self.assertEqual(later["filterCleaning"]["received_at"], before["filterCleaning"]["received_at"])
        self.assertFalse(later["drawerCleaning"]["retained"])
        self.assertNotEqual(later["drawerCleaning"]["received_at"], before["drawerCleaning"]["received_at"])
        self.assertEqual(a.api.calls, ["v2", "maintenance"] * 4)

    async def test_v1_fallback_and_malformed_replies_no_claim(self):
        a = probe(connected=None)
        a.api.v2.append({})
        a.api.v1.extend([
            {"programsCounter": 1, "temperatureUsage": {"tempUsageStatistics": {"temp40": 101}}},
            {"programsCounter": 2, "errorType": "Invalid"},
            {"programsCounter": -1, "loadingPercentage": [{"current": "nan"}]},
            [],
        ])
        a.api.maintenance.extend([{}, {}, {}, {}])
        await a.load_statistics()
        row = receipts(a)["programsCounter"]
        self.assertEqual(row["source"], "statistics_v1")
        self.assertIsNone(row["device_connected"])
        self.assertNotIn("temperatureUsage", receipts(a))
        for _ in range(3):
            await a.load_statistics()
            current = receipts(a)["programsCounter"]
            self.assertEqual(a._statistics["programsCounter"], 1)
            self.assertTrue(current["retained"])
            self.assertEqual(current["received_at"], row["received_at"])
        self.assertEqual(a.api.calls, ["v2"] + ["v1", "maintenance"] * 4)

    async def test_v2_nonzero_resultcode_retains_old_counter_without_fallback(self):
        a = probe()
        a.api.v2.extend([{"programsCounter": 7}, {"programsCounter": 999, "resultCode": "7"}])
        a.api.maintenance.extend([{}, {}])
        await a.load_statistics()
        before = receipts(a)["programsCounter"]
        await a.load_statistics()
        self.assertEqual(a._statistics["programsCounter"], 7)
        self.assertEqual(receipts(a)["programsCounter"]["received_at"], before["received_at"])
        self.assertTrue(receipts(a)["programsCounter"]["retained"])
        self.assertEqual(a.api.calls, ["v2", "maintenance", "v2", "maintenance"])

    async def test_overlap_maintenance_no_older_receipt_refresh(self):
        a = probe()
        pending = asyncio.get_running_loop().create_future()
        a.api.maintenance.extend([pending, {"drawerCleaning": {"count": 10}}])
        early, late = {}, {}
        earlier = asyncio.create_task(a._read_maintenance(early))
        await asyncio.sleep(0)
        await a._read_maintenance(late)
        pending.set_result({"drawerCleaning": {"count": 2}})
        result = await earlier
        self.assertEqual(result["drawerCleaning"], {"count": 10})
        self.assertEqual(early["drawerCleaning"][1]["received_at"], late["drawerCleaning"][1]["received_at"])
        self.assertTrue(early["drawerCleaning"][1]["retained"])
        self.assertFalse(late["drawerCleaning"][1]["retained"])

    async def test_stats_exception_and_maintenance_failure_keep_independent_receipts(self):
        a = probe()
        a.api.v2.extend([{},])
        a.api.v1.extend([
            {"programsCounter": 4}, RuntimeError("no response"), {"programsCounter": 5},
        ])
        a.api.maintenance.extend([{"drawerCleaning": {"count": 1}}, RuntimeError("maintenance")])
        await a.load_statistics()
        before = receipts(a)
        with self.assertRaises(RuntimeError):
            await a.load_statistics()
        after = receipts(a)
        self.assertTrue(after["programsCounter"]["retained"])
        self.assertEqual(after["programsCounter"]["received_at"], before["programsCounter"]["received_at"])
        self.assertFalse(after["drawerCleaning"]["retained"])
        self.assertEqual(after["drawerCleaning"]["received_at"], before["drawerCleaning"]["received_at"])
        with self.assertRaises(RuntimeError):
            await a.load_statistics()
        after = receipts(a)
        self.assertFalse(after["programsCounter"]["retained"])
        self.assertNotEqual(after["programsCounter"]["received_at"], before["programsCounter"]["received_at"])
        self.assertTrue(after["drawerCleaning"]["retained"])
        self.assertEqual(after["drawerCleaning"]["received_at"], before["drawerCleaning"]["received_at"])
        self.assertEqual(a._statistics["drawerCleaning"], {"count": 1})
        self.assertEqual(a.api.calls, ["v2", "v1", "maintenance", "v1", "v1", "maintenance"])

    async def test_v2_transport_error_never_downgrades_or_spends_fallback_call(self):
        for error in (
            RuntimeError("hOn rate limited (status 429)"),
            RuntimeError("hOn server error (status 503)"),
            TimeoutError("synthetic timeout"),
            ConnectionRefusedError("synthetic"),
            RuntimeError("Unauthorized (status 401)"),
            _errors.HonCodedError(_errors.DECODE_ERROR, "synthetic"),
        ):
            with self.subTest(error=type(error).__name__, detail=str(error)):
                a = probe()
                a.api.v2.extend([{"programsCounter": 1}, error, {"programsCounter": 2}])
                a.api.maintenance.extend([{}, {}])
                await a.load_statistics()
                before = receipts(a)["programsCounter"]
                with self.assertRaises(type(error)):
                    await a.load_statistics()
                self.assertFalse(a._statistics_v1_only)
                self.assertEqual(a.api.calls, ["v2", "maintenance", "v2"])
                self.assertEqual(a._statistics["programsCounter"], 1)
                self.assertTrue(receipts(a)["programsCounter"]["retained"])
                self.assertEqual(receipts(a)["programsCounter"]["received_at"], before["received_at"])
                await a.load_statistics()  # next normal eligible refresh, no extra retry loop
                self.assertEqual(a._statistics["programsCounter"], 2)
                self.assertEqual(a.api.calls, ["v2", "maintenance", "v2", "v2", "maintenance"])

    async def test_generic_unsupported_v2_still_falls_back(self):
        a = probe()
        a.api.v2.append(RuntimeError("unsupported endpoint"))
        a.api.v1.append({"programsCounter": 1})
        a.api.maintenance.append({})
        await a.load_statistics()
        self.assertTrue(a._statistics_v1_only)
        self.assertEqual(a.api.calls, ["v2", "v1", "maintenance"])

    async def test_non_target_unchanged_legacy_fallback(self):
        a = probe(model="Synthetic other model")
        a.api.v2.append(RuntimeError("hOn rate limited (status 429)"))
        a.api.v1.append({"programsCounter": 1})
        a.api.maintenance.append({})
        await a.load_statistics()
        self.assertTrue(a._statistics_v1_only)
        self.assertEqual(a.api.calls, ["v2", "v1", "maintenance"])

    async def test_pending_maintenance_keeps_previous_verified_count(self):
        a = probe()
        a.api.v2.extend([{"programsCounter": 1}, {"programsCounter": 2}])
        pending = asyncio.get_running_loop().create_future()
        a.api.maintenance.extend([{"drawerCleaning": {"count": 4}}, pending])
        await a.load_statistics()
        before = receipts(a)["drawerCleaning"]
        task = asyncio.create_task(a.load_statistics())
        await asyncio.sleep(0)
        self.assertEqual(a._statistics["programsCounter"], 2)
        self.assertEqual(a._statistics["drawerCleaning"]["count"], 4)
        self.assertTrue(receipts(a)["drawerCleaning"]["retained"])
        self.assertEqual(receipts(a)["drawerCleaning"]["received_at"], before["received_at"])
        pending.set_result({"drawerCleaning": {"count": 5}})
        await task
        self.assertEqual(a._statistics["drawerCleaning"]["count"], 5)
        self.assertFalse(receipts(a)["drawerCleaning"]["retained"])

    async def test_older_rejected_maintenance_preserves_newer_good_diagnosis(self):
        a = probe()
        pending = asyncio.get_running_loop().create_future()
        a.api.maintenance.extend([pending, {"drawerCleaning": {"count": 10}}])
        early, late = {}, {}
        earlier = asyncio.create_task(a._read_maintenance(early))
        await asyncio.sleep(0)
        await a._read_maintenance(late)
        pending.set_result({"errorCode": "77", "errorMessage": "synthetic"})
        self.assertEqual(await earlier, {"drawerCleaning": {"count": 10}})
        self.assertIsNone(a._maintenance_rejected)
        self.assertEqual(early["drawerCleaning"][1]["received_at"], late["drawerCleaning"][1]["received_at"])

    async def test_overlap_failed_old_stats_preserves_new_receipt(self):
        a = probe()
        a._statistics_v1_only = True
        pending = asyncio.get_running_loop().create_future()
        a.api.v1.extend([pending, {"programsCounter": 1}])
        a.api.maintenance.append({})
        older = asyncio.create_task(a.load_statistics())
        await asyncio.sleep(0)
        await a.load_statistics()
        current = receipts(a)
        pending.set_exception(RuntimeError("old failure"))
        with self.assertRaises(RuntimeError):
            await older
        self.assertEqual(receipts(a), current)
        self.assertFalse(current["programsCounter"]["retained"])

    async def test_invalid_replacement_drops_provenance(self):
        a = probe()
        a.api.v2.extend([{"programsCounter": 1}, {"programsCounter": 1}])
        a.api.maintenance.extend([
            {"drawerCleaning": {"count": 10}},
            {"drawerCleaning": {"count": "invalid"}},
        ])
        await a.load_statistics()
        self.assertIn("drawerCleaning", receipts(a))
        await a.load_statistics()
        self.assertNotIn("drawerCleaning", receipts(a))

    async def test_nested_mutation_cannot_reuse_receipt_or_change_detached_snapshot(self):
        a = probe()
        a.api.v2.append({
            "programsCounter": 4,
            "temperatureUsage": {"tempUsageStatistics": {"temp40": 25}},
            "mostUsedPrograms": [{"programName": "HQD_SMART", "count": 2, "private": "SYNTHETIC"}],
            "loadingPercentage": [{"current": 0.1, "max": 2, "private": "SYNTHETIC"}],
        })
        a.api.maintenance.append({"drawerCleaning": {"count": 7, "remaining": -3, "private": "SYNTHETIC"}})
        await a.load_statistics()
        values, accepted = a.casa_wd_statistics_snapshot(dict(a._statistics), a._statistics)
        self.assertEqual(values["drawerCleaning"], {"count": 7, "remaining": -3})
        self.assertNotIn("SYNTHETIC", repr(values))
        self.assertEqual(set(values), set(accepted))
        a._statistics["temperatureUsage"]["tempUsageStatistics"]["temp40"] = 99
        a._statistics["mostUsedPrograms"][0]["count"] = 3
        a._statistics["drawerCleaning"]["remaining"] = -4
        a._statistics["loadingPercentage"][0]["current"] = 1.1
        updated, later = a.casa_wd_statistics_snapshot(dict(a._statistics), a._statistics)
        self.assertEqual(updated, {"programsCounter": 4})
        self.assertEqual(set(later), {"programsCounter"})
        self.assertEqual(values["temperatureUsage"]["tempUsageStatistics"]["temp40"], 25)
        self.assertEqual(values["mostUsedPrograms"][0]["count"], 2)
        self.assertEqual(values["drawerCleaning"]["remaining"], -3)
        self.assertEqual(a.api.calls, ["v2", "maintenance"])

    async def test_v1_error_is_not_a_verified_reading_and_valid_maintenance_survives(self):
        a = probe()
        a._statistics_v1_only = True
        a.api.v1.append({"programsCounter": 999, "errorMessage": "SYNTHETIC"})
        a.api.maintenance.append({"drawerCleaning": {"count": 1}})
        await a.load_statistics()
        self.assertNotIn("programsCounter", a._statistics)  # malformed v1 never enters cache
        values, evidence = a.casa_wd_statistics_snapshot(dict(a._statistics), a._statistics)
        self.assertEqual(values, {"drawerCleaning": {"count": 1}})
        self.assertEqual(set(evidence), {"drawerCleaning"})
        self.assertEqual(a.api.calls, ["v1", "maintenance"])

    async def test_real_coordinator_projection_uses_only_verified_values(self):
        a = probe()
        a._statistics_v1_only = True
        a.api.v1.append({"programsCounter": 999, "errorType": "SYNTHETIC"})
        a.api.maintenance.append({"drawerCleaning": {"count": 0}})
        await a.load_statistics()
        helpers = {
            **globals(), "_get_type": lambda a: a.appliance_type,
            "_get_model": lambda a: a.model_name, "_get_name": lambda a: "Synthetic",
            "_get_serial": lambda a: "", "_get_mac": lambda a: "",
            "_get_attributes": lambda a: {**a._attributes, **a.settings},
            "_debug_container_to_dict": lambda value, _: dict(value),
        }
        client = _extract(CLIENT, set(), {"_build_appliance_entry"}, "ClientProbe", helpers)
        a.statistics = a._statistics
        a.attributes = {"available": False}
        a.settings = {"available": True}
        entry = client._build_appliance_entry(a)
        self.assertIs(entry["casa_wd_appliance_online"], False)
        self.assertNotIn("programsCounter", entry["statistics"])
        self.assertEqual(entry["casa_wd_verified_statistics"], {"drawerCleaning": {"count": 0}})
        self.assertEqual(set(entry["casa_wd_statistics_receipts"]), {"drawerCleaning"})
        def broken(*args):
            raise RuntimeError("synthetic")
        a.casa_wd_statistics_snapshot = broken
        entry = client._build_appliance_entry(a)
        self.assertEqual(entry["casa_wd_verified_statistics"], {})
        self.assertEqual(entry["casa_wd_statistics_receipts"], {})
        self.assertEqual(a.api.calls, ["v1", "maintenance"])

    async def test_bad_counts_and_malformed_nonempty_rows_are_not_zero(self):
        a = probe()
        a.api.v2.append({"programsCounter": 1.5, "mostUsedPrograms": [
            {"programName": "HQD_SMART", "count": 2.5}],
            "loadingPercentage": [{"current": -1, "max": 2}]})
        a.api.maintenance.append({"drawerCleaning": {"count": -1}})
        await a.load_statistics()
        self.assertEqual(a.casa_wd_statistics_snapshot(dict(a._statistics), a._statistics), ({}, {}))
        self.assertEqual(a.api.calls, ["v2", "maintenance"])

    async def test_maintenance_merge_does_not_mutate_published_generation(self):
        a = probe()
        a.api.v2.append({"programsCounter": 1})
        pending = asyncio.get_running_loop().create_future()
        a.api.maintenance.append(pending)
        task = asyncio.create_task(a.load_statistics())
        await asyncio.sleep(0)
        source = a._statistics
        pending.set_result({"drawerCleaning": {"count": 4}})
        await task
        self.assertEqual(source, {"programsCounter": 1})
        self.assertIsNot(source, a._statistics)
        self.assertEqual(a.casa_wd_statistics_snapshot(dict(source), source), ({}, {}))
        self.assertEqual(set(receipts(a)), {"programsCounter", "drawerCleaning"})

    async def test_non_target_and_snapshot_mismatch(self):
        for model in (None, "Other WD"):
            a = probe(model)
            a.api.v2.append({"programsCounter": 1})
            a.api.maintenance.append({})
            await a.load_statistics()
            self.assertEqual(receipts(a), {})
            self.assertEqual(a.api.calls, ["v2", "maintenance"])
        a = probe()
        a.api.v2.append({"programsCounter": 1})
        a.api.maintenance.append({})
        await a.load_statistics()
        self.assertEqual(a.casa_wd_statistics_receipts({"programsCounter": 9}, a._statistics), {})
        self.assertEqual(a.casa_wd_statistics_receipts(dict(a._statistics), dict(a._statistics)), {})


if __name__ == "__main__":
    unittest.main()
