# SPDX-License-Identifier: AGPL-3.0-or-later
"""Actual patch diagnostic class/registry tests without HA runtime/network.
Exercise installed base and HonAttribute source with a fake coordinator/entity boundary.
"""
from datetime import datetime, timezone
import ast
import unittest
from casa_wd_source_harness import SOURCE, DEVICE_ID, Harness, load_driver

PATCHED=SOURCE

class TestNativeDiagnostics(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.mod=load_driver(PATCHED)
    def harness(self,**kwargs): return Harness(self.mod,**kwargs)
    def sensors(self,h): return {e.casa_key:e for e in self.mod.create_casa_wd_sensors(h.coordinator,DEVICE_ID,h.data)}
    def test_inventory_model_scope_and_entity_category(self):
        h=self.harness();ss=self.sensors(h)
        self.assertEqual(len(ss),58)
        self.assertEqual(len(ss),len({e._attr_unique_id for e in ss.values()}))
        self.assertEqual(len([s for s in ss.values() if s._attr_entity_registry_enabled_default]),20)
        self.assertTrue(all(e._attr_entity_category=='diagnostic' for e in ss.values()))
        self.assertEqual(len(self.mod.CATALOGUE_FIELDS),30)
        for field in self.mod.CATALOGUE_FIELDS:
            self.assertIn('raw_'+field,ss)
        self.assertTrue(all(not hasattr(e,'async_turn_on') and not hasattr(e,'async_set_native_value') for e in ss.values()))
        for changes in ({'model':None},{'model':'different'},{'appliance_type':'WM'},{'appliance_type':'TD'}):
            with self.subTest(case=changes): self.assertEqual(self.sensors(self.harness(**changes)),{})
        self.assertEqual(h.coordinator.traffic,[])
    def test_actual_provenance_numeric_zero_and_update(self):
        h=self.harness();raw=self.sensors(h)['raw_autoDetergentStatus']
        self.assertIsNone(raw.native_value)
        h.set_shadow('autoDetergentStatus','0')
        self.assertEqual(raw.native_value,0)
        attrs=raw.extra_state_attributes
        self.assertEqual(attrs['received_via'],'rest')
        self.assertIsNotNone(attrs['received_at'])
        h.set_shadow('autoDetergentStatus','1')
        self.assertEqual(raw.native_value,1)
        h.set_shadow('autoDetergentStatus',None)
        self.assertIsNone(raw.native_value)
        self.assertNotIn('received_at',raw.extra_state_attributes)
        self.assertEqual(h.coordinator.traffic,[])
    def test_untrusted_raw_never_falls_through_to_setting_or_optimistic_value(self):
        h=self.harness();raw=self.sensors(h)['raw_dryTime']
        h.data['settings']={'dryTime':'4'}
        h.data['statistics']={'dryTime':7}
        h.data['attributes']['dryTime']='4'
        self.assertIsNone(raw.native_value)
        h.set_shadow('dryTime','4')
        self.assertEqual(raw.native_value,4)
        actual=h.appliance.attributes['parameters']['dryTime']
        actual.value='8' # direct write, not receipt
        self.assertIsNone(raw.native_value)
        h.set_shadow('dryTime','4');actual=h.appliance.attributes['parameters']['dryTime'];actual.update({'parNewVal':'5'},shield=True)
        self.assertIsNone(raw.native_value)
        good=self.mod.HonAttribute({'parNewVal':'7','lastUpdate':datetime.now(timezone.utc).isoformat()})
        h.data['attributes']['dryTime']=good # flattened candidate must not override invalid nested value
        self.assertIsNone(raw.native_value)
        h.appliance.attributes['parameters'].pop('dryTime')
        self.assertIsNone(raw.native_value) # direct value remains ambiguous with settings/statistics
        h.data['settings'].pop('dryTime');h.data['statistics'].pop('dryTime')
        self.assertEqual(raw.native_value,7) # only proven HonAttribute fallback accepted
        for bad in ('abc','inf','nan','1234567890123456789012345678901234567890'):
            h.set_shadow('dryTime',bad)
            self.assertIsNone(raw.native_value)
        self.assertEqual(h.coordinator.traffic,[])
    def test_disconnected_missing_and_registry_changed(self):
        h=self.harness();raw=self.sensors(h)['raw_dryTime'];h.set_shadow('dryTime','4')
        self.assertEqual(raw.native_value,4)
        h.set_shadow('available',False);self.assertFalse(raw.available);self.assertIsNone(raw.native_value);self.assertEqual(raw.extra_state_attributes,{})
        h.set_shadow('available',True);h.data['model']='different';self.assertFalse(raw.available);self.assertIsNone(raw.native_value)
    def test_stats_counters_separate_and_no_guessed_load_ratio(self):
        h=self.harness();ss=self.sensors(h)
        h.data['statistics']={'programsCounter':10,'temperatureUsage':{'tempUsageStatistics':{'temp0to30':87,'temp40':0,'temp60to90':101}},'drawerCleaning':{'count':12,'tot':10,'remaining':-2,'percentage':120},'loadingPercentage':[{'current':5,'max':0},{'current':2,'max':4},{'current':3,'max':-1}], 'lastCheckup':'2026-01-02T03:04:05+00:00','mostUsedPrograms':[{'programName':'HQD_DRY','count':3,'unexpected':'private-value'},{'programName':'HQD_DRY','count':2},{'programName':'invalid email@example.test','count':0},{'programName':'HQD_SMART','count':-1}]}
        self.assertEqual(ss['stat_programsCounter'].native_value,10)
        self.assertEqual(ss['stat_temp0to30'].native_value,87)
        self.assertEqual(ss['stat_temp40'].native_value,0)
        self.assertIsNone(ss['stat_temp60to90'].native_value)
        self.assertEqual(ss['stat_drawerCleaning'].native_value,12)
        self.assertEqual(ss['stat_drawerCleaning'].extra_state_attributes['remaining'],-2)
        self.assertEqual(ss['stat_loadingPercentage'].native_value,2)
        self.assertEqual(ss['stat_loadingPercentage'].extra_state_attributes['records_with_positive_max'],1)
        self.assertEqual(ss['stat_mostUsedPrograms'].native_value,2) # duplicates remain distinct
        self.assertEqual(ss['stat_mostUsedPrograms'].extra_state_attributes['rows'],[{'programName':'HQD_DRY','count':3},{'programName':'HQD_DRY','count':2}])
        self.assertEqual(ss['stat_lastCheckup'].native_value.isoformat(),'2026-01-02T03:04:05+00:00')
        self.assertIsNone(ss['raw_temp0to30'].native_value) # separate shadow key
        h.set_shadow('temp0to30','9')
        self.assertEqual(ss['raw_temp0to30'].native_value,9)
        self.assertEqual(ss['stat_temp0to30'].native_value,87)
        self.assertEqual(h.coordinator.traffic,[])
    def test_technical_inventory_withholds_raw_text_and_duplicate_errors(self):
        h=self.harness();technical=self.sensors(h)['technical_inventory']
        for field in self.mod.WITHHELD_TECHNICAL: h.set_shadow(field,88)
        h.set_shadow('dryStatus','1');h.set_shadow('voiceModuleVolume','0')
        values=technical.extra_state_attributes['observed_values']
        self.assertFalse(set(self.mod.WITHHELD_TECHNICAL)&set(values))
        self.assertEqual(values['dryStatus'],1);self.assertEqual(values['voiceModuleVolume'],0)
        self.assertEqual(technical.native_value,2)
        self.assertEqual(h.coordinator.traffic,[])
    def test_native_sensor_platform_hook_present(self):
        tree=ast.parse((PATCHED/'sensor.py').read_text(encoding='utf-8'))
        setup=next(node for node in tree.body if isinstance(node,ast.AsyncFunctionDef) and node.name=='async_setup_entry')
        calls=[node for node in ast.walk(setup) if isinstance(node,ast.Call) and isinstance(node.func,ast.Name) and node.func.id=='create_casa_wd_sensors']
        self.assertEqual(len(calls),1)

if __name__=='__main__': unittest.main()
