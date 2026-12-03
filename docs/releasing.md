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
6. Open the Space and check that the footer shows the new version.

Tag names may use letters, digits, dots, dashes and underscores only.

## To re-deploy an existing version

Actions tab → **Release to Hugging Face Space** → **Run workflow**. Enter the tag. It is a dry run unless you untick **dry_run**.

## Where the version shows

- The page footer ("Version …"). A copy that was not released shows "Version dev".
- Saved JSON files (`appVersion`).
- Excel files (File → Info → Properties: "Made with EYBC Scheduler …").
