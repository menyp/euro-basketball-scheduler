# When something goes wrong

One page, in plain words. Keep it open during a tournament.

## Before every tournament

1. **Don't release in the days before the tournament.** Release at least a week before, then generate one schedule on the live app ([releasing.md](releasing.md)).
2. **Write down two version names:** the live one (page footer, for example "Version v2026.12.1") and the one before it (GitHub → **Releases**). You need the second one if you have to undo a release.
3. **When the schedule is final, press Save JSON and Export Excel.** Keep both files outside the browser, for example in Drive. The page keeps nothing: closing or reloading the tab loses everything that was not saved. (The one exception is a Generate that has not been shown yet: see E.)
4. **During the tournament, press Save JSON after every change** (scores, edits). Keep the older files too; don't overwrite them.

## A. A schedule looks wrong

1. **Don't press Generate again.** A new solve can give a completely different schedule, and every team would need to be told again.
2. **Load JSON** with the last good file, then press **Audit Schedule** to see which rule is broken and where.
3. Fix the game with **Edit Mode**, press **Audit Schedule** again, then **Save JSON** and **Export Excel**.
4. Open a **Bug** task on GitHub; its template asks the right questions. The repository is public: no real team names.

## B. The page says "Server unreachable" or "Falling back to greedy algorithm"

The page could not reach the real scheduler, so it made a schedule with a simpler method inside the browser. **Never use that schedule for a real event**: it can break rules the real scheduler keeps.

1. Wait a minute and try again. The live app goes to sleep when nobody has used it for a while, and waking it up can take a few minutes.
2. Open the app's page on Hugging Face, signed in: <https://huggingface.co/spaces/menyp/eybc-scheduler>. It is private, so it says "not found" when you are not signed in. If it shows an error or says it is sleeping or paused, use its restart button.

## C. A new release broke something

Put the previous version back. It takes a few minutes and touches nothing else:

1. GitHub → **Actions** → **Release to Hugging Face Space** → **Run workflow**.
2. In **ref**, type the name of the last good version, for example `v2026.12.1`.
3. Untick **dry_run**, then press **Run workflow**.
4. When it finishes, check that the page footer shows that version, and generate one schedule.

Then open a **Bug** task for what broke. The fix goes through a normal pull request, and the next release waits for a calm day.

Until the first release is published, there is no earlier version to go back to. After that, every release can be undone this way.

## D. Everything is down and games are being played now

The last saved Excel and JSON files **are** the schedule. Keep scores on paper or in the Excel file and type them in later. Fixing the app can wait until the day's games are over.

## E. A Generate seems lost

The page is back at the start, or it says it can't reach the scheduler. The scheduler keeps every schedule it makes for a day after it ends, even when the page was closed, reloaded or lost its connection.

1. **Reload the page, in the same browser.** If your Generate is still running or has finished, the page says so: press **Follow it** or **Show the schedule**. Both bring back the setup that Generate was started with.
2. **"Can't reach the scheduler":** check the internet connection, then press **Try again**. OK is safe too: reloading the page offers the Generate again.
3. **"The Generate was lost":** the scheduler restarted (after a new release, for example), and a restart loses the Generate that was running. Press Generate again.
4. **"A Generate started at 09:26 is still running":** the scheduler makes one schedule at a time. **Keep it running** and wait for it, or **Stop it and start mine**.

Use a normal browser window for Generate, not a private one: a private window cannot keep anything over a reload, so step 1 then offers nothing, and the running Generate can only be stopped (step 4).

## Who does what

- **The owner** decides, and presses Release or Run workflow.
- **Claude** prepares the fix as a pull request and merges it only after the owner's OK. Even in an emergency there are no shortcuts: `main` stays protected, because a rushed fix to a schedule is how a second problem starts.
- **For a developer only:** the app also runs on a laptop. `pip install -r requirements.txt`, then `python app.py`, then open <http://localhost:5000>. Set this up and try it before the tournament, not during it.
