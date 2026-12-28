# SPDX-License-Identifier: AGPL-3.0-or-later
"""Deterministic fail-closed checks for high-confidence source/security regressions."""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "addhon"
ERRORS = []
SECRET_PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    re.compile(r"\b(?:ghp_|github_pat_)[A-Za-z0-9_]{30,}\b"),
    re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"),
)
FORBIDDEN = {"eval", "exec", "os.system", "pickle.load", "pickle.loads", "yaml.unsafe_load"}

for file in sorted(ROOT.rglob("*.py")):
    source = file.read_text(encoding="utf-8")
    relative = file.relative_to(ROOT)
    for pattern in SECRET_PATTERNS:
        if pattern.search(source):
            ERRORS.append(f"{relative}: high-confidence secret pattern; value omitted")
    tree = ast.parse(source, filename=str(relative))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = ast.unparse(node.func)
        if name in FORBIDDEN or name.startswith("subprocess."):
            ERRORS.append(f"{relative}:{node.lineno}: forbidden execution/deserialization")
        for kw in node.keywords:
            if kw.arg in {"ssl", "verify", "check_hostname"} and isinstance(kw.value, ast.Constant) and kw.value.value is False:
                ERRORS.append(f"{relative}:{node.lineno}: TLS verification disabled")
        # These modules must send requests exclusively through the shared policy.
        if file.name in {"auth.py", "ciam_http.py", "translations.py"} and name in {
            "self._session.get", "self._session.post", "session.get", "session.post",
            "session.request", "self._session.request",
        }:
            ERRORS.append(f"{relative}:{node.lineno}: request bypasses origin policy")

manifest = json.loads((ROOT / "manifest.json").read_text())
requirements = manifest["requirements"]
aws = next((r for r in requirements if r.startswith("awsiotsdk>=")), "")
match = re.fullmatch(r"awsiotsdk>=(\d+)\.(\d+)\.(\d+)", aws)
if not match or tuple(map(int, match.groups())) < (1, 28, 2):
    ERRORS.append("manifest: AWS SDK security floor not met")

if ERRORS:
    raise SystemExit("\n".join(ERRORS))
print("Security source policy: PASS (scope: high-confidence patterns, not a full SAST)")
