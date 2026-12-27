# WD native diagnostics extension (fork)

This branch is derived from addhOn upstream v5.32.0, with a model-scoped (Haier HWD100BD1499U1NI), read-only catalogue extension and guarded experimental AutoDose staging. Upstream attribution and AGPL-3.0-or-later licence are retained. The source branch `main` remains a mirror of upstream, while `casa-wd` carries this extension. See [upstream usage instructions](https://github.com/tis24dev/addhOn) for the base integration. This is an independent fork, not an official Haier product.

## Revision 0.2.2 / integration 5.32.0.2

- Expose the 11 existing model-scoped native statistics sensors when the appliance is disconnected but the coordinator remains healthy, the appliance is still present, and a valid statistic exists. Unknown or invalid values stay unavailable; nothing is reset to zero on disconnect.
- Include `appliance_online`, `data_status`, `cloud_receipt_at`, `cloud_receipt_source`, and `appliance_online_at_receipt` in statistic sensor attributes. Receipt time means acceptance of the cloud response, not the measurement time. Cached values keep their original receipt; unknown provenance is explicitly identified.
- Do not change polling, endpoint selection, commands, safety gates, entity identifiers, default enablement, or any other appliance's entities. Only existing statistics and maintenance reads are observed.
- Home Assistant Recorder can retain recorded values and timestamps according to its configuration. The integration does not add a database or guarantee restoration of an in-memory statistics snapshot after restart; valid cloud data must still be received after setup for native sensors to expose it.
- Synthetic tests exercise offline availability and provenance, not physical operation or cloud availability for a particular appliance. Never publish raw diagnostics or sensitive account data.

## Revision 0.2.1 / integration 5.32.0.1

- Inspect raw, bounded declarative catalogue enums in either pipe-delimited or native list/tuple form; keep actual wire spelling, ordering and scalar-type evidence. Do not synthesize missing choices.
- Recognise the exact H1/H2/H3 label variants only for the audited i-Refresh category; report raw codes separately. No inferred remote execution capability.
- Preserve privacy allowlists and mark ambiguous, unsupported, or malformed domains incomplete. Array-shaped rule effects are not considered executable by an engine expecting pipe strings.
- Export a projection revision marker, so a new diagnostic can be distinguished from older exports.
- Include the two existing guarded AutoDose switch descriptions in the diagnostic source index for the scoped model and applicable schema. Their `write` source records local next-start staging only, not a physical write or an authorization to start.
- Keep all 61 existing Italian compatibility labels and warning-state strings unchanged in a dedicated packaged resource. The legacy labels remain Italian independent of HA language to preserve names and consumers; a missing or malformed resource logs a warning and falls back to English.

No new command, option setter, entity ID, remote-control bypass, polling or cloud traffic is introduced by this revision. Existing experimental AutoDose entities remain disabled by default. Local tests use synthetic fixtures and mocked dependencies; they do not prove physical operation. Device diagnostics may contain sensitive data; do not post raw diagnostics publicly.

## Offline regression suite

Run `python -m unittest discover -s tests/casa_wd -p 'test_*.py' -v` from the repository root and `python -m compileall -q custom_components/addhon`. The dedicated WD CI uses Python 3.13 and the upstream test job is separate. The fork's installation package must be built from its corresponding tag, not from the unmodified `main` branch.

## Distribution

The integration version is `5.32.0.2` (fork revision of upstream 5.32.0; tag `v5.32.0.2`). A distributable HACS release is valid only when it has a matching `addhon.zip` asset with `manifest.json` at its root. For a fresh, separate installation, the native Marketplace can add a custom repository by link after a compatible release is published. Do not install two repositories providing the `addhon` domain simultaneously. Home Assistant's native Marketplace refuses installation of another repository providing an already-installed domain and blocks uninstallation while the integration is configured. Do not delete the Home Assistant configuration entry or manually change its internal registry to switch repositories. Back up the integration and its registry before any supported migration. A manually maintained overlay is not managed by the upstream update source; an upstream update may overwrite it.
