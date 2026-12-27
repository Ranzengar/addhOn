# SPDX-License-Identifier: AGPL-3.0-or-later
"""Integration smoke tests: preserve v1 stable IDs, connect v2 diagnostics only."""
import ast
from pathlib import Path
import sys
import unittest

from casa_wd_source_harness import SOURCE, DEVICE_ID,Harness,load_driver

V2=SOURCE

class V2PlatformRegression(unittest.TestCase):
    def test_historical_58_diagnostic_entities_keep_unique_ids_and_defaults(self):
        # The complete inventory/default assertions live in test_diagnostic_source;
        # use current checked-out source rather than requiring historical copies.
        m = load_driver(V2)
        h = Harness(m)
        entities = m.create_casa_wd_sensors(h.coordinator, DEVICE_ID, h.data)
        self.assertEqual(len(entities), 58)
        self.assertEqual(len({e._attr_unique_id for e in entities}), 58)
        self.assertEqual(sum(e._attr_entity_registry_enabled_default for e in entities), 20)
        self.assertEqual(h.coordinator.traffic, [])

    def test_sensor_platform_wires_three_factories_only_once(self):
        tree=ast.parse((V2/'sensor.py').read_text())
        setup=next(node for node in tree.body if isinstance(node,ast.AsyncFunctionDef) and node.name=='async_setup_entry')
        names={n.func.id for n in ast.walk(setup) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name)}
        for helper in ('create_casa_wd_sensors','create_casa_wd_warning_sensors','create_casa_wd_capability_sensors'):
            self.assertIn(helper,names)
            self.assertEqual(sum(isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id==helper for n in ast.walk(setup)),1)

    def test_native_button_guards_precede_send(self):
        tree=ast.parse((V2/'button.py').read_text())
        cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='HonProgramCommandButton')
        press=next(n for n in cls.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='async_press')
        guards=[n for n in ast.walk(press) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='refuse_unless_autodose_choices_valid']
        sends=[n for n in ast.walk(press) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='send']
        self.assertEqual(len(guards),3)
        self.assertEqual(len(sends),1)
        self.assertTrue(all(g.lineno<sends[0].lineno for g in guards))

    def test_dry_preview_has_no_registration_or_service(self):
        files=('sensor.py','switch.py','button.py','diagnostics.py')
        for f in files:
            text=(V2/f).read_text()
            self.assertNotIn('preview_drying(',text)
        self.assertNotIn('preview_drying(', (V2/'select.py').read_text())

if __name__=="__main__":unittest.main()
