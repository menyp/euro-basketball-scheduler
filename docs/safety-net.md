# The engine safety net

What checks the scheduler on every pull request and every night, and what to do when one of them goes red. Built in Phase 2 (stories 2.1 to 2.9).

## On every pull request

| Check | What it proves | When it fails |
| --- | --- | --- |
| **Referee** (`referee.py`, `tests/python/test_referee.py`) | An independent checker, with no solver code, finds every hard-rule break in a schedule | A rule check got weaker, or a test schedule changed |
| **Solver fingerprint** (`tools/solver_fingerprint.py`) | The model sent to the solver is byte-for-byte the same as before | The change altered what the solver is asked. If that was the point, run `python tools/solver_fingerprint.py --update` and say why in the pull request |
| **Quality scores** (`tools/quality_scores.py`) | Three setups solved repeatably are no worse on any score (games placed, rule breaks, short rests, venue changes, blank days, main venue) | A score got worse. If it got better, take the new baseline from the Nightly run's `quality-scores` file (see below) |
| **Page flow** (`tests/flow-tests.js`) | The page handles a real solver result end to end: scores, standings, seeding, Audit, Save/Load, Excel export, Validate Edited Excel, an Edit Mode move | Read the FAIL line; `KNOWN` lines are known bugs and do not fail |
| **Server on a saved schedule** (`tests/python/test_server_saved.py`) | Everything around the solver (training games, blank-day rotation, validator, health report, the API routes), with a recorded solver run instead of solving | Read the failing test's message |
| **Same bracket on page and server** (`tools/bracket_contract.py`, `tests/fixtures/brackets.json`) | For every supported group layout, the page's bracket builder (used without the server) makes the same playoff games as the engine; the file also lists the training games the engine adds so every team plays 4 to 5 games | The engine's bracket changed: run `python tools/bracket_contract.py --update` and say why. Or the page's builder drifted: fix `getBracketGames` |

The saved solver run lives in `tests/fixtures/results/`. Re-save it with `python tools/save_solver_result.py awkward-a` only when the shape of the result changes on purpose. When only a step after the solver or the route changed, rebuild the result from the recorded run instead, without solving: `python tools/save_solver_result.py --from-recording awkward-a`.

## In every result the app gets (story 3.6)

- `/api/generate` sends `check`, the referee's verdict on the schedule it returns: every rule with its number of breaks, and the breaks themselves (at most 200). If the check itself fails, `check` says so and the schedule still comes back.
- If a step after the solve fails (training games, the blank-day rotation), the schedule comes back as the solver made it, with a line in `warnings`. A finished solve is never lost.
- The page's Generate runs as a job (#151): `/api/generate?run=ID&job=1` answers at once, and `/api/generate/result?run=ID` later gives exactly the answer `/api/generate` gives, `check` included, for 24 hours after the job ends. A test replays the recorded solve through the job path and gets the saved result; a slow test runs the real solver both ways and gets the same answer (`tests/python/test_generate_job.py`).
- `/api/generate`, `/api/validate` and `/api/health-report` send `unmatchedRules`: one plain sentence for every rule that matches nothing in the setup (a venue, team, division, group or day it does not have), so it does nothing.
- Every unplaced game is tried in every free slot (a court free at one of the day's start times), with the whole referee run again each time. Its `not_placed` break says either that no free slot keeps every rule, or the first slot that does: then the solver missed it. The break carries `freeSlot` (day, time, court, venue, or nothing) and `freeSlotsTried`. Each game is tried on its own, so two unplaced games can name the same free slot. Preferences such as show courts (#107) are not rules, so they are not part of this check. At most 40 unplaced games are tried; the rest are listed.
- The referee also checks the playoff order: a Final, 3rd place or placement game starts only after the semi-finals that decide its teams have finished.
- Since story 3.8 (#51) it also checks that a bracket's semi-finals are on the same day, that a training game for a group place ("3rd Group A") starts only after that group's last game, and that every team plays 4 to 5 games, training games included, whatever place it finishes in (`minGamesPerTeam` and `maxGamesPerTeam` in the setup, Setup's "At least" and "At most" since story 3.8c; 4 and 5 when not set). Each such break names the place for the RULE CHECK box on the Schedule tab (#49): `group`, `place`, `kind` (`under` or `over`), `games` and `limit`.

The page does not show these yet; that part of story 3.6 waits for an approved sketch.

## Every night (`.github/workflows/nightly.yml`)

A pull request that changes the engine (`scheduler.py`, `referee.py`), the solver version (`requirements.txt`) or these tools runs the same jobs, except the real setups.

| Job | What it does |
| --- | --- |
| **Bug drill** (`tools/bug_drill.py`) | Plants 384 known bugs, one at a time, in a scratch copy, and checks the tests catch each. The night run plays it in 8 parts at the same time (#124; 4 parts until 30 December 2026, when a part needed more than 45 minutes; 7 since #151; 8 since #58, which keeps the longest part near half an hour). A `MISSED` bug means the tests have a gap. A `STALE` bug means the code it changes was rewritten: update its entry |
| **Real setups** | Solves June 2026, the page's sample and the 57-team awkward setup with seeds 1, 2 and 3, up to 10 minutes per solver phase. The referee checks every schedule |
| **Random setups** | Ten random tournaments, checked by the referee. The summary names the seed; rerun one with `python tools/nightly.py random --seed <seed> --only <n>` |
| **Quality scores** (`tools/quality_scores.py --nightly`) | The three quick setups plus the 57-team awkward setup and the page's sample, solved repeatably; no score may get worse. June 2026 is left to the real-setup job: with one worker it finds no schedule in a usable budget |

**The quality baseline comes from GitHub's machines.** Solved repeatably, a setup gives the same scores every time on the same kind of machine, but Windows and Linux give different ones (found 2026-12-03). So `tests/fixtures/quality-baseline.json` holds the scores of GitHub's Linux machines and says so (`"_made_on": "Linux"`). On a Windows or Mac computer the scores are shown but not compared, and `--update` refuses to write. To refresh the baseline after a change that makes scores better: open the pull request's Nightly run on GitHub (Actions → Nightly), download its `quality-scores` file, copy the `quality-baseline.json` inside it over the one in `tests/fixtures/`, and say in the pull request which scores moved and why.

The night fails when a schedule breaks a hard rule, the solver leaves a game unplaced although a free slot keeps every rule, the solver crashes, a small setup gets no schedule, or a quality score gets worse. Then an issue labelled `nightly-failure` is opened, or the open one gets a comment, with a link to the run. Failing setups can be downloaded from the run page.

Known bracket problems (story 3.8, #51) are excused, but only for the playoff games of a division whose bracket the referee already reports as broken. "Every team plays 4 to 5 games" is excused only for a division whose group layout has no working bracket yet: three groups (9 teams), five groups, a group of two, 3 teams or fewer, that is, any layout not in `tests/fixtures/brackets.json`. Generate will stop for those layouts with a clear message (#51, part 2); then remove these excuses in `tools/nightly.py` and the `KNOWN` lines in the tests.

Big setups that find no schedule in time are reported, not failed: the summary shows whether they fit in the time the organiser has.

## Run it yourself

```
python -m pytest                       # fast Python tests
python -m pytest -m slow               # solver tests, fingerprints, quality scores
cd tests && npm ci && npm test         # page tests, including the flow test
python tools/bug_drill.py              # about 3 hours
python tools/bug_drill.py --shard 1/8  # an eighth of it; the night run plays the 8 parts at once
python tools/nightly.py random --seed 1 --count 3 --minutes-per-phase 0.5
```
