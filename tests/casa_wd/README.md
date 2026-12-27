# Offline washer/dryer regression tests

From the repository root, run with Python 3.12:

```sh
python -m unittest discover -s tests/casa_wd -p 'test_*.py' -v
```

The standard library is sufficient for this suite; Home Assistant, its runtime,
cloud credentials and an appliance are not required. The tests resolve
`custom_components/addhon` automatically. For a separately staged **complete**
integration source directory, set `ADDHON_WD_TEST_SOURCE` to that directory.

Coverage:

- Native parameter/catalogue reads, diagnostic sensor registration and source
  provenance; exact model scope and unchanged local native option staging.
- AutoDose proof validity, local staging, rejection, rollback, native Start
  guard ordering and client boundary denial.
- Drying and i-Refresh read-only diagnostics and synthetic preview validation.
- Capability projection 0.2.1: pipe/list/tuple enum order and scalar type
  metadata, distinct declared choices, missing or invalid defaults, malformed
  or private inputs, resource limits, i-Refresh case-sensitive wire tokens,
  unsupported rule-effect container formats, version metadata and export /
  Recorder size bounds.

All fixture values are synthetic, including malformed input used to verify
redaction and refusal behavior. Test helpers extract real source definitions
in an isolated module with narrow test doubles at the Home Assistant and
network boundary; they do not simulate a successful physical command. No
recorded account, device, diagnostics or home configuration is included.
The suite is a source-level offline regression check, **not** a full Home
Assistant integration test or evidence of remote-control authorisation or
physical appliance behavior.
