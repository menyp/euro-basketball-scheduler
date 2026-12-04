# Engine trial: one combined model (story 3.1, issue #44)

Local trial, 3 and 4 December 2026. Nothing in the app changed and nothing went live. This is a draft for the owner's go or no-go decision (due 31 January 2027). The results are for `main` at commit 14085b8 (see "Main changed during the trial").

## In short

**What was compared.** Today's engine plans in two steps: first all group games, then the playoffs, with a fixed wall between them. The trial engine (the "combined model") plans group games and playoffs together in one go. Both engines were run on all six test setups, once with 2 processor cores (like the free hosted machine) and once with 8, with the same random seed. The referee (the independent rule checker) and the quality scores judged both in exactly the same way.

**What the combined model did better.**

- **June 2026 (the real setup, with U18 GIRLS at Blanes and Pineda only).** Today's engine produced **no schedule at all** in 5 minutes, with 2 or 8 cores. The combined model placed **181 of 182 games** with 2 cores and 180 of 182 with 8 cores in 5 minutes, and broke no rule apart from the missing games. In extra runs it placed **all 182** with 12 cores (after 110 seconds), and with 8 cores and a different seed (after 32 seconds), both times with no rule breaks and no team without a game on any day.
- **The sample setup, 8 cores.** The combined model had all 182 games placed after 54 seconds. Its schedule had **no rule breaks and no day without a game for any team, and it needed no training games**. Today's engine also placed all 182 games with no rule breaks, but it left 2 team-days (4 with 2 cores) with no game at all, shown to the organiser as a warning.
- **Speed.** Inside the run, the combined model had every game placed after 6 to 13 seconds on the awkward setups and 54 seconds on the sample setup (8 cores). Today's engine can only start the playoffs once its group-game step has ended, which took 15 to 322 seconds. Note: neither engine has an early-stop rule, so both usually hand over their answer only when the time limit ends: about 5 minutes for the combined model (7 to 101 seconds in the three runs where it could prove its answer is the best), and from half a minute to 11 minutes for today's engine. An early-stop rule would let the combined model answer much sooner; it is not built yet.

**Where it was worse.**

- **On 2 cores it is too slow on the big setups.** Sample setup: 176 of 182 after 5 minutes (6 playoff games missing, two of them finals; 177 with a second seed). Given 10 minutes it placed all 182, after 6.5 minutes. June 2026: 181 of 182 after 5 minutes, and still 181 after 10 minutes.
- **Finals at the target time (17:30):** 0 to 2 of 7 finals, against 5 of 7 for today's engine. That preference is not in the combined model yet.
- **Venue changes** (a team moving between venues on one day): about the same overall. Worse on awkward-b (10 against 7 or 8), equal or better elsewhere. Two runs of today's engine on the same setup can differ by up to 8 (awkward-c: 14 in one run, 22 in another, both with 8 cores), so small differences here are mostly luck.
- **The March 2027 plan** (which does not fit): it lists what fits, but it also plans finals for divisions whose group games mostly do not fit, and 2 teams have no group game at the main venue among the games it placed.

**Main changed during the trial.** While the trial ran, PR #97 was merged: the steps after the solve (training games, and the "rotation" that moves group games to fill days without a game) now keep the rules. On the earlier code, those steps broke rules in both engines' schedules (1 to 14 breaks per run, see "Main changed during the trial"). Today's engine was run again in full on the new code, the combined model's saved solves were finished again with the new steps, and the new referee judged everything. On the new code neither engine's finished schedule breaks a rule, apart from games left unplaced.

