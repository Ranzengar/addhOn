# SPDX-License-Identifier: AGPL-3.0-or-later
"""Regression against actual candidate source, no Home Assistant or network."""
from __future__ import annotations

import ast
import asyncio
import logging
import math
import unittest
from collections.abc import Mapping
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from math import isfinite
from threading import RLock
from types import SimpleNamespace
from typing import Any, Final, Optional

from test_casa_wd_receipts import _extract, ENGINE, CLIENT

ROOT = CLIENT.parent
MODEL = "HWD100BD1499U1NI"
FIELDS = {
    "remoteCtrValid": "1", "machMode": "1", "doorStatus": "0",
    "doorLockStatus": "0", "lockStatus": "0",
}


class Clock:
    def __init__(self):
        self.at = 100.0

    def __call__(self):
        return self.at

    def advance(self, seconds=1):
        self.at += seconds


def definitions(path, wanted, ns):
    body = [ast.parse("from __future__ import annotations").body[0]]
    body.extend(n for n in ast.parse(path.read_text()).body
                if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in wanted)
    exec(compile(ast.Module(body=body, type_ignores=[]), str(path), "exec"), ns)


def harness():
    clock = Clock()
    ns = {
        **globals(), "monotonic": clock, "_LOGGER": logging.getLogger("test_wd_context"),
        "_UNREAD": object(), "observe_shadow_read": lambda a: None,
        "API_URL": "https://invalid.invalid", "_command_timestamp": lambda: "synthetic",
        "_note_command": lambda *a, **k: None, "_note_sent": lambda *a: None,
    }
    definitions(ROOT / "client/helpers.py", {"str_to_float", "parse_cloud_timestamp"}, ns)
    definitions(ROOT / "client/engine/attributes.py", {"HonAttribute"}, ns)
    cls = _extract(ENGINE, {
        "_CASA_WD_STATISTICS_MODEL", "_CASA_WD_PRECISE_FIELDS", "_CASA_WD_START_FIELDS",
        "_CASA_WD_MAX_CONTEXT_AGE", "_casa_wd_context_shape", "_maintenance_error",
        "_MAINTENANCE_ERROR_KEYS", "_blank", "_zero", "_pushed_since",
    }, {
        "_casa_wd_statistics_supported", "casa_wd_connectivity", "_casa_wd_reconcile_connectivity",
        "casa_wd_start_permitted", "mark_realtime_seen", "mark_realtime_disconnected",
        "adopt_pushed_parameter", "load_attributes", "context_read_within",
    }, "ContextProbe", ns)
    definitions(CLIENT, {"_get_attributes", "_get_type", "_get_model"}, ns)
    transport = _extract(ROOT / "client/transport/api.py", {
        "_casa_wd_envelope_error",
    }, {"send_command", "load_attributes", "_load_statistics", "load_maintenance"}, "TransportProbe", ns)
    return clock, ns, cls, transport


class API:
    def __init__(self):
        self.queue = []
        self.calls = 0

    async def load_attributes(self, _):
        self.calls += 1
        value = self.queue.pop(0)
        if isinstance(value, asyncio.Future):
            return await value
        if isinstance(value, Exception):
            raise value
        return value


class Response:
    def __init__(self, value):
        self.value = value

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def json(self, **kwargs):
        return self.value


class Connection:
    def __init__(self):
        self.posts = []
        self.gets = []
        self.answer = {}
        self.device = SimpleNamespace(payload=lambda **k: {})

    def get(self, url, **kwargs):
        self.gets.append(url)
        return Response(self.answer)

    def post(self, url, **kwargs):
        self.posts.append(kwargs["json"]["commandName"])
        return Response({"payload": {"resultCode": "0"}})


def context(fields=None, category="CONNECTED"):
    return {
        "lastConnEvent": {"category": category, "instantTime": "2026-01-01T10:00:00Z"},
        "shadow": {"parameters": {
            name: {"parNewVal": raw, "lastUpdate": "2026-01-01T09:00:00Z"}
            for name, raw in (FIELDS if fields is None else fields).items()
        }},
    }


