# tools/

Analysis scripts kept for reference. They are not part of the app or the test suite.

| Script | What it does | How to run (from the repo root) |
| --- | --- | --- |
| `measure_blank_days.py` | Counts blank days per team in a saved schedule | `python tools/measure_blank_days.py --snapshot docs/archive/cpsat_output.json` |
| `verify_audit_blank_days.py` | Re-checks the blank-day counts in a May 2026 review file | `python tools/verify_audit_blank_days.py docs/archive/audit-2026-05-08.md` |

`measure_blank_days.py --regenerate` imports the solver, so run it with the repo root on the path:
`PYTHONPATH=. python tools/measure_blank_days.py --config <config.json> --regenerate`.

`tests/tools/audit-rule-violations.js` is a one-off page check from May 2026. It lives under `tests/` so it can use the test folder's `jsdom`: `node tests/tools/audit-rule-violations.js`.
