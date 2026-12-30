# The new engine inside the app: first comparison (story V2.3a, issue #60)

30 December 2026. The owner said "go" to the combined model on 30 December 2026 (#44, [decisions](../decisions.md)). Story #60 turns the trial model (`tools/trial_combined_model.py`) into an engine of the app, `combined_engine.py`. It sits behind a switch that is off. This page compares it with today's engine on the same test setups, the way the trial did ([combined-model-trial.md](combined-model-trial.md)).

## In short

- **Every game placed, where it fits.** On the three awkward setups, the sample setup and June 2026, the new engine placed every game. That held with 2 and 8 cores and both seeds. Today's engine has no schedule for June 2026 at all (as in the trial).
- **No rule broken.** The referee found no rule break in any of the new engine's 24 schedules. The only exception is March 2027, which does not fit: the games left out are listed as not placed, and no free slot could take any of them.
- **Every game placed much sooner:** after 4 to 77 seconds, against 19 to 513 seconds for today's engine. The trial needed 6.5 minutes for the sample setup on 2 cores.
- **Quality about the same or better.**
  - The sample setup has no team-day without a game (today's engine: 2 to 8).
  - Finals at the target time are the same as today's engine (5 of 7 on the sample setup; the trial had 0 to 2).
  - Short rests are 0 or 1.
  - Venue changes are about the same, sometimes more, sometimes fewer.
- **March 2027 (does not fit): "place what fits" now works as intended.** The new engine places the 22 group games that fit, plus the playoffs of the 2 divisions whose group games all fit. It holds back the playoffs of the other 4 divisions and lists every game it left out. Every team with a game placed has a group game at the main venue. Today's engine stops with no schedule.
- **On Linux with 2 cores (a container like the hosted machine):** sample and June 2026 had every game placed after 15 to 58 seconds, with no rule break.
- **A crash inside the solver was found and avoided.** See the next section.
- **What this means for the switch (#147).** Conditions 1 to 3 of the trial's recommendation are met on this machine and in the 2-core container:
  1. every game placed on 2 cores well within 10 minutes;
  2. the missing preferences ported, with quality no worse;
  3. "place what fits" holding back playoffs.

  Condition 4, the same comparison on the real hosted machine, is part of #147.

## What changed since the trial

| The trial's weak point | What the new engine does |
| --- | --- |
| Slow to place every game on 2 cores (sample setup: 6.5 minutes) | It works in three stages, each starting from the one before. First, a quick plan whose only aim is to place every game. Then a plan with no day without a game. Then the full model with every preference. Only the first two stages stop by themselves: when they cannot do better, after 30 seconds without a better plan, or after a quarter of the time left. The last stage never stops by itself. As with today's engine, the organiser decides when it stops (#47) |
| Preferences missing: Finals at their target time (3rd place one slot earlier), show courts, older divisions first at the main venue, best Final times, long games in a row, shuttle zones, the High Priority rules | Every preference of today's two steps, with the same weights. A test checks that each weight still equals `scheduler.py`'s |
| Planned finals for divisions whose group games mostly did not fit | "Place what fits" does not plan the playoffs of a division unless all its group games are placed. Every team with a game keeps a group game at the main venue |
| A bracket's semi-finals could be on different days | Same day, as in today's engine |

## After the first review (30 December 2026)

A review of the pull request found five things to put right. What the new engine does now:

| What the review found | What the new engine does now |
| --- | --- |
| "Place what fits" held back the playoffs of both divisions of a small test setup and left the last day empty. Every game left out said "no room left that keeps every rule", but the referee found a free slot for each | Group games may use the last day too, before their division's playoffs (only when not every group game fits; otherwise the last day stays for the playoffs). When a game is left out, a last check keeps every placed game where it is, places anything that still fits, and proves that the rest does not. A game left out says "no free slot" only with that proof. A division's playoffs held back say "held back" |
| The same run said "already plays the most games allowed" for teams with one game | The steps after the solve (training games, days without a game, the blank-day rotation) run only for the divisions whose group games are all placed. "At most" counts the playoff games that are placed, not the whole bracket. A division with group games missing keeps its days without a game, marked "group games missing" |
| The tests of the hard rules passed with the rules taken out | Each hard rule has its own test on a small setup where it matters: a game put where the rule forbids it must make the plan impossible, and the same game put where the rule allows it must not. 24 planted bugs in the new engine (bug drill CE1 to CE24), each caught |
| "Use the best so far" during the first two plans gave a plan with no preferences. At the start of each stage the progress bar said "no schedule yet", with a plan in hand. If the full model was quiet for 15 minutes before its first plan, the question said "no schedule is made", but "Stop" gave the second plan | The organiser's step (the button and the question) is shown once for the whole solve, from the full model's first plan. If the full model has no plan of its own after 2 minutes, the step is shown with the plan in hand. When the schedule returned is not the full model's own, a warning says plainly which plan it is and why. A stage that ends without a plan never throws away the plan in hand |
| Semi-finals early on the last day were counted from the day's first slot | Counted from 09:00, as in today's engine |

Found while fixing these:

- **A Final or 3rd place only with both its semi-finals.** In a setup that does not fit, the model planned a Final and a 3rd place without their semi-finals; the referee reports that as a bracket that does not work. It is now a rule of the model. Today's engine has no such rule.
- **A first stage without time no longer ends the solve.** The first stage has a quarter of the time. When that was not enough for a plan (the setup awkward-a with 1 worker), the solve stopped with no schedule. Now the next stages, with more time, still run. Only a stage that proves no plan exists stops the solve (the stages all have the same rules).

## The settings of #141, merged while this was open

Story V2.2a (#141, pull request #149) was merged into `main` on 30 December 2026, while this work was open. Its new Setup choices are not all in the new engine yet; story #147 adds them. Until then:

- **No lunch break** and **the exact main venue name** already work: they change the time slots and the main venue's courts, which the new engine reads from the same setup (`scheduler._build_context`). A test solves a setup with no lunch break, and the referee (which knows the setting) finds no break.
- **No main venue**, **the group game at the main venue set to High Priority or Off**, and **venue-change rest off** (which now keeps one free slot between games at two venues): Generate with the new engine stops at once, with a plain message naming the choice, instead of making a schedule that ignores it. The two test setups #141 added (`no-main-venue`, `venue-rest-off`) get that message.
- With the setup choices as they were before #141 (every other test setup), the new engine builds exactly the same model as before the merge (checked on all 6 setups, every stage, both modes), so the results below still hold.

## Where the new engine differs from today's engine, on purpose

The referee checks the same rules for both engines. These differences are known and kept:

1. **No fixed wall between group games and playoffs.** Today's engine keeps some slots of the playoff days for the playoffs. The new engine has the rule "every group game of a division starts before its first playoff game" instead.
2. **Games per team per day follow each team's real paths** (its group games, a semi-final, one game after it), not "one group game fewer on any playoff day".
3. **Final and 3rd place target times count on every day**, not only on the last day, so a Final is never moved to an earlier day to save its target-time cost.
4. **A Final or 3rd place only with both its semi-finals** (see above).
5. **"Place what fits"** when not every group game fits. Today's engine gives no schedule then.
6. **Rest between a group game and a playoff game follows the rest switches** (`ruleRest`, `ruleVenueRest`), as between two group games. Today's engine always keeps 180 minutes (270 across venues) there (`scheduler.py`, the playoffs step). Rest from a semi-final to the game it feeds is kept whatever the switches say, as in today's engine. So the new engine does not follow the same switches for both kinds of playoff rest either. With the switches on, as in every test setup, the engines agree. Story #147 settles this with the rest rules of #141.
7. **No main-venue game is asked of a division whose Mandatory venue rule leaves out the main venue.** Today's engine gives no schedule there; the referee does not ask for that game either. The owner has decided that this combination will stop Generate before it starts (the V2 "Ready to generate?" box, #53).

## A crash inside the solver, found and avoided

While this comparison ran, the new engine's process sometimes ended with no answer. On this PC that was about 4 runs in 10 on the sample setup with 2 cores. No crash came from today's engine.

On Linux, in a 2-core container like the hosted machine, the message was `std::out_of_range: absl::btree_map::at`. A debugger showed where it happens: inside OR-Tools' own presolve, not in our code. (Presolve is the step that simplifies the model before the search. The exact place is `SolutionCrush`, called from `ProcessVariableOnlyUsedInEncoding`, during an LNS step.)

The new engine now sets the solver option `keep_all_feasible_solutions_in_presolve`. It tells presolve to keep every possible schedule, which turns off the kind of simplification where the crash happens. Since then no run has crashed: 0 crashes in 32 runs (the 24 runs of the new engine below, and 8 runs on Linux with 2 cores, 6 of them on the sample setup and 2 on June 2026). Before the setting: about 4 in 10 on Linux, and 6 of about 15 on this PC (sample setup, 2 cores). Today's engine is not changed.

In the app, such a crash would end the server process during Generate, and the page would say the connection was lost. So this must be checked again with every OR-Tools upgrade. It is worth reporting to OR-Tools.

## How it was run

| Item | Setting |
| --- | --- |
| Code | branch `feat/60-combined-engine` (from `main` at 995750c) |
| Machine | Windows PC, 12 logical cores, Python 3.14.4, OR-Tools 9.15.6755. Other work ran on the same PC at the same time, so the times are rough |
| Setups | the six test setups in `tests/fixtures` |
| Cores and luck | 2 and 8 solver workers; seeds 7 and 11 (CP-SAT `random_seed`). Each cell of the tables below gives the two seeds as "seed 7 / seed 11" |
| How a solve ends | As in the app (#47), but with shorter numbers to keep the machine time reasonable. A "patient organiser" presses "Use the best so far" when a solver step has found nothing better for 60 seconds (the app asks after 15 minutes). Each step ends after 300 seconds (the app: 50 minutes). Today's engine has up to two steps per round (group games, then playoffs). The new engine counts its three stages as one step |
| Judged by | `referee.check` and `tools/quality_scores.py`, the same code for both engines. "Rule breaks" are those `tools/nightly.py` does not excuse. A game left out although a free slot would take it counts as a break. A game that truly does not fit does not count, and neither do the known bracket problems of group layouts with no working bracket yet |
| Tool | `python tools/compare_engines.py --out <folder> --limit 300 --patience 60 --seeds 7,11 --workers 2,8` (each solve in its own process, one at a time) |
| Machine time | 48 solves, 2 hours 16 minutes in all, one at a time. The new engine was solved again after the crash fix; the table has only those runs. Linux container: 4 more solves, 20 minutes |

## Results

### Both engines, this PC

"Seed 7 / seed 11" in every cell. "Games placed" counts group and playoff games, not training games.

What the columns mean:

- **Rule breaks:** the referee's breaks that are not excused (see "How it was run"). In March 2027 it does not count the 42 group games that do not fit.
- **Every game placed after:** when every game was first placed. For today's engine this is when its playoff step placed the last game.
- **Answer after:** when the patient organiser had the schedule. The new engine's last stage keeps finding small improvements, so it mostly runs to the 300-second limit.
- **Team-days without a game (strict):** a day counts as one without a game for a team when at least one place the team could finish in its group has no game that day, training games included (`tools/trial_compare.py`).
- **Short rests:** two games of a team less than 4 hours apart, start to start.
- **Venue changes:** a team moving between venues on one day.
- **Finals at target time:** Finals on the last day at the Final time.

| Setup | Cores | Engine | Games placed | Rule breaks | Every game placed after (s) | Answer after (s) | Team-days without a game (strict) | Short rests | Venue changes | Finals at target time | Crashes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| awkward-a | 2 | Today's | 45 of 45 / 45 of 45 | 0 / 0 | 67 / 67 | 78 / 98 | 0 / 0 | 0 / 0 | 0 / 5 | 2 of 2 / 2 of 2 | 0 / 0 |
| awkward-a | 2 | New | 45 of 45 / 45 of 45 | 0 / 0 | 5 / 8 | 167 / 97 | 0 / 0 | 0 / 0 | 3 / 2 | 2 of 2 / 2 of 2 | 0 / 0 |
| awkward-a | 8 | Today's | 45 of 45 / 45 of 45 | 0 / 0 | 20 / 19 | 20 / 20 | 0 / 0 | 0 / 0 | 0 / 0 | 2 of 2 / 2 of 2 | 0 / 0 |
| awkward-a | 8 | New | 45 of 45 / 45 of 45 | 0 / 0 | 8 / 9 | 40 / 49 | 0 / 0 | 0 / 0 | 2 / 5 | 2 of 2 / 2 of 2 | 0 / 0 |
| awkward-b | 2 | Today's | 51 of 51 / 51 of 51 | 0 / 0 | 75 / 77 | 75 / 77 | 0 / 0 | 0 / 0 | 8 / 11 | 1 of 1 / 1 of 1 | 0 / 0 |
| awkward-b | 2 | New | 51 of 51 / 51 of 51 | 0 / 0 | 5 / 4 | 89 / 84 | 0 / 0 | 0 / 0 | 11 / 10 | 1 of 1 / 1 of 1 | 0 / 0 |
| awkward-b | 8 | Today's | 51 of 51 / 51 of 51 | 0 / 0 | 61 / 75 | 61 / 75 | 0 / 0 | 0 / 0 | 10 / 9 | 1 of 1 / 1 of 1 | 0 / 0 |
| awkward-b | 8 | New | 51 of 51 / 51 of 51 | 0 / 0 | 5 / 5 | 40 / 35 | 0 / 0 | 0 / 0 | 5 / 6 | 1 of 1 / 1 of 1 | 0 / 0 |
| awkward-c | 2 | Today's | 81 of 81 / 81 of 81 | 0 / 0 | 115 / 101 | 115 / 101 | 0 / 0 | 0 / 0 | 24 / 21 | 0 of 0 / 0 of 0 | 0 / 0 |
| awkward-c | 2 | New | 81 of 81 / 81 of 81 | 0 / 0 | 5 / 4 | 104 / 229 | 0 / 0 | 0 / 0 | 20 / 21 | 0 of 0 / 0 of 0 | 0 / 0 |
| awkward-c | 8 | Today's | 81 of 81 / 81 of 81 | 0 / 0 | 185 / 270 | 185 / 270 | 0 / 0 | 0 / 0 | 24 / 15 | 0 of 0 / 0 of 0 | 0 / 0 |
| awkward-c | 8 | New | 81 of 81 / 81 of 81 | 0 / 0 | 5 / 5 | 118 / 177 | 0 / 0 | 0 / 0 | 18 / 23 | 0 of 0 / 0 of 0 | 0 / 0 |
| sample-default | 2 | Today's | 182 of 182 / 182 of 182 | 0 / 0 | 278 / 248 | 363 / 392 | 8 / 4 | 0 / 0 | 42 / 38 | 5 of 7 / 5 of 7 | 0 / 0 |
| sample-default | 2 | New | 182 of 182 / 182 of 182 | 0 / 0 | 24 / 14 | 306 / 304 | 0 / 0 | 0 / 0 | 40 / 34 | 5 of 7 / 5 of 7 | 0 / 0 |
| sample-default | 8 | Today's | 182 of 182 / 182 of 182 | 0 / 0 | 273 / 513 | 286 / 532 | 4 / 2 | 0 / 0 | 41 / 44 | 5 of 7 / 5 of 7 | 0 / 0 |
| sample-default | 8 | New | 182 of 182 / 182 of 182 | 0 / 0 | 24 / 27 | 309 / 317 | 0 / 0 | 0 / 0 | 45 / 42 | 5 of 7 / 5 of 7 | 0 / 0 |
| june-2026 | 2 | Today's | no schedule / no schedule | - / - | - / - | 315 / 311 | - / - | - / - | - / - | - / - | 0 / 0 |
| june-2026 | 2 | New | 182 of 182 / 182 of 182 | 0 / 0 | 47 / 77 | 311 / 311 | 0 / 13 | 1 / 0 | 43 / 29 | 5 of 7 / 5 of 7 | 0 / 0 |
| june-2026 | 8 | Today's | no schedule / no schedule | - / - | - / - | 311 / 333 | - / - | - / - | - / - | - / - | 0 / 0 |
| june-2026 | 8 | New | 182 of 182 / 182 of 182 | 0 / 0 | 42 / 21 | 303 / 311 | 0 / 3 | 0 / 1 | 36 / 42 | 5 of 7 / 5 of 7 | 0 / 0 |
| march-2027-planned | 2 | Today's | no schedule / no schedule | - / - | - / - | 6 / 6 | - / - | - / - | - / - | - / - | 0 / 0 |
| march-2027-planned | 2 | New | 29 of 80 / 29 of 80 | 0 / 0 | - / - | 138 / 219 | 74 / 74 | 0 / 0 | 8 / 8 | 1 of 2 / 1 of 2 | 0 / 0 |
| march-2027-planned | 8 | Today's | no schedule / no schedule | - / - | - / - | 5 / 7 | - / - | - / - | - / - | - / - | 0 / 0 |
| march-2027-planned | 8 | New | 29 of 80 / 29 of 80 | 0 / 0 | - / - | 38 / 33 | 74 / 74 | 0 / 0 | 8 / 8 | 1 of 2 / 1 of 2 | 0 / 0 |

### The new engine on Linux, 2 cores

A `python:3.11-slim` container limited to 2 cores (`docker run --cpus 2`), like the hosted copy's `Dockerfile`, on the same PC.

| Setup | Cores | Engine | Games placed | Rule breaks | Every game placed after (s) | Answer after (s) | Team-days without a game (strict) | Short rests | Venue changes | Finals at target time | Crashes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| sample-default | 2 | New | 182 of 182 / 182 of 182 | 0 / 0 | 49 / 18 | 308 / 304 | 4 / 0 | 2 / 0 | 43 / 37 | 5 of 7 / 5 of 7 | 0 / 0 |
| june-2026 | 2 | New | 182 of 182 / 182 of 182 | 0 / 0 | 15 / 58 | 274 / 317 | 0 / 3 | 0 / 0 | 39 / 33 | 5 of 7 / 5 of 7 | 0 / 0 |

## Limits

- One machine, shared with other work: the times are rough. The hosted machine (#147) may be slower. The Linux container rows give a first idea of it.
- 60 seconds of patience and 300 seconds per step are far shorter than the app's 15 and 50 minutes. Both engines would do better with the app's numbers.
- Two seeds per setup. Runs with several cores do not repeat exactly.
- The settings of story V2.2a (#141) are not in the new engine yet; they come with #147.
- The referee does not know that a held-back playoff game cannot be played (its division has group games missing), nor which days are playoff days. So "held back" is checked by the tests, not by the referee's free-slot search.
