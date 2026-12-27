"""Offline regression of the exact native-engine receipt branches.

Extract tested source with AST so tests require neither Home Assistant nor hOn.
No request is made outside the fake API; existing call counts are assertions.
"""
import ast
import asyncio
import logging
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


names = {**globals(), "datetime": Clock, "_LOGGER": logging.getLogger(__name__)}
Probe = _extract(
    ENGINE,
    {
        "FOLLOWED_TYPES", "STATISTICS_V2_TYPES", "STATISTICS_KEYS", "_STATISTICS_SHAPES",
        "_STATISTICS_ERROR_KEYS", "_MAINTENANCE_ERROR_KEYS", "STALE_STATISTICS_LIMIT",
        "_CASA_WD_STATISTICS_MODEL", "_CASA_WD_MAINTENANCE_FIELDS",
        "_CASA_WD_STATISTICS_FIELDS", "_statistics_error", "_maintenance_error",
        "_statistics_shaped", "_blank", "_zero", "_as_int", "_casa_wd_retained_receipts",
        "_casa_wd_number", "_casa_wd_valid_statistic",
    },
    {
        "_casa_wd_statistics_supported", "_casa_wd_accepted_receipts",
        "casa_wd_statistics_receipts", "_statistics_stale", "_read_statistics",
        "_read_maintenance", "_log_rejected", "load_statistics",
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
        for _ in range(2):
            await a.load_statistics()
            self.assertEqual(receipts(a), {})
        # Native v1 never promised to accept lists; the optional receipt logic must
        # not change its failure if upstream receives a non-mapping.
        with self.assertRaises(TypeError):
            await a.load_statistics()
        self.assertEqual(a.api.calls, ["v2"] + ["v1", "maintenance"] * 4)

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

    async def test_stats_exception_retains_only_old_stats_and_maintenance_failure_does_not(self):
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
        self.assertNotIn("drawerCleaning", after)
        self.assertEqual(a.api.calls, ["v2", "v1", "maintenance", "v1", "v1", "maintenance"])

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
