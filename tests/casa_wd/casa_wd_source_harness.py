# SPDX-License-Identifier: AGPL-3.0-or-later
"""Load exact integration source definitions with offline HA dependencies.

This is deliberately not a replacement driver: AST extraction runs real source
functions/classes including the native pending buffer. No source patches, no live
network, no devices, no actual HA service dispatch. Dependency stubs are narrow;
when an unexpected dependency is required, the test fails instead of granting it.
"""
from __future__ import annotations
import ast
import dataclasses
import logging
import hashlib
import importlib.util
import os
import weakref
import math
import re
import time
import types
from datetime import datetime, timedelta, timezone
from typing import Final, Optional
from collections.abc import Mapping
from decimal import Decimal
from types import MappingProxyType
from pathlib import Path
import sys

def _source_root():
    """Find the real repository integration source or an explicitly staged copy."""
    override = os.environ.get("ADDHON_WD_TEST_SOURCE")
    candidates = [Path(override)] if override else [
        parent / "custom_components" / "addhon"
        for parent in Path(__file__).resolve().parents
    ]
    for candidate in candidates:
        if (candidate / "casa_wd_capabilities.py").is_file():
            required = (
                "const.py", "base_entity.py", "hon_commands.py", "program_options.py",
                "client/engine/attributes.py", "client/engine/parameter/base.py",
                "client/engine/parameter/range.py", "client/engine/parameter/fixed.py",
                "client/engine/appliance.py", "remote_control.py", "select.py",
                "button.py", "sensor.py", "switch.py", "diagnostics.py",
                "casa_wd_autodose.py", "casa_wd_diagnostics.py", "casa_wd_warnings.py",
                "casa_wd_capabilities.py", "casa_wd_dry_refresh.py",
                "casa_wd_locale.py", "translations/casa_wd/it.json",
            )
            missing = [name for name in required if not (candidate / name).is_file()]
            if missing:
                raise RuntimeError(f"Integration source incomplete: {missing}")
            return candidate.resolve()
    raise RuntimeError("Could not locate custom_components/addhon (set ADDHON_WD_TEST_SOURCE for a staged source copy)")

BASE = _source_root()
SOURCE = BASE
DEVICE_ID='fake-unit'

