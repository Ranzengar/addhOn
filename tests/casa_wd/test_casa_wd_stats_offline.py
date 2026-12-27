# SPDX-License-Identifier: AGPL-3.0-or-later
"""Field validation and cloud receipt semantics on actual native sensors."""
from copy import deepcopy
import unittest

from casa_wd_source_harness import SOURCE, DEVICE_ID, Harness, load_driver


RECEIPTS = "casa_wd_statistics_receipts"
AT = "2026-01-02T03:04:05+00:00"


class TestStatisticReceipts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_driver(SOURCE)

    def setUp(self):
        self.h = Harness(self.mod)
        self.h.set_shadow("available", False)
        self.s = {
            sensor.casa_key: sensor
            for sensor in self.mod.create_casa_wd_sensors(
                self.h.coordinator, DEVICE_ID, self.h.data
            )
        }
        self.h.data["statistics"] = {
            "programsCounter": 0,
            "temperatureUsage": {
                "tempUsageStatistics": {"temp0to30": 100, "temp40": 0, "temp60to90": 101}
            },
            "drawerCleaning": {"count": 12, "remaining": -2},
            "mostUsedPrograms": [],
            "loadingPercentage": [],
        }

    def stat(self, field):
        return self.s["stat_" + field]

    def test_known_receipt_and_offline_connection(self):
        self.h.data[RECEIPTS] = {
            "programsCounter": {
                "received_at": AT,
                "source": "statistics_v2",
                "device_connected": False,
            },
            "temperatureUsage": {
                "received_at": AT,
                "source": "statistics_v1",
                "device_connected": True,
                "retained": True,
            },
        }
        cycles = self.stat("programsCounter")
        self.assertTrue(cycles.available)
        self.assertEqual(cycles.native_value, 0)
        attrs = cycles.extra_state_attributes
        self.assertEqual(attrs["data_status"], "cloud_receipt_known")
        self.assertEqual(attrs["cloud_receipt_at"], AT)
        self.assertEqual(attrs["cloud_receipt_source"], "statistics_v2")
        self.assertIs(attrs["appliance_online"], False)
        self.assertIs(attrs["appliance_online_at_receipt"], False)
        self.assertEqual(self.stat("temp40").native_value, 0)
        self.assertEqual(self.stat("temp40").extra_state_attributes["data_status"], "retained_cache")
        self.assertIs(self.stat("temp0to30").extra_state_attributes["appliance_online_at_receipt"], True)
        self.assertFalse(self.stat("temp60to90").available)
        self.assertEqual(self.stat("temp60to90").extra_state_attributes, {})
        # A rebuilt identical coordinator snapshot is not a new cloud receipt.
        self.h.coordinator.data[DEVICE_ID] = dict(self.h.data)
        self.h.coordinator.data[DEVICE_ID][RECEIPTS] = deepcopy(self.h.data[RECEIPTS])
        self.assertEqual(cycles.extra_state_attributes, attrs)

    def test_invalid_or_missing_receipt_never_creates_timestamp(self):
        cycles = self.stat("programsCounter")
        for receipt in (
            None, {"received_at": "bad", "source": "statistics_v2"},
            {"received_at": "2026-12-27T12:00:00", "source": "statistics_v2"},
            {"received_at": AT, "source": "unknown"},
            {"received_at": AT, "source": ["statistics_v2"]},
            {"received_at": AT, "source": "statistics_v2", "retained": "false"},
        ):
            with self.subTest(receipt=receipt):
                self.h.data[RECEIPTS] = {"programsCounter": receipt}
                self.assertTrue(cycles.available)
                attrs = cycles.extra_state_attributes
                self.assertEqual(attrs["data_status"], "provenance_unknown")
                self.assertIsNone(attrs["cloud_receipt_at"])
                self.assertIsNone(attrs["cloud_receipt_source"])
                self.assertIsNone(attrs["appliance_online_at_receipt"])
        self.h.data[RECEIPTS] = {"programsCounter": {
            "received_at": AT, "source": "statistics_v1",
            "device_connected": "false",  # non-boolean receipt metadata is unknown
        }}
        self.assertEqual(cycles.extra_state_attributes["data_status"], "cloud_receipt_known")
        self.assertIsNone(cycles.extra_state_attributes["appliance_online_at_receipt"])

    def test_unknown_live_connection_and_maintenance_isolation(self):
        self.h.set_shadow("available", None)
        self.h.data[RECEIPTS] = {"drawerCleaning": {
            "received_at": AT, "source": "maintenance", "device_connected": None
        }}
        attrs = self.stat("drawerCleaning").extra_state_attributes
        self.assertIsNone(attrs["appliance_online"])
        self.h.data["statistics"]["available"] = True  # unrelated statistics cannot supply connection
        self.assertIsNone(self.stat("drawerCleaning").extra_state_attributes["appliance_online"])
        self.assertEqual(attrs["remaining"], -2)
        self.assertEqual(attrs["cloud_receipt_at"], AT)
        self.assertEqual(self.stat("programsCounter").extra_state_attributes["data_status"], "provenance_unknown")
        self.h.data["attributes"]["available"] = "0"
        self.assertIs(self.stat("programsCounter").extra_state_attributes["appliance_online"], False)
        self.h.data["attributes"]["available"] = "unknown"
        self.assertIsNone(self.stat("programsCounter").extra_state_attributes["appliance_online"])

    def test_empty_valid_sample_distinguished_from_malformed(self):
        for field in ("mostUsedPrograms", "loadingPercentage"):
            sensor = self.stat(field)
            self.assertTrue(sensor.available)
            self.assertEqual(sensor.native_value, 0)
            for value in (None, {}, [{"invalid": True}]):
                self.h.data["statistics"][field] = value
                self.assertFalse(sensor.available)
                self.assertIsNone(sensor.native_value)
                self.assertEqual(sensor.extra_state_attributes, {})

    def test_receipt_without_value_not_available(self):
        field = "programsCounter"
        self.h.data[RECEIPTS] = {field: {
            "received_at": AT, "source": "statistics_v1", "retained": True
        }}
        self.h.data["statistics"].pop(field)
        self.assertFalse(self.stat(field).available)
        self.assertIsNone(self.stat(field).native_value)

    def test_live_state_errors_do_not_bypass_gate(self):
        sensor = self.stat("programsCounter")
        self.assertTrue(sensor.available)
        self.h.coordinator.last_update_success = False
        self.assertFalse(sensor.available)
        self.assertIsNone(sensor.native_value)
        self.assertEqual(sensor.extra_state_attributes, {})
        self.h.coordinator.last_update_success = True
        self.h.data["model"] = "different"
        self.assertFalse(sensor.available)
        self.h.data["model"] = self.mod.MODEL
        self.h.coordinator.data.pop(DEVICE_ID)
        self.assertFalse(sensor.available)
        self.assertEqual(self.h.coordinator.traffic, [])


if __name__ == "__main__":
    unittest.main()