**What is uncertain.** Luck matters a lot: on June 2026 with 8 cores, one seed ended at 180 of 182 after 5 minutes and another had all 182 after 32 seconds. The main table uses one seed per run, and runs with several cores do not repeat exactly. Everything ran on a 12-core office PC, not on the hosted machine. The time limits were 5 minutes (combined) and 5 minutes per solver step (today's engine).

**Draft recommendation: go, with conditions** (details at the end). Keep building the combined model, because it schedules a real setup that today's engine cannot, and its own plans broke no rule in any run. Do not switch the app to it until it places every game on 2 cores within 10 minutes and the missing preferences are added.

## How the trial was run

| Item | Setting |
| --- | --- |
| Code | `main` at 14085b8 (4 December 2026). The first round of solves ran on 8ed872d; see "Main changed during the trial" |
| Machine | Windows PC, 12 logical cores, Python 3.14.4, OR-Tools 9.15.6755 |
| Engines | Today's engine: `scheduler.solve_schedule`, unchanged. Combined model: `tools/trial_combined_model.py` |
| Cores | 2 and 8 solver workers (`numWorkers`), one solve at a time |
| Seed | 7 for every run (CP-SAT `random_seed`) |
| Time limit, combined model | 300 seconds of wall-clock time for the whole solve |
| Time limit, today's engine | 300 seconds per solver call (`time_limit`). It calls the solver twice (group games, then playoffs), so a run can take up to about 10 minutes. The page sends 3000 seconds; 600 was suggested; 300 was used to keep the whole trial near 3 hours (see "Limits") |
| Judged by | `referee.check` and `tools/quality_scores.py` `scores()`, the same code for both engines |
| Tool | `python tools/trial_compare.py --out <folder> --combined-time 300 --today-time 300 --seed 7` |
| Raw results | Saved outside the repo (one JSON file per run with the full schedule, so it can be scored again without solving; `--rescore-only` scores them again) |
| Machine time | Main table: 24 solves, 1 hour 42 minutes, then today's engine's 12 solves again on the new code, 52 minutes. Extra runs (combined model only): 5 solves, 35 minutes. About 3 hours 10 minutes in all. Each solve ran alone |

Both engines end with the same code after the solve (`_assemble_sched`, then `_finish`, which runs `_apply_no_blank_day_check`), so training games are added to both and the referee sees the same kind of schedule. For the combined model the scores were also taken on its own schedule before that step ("model only").

What the columns mean:

- **Time**: wall-clock seconds for the whole run.
- **All placed at**: when every game was first placed. For the combined model this comes from the solver's progress reports. Today's engine has no such report and no early stop, so it is the moment it returned.
- **Known bracket breaks**: breaks caused by the bracket problems that story 3.8 will fix (for example a 2-group division whose two semi-finals both name the same two group winners). They are the same for both engines.
- **Other breaks**: every other referee break, including games left unplaced.
- **Blank team-days, short rest, venue changes, no main venue**: the quality scores. Lower is better.

## Main changed during the trial

`main` moved from 8ed872d to 14085b8 while the solves ran (PRs #94 to #99). Two changes matter here:

- **PR #97** makes the steps after the solve keep the rules: training games and the rotation now respect venue rules, team blocks, late arrivals, rest before a possible playoff game, games per day and the main-venue game. Where no slot keeps every rule, the team is left without a game that day and the organiser gets a warning.
- **The referee** gained a check that every team plays a group game at the main venue, and an unplaced game now says whether a free slot could take it.

The solving part of `scheduler.py` (both solver steps, the setup reading, the assembly) did not change. So:

- Today's engine was **run again in full** on 14085b8 (all 12 runs).
- The combined model's saved solves were **finished again** with the new steps after the solve (`trial_compare.py --refinish`), without solving again. Its times and its own schedules are those of the first round.
- Every run was **judged again** by the new referee.

The first round's results are kept with the raw results. What changed, run by run:

| Run | Other breaks on 8ed872d | Other breaks on 14085b8 | No main venue (before, after) | Days without a game, with a warning (after) |
| --- | --- | --- | --- | --- |
| Today's engine, sample, 2 cores | 4 (rest after a venue change 3, games per day 1) | 0 | 1, 0 | 4 |
| Today's engine, sample, 8 cores | 2 (rest after a venue change 1, games per day 1) | 0 | 1, 0 | 2 |
| Combined, sample, 2 cores | 14 (not placed 6, training games 8) | 6 (not placed) | 0, 0 | 4 |
| Combined, June 2026, 2 cores | 10 (not placed 1, after-solve steps 9) | 1 (not placed) | 1, 0 | 5 |
| Combined, June 2026, 8 cores | 16 (not placed 2, after-solve steps 14) | 2 (not placed) | 3, 0 | 4 |
| Combined, sample, 2 cores, 10 minutes | 1 (rotation) | 0 | 2, 0 | 0 |
| Combined, sample, 2 cores, seed 11 | 17 (not placed 5, after-solve steps 12) | 5 (not placed) | 1, 0 | 6 |
| Combined, June 2026, 2 cores, 10 minutes | 11 (not placed 1, after-solve steps 10) | 1 (not placed) | 0, 0 | 4 |

Every other run had no break from the steps after the solve in either round. Today's engine's venue changes also moved between the two rounds (for example awkward-c 19 and 14 before, 26 and 22 after). Its solver did not change and training games do not count in that score, so this is the normal spread between runs, not an effect of PR #97.

## Results

### Main table

| Setup | Engine | Cores | Result | Time s | All placed at s | Placed | Unplaced | Known bracket breaks | Other breaks | Blank team-days | Short rest | Venue changes | No main venue |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| awkward-a | Today's | 2 | full | 315 | 315 | 46 | 0 | 7 | 0 | 0 | 0 | 2 | 0 |
| awkward-a | Today's | 8 | full | 29 | 29 | 46 | 0 | 7 | 0 | 0 | 0 | 2 | 0 |
| awkward-a | Combined | 2 | full | 301 | 13 | 46 | 0 | 7 | 0 | 0 | 0 | 2 | 0 |
| awkward-a | Combined | 8 | full, proven best | 20 | 6 | 46 | 0 | 7 | 0 | 0 | 0 | 2 | 0 |
| awkward-b | Today's | 2 | full | 308 | 308 | 52 | 0 | 2 | 0 | 0 | 0 | 8 | 0 |
| awkward-b | Today's | 8 | full | 170 | 170 | 52 | 0 | 2 | 0 | 0 | 0 | 7 | 0 |
| awkward-b | Combined | 2 | full | 301 | 6 | 52 | 0 | 2 | 0 | 0 | 0 | 10 | 0 |
| awkward-b | Combined | 8 | full, proven best | 101 | 7 | 52 | 0 | 2 | 0 | 0 | 0 | 10 | 0 |
| awkward-c | Today's | 2 | full | 317 | 317 | 81 | 0 | 3 | 0 | 0 | 0 | 26 | 0 |
| awkward-c | Today's | 8 | full | 314 | 314 | 81 | 0 | 3 | 0 | 0 | 0 | 22 | 0 |
| awkward-c | Combined | 2 | full | 302 | 9 | 81 | 0 | 3 | 0 | 0 | 0 | 23 | 0 |
| awkward-c | Combined | 8 | full | 301 | 7 | 81 | 0 | 3 | 0 | 0 | 0 | 22 | 0 |
| sample-default | Today's | 2 | full | 655 | 655 | 182 | 0 | 0 | 0 | 0 | 0 | 38 | 0 |
| sample-default | Today's | 8 | full | 383 | 383 | 182 | 0 | 0 | 0 | 0 | 0 | 40 | 0 |
| sample-default | Combined | 2 | partial | 302 | - | 176 | 6 | 0 | 6 (not placed) | 0 | 0 | 32 | 0 |
| sample-default | Combined | 8 | full | 302 | 54 | 182 | 0 | 0 | 0 | 0 | 0 | 38 | 0 |
| june-2026 | Today's | 2 | no schedule | 316 | - | 0 | 0 | 7 | 108 (every group game missing) | 264 | 0 | 0 | 88 |
| june-2026 | Today's | 8 | no schedule | 315 | - | 0 | 0 | 7 | 108 (every group game missing) | 264 | 0 | 0 | 88 |
| june-2026 | Combined | 2 | partial | 302 | - | 181 | 1 | 0 | 1 (not placed) | 0 | 0 | 33 | 0 |
| june-2026 | Combined | 8 | partial | 302 | - | 180 | 2 | 0 | 2 (not placed) | 0 | 0 | 33 | 0 |
| march-2027-planned | Today's | 2 | no schedule | 2 | - | 0 | 0 | 6 | 64 (every group game missing) | 108 | 0 | 0 | 36 |
| march-2027-planned | Today's | 8 | no schedule | 1 | - | 0 | 0 | 6 | 64 (every group game missing) | 108 | 0 | 0 | 36 |
| march-2027-planned | Combined | 2 | placed what fits | 301 | - | 33 | 47 | 3 | 91 (see below) | 28 | 0 | 0 | 8 |
| march-2027-planned | Combined | 8 | placed what fits, proven best | 7 | - | 33 | 47 | 3 | 91 (see below) | 28 | 0 | 0 | 8 |

"Placed" counts group and playoff games, not training games. "No schedule" means the solver ended without any answer (UNKNOWN for June 2026 after the time limit, INFEASIBLE for March 2027 within 2 seconds), so the referee counts every game as missing. In those rows, and in the March rows of the combined model, the "known bracket breaks" are mostly "this division has no playoff games", a side effect of the missing schedule. The 91 other breaks of the combined model on March are 42 missing group games (counted twice, by two rules), 5 missing playoff games, and 2 teams with no group game at the main venue among those placed.

For every unplaced game in the combined model's partial schedules (sample and June 2026), the referee confirms that none of the free slots left would keep every rule. So the missing games are not an easy fix after the solve.

### Extra measures

| Setup | Engine | Cores | Combined: best answer found at s | Strict blank team-days | Days without a game, with a warning | Training games added | Finals at 17:30 | Model only: other breaks | Model only: strict blank team-days |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| awkward-a | Today's | 2 | - | 7 | 0 | 8 | 2 of 2 | - | - |
| awkward-a | Today's | 8 | - | 7 | 0 | 8 | 2 of 2 | - | - |
| awkward-a | Combined | 2 | 146 | 7 | 0 | 8 | 0 of 2 | 0 | 20 |
| awkward-a | Combined | 8 | 19 | 7 | 0 | 8 | 0 of 2 | 0 | 20 |
| awkward-b | Today's | 2 | - | 0 | 0 | 12 | 1 of 1 | - | - |
| awkward-b | Today's | 8 | - | 0 | 0 | 12 | 1 of 1 | - | - |
| awkward-b | Combined | 2 | 12 | 0 | 0 | 12 | 0 of 1 | 0 | 21 |
| awkward-b | Combined | 8 | 55 | 0 | 0 | 12 | 0 of 1 | 0 | 21 |
| awkward-c | Today's | 2 | - | 0 | 0 | 31 | none | - | - |
| awkward-c | Today's | 8 | - | 0 | 0 | 31 | none | - | - |
| awkward-c | Combined | 2 | 99 | 0 | 0 | 31 | none | 0 | 60 |
| awkward-c | Combined | 8 | 128 | 0 | 0 | 32 | none | 0 | 60 |
| sample-default | Today's | 2 | - | 4 | 4 | 1 | 5 of 7 | - | - |
| sample-default | Today's | 8 | - | 2 | 2 | 1 | 5 of 7 | - | - |
| sample-default | Combined | 2 | 221 | 4 | 4 | 4 | 1 of 5 | 6 (not placed) | 12 |
| sample-default | Combined | 8 | 243 | 0 | 0 | 0 | 2 of 7 | 0 | 0 |
| june-2026 | Today's | 2 | - | 264 | 0 | 0 | none | - | - |
| june-2026 | Today's | 8 | - | 264 | 0 | 0 | none | - | - |
| june-2026 | Combined | 2 | 294 | 5 | 5 | 2 | 2 of 7 | 1 (not placed) | 8 |
| june-2026 | Combined | 8 | 295 | 16 | 4 | 5 | 2 of 7 | 2 (not placed) | 22 |
| march-2027-planned | Today's | 2 | - | 108 | 0 | 0 | none | - | - |
| march-2027-planned | Today's | 8 | - | 108 | 0 | 0 | none | - | - |
| march-2027-planned | Combined | 2 | 103 | 64 | 48 | 0 | 1 of 6 | 91 (as above) | 64 |
| march-2027-planned | Combined | 8 | 6 | 64 | 48 | 0 | 1 of 5 | 91 (as above) | 64 |

- **Best answer found at**: the combined model also has no early stop. It keeps searching until the time limit unless it proves its answer is the best possible. On awkward-a with 2 cores its final answer was found at 146 seconds (the same answer the 8-core run proved best).
- **Strict blank team-days**: a day counts as blank for a team if it has no game by name and at least one place it could finish in its group has no game that day. The quality score counts a day as covered if any playoff game the team could reach is on that day. In the finished schedules most blanks are covered by training games.
- **Days without a game, with a warning**: team-days the steps after the solve found blank and could not fill with a training game that keeps every rule.
- **Model only**: the combined model's own schedule, before the steps after the solve.

### Extra runs (combined model only)

Run after the main table, to check the port, the 10-minute bar on 2 cores, and the effect of the seed. Finished again on 14085b8 like the main runs.

| Purpose | Setup | Cores | Seed | Limit s | Placed | All placed at s | Other breaks (finished schedule) | Model only: other breaks | Strict blank team-days (finished / model only) | No main venue | Finals at 17:30 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Port check (the December review used 12) | june-2026 | 12 | 7 | 300 | 182 of 182 | 110 | 0 | 0 | 0 / 0 | 0 | 0 of 7 |
| 10 minutes on 2 cores | june-2026 | 2 | 7 | 600 | 181 of 182 | - | 1 (not placed) | 1 (not placed) | 4 / 8 | 0 | 3 of 7 |
| 10 minutes on 2 cores | sample-default | 2 | 7 | 600 | 182 of 182 | 396 | 0 | 0 | 0 / 2 | 0 | 3 of 7 |
| Second seed | sample-default | 2 | 11 | 300 | 177 of 182 | - | 5 (not placed) | 5 (not placed) | 6 / 12 | 0 | 1 of 7 |
| Second seed | june-2026 | 8 | 11 | 300 | 182 of 182 | 32 | 0 | 0 | 0 / 0 | 0 | 2 of 7 |

What they show:

- **The port is sound.** With enough search (12 cores, or 8 cores with seed 11) June 2026 is fully placed, with no rule breaks, no blank days and no training games needed. This matches the December review (all games placed, no blank days).
- **The seed matters a lot** on June 2026: 180 of 182 after 5 minutes with seed 7, all 182 after 32 seconds with seed 11, both on 8 cores.
- **2 cores with 10 minutes** is enough for the sample setup (all placed after 396 seconds) but not for June 2026 (181 of 182).

## What the rule breaks are

1. **Known bracket problems (story 3.8).** Every setup with a bracket problem shows the same count for both engines: 7 on awkward-a, 2 on awkward-b, 3 on awkward-c. On awkward-a this includes a team "in two games at once" and "3 games in a day", both caused by U12 MIXED's two semi-finals naming the same two group winners. They are counted as known.
2. **Games left unplaced.** The combined model's partial schedules (sample with 2 cores, June 2026) miss 1 to 6 playoff games, which the referee counts as breaks. Apart from those, its schedules broke no rule in any run, before or after the steps after the solve.
3. **March 2027, "place what fits".** Besides the games that do not fit, 2 teams have no group game at the main venue among the games placed. In this fallback mode the main-venue game is a preference, not a rule, so the model gave it up to fit more games. Today's engine has no schedule to compare.
4. **The steps after the solve, on the earlier code (8ed872d), in both engines.** These are fixed by PR #97 and do not appear on 14085b8, but they show why the fix mattered:
   - Today's engine, sample setup: the rotation (`_rotate_structural_blanks`) gave one U12 team two group games on day 2, although U12 MIXED plays its semi-finals that day, and put a group game only 180 minutes before a possible semi-final at another venue (the rule is 270). Today's two solver steps forbid both, so the rotation made them after the solve. It also left one team without a group game at the main venue. With 2 cores, one training game also sat 180 minutes before a possible semi-final at another venue.
   - Combined model, sample (2 cores) and June 2026: `_place_tbd_for_unpaired` put training games against "TBD" on courts the division may not use (for example U18 BOYS at Palafolls or Santa Susanna), at venues blocked for the team, or in the slot of a semi-final the team might play; the rotation moved U12 MIXED, U14 GIRLS and U16 GIRLS group games on day 2 to after the start of their division's playoffs.

**Referee false alarms:** none found. Every break above was checked against the schedule and is a real problem a team would meet.

## How it measures against the proposed go bar

| Proposed bar (issue #44) | Result in this trial |
| --- | --- |
| No rule breaks (known bracket problems excepted) | Met on every setup, apart from games left unplaced (sample with 2 cores, June 2026) and, in the March "place what fits" result, 2 teams without a main-venue group game. Today's engine also has no breaks where it has a schedule. |
| At least as many games placed as today | Met on every setup except sample with 2 cores (176 against 182). |
| No worse on days without a game, short rests and main-venue games | Met where both have a schedule: no short rest and every team has a main-venue game in both; on the sample setup with 8 cores the combined model leaves no team-day without a game, today's engine 2 (4 with 2 cores). June 2026: today's engine has no schedule; the combined model leaves 4 or 5 team-days without a game, with a warning. |
| A schedule within 10 minutes on 2 cores, June 2026 too | **Not met.** With 2 cores and no starting plan, June 2026 stays at 181 of 182 after 10 minutes. The sample setup gets all 182 after 6.5 minutes (see the extra runs). Today's engine produces no June schedule at all. |
| The March plan: places what fits, says plainly what is left | Partly. It places 33 of 80 games and lists the other 47, and the referee lists every missing group game. But it also places finals for divisions whose group games mostly do not fit, so the result is a list of what fits, not a usable schedule. Today's engine stops with "64 group games need 28 court slots (capacity 42)". |
| Not in the bar, but worse | Finals at the 17:30 target time (not ported yet). Venue changes on awkward-b (10 against 7 or 8). |

## Limits of this trial

- **Not the real host.** "2 cores" means the solver was told to use 2 workers on a 12-core PC. A 2-core hosted machine is likely slower (shared CPU, less memory bandwidth), so the 2-core results may be optimistic.
- **One seed per run.** Multi-core solver runs do not repeat exactly; a second run can place a game more or less, and venue changes moved by up to 8 between two runs of today's engine. The extra seed runs give a first idea of the spread.
- **Two code versions.** The combined model's solves ran on 8ed872d and were finished and judged on 14085b8; this is exact because the solving code did not change between them. Today's engine ran fully on 14085b8. Re-finishing the extra runs (a few seconds of work) overlapped the first solve of the re-run.
- **Time limits.** Today's engine had 300 seconds per solver call instead of the 3000 seconds the page sends. A first attempt with 600 seconds per call was stopped after its first run, once it showed that every run uses its full limit and the trial would go past 3 hours. The December review found its group stage within about 1% of its best after 90 seconds, so more time would mostly not change its placement. On June 2026 its failure is structural (the fixed wall), not a matter of time: the December review showed that this setup, with the same rules, cannot fit behind the wall (a 3000-second run of the same setup plus one late-arrival rule also ended without a schedule).
- **Preferences (soft rules) not ported to the combined model yet:** finals target time, 3rd place before the final, keeping the 17:30 slot for finals, bracket tie-breakers, semi-final timing on the last day, back-to-back older divisions on one court, shuttle balance, High Priority finals-venue tiers, High Priority team "avoid" venues, rest fairness between a group game and a playoff game. None of the test setups uses shuttle zones, avoid venues or High Priority finals venues, so those three made no difference here.
- **Hard rules.** The combined model enforces the same hard rules as today's engine, with two deliberate differences: the fixed wall is replaced by "every group game of a division starts before its first playoff game", and the games-per-day limit follows each team's real possible path instead of "one fewer group game on any playoff day". Both match what the referee checks. Like today's engine, it does not stop one team from being in both duplicate semi-finals (the known bracket problem).
- **"Place what fits"** (used only when the full setup cannot fit) is new in this trial and was not in the December prototype. It should hold back a division's playoffs when its group games do not fit before it is useful.
- **Training games and the rotation** are added after the solve by today's code in both engines. Since PR #97 they keep the rules. The combined model already plans days without a game itself, so for it the rotation is mostly redundant.

## Draft recommendation

**Go, with conditions.** The combined model schedules June 2026, which today's engine cannot, and in every run its own plan broke no hard rule; with enough cores it is also faster and leaves fewer days without a game. But it is not ready to replace today's engine: on 2 cores it did not place every game of June 2026 within 10 minutes (the sample setup needed 6.5 minutes), the result depends a lot on luck (the seed), and it is worse on finals timing. Recommended conditions before the app switches (story 4.3):

1. On a 2-core machine, every game of sample-default and June 2026 placed within 10 minutes, for example by starting from a quick first plan (a "warm start"), by an early-stop rule, or by running on a machine with more cores (#32).
2. The missing preferences ported and the quality scores no worse than today's engine, including finals at the target time and venue changes, judged over several seeds.
3. "Place what fits" holds back playoffs for divisions whose group games do not fit, and keeps every placed team's main-venue game.
4. This same trial repeated on the real host, with two or three seeds per setup.

If the owner says no-go: add the Phase 4 story so a game moved to another day keeps its group. Setups like June 2026 would then still get no schedule from today's engine, so the fixed wall would need another answer.