def load_locale(path=SOURCE):
    """Execute the actual packaged localization loader, including its resource."""
    spec = importlib.util.spec_from_file_location(
        "casa_wd_locale_for_ast_harness", path / "casa_wd_locale.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

class HomeAssistantError(Exception):
    def __init__(self,*args,**kwargs):
        super().__init__(*args)
        self.details=kwargs

class ApiError(Exception):
    pass

class HonParameterRange:
    def __init__(self, lo, hi, step, value):
        self.min=lo
        self.max=hi
        self.step=step
        self.value=str(value)
        self.schema_value=str(value)
        self.group='parameters'
        self.typology='range'
        self._step=step
        self.triggers={}
        self.schema_node={'typology':'range','minimumValue':lo,'maximumValue':hi,'incrementValue':step}
    @staticmethod
    def _decimals(value):
        return len(str(value).partition('.')[2].rstrip('0'))
    @property
    def values(self):
        raise AssertionError('Range values property should not be used by gate')

class HonParameterEnum:
    def __init__(self, values, value):
        self.values=list(map(str, values))
        self.value=str(value)
        self.schema_value=str(value)
        self.group='parameters'

class HonParameterFixed(HonParameterEnum):
    def __init__(self,value):
        super().__init__([value],value)
        self.typology='fixed'
        self.schema_node={'typology':'fixed','fixedValue':value}

class MockCoordinator:
    def __init__(self):
        self.data={}
        self.last_update_success=True
        self.traffic=[]
        self.state_updates=0
    def async_update_listeners(self):
        self.state_updates+=1

class MockBaseEntity:
    """Only HA boundary substitute. If installed exact base is extracted later, use it."""
    def __init__(self,coordinator,appliance_id,client=None):
        self.coordinator=coordinator
        self._appliance_id=appliance_id
        self._hon_client=client
    @property
    def _appliance_data(self):
        return self.coordinator.data.get(self._appliance_id,{})
    @property
    def _appliance(self):
        return self._appliance_data.get('appliance')
    @property
    def available(self):
        return self.coordinator.last_update_success and self._appliance_data.get('connected') is True
    def _get_attr(self,key,default=None):
        return self._appliance_data.get('attributes',{}).get(key,default)
    def _coordinator_store(self,name):
        if not hasattr(self.coordinator,name):
            setattr(self.coordinator,name,{})
        return getattr(self.coordinator,name)
    def async_write_ha_state(self):
        self.coordinator.state_updates+=1

class MockPauseSwitch(MockBaseEntity):
    def __init__(self,coordinator,appliance_id,client=None):
        super().__init__(coordinator,appliance_id,client)
        self._attr_unique_id=f'{appliance_id}_pause_base'

class MockSwitchEntity:
    pass

class MockSelectEntity:
    pass

class MockCoordinatorEntity:
    def __init__(self,coordinator):
        self.coordinator=coordinator
    @property
    def available(self):
        return self.coordinator.last_update_success
    def async_write_ha_state(self):
        self.coordinator.state_updates+=1

def _get_commands(appliance):
    return getattr(appliance,'commands',{}) or {}

def _get_command(appliance,key):
    return _get_commands(appliance).get(key)

def _param_range(param):
    # Semantics of duck-typed schema range (no gate). Use real hon_commands
    # function if installed source is downloaded.
    if param is None:
        return None
    if not all(hasattr(param,n) for n in ('min','max','step')):
        return None
    return tuple(float(getattr(param,n)) for n in ('min','max','step'))

def _param_values(param):
    return getattr(param,'values',[]) or []

def _network_denied(*args,**kwargs):
    raise AssertionError('Unexpected physical/network dispatch in offline test')

def _ancillary_values(nodes):
    # Mock provider of raw schema ancillary values only. Validation remains real.
    return {k:v.get('fixedValue',v.get('defaultValue')) for k,v in nodes.items()}

def _symbol(node):
    if isinstance(node,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef)):
        return node.name
    if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name):
        return node.targets[0].id
    if isinstance(node,ast.AnnAssign) and isinstance(node.target,ast.Name):
        return node.target.id
    return None

def _exec_nodes(path,module,names_or_predicate=None):
    path=Path(path)
    parsed=ast.parse(path.read_text(encoding='utf-8'),str(path))
    # Imports are boundary dependencies provided by the test. Keep exact
    # definitions/assignments plus future annotations and module docstring.
    pred=(lambda name: True) if names_or_predicate is None else (
        names_or_predicate if callable(names_or_predicate) else names_or_predicate.__contains__)
    nodes=[n for n in parsed.body if isinstance(n,ast.ImportFrom) and n.module=='__future__' or _symbol(n) is not None and pred(_symbol(n))]
    tree=ast.Module(body=nodes,type_ignores=[])
    exec(compile(tree,str(path),'exec'),module.__dict__)

