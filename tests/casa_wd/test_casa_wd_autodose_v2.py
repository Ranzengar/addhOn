# SPDX-License-Identifier: AGPL-3.0-or-later
"""Offline v2 AutoDose hardening: real extracted gate/switch/Start source.

The rule branches are synthetic examples of the installed engine's documented
grammar. They are NOT claimed model-specific enum or command evidence.
"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import ast
import asyncio
import hashlib
import sys
import time
import unittest
import weakref

from casa_wd_source_harness import SOURCE, DEVICE_ID, Harness, HomeAssistantError, load_driver, MockCommand

PATCHED=SOURCE
FIELD='autoDetergentStatus'
SOFT='autoSoftenerStatus'
OTHER='haier_SoakPrewashSelection'
TRIGGER='remoteVisible'


class AutoDoseV2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mod=load_driver(PATCHED)
        cls.mod.hashlib=hashlib
        cls.mod.weakref=weakref

    def harness(self, **kwargs):
        h=Harness(self.mod, **kwargs)
        h.appliance.options={}
        h.appliance.followed_starts=0
        for category in h.category.categories.values():
            category.data={}
            category.appliance=h.appliance
        return h

    def switches(self,h):
        return {entity._param:entity for entity in h.register() if isinstance(entity,self.mod.HonCasaWdAutoDoseSwitch)}

    def stage(self,h,field=FIELD,value='0'):
        e=self.switches(h)[field]
        self.assertTrue(e.available)
        asyncio.run(e.async_turn_off() if value=='0' else e.async_turn_on())
        self.assertEqual(h.pending()[field],value)
        self.assertEqual(h.coordinator.traffic,[])
        return e

    def guard(self,h,**kwargs):
        return self.mod.refuse_unless_autodose_choices_valid(
            h.data,h.coordinator,h.category_code,h.pending().copy(),**kwargs,
        )

    def assert_guard_refuses(self,h):
        before=h.pending().copy()
        with self.assertRaises(HomeAssistantError):
            self.guard(h)
        # Rejection occurs in the real button before the executor/physical send.
        button=self.mod.HonProgramCommandButton(h.coordinator, DEVICE_ID, object(), command_name='startProgram',unique_suffix='start_program',translation_key='start_program',icon='mdi:play')
        with self.assertRaises(HomeAssistantError):
            asyncio.run(button.async_press())
        self.assertEqual(h.pending(),before)
        self.assertEqual(h.coordinator.traffic,[])

    def test_native_switch_and_all_three_guard_phases(self):
        h=self.harness()
        original={k:p.value for k,p in h.category.parameters.items()}
        e=self.stage(h)
        self.assertFalse(e.is_on)
        self.stage(h,SOFT,'1')
        self.assertEqual(h.pending(),{'delayTime':'0', FIELD:'0',SOFT:'1'})
        self.assertEqual({k:p.value for k,p in h.category.parameters.items()},original)
        self.guard(h)
        self.guard(h,selected_command=h.category)
        with self.assertRaises(HomeAssistantError):
            self.guard(h,selected_command=h.category,require_applied=True,applied=[FIELD,SOFT])
        h.category.parameters[FIELD].value='0'
        h.category.parameters[SOFT].value='1'
        self.guard(h,selected_command=h.category,require_applied=True,applied=[FIELD,SOFT])
        with self.assertRaises(HomeAssistantError):
            self.guard(h,selected_command=h.category,require_applied=True,applied=[FIELD])
        self.assertEqual(h.coordinator.traffic,[])

    def test_raw_ancillary_wrapped_and_unwrapped_dependencies(self):
        for src in ('ancillary_group','data'):
            for mode in ('target','trigger','extra','reference','alias'):
                for wrapped in (True,False):
                    with self.subTest(src=src,mode=mode,wrapped=wrapped):
                        h=self.harness()
                        e=self.switches(h)[FIELD] # existing registered switch
                        if mode=='target':
                            tree={FIELD:{TRIGGER:{'1':'0'}}}
                        elif mode=='trigger':
                            tree={OTHER:{FIELD:{'1':'0'}}}
                        elif mode=='extra':
                            tree={OTHER:{TRIGGER:{'1':{FIELD:{'0':'1'}}}}}
                        elif mode=='alias':
                            tree={OTHER:{'dosageAlias':{'1':'0'}}}
                            h.appliance.options={'dosageAlias':FIELD}
                        else:
                            tree={OTHER:{TRIGGER:{'1':{'typology':'fixed','fixedValue':'@'+FIELD}}}}
                        node={'typology':'fixed','category':'rule','mandatory':0,'fixedValue':tree} if wrapped else tree
                        getattr(h.category,src)['programRules']=node
                        self.assertFalse(e.available)
                        with self.assertRaises(HomeAssistantError):
                            asyncio.run(e.async_turn_on())
                        self.assertNotIn(FIELD,h.pending())
                        self.assertEqual(h.coordinator.traffic,[])

    def test_unrelated_known_raw_rules_are_inspected_not_blindly_denied(self):
        for wrapped in (True,False):
            with self.subTest(wrapped=wrapped):
                h=self.harness()
                tree={OTHER:{TRIGGER:{'0|1':{'typology':'fixed','fixedValue':'0'}}}}
                h.category.ancillary_group['programRules']=(
                    {'category':'rule','fixedValue':tree,'mandatory':'0'} if wrapped else tree
                )
                self.stage(h)
                self.guard(h)

    def test_valid_typed_and_raw_views_then_changed_echo(self):
        h=self.harness()
        tree={OTHER:{TRIGGER:{'1':{'typology':'fixed','fixedValue':'0'}}}}
        node={'typology':'fixed','category':'rule','mandatory':0,'fixedValue':tree}
        h.category.parameters['programRules']=self.mod.HonParameterFixed('programRules',node,'ancillaryParameters')
        h.category.ancillary_group['programRules']=node
        h.category.rule_targets={OTHER}
        self.stage(h)
        self.guard(h)
        h.category.parameters['programRules'].value={OTHER:{TRIGGER:{'0':'0'}}}
        self.assert_guard_refuses(h)

    def test_unknown_rule_branches_fail_closed(self):
        cases=[
            None, [], {}, # {} is a valid no-rules tree and checked separately
            {'category':'rule','typology':'fixed','fixedValue':None},
            {'category':'rule','typology':'unknown','fixedValue':{}},
            {'category':'rule','typology':'fixed','fixedValue':{},'enumValues':{}},
            {'category':'rule','typology':'fixed','fixedValue':{},'unrecognized':1},
            {OTHER:None}, {OTHER:{TRIGGER:None}},
            {OTHER:{TRIGGER:{'1':{'typology':'unknown','fixedValue':'0'}}}},
            {OTHER:{TRIGGER:{'1':{'typology':'fixed','fixedValue':'0','expression':'something'}}}},
            {OTHER:{TRIGGER:{'1':{'typology':'enum','enumValues':[]}}}},
            {OTHER:{'unrecognizedTrigger':{'1':'0'}}},
            {'unknownTarget':{TRIGGER:{'1':'0'}}},
            {OTHER:{TRIGGER:{'1':{'$unrecognized':{'0':'1'}}}}},
            {OTHER:{TRIGGER:{'1':{'typology':'fixed','fixedValue':'x'*1025}}}},
            {OTHER:{TRIGGER:{'1':{'typology':'fixed','fixedValue':float('nan')}}}},
            {'x'*161:{TRIGGER:{'1':'0'}}},
        ]
        for node in cases:
            if node == {}:
                continue
            with self.subTest(node_kind=type(node).__name__):
                h=self.harness()
                e=self.switches(h)[FIELD]
                h.category.ancillary_group['programRules']=node
                self.assertFalse(e.available)
                with self.assertRaises(HomeAssistantError):
                    asyncio.run(e.async_turn_off())
                self.assertNotIn(FIELD,h.pending())
        h=self.harness()
        h.category.ancillary_group['programRules']={}
        self.stage(h)
        self.guard(h)

    def test_mismatch_bound_depth_and_unknown_runtime_rule(self):
        for mode in ('duplicate','depth','cyclic','size','runtime','missing_group','missing_data'):
            with self.subTest(mode=mode):
                h=self.harness()
                e=self.switches(h)[FIELD]
                if mode=='duplicate':
                    h.category.ancillary_group['programRules']={OTHER:{TRIGGER:{'1':'0'}}}
                    h.category.data['programRules']={OTHER:{TRIGGER:{'0':'0'}}}
                elif mode=='depth':
                    branch={'typology':'fixed','fixedValue':'0'}
                    for _ in range(20):
                        branch={TRIGGER:{'1':branch}}
                    h.category.ancillary_group['programRules']={OTHER:{TRIGGER:{'1':branch}}}
                elif mode=='cyclic':
                    tree={OTHER:{TRIGGER:{}}}
                    tree[OTHER][TRIGGER]['1']=tree
                    h.category.ancillary_group['programRules']=tree
                elif mode=='size':
                    h.category.ancillary_group['programRules']={OTHER:{TRIGGER:{str(i):'0' for i in range(4001)}}}
                elif mode=='runtime':
                    h.category.rule_targets={OTHER}
                elif mode=='missing_group':
                    h.category.ancillary_group=False
                elif mode=='missing_data':
                    del h.category.data
                self.assertFalse(e.available)
                with self.assertRaises(HomeAssistantError):
                    asyncio.run(e.async_turn_on())
                self.assertNotIn(FIELD,h.pending())

    def test_valid_but_changed_schema_refuses_then_can_restage(self):
        h=self.harness()
        self.stage(h)
        self.guard(h)
        # Both defaults are legal binary values. Merely validating a domain
        # at Start wouldn't notice the declared program schema changed.
        h.category.parameters[FIELD]._attributes['defaultValue']='0'
        self.assert_guard_refuses(h)
        self.stage(h,value='1')
        self.guard(h)
        h.category.ancillary_group['programRules']={OTHER:{TRIGGER:{'1':'0'}}}
        self.assert_guard_refuses(h)

    def test_scope_and_expiry_and_concurrency(self):
        for mode in ('stale_context','old_stage','future_stage','changed_map','external_start','changed_category','remote_invalid','raw_shadow_changed','wrong_group','wrong_runtime_grid','injected'):
            with self.subTest(mode=mode):
                h=self.harness()
                if mode=='injected':
                    h.pending()[FIELD]='0'
                    self.assert_guard_refuses(h)
                    continue
                self.stage(h)
                if mode=='stale_context':
                    h.appliance._last_update=datetime.now()-timedelta(days=1)
                elif mode in ('old_stage','future_stage'):
                    proof=getattr(h.coordinator,self.mod.CASA_WD_STAGE_STORE)[DEVICE_ID]
                    proof[FIELD]=proof[FIELD][:-1]+(time.monotonic()+(-601 if mode=='old_stage' else 5),)
                elif mode=='changed_map':
                    getattr(h.coordinator,self.mod.PROGRAM_PENDING_OPTIONS)[DEVICE_ID]=h.pending().copy()
                elif mode=='external_start':
                    h.appliance.followed_starts+=1
                elif mode=='changed_category':
                    other=MockCommand(h.category.parameters.copy(),h.coordinator,fixed_factory=h.fixed)
                    other.data={}
                    other.appliance=h.appliance
                    other.categories=h.category.categories
                    h.category.categories[h.category_code]=other
                elif mode=='remote_invalid':
                    h.set_shadow('remoteCtrValid',None)
                elif mode=='raw_shadow_changed':
                    h.appliance.attributes['parameters']['remoteCtrValid'].value='0'
                elif mode=='wrong_group':
                    h.category.parameters[FIELD]._group='ancillaryParameters'
                elif mode=='wrong_runtime_grid':
                    h.category.parameters[FIELD].max=2
                self.assert_guard_refuses(h)

    def test_failed_native_buffer_rolls_back_only_field(self):
        h=self.harness()
        e=self.stage(h)
        self.stage(h,SOFT,'1')
        proof=getattr(h.coordinator,self.mod.CASA_WD_STAGE_STORE)[DEVICE_ID]
        self.assertIn(FIELD,proof)
        original=h.pending().copy()
        native=e._buffer
        def failing(value):
            native(value)
            raise RuntimeError('mock listener failure')
        e._buffer=failing
        with self.assertRaises(HomeAssistantError):
            asyncio.run(e.async_turn_on())
        self.assertEqual(h.pending(),original)
        self.assertNotIn(FIELD,proof)
        self.assertIn(SOFT,proof)
        self.assert_guard_refuses(h)

    def test_malformed_stage_rolls_back_only_new_field(self):
        h=self.harness()
        e=self.switches(h)[FIELD]
        old=h.pending().copy()
        native=e._buffer
        def changing(value):
            native(value)
            h.category.parameters[FIELD]._attributes['defaultValue']='0'
        e._buffer=changing
        with self.assertRaises(HomeAssistantError):
            asyncio.run(e.async_turn_on())
        self.assertEqual(h.pending(),old)
        self.assertEqual(h.coordinator.traffic,[])

    def test_expired_display_unknown_but_can_be_restaged(self):
        h=self.harness()
        e=self.stage(h)
        proof=getattr(h.coordinator,self.mod.CASA_WD_STAGE_STORE)[DEVICE_ID]
        self.assertTrue(self.mod.pending_autodose_proof_valid(h.data,h.coordinator,h.category_code,FIELD,'0'))
        proof[FIELD]=proof[FIELD][:-1]+(time.monotonic()-601,)
        self.assertFalse(self.mod.pending_autodose_proof_valid(h.data,h.coordinator,h.category_code,FIELD,'0'))
        self.assertTrue(e.available)
        self.assertIsNone(e.is_on)
        self.stage(h)
        self.assertTrue(self.mod.pending_autodose_proof_valid(h.data,h.coordinator,h.category_code,FIELD,'0'))
        self.assertFalse(e.is_on)

    def test_native_clear_and_recreate_same_program_never_reuses_proof(self):
        h=self.harness()
        self.stage(h)
        old=h.pending()
        h.select_program('hqd_dry')
        h.select_program(h.category_code)
        new={'delayTime':'0', FIELD:'0'}
        getattr(h.coordinator,self.mod.PROGRAM_PENDING_OPTIONS)[DEVICE_ID]=new
        self.assertEqual(old,new)
        self.assertIsNot(old,new)
        self.assert_guard_refuses(h)
        self.stage(h)
        self.guard(h)

    def test_native_program_selection_clears_and_same_retains(self):
        h=self.harness()
        self.stage(h)
        h.select_program(h.category_code)
        self.guard(h) # existing behavior same code retains options/proof
        h.select_program('hqd_dry')
        self.assertEqual(h.pending(),{})
        self.assertEqual(h.coordinator.traffic,[])

    def test_other_model_registrations_unchanged(self):
        for model,kind in [('different','WD'),('HWD100BD1499U1NI','WM'),('HWD100BD1499U1NI','TD')]:
            h=self.harness(model=model,appliance_type=kind)
            self.assertEqual(self.switches(h),{})
            self.assertEqual(h.coordinator.traffic,[])

    def test_native_call_sites_are_guarded(self):
        switch=ast.parse((PATCHED/'switch.py').read_text())
        cl=next(n for n in switch.body if isinstance(n,ast.ClassDef) and n.name=='HonCasaWdAutoDoseSwitch')
        stage=next(n for n in cl.body if isinstance(n,ast.FunctionDef) and n.name=='_stage')
        calls=[n for n in ast.walk(stage) if isinstance(n,ast.Call)]
        self.assertEqual(sum(isinstance(n.func,ast.Name) and n.func.id=='casa_wd_record_stage' for n in calls),1)
        self.assertFalse(any(isinstance(n.func,ast.Attribute) and n.func.attr=='_buffer' for n in calls))
        button=ast.parse((PATCHED/'button.py').read_text())
        cl=next(n for n in button.body if isinstance(n,ast.ClassDef) and n.name=='HonProgramCommandButton')
        press=next(n for n in cl.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='async_press')
        guards=sorted([n.lineno for n in ast.walk(press) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='refuse_unless_autodose_choices_valid'])
        sends=[n.lineno for n in ast.walk(press) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and n.func.attr=='send']
        self.assertEqual(len(guards),3)
        self.assertEqual(len(sends),1)
        self.assertLess(guards[-1],sends[0])


if __name__=='__main__':
    unittest.main()
