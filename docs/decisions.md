# Decisions

Product and engineering decisions, newest first within each part. Add a line when the owner decides something; don't rewrite old lines. Mark a decision "replaced by" a newer one instead of deleting it.

## Product rules

| Date | Decision | Notes |
| --- | --- | --- |
| 2026-11-30 | **Split halls.** Some halls divide into two half courts. U12 and U14 (boys and girls) may play on a half court. Every U16 and U18 game (boys and girls) needs the whole hall. | Used by the Capacity Check today. The generator learns it in stories 4.4 and 4.6. |
| 2026-06 | **Main-venue share has a floor per division** set by the setup (for example about 38% for U14 BOYS in June 2026). Rebalancing it further was tried and is not pursued. | |
| 2026-06 | **Every team should play at least one group game at the main venue.** Best effort, not guaranteed. | Whether this applies to every event, or only to June-type events, is open (event profile, story 4.1). |
| Open | **Shuttle zones at away venues** should be balanced (a soft rule). | The design questions are still open. |

## Engineering

| Date | Decision | Notes |
| --- | --- | --- |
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

- Access to the hosted copy (#32).
- The March 2027 format (#57).
- Go or no-go on the combined engine model, by 31 January 2027 (#44).
