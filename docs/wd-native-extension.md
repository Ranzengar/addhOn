# WD native diagnostics extension (fork)

This branch is derived from addhOn upstream v5.32.0, with a model-scoped (Haier HWD100BD1499U1NI), read-only catalogue extension and guarded experimental AutoDose staging. Upstream attribution and AGPL-3.0-or-later licence are retained. The source branch `main` remains a mirror of upstream, while `casa-wd` carries this extension. See [upstream usage instructions](https://github.com/tis24dev/addhOn) for the base integration. This is an independent fork, not an official Haier product.

## Privacy and release boundary

This distribution includes only general integration source, synthetic regression tests, and public documentation. Never commit device/account identifiers, credentials, raw diagnostics, HA configuration, backup archives, or private project files. License and notices are retained. The code-only ZIP and its checksum are built in read-only CI from the release source. Installation and migration are separate operations.

## Revision 0.2.6 / integration 5.32.0.6 (security candidate)

- Restrict authenticated transport to explicit HTTPS origins and reject automatic redirects. Authentication handles bounded, same-origin redirects and the OAuth callback locally.
- Recheck the scoped WD start authorization after authentication, immediately before sending. Never automatically replay a mutation on an authentication failure. Read-only appliance-list POST retains its retry policy.
- Fetch public catalogs in an isolated anonymous HTTPS session restricted to the documented CDN and public network addresses. Bound JSON response sizes, nesting and MQTT payloads.
- Share a defensive redactor between diagnostic and debug output. Full diagnostics remain private; use only the closed-schema public summary for sharing.
- Raise the AWS IoT SDK floor to 1.28.2; verify the installed runtime and compatibility before deployment. The candidate CI is read-only and includes dependency inventory, dependency audit and static security checks.
- No new polling timer, physical command, database, or remote-control bypass. Automated local regressions do not establish live cloud/firmware compatibility. This revision is intended for a GitHub pre-release, opt-in only.

## Revision 0.2.5 / integration 5.32.0.5 (consolidation)

- Reject malformed context and error envelopes for the exact audited WD. Existing context-read throttle is separate from fresh, verified start evidence; unknown connection is distinct from a disconnected appliance.
- Serialize scoped shadow updates with MQTT batches and distinguish a same-value MQTT confirmation from a change timestamp. A later receipt prevents an in-flight older REST row from winning.
- Retain the previous verified v1 statistics and receipt on invalid answers; reject nonzero v2 result codes. The existing statistics/maintenance scheduling and fallback budget are unchanged.
- Preserve finite fractional JSON numbers for the four WD water/electricity consumption fields; the upstream command parser and other devices retain their existing conversion.
- Prevent statistics/settings collisions on connectivity, physical authorization/lock fields and the four consumption keys. At the actual startProgram send boundary require explicit online state plus fresh complete REST safety context and raw confirmed physical remote, idle and benign door/lock flags. The context age limit is 120 seconds. No remote-control bypass, no changes to stop/pause semantics, no new command or timer. This is intentionally more restrictive than the upstream fail-open policy: HA may refuse an otherwise valid start if safety fields are missing or an explicit disconnect is recent.
- Offline regressions cover the original upstream defects and simulated API traffic. The historical revision was not individually validated against a physical appliance; synthetic tests do not establish end-to-end operation. No persistence database is added. Real-device validation is required before promotion, including physical authorization and each safety field.
- Remaining limitations include cloud-side stale events/timestamps, native MQTT ordering when multiple cloud pushes themselves arrive out of order, partial semantic validity of other statistics, overlapping statistics reads, process restart (in-memory evidence), and a physical state that can change after the final check. The cloud and appliance remain authoritative.

## Revision 0.2.4 / integration 5.32.0.4 (audit)

- A recognized transport/account failure on the existing WD v2 statistics read is not evidence that v2 is unsupported. Propagate the original exception instead of sending a v1 fallback after rate limiting, a server/network/timeout/decode failure, or authentication rejection. Keep the existing fallback for unsupported, empty or incompatible responses. The next eligible normal poll can still use v2; no timer or extra retry is added.
- Before a maintenance response arrives, retain the previous maintenance half with its original receipt and retained status. A failed maintenance request no longer makes a previously verified cleaning count disappear solely because of the engine merge. The exception still reaches the caller, which retains its existing retry/availability policy; this does not guarantee HA availability when the coordinator itself fails.
- An older rejected maintenance response cannot overwrite the diagnosis of a newer accepted maintenance response. Other appliance models, native command semantics, entities, cadence and Recorder are unchanged. This is a scoped compatibility change, not a complete upstream audit.

## Revision 0.2.3 / integration 5.32.0.3

- Freeze only bounded diagnostic field projections at cloud receipt, and expose a detached verified snapshot with matching receipts. A mutated nested cache value, replaced generation, invalid response, or failed verification cannot be mislabeled as a verified reading. A v1 HTTP-200 error body may remain visible in the upstream cache for compatibility but is not published by the model-specific statistic sensors.
- Preserve zero, valid negative *auxiliary* maintenance fields (raw, not interpreted thresholds), duplicate programme rows, partial temperature bands and original retained timestamps. Reject fractional programme/cycle counters and negative maintenance counts. A legacy coordinator without the verified projection key still supports values with unknown provenance; an explicitly empty new projection is authoritative.
- Copy on write when merging WD maintenance to prevent cross-generation metadata during realtime snapshots. Existing upstream cache policy, calls, cadence, entities, enablement and command dispatch are unchanged.
- The revision adds no database. Recorder history is unaffected; the verified projection is intentionally in-memory and must be re-established after restart.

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

## Public release procedure

- Review an allowlisted snapshot against the maintained branch; do not import unrelated development history, private data, or diagnostics.
- The read-only CI tests both the declared AWS IoT SDK floor and a newer test version, runs the upstream and WD-specific suites, source/security checks, dependency audit, HACS and Hassfest on the public code, then generates a deterministic code-only ZIP, inventory and checksum.
- The package job runs only after all applicable checks succeed. The operator publishes the matching artifact as a GitHub prerelease, never overwriting an existing release asset. Use synthetic fixtures; physical control or full firmware compatibility is not claimed.
- Checks and download compatibility are not substitutes for a clean, separate Home Assistant installation test. No production deployment is performed by CI.

## Distribution

The release candidate integration version is `5.32.0.6` (fork revision of upstream 5.32.0). Use a matching published tag and verified release asset; a development commit alone is not an installation package. A distributable HACS release is valid only when it has a matching `addhon.zip` asset with `manifest.json` at its root. For a fresh, separate installation, the native Marketplace can add a custom repository by link after a compatible release is published. Do not install two repositories providing the `addhon` domain simultaneously. Home Assistant's native Marketplace refuses installation of another repository providing an already-installed domain and blocks uninstallation while the integration is configured. Do not delete the Home Assistant configuration entry or manually change its internal registry to switch repositories. Back up the integration and its registry before any supported migration. A manually maintained overlay is not managed by the upstream update source; an upstream update may overwrite it.