def load_driver(path):
    path=Path(path)
    mod=types.ModuleType(f'addhon_native_{len(sys.modules)}_{path.name}')
    sys.modules[mod.__name__]=mod
    g=mod.__dict__
    # Constants here are semantic HA boundary substitutes. Real const.py is
    # loaded if available and actual constants override these stubs.
    for t in ('WD','WM','TD','DW','AC','AP','FR','FRE','HO','HW','REF','WC','LC'):
        g[f'APPLIANCE_{t}']=t
    g.update(
        dataclass=dataclasses.dataclass,logging=logging,hashlib=hashlib,weakref=weakref,time=time,Mapping=Mapping,MappingProxyType=MappingProxyType,Decimal=Decimal,math=math,re=re,datetime=datetime,timedelta=timedelta,timezone=timezone,Final=Final,Optional=Optional,
        DOMAIN='addhon',HomeAssistantError=HomeAssistantError,ApiError=ApiError,
        HonBaseEntity=MockBaseEntity,CoordinatorEntity=MockCoordinatorEntity,HonParameterRange=HonParameterRange,HonParameterFixed=HonParameterFixed,
        SwitchEntity=MockSwitchEntity,SelectEntity=MockSelectEntity,HonWashingMachinePauseSwitch=MockPauseSwitch,
        PROGRAM_OPTION_SOURCES='program_option_sources',PROGRAM_PARAM_NAMES=('program','prCode'),
        PROGRAM_PENDING_OPTIONS='program_pending_options',PROGRAM_PENDING_STORE='program_pending_store',
        APPLIANCE_PROGRAM_GROUP=('WM','WD','TD','DW'), SYNTHETIC_CATEGORY='_',
        ancillary_values=_ancillary_values,redact_id=lambda *a:'synthetic',redact_store=lambda *a:'synthetic',debug_key_sample=lambda *a:[],
        str_to_float=lambda v:float(v),
        get_command=_get_command,get_commands=_get_commands,param_range=_param_range,param_values=_param_values,
        action_turn=_network_denied,in_program_turn=_network_denied,snapshot_params=_network_denied,restore_params=_network_denied,
        async_dispatch_patch=_network_denied,shadow_unsynced=lambda *a:False,
        _SETTINGS_SWITCHES={},_COOLING_TYPES=('FR','FRE','REF'),
        casa_wd_text=load_locale(path).casa_wd_text,
    )
    # If parent obtained const.py, extract literals needed by real algorithms.
    const=path/'const.py'
    if not const.exists():
        const=BASE/'const.py'
    if const.exists():
        # Avoid pulling unrelated UI translation tables or HA imports.
        needed=set(g)|{'WM_ATTR_STATUS','WM_ATTR_DOOR','WM_ATTR_DOOR_OPEN','WM_ATTR_DOOR_LOCK','WM_ATTR_LOCK','WM_ATTR_CHILD_LOCK','WM_ATTR_REMOTE_CONTROL','WM_STATE_MAP','MACHINE_MODE_MAP','ACCOUNT_DEVICE_SUFFIX','SCAN_INTERVAL'}
        _exec_nodes(const,mod,lambda n:n in needed and n.isupper())
    base=path/'base_entity.py'
    if not base.exists():
        base=BASE/'base_entity.py'
    if base.exists():
        _exec_nodes(base,mod,{'_LOGGER','HonBaseEntity','coordinator_data_map'})
    commands=path/'hon_commands.py'
    if not commands.exists():
        commands=BASE/'hon_commands.py'
    if commands.exists():
        _exec_nodes(commands,mod,{'get_command','get_commands','param_range','param_values','SYNTHETIC_CATEGORY'})
    attrs=BASE/'client/engine/attributes.py'
    if attrs.exists():
        _exec_nodes(attrs,mod,{'HonAttribute'})
    parameter_dir=BASE/'client/engine/parameter'
    if all((parameter_dir/p).exists() for p in ('base.py','range.py','fixed.py')):
        _exec_nodes(parameter_dir/'base.py',mod,{'HonParameter'})
        _exec_nodes(parameter_dir/'range.py',mod,{'HonParameterRange','_MAX_RANGE_VALUES'})
        _exec_nodes(parameter_dir/'fixed.py',mod,{'HonParameterFixed'})
    appliance_py=BASE/'client/engine/appliance.py'
    if appliance_py.exists():
        source=ast.parse(appliance_py.read_text(encoding='utf-8'),str(appliance_py))
        klass=next(n for n in source.body if isinstance(n,ast.ClassDef) and n.name=='HonAppliance')
        method=next(n for n in klass.body if isinstance(n,ast.FunctionDef) and n.name=='context_read_within')
        exec(compile(ast.fix_missing_locations(ast.Module(body=[ast.ImportFrom(module='__future__',names=[ast.alias(name='annotations')],level=0,lineno=1,col_offset=0),method],type_ignores=[])),str(appliance_py),'exec'),mod.__dict__)
    options=path/'program_options.py'
    if not options.exists():
        options=BASE/'program_options.py'
    _exec_nodes(options, mod)
    autodose=path/'casa_wd_autodose.py'
    if autodose.exists():
        _exec_nodes(autodose,mod)
    # Extract the exact registration function, descriptor table, native switch
    # and all new Casa declarations. Other switch families are not invoked.
    if autodose.exists():
        source=ast.parse((path/'switch.py').read_text(encoding='utf-8'))
        for statement in source.body:
            if isinstance(statement,ast.ImportFrom) and statement.module=='casa_wd_autodose':
                for name in statement.names:
                    g[name.asname or name.name]=g[name.name]
    names={'_LOGGER','HonProgramOptionSwitchDescription','_WASH_TYPES','_DRY_TYPES','_DW_TYPES','_HYGIENE_TYPES','_PROGRAM_OPTION_SWITCHES','_appliance_switches','_command_names','_param_snapshot','HonProgramOptionSwitch'}
    _exec_nodes(path/'switch.py',mod,lambda n:n in names or 'casa' in n.lower())
    select=path/'select.py'
    if not select.exists():
        select=BASE/'select.py'
    if select.exists():
        _exec_nodes(select,mod,{'HonProgramSelect'})
    button=path/'button.py'
    if not button.exists():
        button=BASE/'button.py'
    remote=BASE/'remote_control.py'
    if remote.exists():
        g.update(code=lambda value:None if value is None else str(value), APPLIANCE_OV='OV')
        _exec_nodes(remote,mod)
    if button.exists():
        g.update(ButtonEntity=type('MockButtonEntity',(),{}))
        _exec_nodes(button,mod,{'HonProgramCommandButton'})
    diagnostics=path/'casa_wd_diagnostics.py'
    if diagnostics.exists():
        g.update(SensorEntity=type('MockSensorEntity',(),{}),SensorDeviceClass=types.SimpleNamespace(TIMESTAMP='timestamp'),EntityCategory=types.SimpleNamespace(DIAGNOSTIC='diagnostic'))
        _exec_nodes(diagnostics,mod)
    return mod

