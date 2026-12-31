# Releasing a new version

Merging a pull request into `main` does **not** change the live app. The hosted copy (the Hugging Face Space) only changes when you publish a release.

## To go live

1. Check that every change you want is merged into `main`, and that the CI run on `main` passed (green tick on the latest commit).
2. On GitHub, open **Releases → Draft a new release**.
3. **Choose a tag:** type a new one such as `v2026.12.1` (year, month, a number), target `main`.
4. Write one or two lines on what changed, then press **Publish release**.
5. The workflow "Release to Hugging Face Space" starts. It:
   - stops if CI did not pass on that exact commit;
   - writes the tag into the page, so the footer says for example "Version v2026.12.1";
   - pushes to the Space, which rebuilds in a few minutes.
6. Open the Space (signed in to Hugging Face; it is private) and check that the footer shows the new version.
7. **Generate one schedule on the live app** with a real setup. If anything looks wrong, put the previous version back (below).

**When not to release:** in the days just before a tournament. There is no test site (a decision of 2026-12-03, see [decisions.md](decisions.md)), so a release is checked on the live app, and that needs calm time.

Tag names may use letters, digits, dots, dashes and underscores only.

## To undo a release, or re-deploy an existing version

The full emergency steps, including what to do during a tournament, are in [emergency.md](emergency.md).

Actions tab → **Release to Hugging Face Space** → **Run workflow**. Enter the tag of the version you want live (to undo, the one before the bad release). It is a dry run unless you untick **dry_run**.

When the Space has rebuilt, reload the app's page and check that the footer shows that version. A page still open from the other version can fail to Generate until it is reloaded.

## Where the version shows

- The page footer ("Version …"). A copy that was not released shows "Version dev".
- Saved JSON files (`appVersion`).
- Excel files (File → Info → Properties: "Made with EYBC Scheduler …").
