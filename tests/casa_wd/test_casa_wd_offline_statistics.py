# SPDX-License-Identifier: AGPL-3.0-or-later
"""Synthetic integration-facing QA for the exact v0.2.2 entity source.

Uses the existing source harness (real definitions + deliberately narrow HA
boundaries). Does not connect to HA/hOn, change remote control, or send commands.
Set ADDHON_WD_TEST_SOURCE to the merged integration checkout. While reviewing
an isolated diagnostic overlay, ADDHON_WD_TEST_STATISTICS_SOURCE may point to
its casa_wd_diagnostics.py; that exact source is then loaded into the harness.
"""
from datetime import datetime
import os
from pathlib import Path
import unittest

from casa_wd_source_harness import DEVICE_ID, Harness, SOURCE, _exec_nodes, load_driver


_RECEIPTS = 'casa_wd_statistics_receipts'
_AT = '2026-01-03T08:30:00+00:00'
_CHECKUP = '2026-01-01T04:05:06+00:00'
_STATS = {
    'programsCounter': 0,
    'temperatureUsage': {'tempUsageStatistics': {'temp0to30': 80, 'temp40': 0, 'temp60to90': 20}},
    'filterCleaning': {'tot': 10, 'count': 0, 'remaining': 10, 'percentage': 0},
    'drumCleaning': {'tot': 20, 'count': 2, 'remaining': 18, 'percentage': 10},
    'drawerCleaning': {'tot': 10, 'count': 4, 'remaining': 6, 'percentage': 40},
    'lastCheckup': _CHECKUP,
    'mostUsedPrograms': [{'programName': 'HQD_DRY', 'count': 3}],
    'loadingPercentage': [{'current': 1, 'max': 2}],
    'resultCode': '0',
}
_EXPECTED = {
    'programsCounter': 0, 'temp0to30': 80, 'temp40': 0, 'temp60to90': 20,
    'filterCleaning': 0, 'drumCleaning': 2, 'drawerCleaning': 4,
    'lastCheckup': datetime.fromisoformat(_CHECKUP),
    'mostUsedPrograms': 1, 'loadingPercentage': 1, 'resultCode': '0',
}
_DISABLED = {'filterCleaning', 'drumCleaning', 'resultCode'}


def _receipt(*, at=_AT, source='statistics_v2', connected=False, retained=False, **extra):
    return {'received_at': at, 'source': source, 'device_connected': connected,
            'retained': retained, **extra}


class TestOfflineStatisticIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod = load_driver(SOURCE)
        if overlay := os.environ.get('ADDHON_WD_TEST_STATISTICS_SOURCE'):
            _exec_nodes(Path(overlay), cls.mod)

    def setUp(self):
        import copy
        self.h = Harness(self.mod)
        self.h.data['statistics'] = copy.deepcopy(_STATS)
        self.s = {e.casa_key: e for e in self.mod.create_casa_wd_sensors(
            self.h.coordinator, DEVICE_ID, self.h.data)}
        self.stat = {key[5:]: sensor for key, sensor in self.s.items()
                     if key.startswith('stat_')}

    def tearDown(self):
        # Property reads must not initiate network/commands or force coordinator
        # publications; a real refresh remains the existing integration cadence.
        self.assertEqual(self.h.coordinator.traffic, [])
        self.assertEqual(self.h.coordinator.state_updates, 0)

    def offline(self):
        self.h.set_shadow('available', False)
        self.h.data['connected'] = False
        self.h.appliance.connection = False

    def test_all_eleven_statistics_readable_offline_without_live_shadow(self):
        # All existing identities and HA defaults remain unchanged; avoid
        # silently losing Recorder history or enabling disabled diagnostics.
        self.assertEqual(set(self.stat), set(_EXPECTED))
        self.h.set_shadow('temp40', '9')
        self.h.set_shadow('dryTime', '4')
        self.offline()
        for field, expected in _EXPECTED.items():
            with self.subTest(field=field):
                sensor = self.stat[field]
                self.assertEqual(sensor._attr_unique_id, f'{DEVICE_ID}_casa_wd_stat_{field}')
                self.assertEqual(sensor._attr_entity_registry_enabled_default, field not in _DISABLED)
                self.assertTrue(sensor.available)
                self.assertEqual(sensor.native_value, expected)
                self.assertIsNone(getattr(sensor, '_attr_state_class', None))
                attrs = sensor.extra_state_attributes
                self.assertEqual(attrs['field'], field)
                self.assertTrue(attrs['source'].startswith('hOn statistics'))  # private UI discovery contract
                self.assertIs(attrs['appliance_online'], False)
        for key in ('raw_temp40', 'raw_dryTime', 'technical_inventory'):
            with self.subTest(raw=key):
                sensor = self.s[key]
                self.assertFalse(sensor.available)
                self.assertIsNone(sensor.native_value)
                self.assertEqual(sensor.extra_state_attributes, {})

    def test_offline_payload_without_provenance_never_invents_freshness(self):
        self.offline()
        # A pre-existing statistics dictionary is not evidence that the endpoint
        # responded during this refresh; lastCheckup is a content date only.
        for field in ('programsCounter', 'lastCheckup', 'temp40'):
            with self.subTest(field=field):
                s = self.stat[field]
                self.assertTrue(s.available)
                a = s.extra_state_attributes
                self.assertEqual(a['data_status'], 'provenance_unknown')
                self.assertIsNone(a['cloud_receipt_at'])
                self.assertIsNone(a['cloud_receipt_source'])
                self.assertIsNone(a['appliance_online_at_receipt'])
        self.assertEqual(self.stat['lastCheckup'].native_value.isoformat(), _CHECKUP)

    def test_receipt_is_field_scoped_and_retained_has_original_timestamp(self):
        self.offline()
        cache_at = '2026-01-02T05:10:00+00:00'
        self.h.data[_RECEIPTS] = {
            'programsCounter': _receipt(),
            'temperatureUsage': _receipt(source='statistics_v1'),
            'drawerCleaning': _receipt(at=cache_at, source='maintenance', connected=True, retained=True),
            # This must not establish a receipt for other fields nor be copied in attributes.
            'unmapped': _receipt(secret='SYNTHETIC-PRIVATE'),
        }
        for field in ('programsCounter', 'temp0to30', 'temp40', 'temp60to90'):
            with self.subTest(field=field):
                a = self.stat[field].extra_state_attributes
                self.assertEqual(a['data_status'], 'cloud_receipt_known')
                self.assertEqual(datetime.fromisoformat(a['cloud_receipt_at']), datetime.fromisoformat(_AT))
                self.assertEqual(a['cloud_receipt_source'], 'statistics_v2' if field == 'programsCounter' else 'statistics_v1')
                self.assertIs(a['appliance_online_at_receipt'], False)
        drawer = self.stat['drawerCleaning']
        retained = drawer.extra_state_attributes
        self.assertEqual(retained['data_status'], 'retained_cache')
        self.assertEqual(datetime.fromisoformat(retained['cloud_receipt_at']), datetime.fromisoformat(cache_at))
        self.assertEqual(retained['cloud_receipt_source'], 'maintenance')
        self.assertIs(retained['appliance_online_at_receipt'], True)
        self.assertIs(retained['appliance_online'], False)
        self.assertEqual(self.stat['drumCleaning'].extra_state_attributes['data_status'], 'provenance_unknown')
        # Read again after the device context changes but the response does not:
        # receipt timestamp, status and receipt-time connectivity must not move.
        self.h.set_shadow('available', True)
        self.h.data['connected'] = True
        self.h.appliance.connection = True
        refreshed = drawer.extra_state_attributes
        self.assertIs(refreshed['appliance_online'], True)
        for key in ('cloud_receipt_at', 'cloud_receipt_source', 'appliance_online_at_receipt', 'data_status'):
            self.assertEqual(retained[key], refreshed[key])
        self.assertNotIn('SYNTHETIC-PRIVATE', repr(refreshed))

    def test_verified_projection_is_authoritative_even_when_empty(self):
        self.offline()
        self.h.data["statistics"] = {
            "programsCounter": 999, "errorMessage": "SYNTHETIC",
            "drawerCleaning": {"count": 999},
        }
        self.h.data["casa_wd_verified_statistics"] = {}
        self.assertFalse(self.stat["programsCounter"].available)
        self.assertIsNone(self.stat["drawerCleaning"].native_value)
        self.h.data["casa_wd_verified_statistics"] = {"drawerCleaning": {"count": 0}}
        self.h.data[_RECEIPTS] = {"drawerCleaning": _receipt(source="maintenance")}
        self.assertFalse(self.stat["programsCounter"].available)
        self.assertEqual(self.stat["drawerCleaning"].native_value, 0)
        self.assertEqual(self.stat["drawerCleaning"].extra_state_attributes["data_status"], "cloud_receipt_known")
        self.h.data["attributes"]["available"] = True
        self.h.data["casa_wd_appliance_online"] = False
        self.assertIs(self.stat["drawerCleaning"].extra_state_attributes["appliance_online"], False)
        self.h.data["casa_wd_appliance_online"] = None
        self.assertIsNone(self.stat["drawerCleaning"].extra_state_attributes["appliance_online"])

    def test_legacy_invalid_counts_not_available(self):
        self.offline()
        self.h.data["statistics"] = {"programsCounter": 0.5,
            "drawerCleaning": {"count": -1}, "mostUsedPrograms": [
                {"programName": "HQD_SMART", "count": 2.5}]}
        for field in ("programsCounter", "drawerCleaning", "mostUsedPrograms"):
            self.assertFalse(self.stat[field].available)
            self.assertIsNone(self.stat[field].native_value)

    def test_bad_receipt_cannot_promote_or_reveal_cached_value(self):
        self.offline()
        for receipt in (
            _receipt(at='synthetic nonsense timestamp'),
            _receipt(at='2026-01-03T08:30:00'),  # no timezone
            _receipt(source='SYNTHETIC-PRIVATE'),
            _receipt(retained='false'),  # malformed present flag cannot be promoted
            _receipt(retained=None),
            'SYNTHETIC-PRIVATE',
        ):
            with self.subTest(receipt_type=type(receipt).__name__):
                self.h.data[_RECEIPTS] = {'programsCounter': receipt}
                sensor = self.stat['programsCounter']
                self.assertTrue(sensor.available)
                self.assertEqual(sensor.native_value, 0)
                a = sensor.extra_state_attributes
                self.assertEqual(a['data_status'], 'provenance_unknown')
                self.assertIsNone(a['cloud_receipt_at'])
                self.assertIsNone(a['cloud_receipt_source'])
                self.assertNotIn('SYNTHETIC-PRIVATE', repr(a))

    def test_unknown_connectivity_not_inferred_from_ambiguous_namespaces(self):
        self.h.data['statistics']['available'] = True
        self.h.data['settings'] = {'available': True}
        self.h.data['connected'] = True
        self.h.appliance.connection = True
        sensor = self.stat['programsCounter']
        receipt = _receipt(connected='false')  # current metadata contract is strict bool/null
        receipt.pop('retained')  # older/optional omission does not invalidate actual receipt
        self.h.data[_RECEIPTS] = {'programsCounter': receipt}
        for available in (None, '', 'not-connected', 2, {'private-key': 'SYNTHETIC-PRIVATE'}):
            with self.subTest(available=type(available).__name__):
                self.h.data['attributes']['available'] = available
                self.assertTrue(sensor.available)
                attrs = sensor.extra_state_attributes
                self.assertIsNone(attrs['appliance_online'])
                self.assertIsNone(attrs['appliance_online_at_receipt'])
                self.assertEqual(attrs['data_status'], 'cloud_receipt_known')
                self.assertNotIn('SYNTHETIC-PRIVATE', repr(attrs))
        self.h.data['attributes'].pop('available')
        self.assertIsNone(sensor.extra_state_attributes['appliance_online'])

    def test_absence_or_invalid_value_not_zero_even_with_receipt(self):
        self.offline()
        self.h.data[_RECEIPTS] = {key: _receipt() for key in _STATS}
        self.h.data['statistics'] = {
            'programsCounter': -1,
            'temperatureUsage': {'tempUsageStatistics': {'temp0to30': 101, 'temp40': True, 'temp60to90': 'inf'}},
            'filterCleaning': {'tot': 10},
            'drumCleaning': None,
            'drawerCleaning': 'malformed',
            'lastCheckup': '2026-01-03',
            'mostUsedPrograms': {'unexpected': 'payload'},
            'loadingPercentage': 'not readings',
            'resultCode': True,
        }
        for statistics in (self.h.data['statistics'], None, [], {}, 'bad'):
            self.h.data['statistics'] = statistics
            for field, sensor in self.stat.items():
                with self.subTest(field=field, payload=type(statistics).__name__):
                    self.assertFalse(sensor.available)
                    self.assertIsNone(sensor.native_value)
                    self.assertEqual(sensor.extra_state_attributes, {})

    def test_coordinator_failure_missing_device_wrong_model_never_leak_cache(self):
        self.offline()
        self.h.data[_RECEIPTS] = {key: _receipt(retained=True) for key in _STATS}
        def unavailable():
            for field, sensor in self.stat.items():
                with self.subTest(field=field):
                    self.assertFalse(sensor.available)
                    self.assertIsNone(sensor.native_value)
                    self.assertEqual(sensor.extra_state_attributes, {})
        self.h.coordinator.last_update_success = False
        unavailable()
        self.h.coordinator.last_update_success = True
        self.h.coordinator.data = {f'{DEVICE_ID}-other': self.h.data}
        unavailable()
        self.h.coordinator.data = None
        unavailable()
        self.h.coordinator.data = {DEVICE_ID: self.h.data}
        real_model = self.h.data['model']
        for model in (None, '', 'synthetic-other-model'):
            self.h.data['model'] = model
            unavailable()
            self.assertEqual(self.mod.create_casa_wd_sensors(self.h.coordinator, DEVICE_ID, self.h.data), [])
        self.h.data['model'] = real_model
        self.h.data['type'] = 'WM'
        unavailable()


if __name__ == '__main__':
    unittest.main()
