<div align="center">

# addhOn · Casa WD

### Independent washer-dryer extension of addhOn

**A custom Home Assistant integration for controlling Haier appliances via the hOn cloud API. It discovers your paired appliances, exposes them as Home Assistant entities, and routes control commands to the supported types**

[![Release](https://img.shields.io/github/v/release/Ranzengar/addhOn?logo=github&label=release)](https://github.com/Ranzengar/addhOn/releases)
[![CI](https://img.shields.io/github/actions/workflow/status/Ranzengar/addhOn/casa-wd-ci.yml?branch=casa-wd&label=CI&logo=github)](https://github.com/Ranzengar/addhOn/actions/workflows/casa-wd-ci.yml)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg?logo=homeassistant&logoColor=white)](https://hacs.xyz/)
[![Home Assistant](https://img.shields.io/badge/Home%20Assistant-2024.12%2B-41BDF5.svg?logo=homeassistant&logoColor=white)](https://www.home-assistant.io/)
[![License: AGPL v3](https://img.shields.io/badge/license-AGPL%20v3-blue.svg)](https://www.gnu.org/licenses/agpl-3.0)
[![Last commit](https://img.shields.io/github/last-commit/Ranzengar/addhOn/casa-wd?logo=github)](https://github.com/Ranzengar/addhOn/commits/casa-wd)
[![💖 Sponsor](https://img.shields.io/badge/Sponsor-GitHub%20Sponsors-pink?logo=github)](https://github.com/sponsors/tis24dev)

</div>

---

## About this fork

This is an independent fork of [tis24dev/addhOn](https://github.com/tis24dev/addhOn), not an official Haier product. The Casa WD extension adds guarded, model-scoped diagnostics and offline statistics with defensive transport and data handling. See [the WD release notes and limitations](docs/wd-native-extension.md). Version 5.32.0.6 is a release candidate, not an automatic stable update. The original domain `addhon` and entity identity are retained.

**Do not install the fork alongside the upstream integration.** They share the same domain. Existing installations must back up and plan a supported migration; do not delete the configured integration, modify internal registry files, or use an upstream update to overwrite a manually maintained overlay.

## Features

- **Automatic device discovery** — discovers all paired Haier devices in your account
- **Multiple device support** — AC units, washing machines, and other hOn-compatible appliances
- **Real-time status** — monitors device state, temperature, modes, and cycle progress
- **Command execution** — control HVAC modes, set temperatures, start/stop programs, and more
- **Asyncio optimization** — dedicated background loop for reliable API communication
- **Smart attribute mapping** — device-specific attribute keys extracted from real diagnostics
- **Full Lovelace support** — integrates seamlessly with Home Assistant UI and automations
- **Two-factor authentication (2FA)** — Two-factor authentication during the login process is supported
- **Multilingual integration** — Currently available in Italian, English, French, German, Spanish, Polish, Dutch, Portuguese and Brazilian Portuguese, with additional languages available upon request.

## Installation

### Prerequisites

- Home Assistant 2024.12.0 or newer
- Haier hOn app account credentials

### Marketplace / HACS (fresh installation)

1. In Home Assistant 2026.11 or newer open **Settings → Marketplace → Add from link**. For older HACS releases, open HACS → menu → **Custom repositories**.
2. Enter **https://github.com/Ranzengar/addhOn** and select **Integration**. The Marketplace requires a GitHub connection for custom repositories.
3. Open this fork's repository page. To use the candidate, opt in to pre-releases and select **5.32.0.6** explicitly. Stable users should leave pre-releases off.
4. Install from the verified release asset; restart Home Assistant if requested.
5. On a fresh setup, add **Haier hOn - addhOn** under Settings → Devices & services and authenticate using your hOn credentials.

The fork publishes code-only, reproducibly built `addhon.zip` archives. Release checksums and inventory are provided. The upstream minimum version is inherited; older HA versions are not all covered by end-to-end compatibility tests. Do not select or install the upstream repository if the intended source is this fork.

If your hOn session later expires, Home Assistant shows a **Reconfigure**
(re-authentication) prompt asking only for the password again; no need to remove
and re-add the integration.

### Options

Open the integration entry and choose **Configure** to toggle:

- **Enable debug logging** — verbose integration logs.
- **Enable MQTT realtime debug** — verbose logs for the live MQTT stream.
- **Enable experimental entities** — entities and controls not yet confirmed on a real
  appliance. The heat-pump water heater (type `HW`) gets its `water_heater` entity and
  boost switch only with this option; without it, its sensors only. What each
  appliance type gets is in [`docs/appliance-support.md`](docs/appliance-support.md).

All three persist across restarts. The polling interval is fixed at 60 seconds.

These toggles are also exposed as switches on a dedicated **addhOn diagnostics**
device (Settings > Devices & Services > addhOn), alongside read-only diagnostics
and quick-action buttons (refresh now, reset debug). A ready-to-paste dashboard
card is in [`docs/debug-device.md`](docs/debug-device.md).

## Troubleshooting

### Capture debug logs

1. **Enable** — open **addhOn diagnostics** (Settings → Devices & Services →
   addhOn) and turn on **Debug logging**. Add **MQTT realtime debug** only when
   investigating push/MQTT updates. *(Same as integration → Configure → Enable
   debug logging.)*
2. **Reproduce** — trigger the problem; press **Refresh now** to force an
   immediate poll for discovery/polling issues.
3. **Review locally** — use Settings → System → Logs. Share only minimal, reviewed, redacted excerpts or the closed-schema public diagnostic summary. Never attach raw logs, device IDs, credentials, tokens, or home-network details.
4. **Disable** — press **Reset debug** on the same device (turns both toggles off
   and restores the default log levels), or just switch them off.

Both toggles persist across restarts. Details:
[`docs/discovery-debugging.md`](docs/discovery-debugging.md) and
[`docs/mqtt-realtime-logging.md`](docs/mqtt-realtime-logging.md).

### Authentication Failed

- Re-enter your Haier email and password via the integration's re-authentication prompt (or remove and re-add the integration)
- Verify the account is active in the Haier hOn app
- Keep 2FA enabled; follow the supported authentication flow. Do not weaken account security to troubleshoot.

### Device Not Discovered

- Ensure the device is paired in the Haier hOn app
- Check internet connectivity
- After pairing a new device in the app, reload the integration (or restart Home Assistant)

### HVAC Mode / Fan Mode Issues

The integration auto-detects the modes each AC supports. If your AC does not respond to a mode:
- Enable debug logging (see above); the climate entity logs its detected `hvac_modes` and `fan_modes` at startup
- Report the unsupported mode on GitHub issues

## Development Notes

### Architecture Decisions

- **Asyncio background loop** — the native client's operations run in a dedicated thread-safe event loop to avoid blocking Home Assistant
- **Command routing** — different device types expect different command structures; the integration detects and routes appropriately
- **Attribute extraction** — device-specific attributes are extracted from real device diagnostics, not hardcoded

### Extending the Integration

To add support for a new Haier device:

1. Pair it in the Haier hOn app
2. Enable debug logging and capture the device diagnostics (see [`docs/discovery-debugging.md`](docs/discovery-debugging.md))
3. Add or extend the relevant platform file (`sensor.py`, `binary_sensor.py`, `number.py`, `select.py`, `switch.py`, ...) and, if the device type needs it, its capability map
4. Use synthetic fixtures in public changes; report only reviewed, sanitized summaries.

## Contributing

Issues and pull requests are welcome! Please include:
- Home Assistant version
- Device model number
- Steps to reproduce

## Attribution

addhOn's cloud client originated from [pyhOn](https://github.com/Andre0512/pyhOn)
(MIT © 2023 Andre Basche) and still contains portions derived from it, tracked
per-module by the independence harness in [`tests/independence/`](tests/independence/).
See [`NOTICE`](NOTICE) for the current derivation status and attribution.

## License

Copyright (C) 2026 tis24dev

Licensed under the [GNU Affero General Public License v3.0](LICENSE). You may use,
modify, and distribute this integration under the AGPL terms; if you run a modified
version as a network service, you must offer users the corresponding source.
Contributions back via pull request are welcome. Previously released under MIT, then
PolyForm Noncommercial.

Portions remain derived from pyhOn (MIT © 2023 Andre Basche); that attribution is
preserved in [`NOTICE`](NOTICE) and applies to those portions.

See <https://www.gnu.org/licenses/agpl-3.0> for the full terms.

## Support

- **Issues:** GitHub Issues
- **Discussions:** GitHub Discussions
- **Documentation:** see the [`docs/`](docs/) folder

---

Built with ❤️ for Home Assistant enthusiasts.
