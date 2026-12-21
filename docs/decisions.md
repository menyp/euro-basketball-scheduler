# Decisions

Product and engineering decisions, newest first within each part. Add a line when the owner decides something; don't rewrite old lines. Mark a decision "replaced by" a newer one instead of deleting it.

## Product rules

| Date | Decision | Notes |
| --- | --- | --- |
| 2026-12-07 | **The scheduler never stops early by itself; the organiser decides.** When a solver step (group games, or playoffs) has found no better schedule for 15 minutes, Generate asks: use it, or keep improving for 15 more minutes (and then asks again, saying whether it found a better one). With no schedule yet it asks: stop, or keep trying. If nobody answers, each step still ends after 50 minutes, as before. | #47 (3.4). The owner chose this over an automatic early stop, which could miss a better schedule. Measured on the sample setup: the last improvement came after 16 minutes (12 cores) and 22 minutes (2 cores); the longest quiet stretch before an improvement was 11 minutes. Both numbers are in `rule_numbers.json`. |
| 2026-12-07 | **Generate asks before it throws away work.** When the schedule has scores or games moved by hand, Generate asks "Replace the current schedule?" and "Keep the current schedule" is the default. With nothing to lose, it asks nothing. A default rule the organiser deleted stays deleted; a new team list gets the defaults again. | #52 (3.9), sketch approved 7 December. |
| 2026-12-07 | **The backup scheduler is never used by surprise.** When the full scheduler makes no schedule (the settings don't fit, it takes too long, or the connection drops), Generate stops with one plain message and the schedule on screen stays. With no server at all, Generate asks first ("Make a draft anyway?"). Every schedule and hand-out says which scheduler made it. The backup is frozen: it learns no new rules. | #48 (3.5), sketch approved 7 December. The owner chose to keep the backup for the no-server case, asked and labelled, rather than remove it. |
| 2026-12-07 | **Excel export asks first when the rule check found broken rules.** | #49 (3.6), page part: `askBeforeExcel`. CSV, print and Save JSON do not ask. |
| 2026-12-07 | **Rest is counted start to start, the same everywhere:** 180 minutes at the same venue (one free slot), 270 after a venue change, and a bracket's later games 180 minutes after its semi-finals (270 at another venue). The page's Audit and the Edit Mode warnings now use the solver's numbers; with venue-change rest set to High Priority, the Audit lists short venue changes as a note. Every fixed rule number is written once, in `rule_numbers.json`. | #46 (3.3) |
| 2026-12-06 | **When more ticked Finals want the Final time than there are show courts, the time wins.** All Finals stay as close to the Final time as they can; the oldest divisions get the show courts first, the others play on other courts at the same time. Each Final that misses a show court is highlighted so the admin cannot miss it: a warning right after Generate that stays until closed, and a yellow note on the Schedule tab. | #107. In the solver, the show-court preference is smaller than one slot of Final-time preference (`SHOW_COURT_WEIGHT`). |
| 2026-12-04 | **Every team plays 4 to 5 games in a tournament,** training games included. A training game fills the gap to 4, only where needed. | #51. The engine adds the missing training games and the referee checks every team (part 1). The two numbers become Setup settings in part 2 (`minGamesPerTeam`, `maxGamesPerTeam`): "At least" and "At most", story 3.8c (#108). No training game takes a team above "At most"; a team already there keeps a day without a game, and the page says why. |
| 2026-12-04 | **The stop only explains; it changes nothing.** Generate stops for a division with 3 teams or fewer, more than 16, or a group split the scheduler has no playoff plan for, and says why in plain words. The organiser sorts it out: change the teams or the groups, or have that format added. New splits and formats are added story by story, as real events need them. | #106 (3.8a). Refines the line below: no automatic fix and no fix buttons. The supported splits are one list: `tests/fixtures/brackets.json`, and the page's `SUPPORTED_GROUP_SPLITS`, which a test keeps the same. |
| 2026-12-04 | **When the logic does not clearly cover a case, Generate stops with a clear message** instead of guessing. The message must show a way forward, because some cases are real and cannot be changed (for example a division that really has 9 teams). | #51 part 2, for 9 teams, 11 teams and more than 16. Refined by the line above (#106): the way forward is for the organiser to decide; the page does not offer one. |
| 2026-12-04 | **Divisions aim for 8 or 10 teams; 16 is the maximum.** | From the co-organiser, #51. |
| 2026-12-04 | **Two-group divisions use cross-over semi-finals** (1st A v 2nd B, 1st B v 2nd A), so the group winners meet only in the Final. **A bracket's semi-finals are on the same day.** | #51 part 1. Before, only U18 GIRLS had cross-over semi-finals. |
| 2026-12-04 | **U18 Finals on the last two main-venue courts is a preference,** not a must. If those courts cannot be used, another main-venue court is used and a notice says so. It becomes a Setup setting. | #51 part 2. Until then it stays a hard rule in the solver. Done in #107: Setup → Show courts (on/off and which divisions, U18 BOYS and U18 GIRLS ticked by default). |
| 2026-11-30 | **Split halls.** Some halls divide into two half courts. U12 and U14 (boys and girls) may play on a half court. Every U16 and U18 game (boys and girls) needs the whole hall. | Used by the Capacity Check today. The generator learns it in stories 4.4 and 4.6. |
| 2026-06 | **Main-venue share has a floor per division** set by the setup (for example about 38% for U14 BOYS in June 2026). Rebalancing it further was tried and is not pursued. | |
| 2026-06 | **Every team should play at least one group game at the main venue.** Best effort, not guaranteed. | Whether this applies to every event, or only to June-type events, is open (event profile, story 4.1). |
| Open | **Shuttle zones at away venues** should be balanced (a soft rule). | The design questions are still open. |

## Engineering

| Date | Decision | Notes |
| --- | --- | --- |
| 2026-12-21 | **The hosted copy is private:** only the owner, signed in to Hugging Face, can open it. **The GitHub Pages copy is switched off.** The server gives out the page and its calls only, and a copy started on a laptop accepts that computer only. | #32. If others need the app later, a password is the next step. |
| 2026-12-03 | **Work the way the registration platform works,** adapted to an internal tool. | The differences are adopted one at a time with the owner. |
| 2026-12-03 | **Protection on `main` applies to everyone, the owner included:** a pull request, the three CI checks and an up-to-date branch are required; no force-push, no deletion. | In an emergency the owner unticks the rule in GitHub Settings, Branches. |
| 2026-12-03 | **Claude merges, after the owner's OK for each pull request,** with a merge commit. | Replaces "the owner merges" (2026-12-02). |
| 2026-12-03 | **No test site.** The scheduler is internal and the owner is its only user, so undoing a bad release is an acceptable risk. Instead, right after each release the owner generates one schedule on the live app, and nothing is released in the days just before a tournament. | Revisit if outside people (clubs, organisers) use it directly, or if it connects to the registration platform. A rehearsal copy that follows `main` was considered and declined. |
| 2026-12-03 | **A task closes when it is proven, not when it is merged.** `Refs #N`, never `Closes`. A task the owner can see stays open "In Review" until tried on the live app after a release; a behind-the-scenes task closes with a one-line proof. | |
| 2026-12-03 | **No chained pull requests.** Every branch starts from `main`. | The chain #92 to #99 from 2026-12-02 is merged in order, not rebuilt. |
| 2026-12-03 | **Plain words.** Every update, question and recommendation must be clear to anyone, with one recommendation and the reason. | |
| 2026-12-03 | **No licence.** The code stays public to read, but nobody may copy or reuse it without the owner's permission. | The README said "MIT" by mistake; corrected. |
| 2026-12-02 | **The repository is public.** No real team, club, player or passenger data in issues, commits or test files. Security issues get neutral titles. | Real setups are anonymised before they become test setups (story 2.2). |
| 2026-12-02 | **Working rules:** engine quality first; rules change per event and are added through one recipe; simple screens, sketched before coding. | Details in [CLAUDE.md](../CLAUDE.md). |
| 2026-12-02 | **Merging is not releasing.** The hosted copy changes only when a GitHub release is published. | [releasing.md](releasing.md), story 1.5. |
| 2026-12-02 | **Work goes story by story,** one branch and one pull request each, in the order of the pinned Roadmap issue (#83). The owner merges. | Who merges: replaced on 2026-12-03 (Claude merges after the owner's OK). |
| 2026-12-02 | **Keep Google OR-Tools CP-SAT** as the engine. | The December 2026 review found its results within about 1% of optimal against an independent solver. A combined model (one solve instead of two phases) is on trial; go or no-go by 31 January 2027 (story 3.1). |
| 2026-12-02 | **`index.html` stays one hand-written file** for now. | Writing it in pieces and generating the one file needs the owner's OK (story 6.5). |

## Waiting for the owner

- The March 2027 format (#57).
- Go or no-go on the combined engine model, by 31 January 2027 (#44).