class MockCommand:
    def __init__(self,parameters=None,coordinator=None,visible=True,actionable=True,fixed_factory=None):
        self.parameters=parameters or {}
        self.ancillary_group={}
        fixed_factory=fixed_factory or (lambda key,value:HonParameterFixed(value))
        if visible is not None:
            self.parameters['remoteVisible']=fixed_factory('remoteVisible','1' if visible else '0')
            self.ancillary_group['remoteVisible']={'fixedValue':'1' if visible else '0'}
        if actionable is not None:
            self.parameters['remoteActionable']=fixed_factory('remoteActionable','1' if actionable else '0')
            self.ancillary_group['remoteActionable']={'fixedValue':'1' if actionable else '0'}
        self.categories={}
        self.available_settings={}
        self.rule_targets=()
        self.selected_explicitly=True
        self.coordinator=coordinator
    async def send(self,*a,**kw):
        if self.coordinator:
            self.coordinator.traffic.append(('send',a,kw))
        raise AssertionError('Mock command.send must never be reached by staging test')

class MockAppliance:
    def __init__(self,command,coordinator,model='HWD100BD1499U1NI',appliance_type='WD'):
        self.model=model
        self.model_name=model
        self.appliance_type=appliance_type
        self.model_attributes={}
        self.connection=True
        self.attributes={'available':True,'parameters':{}}
        self.statistics={}
        self._last_update=datetime.now()
        self._MINIMAL_UPDATE_INTERVAL=5
        self.commands={'startProgram':command,'pauseProgram':MockCommand(coordinator=coordinator),'resumeProgram':MockCommand(coordinator=coordinator)}

