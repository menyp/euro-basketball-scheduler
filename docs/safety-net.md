# The engine safety net

What checks the scheduler on every pull request and every night, and what to do when one of them goes red. Built in Phase 2 (stories 2.1 to 2.9).

## On every pull request

| Check | What it proves | When it fails |
| --- | --- | --- |
| **Referee** (`referee.py`, `tests/python/test_referee.py`) | An independent checker, with no solver code, finds every hard-rule break in a schedule | A rule check got weaker, or a test schedule changed |
| **Solver fingerprint** (`tools/solver_fingerprint.py`) | The model sent to the solver is byte-for-byte the same as before | The change altered what the solver is asked. If that was the point, run `python tools/solver_fingerprint.py --update` and say why in the pull request |
| **Quality scores** (`tools/quality_scores.py`) | Three setups solved repeatably are no worse on any score (games placed, rule breaks, short rests, venue changes, blank days, main venue) | A score got worse. If it got better, run `python tools/quality_scores.py --update` |
| **Page flow** (`tests/flow-tests.js`) | The page handles a real solver result end to end: scores, standings, seeding, Audit, Save/Load, Excel export, Validate Edited Excel, an Edit Mode move | Read the FAIL line; `KNOWN` lines are known bugs and do not fail |
| **Server on a saved schedule** (`tests/python/test_server_saved.py`) | Everything around the solver (training games, blank-day rotation, validator, health report, the API routes), with a recorded solver run instead of solving | Read the failing test's message |

The saved solver run lives in `tests/fixtures/results/`. Re-save it with `python tools/save_solver_result.py awkward-a` only when the shape of the result changes on purpose.

## Every night (`.github/workflows/nightly.yml`)

| Job | What it does |
| --- | --- |
| **Bug drill** (`tools/bug_drill.py`) | Plants 44 known bugs, one at a time, in a scratch copy, and checks the tests catch each. A `MISSED` bug means the tests have a gap. A `STALE` bug means the code it changes was rewritten: update its entry |
| **Real setups** | Solves June 2026, the page's sample and the 57-team awkward setup with seeds 1, 2 and 3, up to 10 minutes per solver phase. The referee checks every schedule |
| **Random setups** | Ten random tournaments, checked by the referee. The summary names the seed; rerun one with `python tools/nightly.py random --seed <seed> --only <n>` |

The night fails when a schedule breaks a hard rule, the solver crashes, or a small setup gets no schedule. Then an issue labelled `nightly-failure` is opened, or the open one gets a comment, with a link to the run. Failing setups can be downloaded from the run page.

Known bracket problems (story 3.8, #51) are excused, but only for the playoff games of a division whose bracket the referee already reports as broken. When 3.8 is fixed, remove that excuse in `tools/nightly.py` (`EXCUSED`) and the `KNOWN` lines in the tests.

Big setups that find no schedule in time are reported, not failed: the summary shows whether they fit in the time the organiser has.

## Run it yourself

```
python -m pytest                       # fast Python tests
python -m pytest -m slow               # solver tests, fingerprints, quality scores
cd tests && npm ci && npm test         # page tests, including the flow test
python tools/bug_drill.py              # about 7 minutes
python tools/nightly.py random --seed 1 --count 3 --minutes-per-phase 0.5
```
