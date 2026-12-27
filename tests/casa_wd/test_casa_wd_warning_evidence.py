# SPDX-License-Identifier: AGPL-3.0-or-later
"""Offline v2 warning evidence tests against real v1 diagnostic source."""
from datetime import datetime, timedelta, timezone
import sys
import types
from pathlib import Path
import unittest
from types import MappingProxyType

from casa_wd_source_harness import SOURCE, DEVICE_ID, Harness, load_driver, _exec_nodes


class WarningEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Original driver/diagnostic contracts, plus only the new source; no HA.
        cls.mod=load_driver(SOURCE)
        cls.mod.MappingProxyType=MappingProxyType
        _exec_nodes(SOURCE/'casa_wd_warnings.py',cls.mod)

    def setUp(self):
        self.h=Harness(self.mod)
        self.now=datetime.now(timezone.utc)

    def sensor(self):
        return self.mod.create_casa_wd_warning_sensors(self.h.coordinator, DEVICE_ID, self.h.data)[0]

    def set_observed(self, field, value, delta=0):
        self.h.set_shadow(field,value)
        self.h.appliance.attributes["parameters"][field]._received_at=self.now-timedelta(seconds=delta)

    def test_exact_model_and_not_problem_sensor(self):
        s=self.sensor()
        self.assertEqual(s.native_value,"mappatura_da_validare")
        self.assertIsNone(s.extra_state_attributes["candidates"]["detWarn"]["problem"])
        self.assertFalse(hasattr(s,"is_on"))
        self.assertEqual(self.mod.create_casa_wd_warning_sensors(self.h.coordinator,DEVICE_ID,{**self.h.data,"model":"other"}),[])
        self.assertEqual(self.mod.create_casa_wd_warning_sensors(self.h.coordinator,DEVICE_ID,{**self.h.data,"type":"TD"}),[])
        self.assertEqual(self.h.coordinator.traffic,[])

    def test_zero_and_one_both_unknown(self):
        for v in (0,1,7):
            self.set_observed("detWarn",v,1)
            e=self.mod.warning_evidence(self.h.data,"detWarn",self.now)
            self.assertEqual(e["raw"],v)
            self.assertEqual(e["status"],"recent_change")
            self.assertIsNone(self.mod.verified_warning(self.h.data,"detWarn",self.now))
        self.assertEqual(self.h.coordinator.traffic,[])

    def test_historical_and_clock_anomaly(self):
        self.set_observed("softWarn",0,901)
        e=self.mod.warning_evidence(self.h.data,"softWarn",self.now)
        self.assertEqual(e["status"],"historical")
        self.assertIsNone(self.mod._decode_verified_sample(e,{0:False,1:True}))
        self.set_observed("softWarn",0,-60)
        e=self.mod.warning_evidence(self.h.data,"softWarn",self.now)
        self.assertEqual(e["status"],"clock_unverified")
        self.assertIsNone(self.mod._decode_verified_sample(e,{0:False,1:True}))

    def test_fake_future_mapping_only(self):
        decode=self.mod._decode_verified_sample
        for raw,want in [(0,False),(1,True),(5,None),(True,None),("1",None),(float("nan"),None)]:
            self.assertIs(decode({"raw":raw,"status":"recent_change"},{0:False,1:True}),want)
        self.assertIsNone(decode({"raw":1,"status":"recent_change"},{1:True}))
        self.assertIsNone(decode({"raw":1,"status":"recent_change"},{0:0,1:1}))
        self.assertIsNone(decode({"raw":True,"status":"recent_change"},{0:False,1:True}))
        self.assertFalse(self.mod.VALIDATED_WARNING_CODES)

    def test_missing_optimistic_and_disconnected(self):
        self.h.data["settings"]={"softWarn":1}
        self.assertEqual(self.mod.warning_evidence(self.h.data,"softWarn",self.now),{"status":"not_observed"})
        self.set_observed("softWarn",0,1)
        self.h.appliance.attributes["parameters"]["softWarn"].value="1"
        self.assertEqual(self.mod.warning_evidence(self.h.data,"softWarn",self.now),{"status":"not_observed"})
        raw=self.sensor()
        self.h.set_shadow("available",False)
        self.assertIsNone(raw.native_value)
        self.assertEqual(raw.extra_state_attributes,{})
        self.assertEqual(self.h.coordinator.traffic,[])

if __name__=="__main__":unittest.main()
