# SPDX-License-Identifier: AGPL-3.0-or-later
"""Build a deterministic, code-only candidate package and verify its structure."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "addhon"
TARGET = ROOT / "dist"
EXPECTED_VERSION = "5.32.0.6"
ALLOWED_SUFFIXES = {".py", ".json", ".yaml", ".yml", ".md", ".png", ".svg", ".txt"}
ALLOWED_NAMES = {"LICENSE", "NOTICE"}


def collect_files() -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for path in sorted(COMPONENT.rglob("*")):
        relative = path.relative_to(COMPONENT)
        if path.is_symlink():
            raise ValueError(f"Unexpected symlink: {relative}")
        if "__pycache__" in relative.parts or path.suffix == ".pyc":
            continue
        if not path.is_file():
            continue
        if any(part.startswith(".") for part in relative.parts):
            raise ValueError(f"Unexpected hidden file: {relative}")
        if path.suffix.lower() not in ALLOWED_SUFFIXES and path.name not in ALLOWED_NAMES:
            raise ValueError(f"Unexpected package file type: {relative}")
        if path.name.lower() in {"secrets.yaml", "configuration.yaml", "automations.yaml"}:
            raise ValueError(f"Unexpected HA configuration file: {relative}")
        data = path.read_bytes()
        if path.suffix == ".json":
            json.loads(data)
        files[relative.as_posix()] = data
    return files


def main() -> None:
    files = collect_files()
    manifest = json.loads(files["manifest.json"])
    if manifest.get("domain") != "addhon" or manifest.get("version") != EXPECTED_VERSION:
        raise ValueError("Unexpected integration identity/version")
    required = {"__init__.py", "config_flow.py", "manifest.json", "LICENSE", "NOTICE"}
    if not required <= files.keys():
        raise ValueError("Required integration files missing")
    if manifest.get("requirements") != ["awsiotsdk>=1.28.2"]:
        raise ValueError("Unexpected declared security dependency")
    TARGET.mkdir(exist_ok=True)
    package = TARGET / "addhon.zip"
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, data in files.items():
            entry = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data)
    with zipfile.ZipFile(package) as archive:
        if archive.testzip() is not None or set(archive.namelist()) != files.keys():
            raise ValueError("ZIP integrity failure")
        for name, data in files.items():
            if archive.read(name) != data:
                raise ValueError(f"ZIP contents mismatch: {name}")
    sha = hashlib.sha256(package.read_bytes()).hexdigest()
    (TARGET / "SHA256SUMS").write_text(f"{sha}  addhon.zip\n", encoding="ascii")
    (TARGET / "inventory.json").write_text(json.dumps({
        "version": EXPECTED_VERSION,
        "package_sha256": sha,
        "files": {name: hashlib.sha256(data).hexdigest() for name, data in files.items()},
    }, indent=2) + "\n", encoding="utf-8")
    print(f"Verified package: {len(files)} files; SHA256 {sha}")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError) as err:
        sys.exit(str(err))
