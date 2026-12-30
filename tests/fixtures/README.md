# Test setups

Solver configs (the shape the page sends to `/api/generate`) used by the tests. **No real names:** every team is called `<DIVISION> T<NN>` with its country tag kept, or `Unknown NN` for a name left over from an older setup. `tests/python/test_fixtures.py` fails if a real-looking name gets in.

| File | What it is | How it was made |
| --- | --- | --- |
| `june-2026.config.json` | The June 2026 event: 7 divisions, 88 teams; Blanes, Palafolls, Pineda, Tordera; its real venue and team rules | The real setup through `tools/anonymise_setup.py` |
| `sample-default.config.json` | The page's built-in sample: 7 divisions, 88 teams; Blanes 5, Santa Susanna 2, Palafolls 2, Pineda 1 | `tests/tools/make-fixtures.js`, then `tools/anonymise_setup.py` |
| `march-2027-planned.config.json` | March 2027 as planned before the format decision (#57): 36 teams; Sant Pol all day, Calella afternoons only. Each split hall counts as one court until story 4.4. **Does not fit as planned.** | `tests/tools/make-fixtures.js` |
| `awkward-a.config.json` | Divisions of 7, 9 and 11 teams (11 gives a group of 2) | `tests/tools/make-fixtures.js` |
| `awkward-b.config.json` | Divisions of 15 and 17 teams | `tests/tools/make-fixtures.js` |
| `awkward-c.config.json` | Divisions of 18, 19 and 20 teams (5 groups each) | `tests/tools/make-fixtures.js` |
| `no-main-venue.config.json` | No main venue, all venues equal (`noMainVenue`, #141): 21 teams in 3 divisions, three halls of 2 courts. It still names a main venue and asks for the Finals and show courts there, as the page sends them; all of it must be ignored | By hand for #141 (made-up names) |
| `venue-rest-off.config.json` | Venue-change rest switched off (#141): a venue change still needs one empty slot. 21 teams in 3 divisions, three venues of 2 courts | By hand for #141 (made-up names) |

The awkward setups use the page's own grouping, so they show what the page really sends for those sizes. The two #141 setups use groups the page would make too (4+4, 4+3, 3+3); their venue names are made up.

## Brackets

`brackets.json` is the engine's playoff bracket for every supported group layout, with the training games it adds so every team plays 4 to 5 games. It is written by `python tools/bracket_contract.py --update`, never by hand. `tests/unit-tests.js` checks that the page's own bracket builder (used without the server) makes the same games, and `tools/nightly.py` excuses "4 to 5 games" only for layouts not in this file.

## Saved solver results

`results/<setup>.result.json` is what `/api/generate` returned for that setup, solved repeatably by `python tools/save_solver_result.py <setup>`. Two setups are saved: `awkward-a` and `sample-default` (since #106, with a bigger work budget, because a budget of 5 finds no schedule for it). The page tests (`tests/flow-tests.js`) hand `sample-default` to the page through a fake server, so they test real solver output without solving. They use `awkward-a` only to check that Generate stops for it: the page has no playoff plan for its 9- and 11-team splits (#106). `tests/python/test_saved_results.py` checks that it still belongs to its setup and holds only known engine problems.

`results/<setup>.phases.json` is what the solver's two phases returned in that same solve. `tests/python/test_server_saved.py` replays it with CP-SAT switched off, so everything around the solver (assembling the schedule, blank-day rotation, training games, the API routes) runs for real in under a second.

`results/<setup>.validate-request.json` is what the page sends to `/api/validate` when the unchanged Excel export is validated. `tests/flow-tests.js` checks the page still sends exactly this for `sample-default`. The server tests post the `awkward-a` one to the real `/api/validate`; the page made it before #106 and no longer remakes it. If the page changes it on purpose, run `node flow-tests.js --update` in `tests/` and explain why in the pull request. #58 re-made the `sample-default` one this way: the page's request now also carries the four event settings at their defaults (`busSeats`, `noMainVenue`, `mainVenueGroupGame`, `lunchBreak`). The setups themselves (`*.config.json`) were made before #58 and have none of them, which means the same; `tests/flow-tests.js` compares the four on their own.

## What Generate sent before the new Setup layout

`setup-layout-before.json` is what the page sent to Generate (the request and its setup fingerprint) for the built-in sample, for each setup above loaded through Load JSON, and for the sample with every switch changed, read from the page on `main` before the Setup tab became six areas (#140). Team names are replaced in the stored request; its hash is of the real one. `tests/setup-layout-tests.js` checks the page still sends exactly this, with the areas closed, open, and opened then closed. It was written by `node tests/tools/setup-cases.js --write "main <commit>"` on `main`; do not rewrite it to make a failing check pass. It was updated once on purpose, by #58 (event settings), in a commit of its own: every case gained the four settings Generate now always sends, at their defaults (`busSeats` 55, `noMainVenue` false, `mainVenueGroupGame` "mandatory", `lunchBreak` true), and "sample-default, every switch changed" now sends `venueRestMandatory` true (the venue-change rest has no High Priority choice any more). Taking those away gives back the saved request, hash for hash, and the setup fingerprint is unchanged except for that one case.

## Adding the next event

1. Save the event's setup from the page (Save JSON), or keep the config it sent.
2. Run `python tools/anonymise_setup.py <saved.json> tests/fixtures/<event>.config.json --label "<what it is>"`. It refuses to write if any original name survives.
3. Add a row to the table above.

To rebuild the page-made setups: `node tests/tools/make-fixtures.js <out-dir>` (after `npm ci` in `tests/`), then anonymise `sample-default.raw.json`.
