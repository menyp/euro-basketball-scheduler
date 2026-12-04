Refs #

<!--
Title: the story's roadmap number and name, ending with the task number, for example "2.5 Quality scores with a baseline (#39)".
Use "Refs #N", never "Closes" or "Fixes": a task closes when it is proven, not when it is merged.
Write for the owner: plain words, no unexplained technical terms.
-->

## What changes
<!-- In plain words: what the organiser will notice, or "nothing you will see" for behind-the-scenes work. -->

## What does NOT change
<!-- Anything a reader might worry about: real schedules, saved files, the screens. -->

## Engine checks
<!-- Required for any change that can change a schedule. Say how each was checked. -->
- [ ] The referee finds no rule breaks on any test setup
- [ ] Quality scores are no worse than the baseline (or the improvement is explained)
- [ ] The solver-input fingerprint is unchanged, or the change is explained here
- [ ] Code review before asking for the merge

## Screen changes only
<!-- Delete this section if no screen changes. -->
- [ ] The owner approved a sketch before coding
- [ ] "What could the user get wrong here?" Each answer is a test:

## Checks
- [ ] Tests added (a bug fix starts with a test that fails on the bug)
- [ ] `python tools/check_all.py` passes locally
- [ ] CI green, nothing skipped
- [ ] The owner approves the merge; going live is a separate release

## For the owner
<!-- Any choice the owner may want to change, with my recommendation. Delete if none. -->
