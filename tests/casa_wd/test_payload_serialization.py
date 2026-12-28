# SPDX-License-Identifier: AGPL-3.0-or-later
"""Command payload boundary regressions, without network or Home Assistant."""
from __future__ import annotations

import ast
import copy
import json
from collections.abc import Mapping
from threading import RLock
from types import SimpleNamespace
import unittest

from test_casa_transport_security import ROOT, api, Response


def canonical_payload(params):
    """Use the real engine carrier; its command owns non-serializable state."""
    path = ROOT / "client" / "engine" / "commands.py"
    body = [ast.parse("from __future__ import annotations").body[0]]
    body.extend(node for node in ast.parse(path.read_text()).body
                if isinstance(node, ast.ClassDef) and node.name == "_CanonicalExactPayload")
    namespace = {"Mapping": Mapping}
    exec(compile(ast.Module(body=body, type_ignores=[]), str(path), "exec"), namespace)
    command = SimpleNamespace(_appliance=SimpleNamespace(_casa_wd_state_lock=RLock()))
    return namespace["_CanonicalExactPayload"](command, params)


class PayloadBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_wire_payload_detached_from_engine_reference(self):
        posts = []

        class Connection:
            device = SimpleNamespace(payload=lambda **_: {"mobileId": "synthetic"})

            def post(self, url, **kwargs):
                body = kwargs["json"]
                # Record snapshots as the upstream end-to-end harness does and
                # also check the actual JSON serializer sees only wire values.
                posts.append(copy.deepcopy(body))
                self.decoded = json.loads(json.dumps(body))
                self.body = body
                return Response(body={"payload": {"resultCode": "0"}})

        connection = Connection()
        client = api.HonApi(connection)
        for kind in ("AC", "WC", "WD"):
            with self.subTest(appliance_type=kind):
                appliance = SimpleNamespace(appliance_type=kind, model_name="synthetic", mac_address="synthetic", options={})
                parameters = canonical_payload({"mode": "2", "target": 22.5})
                ancillary = {"programRules": {"rules": [1, "two"]}}
                self.assertTrue(await client.send_command(appliance, "startProgram", parameters, ancillary, "PROGRAM"))
                self.assertIs(type(connection.body["parameters"]), dict)
                self.assertIs(type(connection.body["ancillaryParameters"]), dict)
                self.assertEqual(parameters, posts[-1]["parameters"])
                self.assertEqual(ancillary, connection.decoded["ancillaryParameters"])
                self.assertEqual(parameters, connection.decoded["parameters"])
                self.assertIsNot(connection.body["parameters"], parameters)
                self.assertTrue(hasattr(parameters, "command"))
