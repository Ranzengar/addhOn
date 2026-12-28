# SPDX-License-Identifier: AGPL-3.0-or-later
"""Run inside the actual Home Assistant Core Python environment, read-only."""
from importlib.metadata import PackageNotFoundError, version
from json import dumps
from platform import python_version

info = {"python": python_version()}
for package in ("homeassistant", "aiohttp", "yarl", "awsiotsdk", "awscrt"):
    try:
        info[package] = version(package)
    except PackageNotFoundError:
        info[package] = "not-installed-in-this-environment"
print(dumps(info, indent=2))
