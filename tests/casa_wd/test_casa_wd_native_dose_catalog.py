# SPDX-License-Identifier: AGPL-3.0-or-later
"""Regression: existing dose sensors read programme suggestions, not tank level."""
import ast
from pathlib import Path
import sys
import types
import unittest

from casa_wd_source_harness import SOURCE, BASE, Harness, DEVICE_ID, load_driver, _exec_nodes

class NativeDoseCatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod=load_driver(BASE)
        # Extract the actual upstream catalogue sensor, use only a boundary
        # substitute for ordinary HonSensor initialization and HA registry.
        cls.mod.HonSensor=cls.mod.HonBaseEntity
        _exec_nodes(BASE/'sensor.py', cls.mod, {'HonProgrammeAncillarySensor'})

    def test_native_registration_off_by_default_not_duplicated(self):
        tree=ast.parse((SOURCE/'sensor.py').read_text())
        for key in ('liquidDetergentDose','powderDetergentDose'):
            calls=[n for n in ast.walk(tree) if isinstance(n,ast.Call) and
                   isinstance(n.func,ast.Name) and n.func.id=='HonSensorEntityDescription' and
                   any(kw.arg=='attr_key' and isinstance(kw.value,ast.Constant) and kw.value.value==key for kw in n.keywords)]
            self.assertEqual(len(calls),1)
            args={kw.arg:kw.value for kw in calls[0].keywords}
            for f,expected in [('catalog_ancillary',True),('gated',True),('entity_registry_enabled_default',False)]:
                self.assertIs(args[f].value,expected)
            self.assertNotIn('native_unit_of_measurement',args)

    def test_zero_allowed_absence_unknown_and_active_vs_selected(self):
        h=Harness(self.mod)
        key='liquidDetergentDose'
        self.assertFalse(self.mod.catalog_declares_ancillary(h.appliance,key))
        h.category.ancillary_group[key]={"typology":"fixed","fixedValue":0}
        self.assertTrue(self.mod.catalog_declares_ancillary(h.appliance,key))
        self.assertEqual(self.mod.programme_ancillary_raw(h.appliance,key,0,h.category_code),0)
        self.assertIsNone(self.mod.programme_ancillary_raw(h.appliance,key,0,'hqd_dry'))
        h.dry_category.ancillary_group[key]={"typology":"fixed","fixedValue":3}
        self.assertEqual(self.mod.programme_ancillary_raw(h.appliance,key,0,'hqd_dry'),3)
        self.assertEqual(self.mod.programme_ancillary_raw(h.appliance,key,2,'hqd_dry'),0)
        self.assertEqual(h.coordinator.traffic,[])

    def test_native_sensor_returns_catalog_number_not_shadow(self):
        h=Harness(self.mod)
        key='powderDetergentDose'
        h.category.ancillary_group[key]={"typology":"fixed","fixedValue":2}
        h.set_shadow(key,99)
        sensor=self.mod.HonProgrammeAncillarySensor(h.coordinator,DEVICE_ID)
        sensor.entity_description=types.SimpleNamespace(attr_key=key)
        self.assertEqual(sensor.native_value,2.0)
        h.category.ancillary_group.pop(key)
        self.assertIsNone(sensor.native_value)
        self.assertEqual(h.coordinator.traffic,[])

if __name__=="__main__":unittest.main()
