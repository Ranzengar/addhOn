# SPDX-License-Identifier: AGPL-3.0-or-later
"""Check the packaged compatibility resource and its real reader offline."""
from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from casa_wd_source_harness import SOURCE

# Canonical digest of the 61 exact legacy presentation strings from v0.2.0.
# Retaining these values prevents entity-name, warning-state and diagnostic text
# changes when the installed extension moves its strings into the resource.
_LEGACY_TEXT_SHA256 = "486ec5a7580bf520c05af940bb3c563e177de86e6e4ef6cb606b14b8ce91639c"
_RESOURCE = SOURCE / "translations" / "casa_wd" / "it.json"


def load_locale():
    spec = importlib.util.spec_from_file_location("casa_wd_real_locale_test", SOURCE / "casa_wd_locale.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LocalizationTests(unittest.TestCase):
    def test_exact_packaged_resource_and_reader(self):
        self.assertTrue(_RESOURCE.is_file(), "The release must include the nested translation resource")
        texts = json.loads(_RESOURCE.read_text(encoding="utf-8"))
        canonical = json.dumps(texts, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        self.assertEqual(len(texts), 61)
        self.assertEqual(hashlib.sha256(canonical).hexdigest(), _LEGACY_TEXT_SHA256)
        reader = load_locale()
        for key, value in texts.items():
            with self.subTest(key=key):
                self.assertEqual(reader.casa_wd_text(key, "English fallback"), value)
        self.assertEqual(reader.casa_wd_text("warning.state.unverified", "unused"), "mappatura_da_validare")
        self.assertEqual(reader.casa_wd_text("name.catalogue_capabilities", "unused"), "Capacità dei programmi (diagnostica)")
        self.assertEqual(reader.casa_wd_text("switch.name.detergent", "unused"), "Autodosaggio detersivo (prossimo avvio, sperimentale)")
        self.assertEqual(reader.casa_wd_text("missing_test_key", "English fallback"), "English fallback")

    def test_every_production_lookup_has_a_resource_entry(self):
        texts = json.loads(_RESOURCE.read_text(encoding="utf-8"))
        calls = set()
        for src in list(SOURCE.glob("casa_wd_*.py")) + [SOURCE / "switch.py"]:
            for node in ast.walk(ast.parse(src.read_text(encoding="utf-8"))):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "casa_wd_text"):
                    continue
                self.assertEqual(len(node.args), 2)
                key, fallback = node.args
                self.assertIsInstance(key, ast.Constant)
                self.assertIsInstance(key.value, str)
                self.assertIsInstance(fallback, ast.Constant)
                self.assertIsInstance(fallback.value, str)
                self.assertTrue(fallback.value.isascii())
                self.assertIn(key.value, texts)
                calls.add(key.value)
        self.assertEqual(calls, set(texts), "Every packaged key is used and every code key has a translation")

    def test_missing_and_malformed_resource_warn_and_use_fallback(self):
        reader = load_locale()
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "it.json"
            for contents in (None, b"{\"invalid\":42}", b"x" * (reader._MAX_RESOURCE_BYTES + 1)):
                if contents is not None:
                    p.write_bytes(contents)
                with mock.patch.object(reader, "_RESOURCE", p), self.assertLogs(reader._LOGGER, "WARNING"):
                    fallback_texts = reader._read_compatibility_texts()
                self.assertEqual(dict(fallback_texts), {})
                with mock.patch.object(reader, "_COMPATIBILITY_TEXTS", fallback_texts):
                    self.assertEqual(reader.casa_wd_text("name.warning_evidence", "Dosing warning verification"), "Dosing warning verification")


if __name__ == "__main__":
    unittest.main()