class Harness:
    def __init__(self,module,model='HWD100BD1499U1NI',appliance_type='WD'):
        self.module=module
        self.coordinator=MockCoordinator()
        self.category_code='hqd_rapid_wash_and_dry'
        self.params={'autoDetergentStatus':self.range('autoDetergentStatus',0,1,1,1),'autoSoftenerStatus':self.range('autoSoftenerStatus',0,1,1,0),'haier_SoakPrewashSelection':self.range('haier_SoakPrewashSelection',0,2,2,0)}
        self.category=MockCommand(self.params,self.coordinator,fixed_factory=self.fixed)
        self.dry_category=MockCommand({'dryLevel':self.range('dryLevel',0,2,1,1)},self.coordinator,fixed_factory=self.fixed)
        self.category.categories={self.category_code:self.category, 'hqd_dry':self.dry_category}
        self.category.available_settings=dict(self.params)
        self.appliance=MockAppliance(self.category,self.coordinator,model,appliance_type)
        self.data={'type':appliance_type,'model':model,'name':'synthetic','appliance':self.appliance,'connected':True,'attributes':{'available': True}}
        self.coordinator.data[DEVICE_ID]=self.data
        setattr(self.coordinator,module.PROGRAM_PENDING_STORE,{DEVICE_ID:self.category_code})
        setattr(self.coordinator,module.PROGRAM_PENDING_OPTIONS,{DEVICE_ID:{'delayTime':'0'}})
        self.install_context_reader()
        self.set_safe_shadow()
    def range(self,key,lo,hi,step,value):
        cls=self.module.HonParameterRange
        if cls is HonParameterRange:
            return cls(lo,hi,step,value)
        return cls(key,{'typology':'range','minimumValue':lo,'maximumValue':hi,'incrementValue':step,'defaultValue':value},'parameters')
    def fixed(self,key,value):
        cls=self.module.HonParameterFixed
        if cls is HonParameterFixed:
            return cls(value)
        return cls(key,{'typology':'fixed','fixedValue':value},'ancillaryParameters' if key.startswith('remote') else 'parameters')
    def set_shadow(self,key,value):
        if value is None:
            self.appliance.attributes['parameters'].pop(key,None)
            self.data['attributes'].pop(key,None)
            return
        if key=='available':
            self.appliance.attributes[key]=value
            self.data['attributes'][key]=value
            return
        HonAttribute=getattr(self.module,'HonAttribute',None)
        item=HonAttribute({'parNewVal':str(value),'lastUpdate':datetime.now(timezone.utc).isoformat()}) if HonAttribute else value
        self.appliance.attributes['parameters'][key]=item
        self.data['attributes']['parameters']=self.appliance.attributes['parameters']
        self.data['attributes'][key]=item
    def set_safe_shadow(self):
        for k,v in {'available':True,'remoteCtrValid':'1','machMode':'0','doorStatus':'0','doorLockStatus':'0','lockStatus':'0'}.items():
            self.set_shadow(k,v)
    def select_program(self,code):
        # Invoke actual native selection method, bypass only unrelated label-builder
        # initialization and emulate label→code mapping as a UI fixture.
        import asyncio
        if not hasattr(self.module,'HonProgramSelect'):
            raise AssertionError('No real select.py source loaded')
        obj=self.module.HonProgramSelect.__new__(self.module.HonProgramSelect)
        self.module.HonBaseEntity.__init__(obj,self.coordinator, DEVICE_ID)
        obj._program_reverse={code:code}
        asyncio.run(obj.async_select_option(code))
    def install_context_reader(self):
        if hasattr(self.module,'context_read_within'):
            self.appliance.context_read_within=types.MethodType(self.module.context_read_within,self.appliance)
    def register(self):
        # client argument is always a forbidden dispatch mock, never an actual client
        return self.module._appliance_switches(self.coordinator,DEVICE_ID,self.data,types.SimpleNamespace(send=_network_denied))
    def pending(self):
        return getattr(self.coordinator,self.module.PROGRAM_PENDING_OPTIONS).get(DEVICE_ID,{})
    def selected(self,code):
        store=getattr(self.coordinator,self.module.PROGRAM_PENDING_STORE)
        if code is None:
            store.pop(DEVICE_ID,None)
        else:
            store[DEVICE_ID]=code
