# SPDX-License-Identifier: AGPL-3.0-or-later
"""Exercise genuine integration source extraction and native buffer in mock runtime.
This verifies native controls are still staged locally, not a physical operation.
"""
import asyncio
import unittest
from casa_wd_source_harness import SOURCE, BASE, Harness, load_driver

class TestNativeSourceBaseline(unittest.TestCase):
    def setUp(self):
        self.module=load_driver(BASE)
    def test_existing_option_registration_is_real(self):
        harness=Harness(self.module)
        actual=harness.register()
        ids={ent._attr_unique_id for ent in actual}
        self.assertIn('fake-unit_opt_soak_prewash',ids)
        self.assertIn('fake-unit_pause_base',ids) # existing Pause uses the HA boundary double
    def test_exact_native_buffer_is_local(self):
        harness=Harness(self.module)
        opt=next(ent for ent in harness.register() if ent._attr_unique_id=='fake-unit_opt_soak_prewash')
        self.assertFalse(opt.is_on)
        before=harness.pending().copy()
        self.assertEqual(float(harness.category.parameters['haier_SoakPrewashSelection'].value),0)
        asyncio.run(opt.async_turn_on())
        self.assertEqual(harness.pending(),{**before,'haier_SoakPrewashSelection':'2'})
        self.assertEqual(float(harness.category.parameters['haier_SoakPrewashSelection'].value),0, 'pending must not mutate actual command at stage')
        self.assertEqual(harness.coordinator.traffic,[])
        asyncio.run(opt.async_turn_off())
        self.assertEqual(harness.pending(),{**before,'haier_SoakPrewashSelection':'0'})
        self.assertEqual(harness.coordinator.traffic,[])
    def test_real_native_select_clears_buffer_only_on_program_change(self):
        harness=Harness(self.module)
        if not hasattr(self.module,'HonProgramSelect'):
            self.skipTest('select.py not acquired')
        opt=next(ent for ent in harness.register() if ent._attr_unique_id=='fake-unit_opt_soak_prewash')
        asyncio.run(opt.async_turn_on())
        staged=harness.pending().copy()
        harness.select_program(harness.category_code)
        self.assertEqual(harness.pending(),staged)
        harness.select_program('hqd_dry')
        self.assertEqual(harness.pending(),{})
        self.assertIs(opt._selected_category(),harness.dry_category)
        self.assertEqual(harness.coordinator.traffic,[])
    def test_actual_selected_category_resolves_without_program_swap(self):
        harness=Harness(self.module)
        opt=next(ent for ent in harness.register() if ent._attr_unique_id=='fake-unit_opt_soak_prewash')
        self.assertIs(opt._selected_category(),harness.category)
        harness.selected('hqd_dry')
        self.assertIs(opt._selected_category(),harness.dry_category)
        self.assertEqual(harness.coordinator.traffic,[])
        self.assertIs(harness.appliance.commands['startProgram'],harness.category)

if __name__=='__main__':
    unittest.main()
