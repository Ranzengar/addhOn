# SPDX-License-Identifier: AGPL-3.0-or-later
"""Integration boundary for the optional, exact-model export."""
from collections.abc import Mapping
from pathlib import Path
import ast
import sys
import types
import unittest

from casa_wd_source_harness import SOURCE, _exec_nodes

class DiagnosticsExportTests(unittest.TestCase):
    def setUp(self):
        pkg="_casa_diagnostics_export_fixture"
        self.package=types.ModuleType(pkg)
        self.package.__path__=[]
        self.dep=types.ModuleType(pkg+".casa_wd_capabilities")
        self.mod=types.ModuleType(pkg+".diagnostics")
        self.mod.__package__=pkg
        self.mod.Mapping=Mapping
        self.calls=[]
        self.dep.export_program_capabilities=lambda data: self.calls.append(data) or {"status":"fixture"}
        for m in (self.package,self.dep,self.mod):sys.modules[m.__name__]=m
        _exec_nodes(SOURCE/'diagnostics.py',self.mod,{"_casa_wd_program_capabilities"})
        self.data={"model":"HWD100BD1499U1NI","type":"WD"}

    def tearDown(self):
        for m in (self.package,self.dep,self.mod):sys.modules.pop(m.__name__,None)

    def test_exact_model_only_and_no_read_on_other_models(self):
        project=self.mod._casa_wd_program_capabilities
        self.assertIsNone(project({"type":"WD","model":"different"}))
        self.assertIsNone(project({"type":"TD","model":"HWD100BD1499U1NI"}))
        self.assertEqual(self.calls,[])
        self.assertEqual(project(self.data),{"status":"fixture"})
        self.assertEqual(self.calls,[self.data])

    def test_fails_closed_does_not_log_internal_error_payload(self):
        def broken(data):
            raise RuntimeError("PRIVATE-FIXTURE")
        self.dep.export_program_capabilities=broken
        self.assertEqual(self.mod._casa_wd_program_capabilities(self.data),{"status":"projection_unavailable"})

    def test_native_block_still_uses_redaction(self):
        text=(SOURCE/'diagnostics.py').read_text()
        tree=ast.parse(text)
        block=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="_appliance_block")
        source=ast.get_source_segment(text,block)
        self.assertIn('block["casa_wd_program_capabilities"] = casa_projection',source)
        self.assertIn('return _mask_favourites(_redact(_mask_favourites(block, placeholders)), placeholders)',source)
        self.assertLess(source.index('block["casa_wd_program_capabilities"]'),source.index('return _mask_favourites'))

if __name__=="__main__":unittest.main()
