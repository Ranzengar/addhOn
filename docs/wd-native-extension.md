# WD native diagnostics extension (fork)

This branch is derived from addhOn upstream v5.32.0, with a model-scoped, read-only catalogue extension and guarded experimental AutoDose staging. Upstream attribution and AGPL-3.0-or-later licence are retained. The source branch `main` remains a mirror of upstream, while `casa-wd` carries this extension.

## Revision 0.2.1 / integration 5.32.0.1

- Inspect raw, bounded declarative catalogue enums in either pipe-delimited or native list/tuple form; keep actual wire spelling, ordering and scalar-type evidence. Do not synthesize missing choices.
- Recognise the exact H1/H2/H3 label variants only for the audited i-Refresh category; report raw codes separately. No inferred remote execution capability.
- Preserve privacy allowlists and mark ambiguous, unsupported, or malformed domains incomplete. Array-shaped rule effects are not considered executable by an engine expecting pipe strings.
- Export a projection revision marker, so a new diagnostic can be distinguished from older exports.

No new command, option setter, entity ID, remote-control bypass, polling or cloud traffic is introduced by this revision. Existing experimental AutoDose entities remain disabled by default. Local tests use synthetic fixtures and mocked dependencies; they do not prove physical operation. Device diagnostics may contain sensitive data; do not post raw diagnostics publicly.

## Offline regression suite

Run `python -m unittest discover -s tests/casa_wd -p 'test_*.py' -v` from the repository root and `python -m compileall -q custom_components/addhon`. The dedicated WD CI uses Python 3.13 and the upstream test job is separate. The fork's installation package must be built from its corresponding tag, not from the unmodified `main` branch.

## Distribution

The integration version is `5.32.0.1` (fork revision of upstream 5.32.0; tag `v5.32.0.1`). A distributable HACS release is valid only when it has a matching `addhon.zip` asset with `manifest.json` at its root. Do not install two repositories providing the `addhon` domain simultaneously. Back up the current integration and registry before a source migration. Do not remove the Home Assistant configuration entry to switch a repository.
