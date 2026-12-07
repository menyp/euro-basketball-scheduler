"""Every rule number is written once (story 3.3, #46).

The numbers live in rule_numbers.json. The solver, the referee and the Excel
checker read them through rule_numbers.py; the page keeps a copy that a page
test compares (tests/unit-tests.js, "RULE NUMBERS").
"""
import io
import json
import pathlib
import tokenize

import referee
import rule_numbers
import scheduler
import validator

ROOT = pathlib.Path(__file__).resolve().parents[2]


def test_the_owners_numbers():
    # Changing one of these changes the event's rules: only with the owner's OK.
    # Rest after a venue change, 270 start to start, confirmed on 7 December 2026.
    numbers = json.loads((ROOT / 'rule_numbers.json').read_text(encoding='utf-8'))
    numbers.pop('_about')
    assert numbers == {
        'slotMinutes': 90,
        'restSameVenueMinutes': 180,
        'restVenueChangeMinutes': 270,
        'preferredRestMinutes': 240,
        'minGamesPerTeam': 4,
        'maxGamesPerTeam': 5,
        'maxGroupSize': 5,
        'showCourtCount': 2,
        'showCourtDivisions': ['U18 BOYS', 'U18 GIRLS'],
        # How long Generate runs (#47, owner decision of 7 December 2026).
        'askAfterQuietMinutes': 15,
        'solverStepMinutes': 50,
    }


def test_the_solver_and_the_checks_read_the_list():
    for name in ('SLOT_MINUTES', 'REST_SAME_VENUE', 'REST_VENUE_CHANGE'):
        assert getattr(scheduler, name) == getattr(referee, name) == getattr(validator, name) == getattr(rule_numbers, name)
    for name in ('MIN_GAMES_PER_TEAM', 'MAX_GAMES_PER_TEAM'):
        assert getattr(scheduler, name) == getattr(referee, name) == getattr(rule_numbers, name)
    assert scheduler.SHOW_COURT_COUNT == rule_numbers.SHOW_COURT_COUNT
    assert scheduler.SHOW_COURT_DIVISIONS == rule_numbers.SHOW_COURT_DIVISIONS
    assert validator._REST_TARGET_GAP == rule_numbers.PREFERRED_REST


def test_the_referees_titles_state_the_numbers():
    assert referee.RULE_TITLES['rest_same_venue'] == 'Rest between games at the same venue (180 min start to start)'
    assert referee.RULE_TITLES['rest_venue_change'] == 'Rest after a venue change (270 min start to start)'


def test_no_rest_number_is_written_again():
    # A minute count written straight into the code is a second copy of a rule
    # that can drift (the page's Audit once used 180 where the solver used 270).
    # Comments and text may mention them; code must use the names.
    numbers = {str(rule_numbers.SLOT_MINUTES), str(rule_numbers.REST_SAME_VENUE),
               str(rule_numbers.REST_VENUE_CHANGE), str(rule_numbers.PREFERRED_REST)}
    found = []
    for name in ('scheduler.py', 'referee.py', 'validator.py', 'app.py', 'tools/quality_scores.py'):
        text = (ROOT / name).read_text(encoding='utf-8')
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type == tokenize.NUMBER and tok.string in numbers:
                found.append('%s:%d %s' % (name, tok.start[0], tok.string))
    assert found == []