class ContextSafety(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.clock, self.ns, self.cls, transport = harness()
        self.a = self.probe()
        self.transport = transport()
        self.transport._connection = Connection()

    def probe(self, model=MODEL):
        a = self.cls()
        a.api = API()
        a.appliance_type = "WD"
        a.model_name = model
        a.mac_address = "synthetic"
        a.options = []
        a.settings = {}
        a.statistics = {}
        a._FOLLOWED_TYPES = {"WD"}
        a._MINIMAL_UPDATE_INTERVAL = 5
        a._REALTIME_LIVENESS_TTL = 300
        a._cycle_log = None
        a._attributes = {"available": None, "parameters": {}}
        a._context_reads_started = a._context_read_applied = 0
        a._last_update = None
        a._connection = False
        a._last_realtime_ts = a._last_realtime_local = None
        a._casa_wd_state_lock = RLock()
        a._casa_wd_online = a._casa_wd_context_at = a._casa_wd_rt_event = None
        a._casa_wd_disconnected_at = None
        a._watch_cycle = lambda _: None
        a.derive_attributes = lambda: None
        return a

    async def read(self, answer, app=None):
        a = app or self.a
        self.clock.advance()
        a.api.queue.append(answer)
        return await a.load_attributes()

    def attribute(self, key):
        return self.a._attributes["parameters"][key]

    async def test_U05_unknown_never_implies_online(self):
        for raw in (None, "", "UNKNOWN"):
            self.assertTrue(await self.read(context(category=raw)))
            self.assertIsNone(self.a.casa_wd_connectivity())
            self.assertFalse(self.a.casa_wd_start_permitted())
        self.assertTrue(await self.read(context(category="DISCONNECTED")))
        self.assertIs(self.a.casa_wd_connectivity(), False)

    async def test_U06_empty_partial_error_and_invalid_context_do_not_authorize(self):
        for bad in ({}, {"activity": {}}, {"shadow": {"parameters": {}}},
                    {"shadow": None}, {"shadow": {"parameters": {"x": []}}},
                    {**context(), "resultCode": 9}, context({"machMode": "1"})):
            await self.read(context())
            self.assertTrue(self.a.casa_wd_start_permitted())
            calls = self.a.api.calls
            await self.read(bad)
            self.assertEqual(self.a.api.calls, calls + 1)
            self.assertFalse(self.a.casa_wd_start_permitted())
            # No extra polling logic: the existing receipt throttle remains.
            self.assertTrue(self.a.context_read_within())
            self.assertEqual(self.attribute("remoteCtrValid").value, 1)

    async def test_U07_unchanged_mqtt_preserves_value_against_inflight_rest(self):
        await self.read(context({**FIELDS, "remoteCtrValid": "0"}))
        attr = self.attribute("remoteCtrValid")
        old_receipt = attr.received_at
        pending = asyncio.get_running_loop().create_future()
        self.clock.advance()
        self.a.api.queue.append(pending)
        task = asyncio.create_task(self.a.load_attributes())
        await asyncio.sleep(0)
        self.clock.advance()
        self.assertTrue(attr.update({"parNewVal": "0"}))
        self.assertEqual(attr.received_at, old_receipt)
        pending.set_result(context())
        self.assertTrue(await task)
        self.assertEqual(attr.value, 0)
        self.assertFalse(self.a.casa_wd_start_permitted())
        self.assertEqual(self.a.api.calls, 2)

    async def test_U07_malformed_mqtt_does_not_restore_stale_authorization(self):
        await self.read(context())
        pending = asyncio.get_running_loop().create_future()
        self.clock.advance()
        self.a.api.queue.append(pending)
        task = asyncio.create_task(self.a.load_attributes())
        await asyncio.sleep(0)
        self.clock.advance()
        self.assertFalse(self.attribute("remoteCtrValid").update({"parNewVal": {"bad": 1}}))
        pending.set_result(context())
        await task
        self.assertFalse(self.a.casa_wd_start_permitted())

    async def test_U08_only_consumption_precision_changes(self):
        await self.read(context({**FIELDS, "currentElectricityUsed": 2.75, "custom": 2.75}))
        self.assertEqual(self.attribute("currentElectricityUsed").value, 2.75)
        self.assertEqual(self.attribute("custom").value, 2)
        other = self.probe("OTHER")
        await self.read(context({"currentElectricityUsed": 2.75}), other)
        self.assertEqual(other._attributes["parameters"]["currentElectricityUsed"].value, 2)

    async def test_U09_settings_cannot_override_connectivity_or_remote(self):
        await self.read(context({**FIELDS, "remoteCtrValid": "0"}, category="DISCONNECTED"))
        self.a.attributes = self.a._attributes
        self.a.settings = {"available": True, "remoteCtrValid": "1", "doorStatus": "1"}
        self.a.statistics = {"available": True, "remoteCtrValid": "1"}
        projected = self.ns["_get_attributes"](self.a)
        self.assertIs(projected["available"], False)
        self.assertIs(projected["remoteCtrValid"], self.attribute("remoteCtrValid"))
        self.assertEqual(projected["remoteCtrValid"].value, 0)
        self.assertFalse(self.a.casa_wd_start_permitted())

    async def test_U10_wire_start_refused_and_stop_untouched(self):
        send = self.transport.send_command
        posts = self.transport._connection.posts
        self.assertFalse(await send(self.a, "startProgram", {}, {}))
        self.assertFalse(await send(self.a, "alias", {}, {}, wire_command="startProgram"))
        self.assertEqual(posts, [])
        self.assertTrue(await send(self.a, "stopProgram", {}, {}))
        await self.read(context())
        self.assertTrue(await send(self.a, "startProgram", {}, {}))
        self.clock.advance(121)
        self.assertFalse(await send(self.a, "startProgram", {}, {}))
        self.assertTrue(await send(self.probe("OTHER"), "startProgram", {}, {}))
        self.assertEqual(posts, ["stopProgram", "startProgram", "startProgram"])

    async def test_all_physical_start_flags_must_be_verified(self):
        # Numeric fractions, bools, nulls, junk, local writes and command shields
        # are not cloud confirmation of an exact allowed flag.
        for key in FIELDS:
            for raw in ("unknown", "", None, 1.1, True):
                await self.read(context({**FIELDS, key: raw}))
                self.assertFalse(self.a.casa_wd_start_permitted(), (key, raw))
        await self.read(context())
        self.attribute("remoteCtrValid").value = "1"
        self.assertFalse(self.a.casa_wd_start_permitted())
        await self.read(context())
        self.attribute("remoteCtrValid").update({"parNewVal": "1"}, shield=True)
        self.assertFalse(self.a.casa_wd_start_permitted())

    async def test_explicit_disconnect_wins_older_rest_even_after_reconnect(self):
        await self.read(context())
        pending = asyncio.get_running_loop().create_future()
        self.clock.advance()
        self.a.api.queue.append(pending)
        task = asyncio.create_task(self.a.load_attributes())
        await asyncio.sleep(0)
        self.clock.advance()
        self.a.mark_realtime_disconnected()
        self.a.mark_realtime_seen("2026-01-01T11:00:00Z")
        pending.set_result(context())
        await task
        self.assertIs(self.a.casa_wd_connectivity(), True)
        self.assertFalse(self.a.casa_wd_start_permitted())
        await self.read(context())
        self.assertTrue(self.a.casa_wd_start_permitted())

    async def test_newer_invalid_read_does_not_allow_older_read_to_resurrect(self):
        pending = asyncio.get_running_loop().create_future()
        self.a.api.queue.append(pending)
        task = asyncio.create_task(self.a.load_attributes())
        await asyncio.sleep(0)
        await self.read({})
        pending.set_result(context())
        self.assertFalse(await task)
        self.assertFalse(self.a.casa_wd_start_permitted())

    async def test_failed_read_invalidates_proof_no_additional_http(self):
        await self.read(context())
        with self.assertRaises(RuntimeError):
            await self.read(RuntimeError("synthetic transport error"))
        self.assertFalse(self.a.casa_wd_start_permitted())
        self.assertEqual(self.a.api.calls, 2)

    async def test_envelope_error_rejected_before_unwrapping(self):
        self.transport._connection.answer = {"errorCode": "45", "payload": context()}
        self.assertEqual(await self.transport.load_attributes(self.a), {})
        self.assertEqual(await self.transport.load_attributes(self.probe("OTHER")), context())
        self.assertEqual(len(self.transport._connection.gets), 2)

    async def test_stats_and_maintenance_envelopes_keep_error_class(self):
        self.transport._connection.answer = {
            "resultCode": "99", "payload": {"programsCounter": 999}
        }
        self.assertEqual(await self.transport._load_statistics(self.a, "v2"),
                         {"errorType": "EnvelopeError"})
        self.assertEqual(await self.transport.load_maintenance(self.a),
                         {"errorType": "EnvelopeError"})
        self.transport._connection.answer = {
            "resultCode": "0", "errorCode": 0, "payload": {"programsCounter": 0}
        }
        self.assertEqual(await self.transport._load_statistics(self.a, "v1"),
                         {"programsCounter": 0})
        self.assertEqual(len(self.transport._connection.gets), 3)

    async def test_stale_mqtt_offline_then_unknown(self):
        self.a.mark_realtime_disconnected()
        await self.read(context())
        self.assertIs(self.a.casa_wd_connectivity(), False)
        self.clock.advance(301)
        await self.read(context(category="UNKNOWN"))
        self.assertIsNone(self.a.casa_wd_connectivity())
        self.assertFalse(self.a.casa_wd_start_permitted())

    async def test_raw_receipt_provenance_rest_without_lastupdate(self):
        await self.read({"lastConnEvent": {"category": "CONNECTED"}, "shadow": {
            "parameters": {"remoteCtrValid": {"parNewVal": "1"}}}})
        self.assertEqual(self.attribute("remoteCtrValid").received_via, "rest")
        self.clock.advance()
        new = self.a.adopt_pushed_parameter("currentWaterUsed", {"parNewVal": 1.25})
        self.assertEqual(new.value, 1.25)
        self.assertEqual(new.received_via, "mqtt")

if __name__ == "__main__":
    unittest.main()
