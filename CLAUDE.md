# CLAUDE.md

Guidance for AI coding sessions in this repository. Rewritten from the code in December 2026; the previous version described the app as it was in March 2026.

## What this is

A tournament scheduler for the Euro Youth Basketball Cup (EYBC). An organiser pastes teams, sets venues, days and rules, generates a schedule, enters scores, and exports hand-outs (Excel, CSV, print grid, JSON) and a shuttle bus plan.

| Part | File | Role |
| --- | --- | --- |
| Page | `index.html` (about 13,600 lines, one file) | The whole UI, all exports, Edit Mode, standings, brackets, shuttle planner, Capacity Check, and a **fallback** scheduler written in JS |
| Engine | `scheduler.py` | The real scheduler: Google OR-Tools CP-SAT. Entry point `solve_schedule(config)` |
| New engine | `combined_engine.py` | V2 (#60): group games and playoffs in one CP-SAT model, same entry point and answer. **Off**: used only when the server setting `SCHEDULER_ENGINE` is `combined`; story V2.3b (#147) decides the switch |
| Checker | `validator.py` | Checks a schedule against the hard rules; health report and comparison |
| Server | `app.py` (Flask) | Serves `index.html`; `/api/generate`, `/api/validate`, `/api/health-report`, `/api/health`, `/api/progress`, `/api/solve-control`, `/api/games-per-team`, `/api/setup-check` |

Without the server (opening `index.html` directly), Generate asks first and can make a draft with the JS fallback, which follows a different and smaller rulebook; its schedule is labelled "not for the event" (#48). The hosted copy is a private Docker Hugging Face Space (`Dockerfile`, gunicorn): only the owner, signed in, can open it, and GitHub Pages is off (#32). The server gives out the page and its `/api` calls only (no static folder); `.dockerignore` lists the only files the hosted copy gets, and `python app.py` accepts this computer only unless `HOST` is set.

## Hard rules

- **Merge only after the owner's OK, every time.** Work on a branch and open a pull request. Claude merges only after the owner says OK for that pull request, with a merge commit (`gh pr merge N --merge`). `main` is protected for everyone, the owner included: a pull request, the three CI checks and an up-to-date branch are required. Going live is a separate GitHub release ([docs/releasing.md](docs/releasing.md)).
- **One story = one GitHub issue = one branch = one pull request.** The ordered list is the pinned Roadmap issue (#83). Discuss the approach before coding anything that is not already spelled out in the issue. Every branch starts from `main`: never build on another unmerged branch (ask the owner first if a story truly needs one).
- **A task closes when it is proven, not when it is merged.** Pull requests and commits say `Refs #N`, never `Closes` or `Fixes`. A task the owner can see or use (the page, Excel, schedules) stays open "In Review" until the owner tries it on the live app after a release. A behind-the-scenes task (tests, CI, documents) is closed by Claude after the merge, with a one-line proof.
- **No test site, by decision.** Right after each release the owner generates one schedule on the live app; nothing is released in the days just before a tournament; a bad release is undone by re-deploying the previous version ([docs/releasing.md](docs/releasing.md)). What to do when something goes wrong: [docs/emergency.md](docs/emergency.md).
- **Engine quality comes first.** A wrong schedule is the worst possible bug. Any change that can change a schedule must show, in its pull request, that no hard rule breaks and that quality did not get worse. The referee, the quality scores and the solver-input fingerprint will automate this; until they exist, compare before and after on the sample setup and say how.
- **Rules change per event.** Add a rule this way: plain words → a setting with a default that leaves past events unchanged → a check and a planted-bug test → a test setup → the solver → the Setup screen. Never hard-code a number in a new place: fixed rule numbers live once in `rule_numbers.json` (#46). The solver, the referee and the Excel checker read it through `rule_numbers.py`; the page keeps a copy (`RULE_NUMBERS`) that a page test compares. The same rule written in several places had drifted (the page's Audit counted venue-change rest as 180 minutes, the solver 270).
- **Plain words with the owner.** The owner is not a developer. Every update, question and recommendation must be clear to anyone: say what each choice means in everyday terms, give one recommendation and why, explain a technical term where it is used, one topic at a time, and end long messages with "Bottom line / What I need from you".
- **Simple screens.** Show the owner a sketch before coding a screen change. For each screen story, answer "what could the user get wrong here?" and turn each answer into a test. Nothing that is sent to the solver may be hidden from the user.
- **The repository is public.** No real team, club, player or passenger data in issues, commits or test files; anonymise real setups first. Give security issues neutral titles and keep the details out of the repo.
- **Keep `index.html` one file**, with no framework and no build step, unless the owner approves story 6.5. All page JavaScript stays inside the one IIFE `(function () { ... }())`.
- **Keep the dark navy + orange (`#FF6B00`) look.** Keep the logo embedded as base64.
- **Keep the Excel day-sheet layout**: columns A to J and rows 1 to 3 are read by another tool.
- **Keep the default sample data** (7 divisions, 88 teams; venues Blanes 5 courts, Santa Susanna 2, Palafolls 2, Pineda 1; lunch 13:30 to 14:30) unless the owner says otherwise. Tests depend on it.

## Running and checking

```bash
pip install -r requirements-dev.txt      # once
cd tests && npm ci && cd ..              # once

python app.py                            # server + page at http://localhost:5000
python tools/check_all.py                # every check CI runs, in one command
```

Separately:
- `pytest` runs the fast Python tests; `pytest -m "slow or not slow"` runs all of them, solver included.
- `pytest -m "slow or not slow" --cov` adds coverage of `app`, `scheduler`, `combined_engine`, `validator` and `solve_control`. CI fails below 57%.
- In `tests/`: `npm test` runs the page unit and smoke tests (offline jsdom), and `npm run lint` lints the page's script.
- `ruff check app.py scheduler.py combined_engine.py validator.py rule_numbers.py solve_control.py tests/python` lints Python (rules in `ruff.toml`).
- `python tools/compare_engines.py --out <folder outside the repo>` runs today's engine and the new one on every test setup (2 and 8 cores, several seeds) and scores both with the referee and the quality scores (#60).

Run every check before asking for a merge. CI runs the same checks on every pull request.

## The page (`index.html`)

- **Setup** (#140, V2.1): six numbered areas in the order an event is prepared (1 Event, 2 Teams, 3 Venues, 4 Days, 5 Games, 6 Rules), then the Capacity Check. Each area is one line when closed, and that line says what Generate will use; every value Generate sends changes its area's line (a page test checks all of them). All areas start closed. The old field ids are kept; the main venue is a tick on its venue that writes the hidden `mainVenue` select. A page test checks that Generate sends exactly what it sent before the new layout (`tests/fixtures/setup-layout-before.json`, `tests/setup-layout-tests.js`).
- **Tabs:** Setup, Groups, Schedule, Standings, Bracket. Until every group game has a score, the Bracket tab shows a notice; playoff slots fill in from the standings (`isRoundRobinComplete()`, `renderBrack()`).
- **State** lives in variables inside the IIFE (about 45 of them; the main ones are `divisions`, `sites`, `sched`, the rule arrays, `teamZones`, `teamPax` and `shuttleConfig`). Many Setup values are read straight from the form fields when needed. Nothing is saved between reloads except the last solve's duration (in `localStorage`); story 3.12 adds save and restore.
- **Generate:** the click handler calls `_runCPSatGenerate()` when the server answered `/api/health`. If that check failed, it asks the server again; only when there is still no server does it offer the fallback (`_askForDraft()` → `_runGreedyGenerate()`). A solver result comes in through `_importSolverResult()`. A solver answer with no schedule, a lost connection or a timeout never falls back: one plain message, OK only, and the schedule on screen stays (`_showNoSchedule`, #48). `schedEngine` records which scheduler made the schedule; the Schedule tab, Excel (Group Stage sheet and file properties), CSV, print views and Save JSON all show it.
- **A long solve: the organiser decides when it stops** (#47). The server sets the time (50 minutes per solver step, `rule_numbers.json`); the page sends none. Each Generate has a run id (`/api/generate?run=`). `solve_control.SolveControl` hears of every better schedule (a CP-SAT solution callback in `_run_solver`) and raises a question after 15 quiet minutes; the page reads it from `/api/progress?run=`, asks ("Use it" / "Keep improving", Enter keeps improving) and answers through `/api/solve-control`, which also serves the progress bar's "Use the best so far" and Cancel. A better schedule withdraws an open question. If nobody answers, nothing changes. The page has no request time limit; when the server stops answering polls for 3 minutes it says the connection is lost.
- **Progress you can see** (#54): while Generate runs, a slim bar under the tabs (`#solveBar`; every tab but Setup, where the Generate button shows the same) gives the time, the step and the "Use the best so far" and Cancel buttons, which click the Generate button's own. The browser tab's title shows the time, or "Your answer is needed" while a question waits; how Generate ended ("Schedule ready" / "No schedule") stays in the title until the organiser comes back. Pop-up notifications only after "Notify me" (the page never asks by itself) and only when the page is not being looked at. Closing or reloading the page during Generate asks first. Code: `solveUiShow`, `solveUiStop`, `solveUiOutcome`, `_notify`.
- **Safe Generate** (#52): before anything else runs, Generate asks when the schedule has scores or games moved by hand (`countScheduleWork()`: a score in either box; `manualOverride` or `isManual`). "Keep the current schedule" is the default button (`appConfirm`'s `focusCancel`). The default venue rule (U18 BOYS at the main venue) is added once per division (`_venueDefaultsDone`), so a deleted rule stays deleted; a new team list (Parse) or a full reset starts again.
- **The fallback is frozen** (#48): it learns no new rules. A page test lists every page name and Setup field it reads (`FROZEN_BACKUP_NAMES`); changing that list needs the owner's OK.
- **Groups:** `ensureManualGroups()` splits each division into groups of at most `MAX_GROUP_SIZE = 5`, and the user can move teams on the Groups tab. Pairings come from `d.manualGroups`. Generate stops (one message, OK only, nothing changed) for a division with fewer than 4 or more than 16 teams, or a split not in `SUPPORTED_GROUP_SPLITS`, the page's copy of the list in `tests/fixtures/brackets.json` (#106).
- **Scores and standings:** score inputs write into `sched`; `computeGroupStandings()` is what the page uses (`computeStandings()` is older). `seedBracketFromStandings()` replaces placeholders such as "1st Group A" in playoff and training games.
- **The RULE CHECK box** (#49), at the top of the Schedule tab: what the server's rule check (`check`), the rules that match nothing (`unmatchedRules`) and a failed step after the solve (`warnings`) said, kept in `ruleCheck` and saved with the schedule in Save JSON. Its first line says when the check no longer covers the schedule on screen (`ruleCheckState()`): games edited by hand (`sched.editedByHand`, or `manualOverride` / `isManual`), a Setup change (a fingerprint of what Generate sends, `_setupKey`), a backup-scheduler schedule, an older file, or a check that could not run. Each game left out says in the red banner whether a free slot would have taken it (`freeSlotCheck`). Excel export asks first when rules are broken; Enter cancels.
- **What Generate will use** (#34), a panel just above the Generate button on the Groups tab: the setup in a few lines, and the entries that match nothing today (a zone, people count or rule for a team, division, venue or day the setup does not have), grouped with [show]. The list is the server's (`/api/setup-check` → `scheduler._unmatched_items`, the same notes as `unmatchedRules`); without a server the panel says it was not checked. It refreshes with `renderGroups()` (`refreshSetupUsePanel`). Generate uses only what today's setup has: the solver ignores those entries, and since #34 it reads zones and people counts only for teams in the setup (`team_div`); a test plants one leftover of every kind and checks the fingerprint does not change. A rule's own box shows a gone division, venue or team as itself, marked, never as another name. Errors and warnings stay until closed; success and info messages fade after 6 seconds.
- **Capacity Check** (#130), last on Setup, folded to one line ("Show the count" opens it): do the teams fit in the venues, days and hours? Counted the way the scheduler counts: court slots from each day's slots (`buildTimeSlots`) times courts, less venue restrictions (exact venue name); group games on Days 1 to N−1; playoff games from `getBracketGames`; training games by the server's rule (`capTrainingDetail`, compared with `tests/fixtures/brackets.json` for every split). "Doesn't fit" is certain (not enough court slots, a team that can't play its group games at the games-per-day limit, or a division Generate would stop for, in `divisionSupportProblem`'s words); "Fits" means fits on paper. Its "what if" team numbers (`capWhatIf`) are not saved or sent, and a new team list clears them. No split halls until the scheduler uses them (#61, #63, #66).
- **Edit Mode's opponent picker** (`runOpponentPicker`, for a "TBD" training opponent and Add Training Game) greys out a team that breaks a rule that day, and a team that already plays "At most" games (#113). That count is the rule checker's (`referee.games_per_team` through `/api/games-per-team`), asked each time the picker opens; until it answers no team can be picked, and with no server the picker says the count was not checked. The first team of Add Training Game follows the same rule, with the same count (#128).
- **Other features:** Edit Mode (`commitMoveGame`), grid view, the Schedule Audit (`runScheduleAudit`), exports (`exportScheduleToXLSX`, CSV, print grid, JSON via `buildSnapshot` and `loadSnapshot`), Validate Edited Excel (`rebuildSchedFromExcel`), and the shuttle planner (`_shuttleBuildReport`).
- **Test hooks:** `window._testExports` and `window._setSched` / `_setSites` etc. exist for the jsdom tests. Add to them rather than reaching into the IIFE another way.

### Schedule data (`sched`)

```
sched = {
  gameDays: [ { label, dayIndex?, divs: [ { name, color,
                 groups: { "<group label>": { group, games: [game] } },  // group games
                 games: [game] } ] } ],                                     // playoff games
  bracketDays: [ ... ],   // a summary view of playoff games; the same games also sit in gameDays
  totalCourts, courts: [ { court, loc } ],
  daySlots: [ ["09:00", ...] ],   // each day's slot times; use these, not the Setup fields
  trainingGames: [ { day, time, court, loc, divName, t1, t2 } ],
  venueRestMandatory
}
game = { time, court, loc, t1, t2, lbl?, score1, score2, locked }
```

Code that walks games must handle both `d.groups[gk].games` and `d.games`, and must not count playoff games twice (they appear in both `gameDays` and `bracketDays`).

### Rules the engine applies (main ones)

- At most `maxGPD` games per team per day; a team never plays twice in one slot.
- Rest between a team's games: 180 minutes start to start at the same venue (one free slot), 270 across venues (switchable; owner confirmed 270 on 7 December 2026). Switched off, venue-change rest still keeps 180 minutes start to start between games at two venues (#141; before, off allowed no gap in the group games and kept 270 in the playoffs). The Audit and the Edit Mode warnings count it the same way; when venue-change rest is set to High Priority, the Audit lists short venue changes as a note.
- Lunch window: no games (setting `lunchBreak`, on by default; #141). Venue hours and blocks; late team arrivals; division and team venue rules (Mandatory or High-Priority).
- Group games come before playoffs. Finals, 3rd place and semi-finals follow the venue rules for those rounds.
- Show courts (Setup → Show courts, #107): the Finals of the ticked divisions (U18 BOYS and U18 GIRLS by default) prefer the main venue's last 2 courts. It is a preference: the Final time comes first, a Final is never left out for it, and the page warns when a ticked Final misses a show court. The fallback scheduler ignores it.
- Brackets (`_build_po_structure`, and the page's `getBracketGames` for the fallback; `tests/fixtures/brackets.json` keeps the two equal): two groups play cross-over semi-finals; a bracket's semi-finals are on the same day; a placement game against a place a group does not have is left out.
- Every team plays 4 to 5 games over the tournament, training games included (owner rule of 4 December 2026). Since story 3.8c (#108) the two numbers are Setup's "At least" (`minGamesPerTeam`, 0 = no minimum) and "At most" (`maxGamesPerTeam`); Generate stops if they can't be used. The engine adds a training game for each place the bracket leaves short (`_bracket_shortfall`), after that group's last game. No training game takes a team above "At most" (`_tournament_games`): a team already there keeps its blank day, marked `reason: 'maxGamesPerTeam'`. The Schedule tab's RULE CHECK box names any group place outside the range, from the server's rule check (`check` in the `/api/generate` answer). Layouts with no working bracket yet (3 groups, 5 groups, a group of 2) are not covered; Generate will stop for them (#51 part 2).
- Every team plays at least one group game at the main venue: the setting `mainVenueGroupGame` (#141). `mandatory`, the default and today's behaviour, is a hard rule (`scheduler.py` "Every team ≥ 1 RR at main venue"), so a Mandatory division rule that keeps a division away from the main venue gives no schedule. `high-priority` is a strong preference that may give way (the rule check lists a miss as a note); `off` drops the rule. With High Priority or Off, a Mandatory team or zone block on the main venue can leave a Final or 3rd place that must be at the main venue with no place; the setup check names that clash.
- No main venue (`noMainVenue`, off by default, #141): all venues are equal, and the main-venue rules (the group game there, the Final, 3rd place and semi-final venue rules, show courts, the second venue) are not used; the setup check lists them. The main venue is matched by its whole name (capitals and spaces at the ends ignored); empty means Blanes.
- The page has no controls yet for `noMainVenue`, `mainVenueGroupGame` and `lunchBreak` (#58): it sends none of them, so the engine uses the defaults.
- After solving, training games can fill a team's blank day, and blank days are rotated between teams.

### The new engine (`combined_engine.py`, V2)

The owner decided "go" on 30 December 2026 (#44): V2 is built on one combined model. It reads the setup with `scheduler._build_context` and ends with `scheduler._assemble_sched` and `_finish`, so its answer has the same shape; it reuses today's helpers and weights (a test checks each weight still equals scheduler.py's). It answers sooner, in three stages (`STAGES`), each starting from the one before: a quick first plan (every game placed), then a plan with no day without a game, then the full model, which improves every preference until the organiser says "use it" or the time ends. Only the first two stages stop by themselves; the last never does (#47). The organiser's step ("Use the best so far", the question after 15 quiet minutes) is shown once, from the full model's first plan (`_Watch`), or with the plan in hand when the full model has none after `OFFER_AFTER_SECONDS`; a schedule that is not the full model's carries a warning saying which plan it is (`plan_note`), and a stage without a plan never throws the plan in hand away. When not every group game fits, it places what fits: group games may use the last day too, a division's playoffs are held back unless all its group games are placed, every team with a game keeps one at the main venue, and the steps after the solve run only for complete divisions (`_post_solve_context`). When a game is left out, a last check (`_fill`) places anything that still fits and proves the rest does not, so every reason given is true. Each hard rule of the model has a test that fails without it (`test_combined_engine.py`, "Each hard rule binds"; bug drill CE1 to CE24). The switch (`SCHEDULER_ENGINE=combined`, read by `app.py` at each Generate) stays off until #147; `/api/health` says which engine runs. A rule added to `scheduler.py` must also be added to `combined_engine.py` until today's engine is retired. It sets the solver option `keep_all_feasible_solutions_in_presolve`: without it OR-Tools 9.15 crashed now and then inside its own presolve on this model (the server process ends; [docs/trials/combined-engine-2026-12-30.md](docs/trials/combined-engine-2026-12-30.md)), so check again after every OR-Tools upgrade. Not in it yet: the settings of #141 (V2.2a), to be added in #147.

## Where things are going

The audit of December 2026 and the ordered plan are in the pinned Roadmap issue (#83). Product decisions are recorded in [docs/decisions.md](docs/decisions.md).
