"""Story 2.7: the saved solver results the page tests load.

tests/flow-tests.js hands the page tests/fixtures/results/<setup>.result.json
as if the server had just solved it. These checks make sure that file still
belongs to its setup and holds only the engine problems already known.
To re-save one: `python tools/save_solver_result.py <setup>`.
"""
import importlib.util
import json
import pathlib

import pytest

import referee

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location('save_solver_result', ROOT / 'tools' / 'save_solver_result.py')
ssr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ssr)

# Rule breaks the referee finds in each saved result. sample-default, the
# page's own sample, has none. All of awkward-a's come from the two group
# layouts that have no working bracket (the page stops Generate for them since
# story 3.8a, #106; the engine still solves them): U14 GIRLS, 9 teams in 3 groups, has no
# playoffs, so its teams play 2 or 3 games; U16 BOYS, 11 teams as 3+3+3+2,
# has a semi-final for a 3rd of Group D that does not exist, and Group D's two
# teams fall short of 4 games. The 7-team U12 MIXED (4+3) is clean since #51.
KNOWN_BREAKS = {
    'awkward-a': {'bracket_shape': 2, 'games_per_team': 11},
    'sample-default': {},
}


@pytest.mark.parametrize('name', ssr.SAVED)
def test_saved_result_belongs_to_its_setup(name):
    cfg, result = ssr.load(name), ssr.load_result(name)
    for key in ('divisions', 'setupFields', 'sites', 'venueBlackouts', 'venueRules'):
        assert result[key] == cfg.get(key), '%s in the saved result differs from the setup' % key
    assert result['status'] in ('optimal', 'feasible')
    assert result['stats']['unscheduled'] == 0 and not result['unscheduledGames']


@pytest.mark.parametrize('name', ssr.SAVED)
def test_saved_result_has_only_the_known_breaks(name):
    report = referee.check(ssr.load(name), ssr.load_result(name)['sched'], [])
    found = {rule: n for rule, n in report['counts'].items() if n}
    assert found == KNOWN_BREAKS[name], referee.summary(report)


def test_the_places_left_short_get_a_training_game():
    """#51: in U12 MIXED (groups of 3 and 4) the 3rd of Group A and the 4th of
    Group B would play 3 games; the engine adds a training game for each, so
    every team of the division plays 4 or 5 (the referee checks it above)."""
    tg = ssr.load_result('awkward-a')['sched']['trainingGames']
    places = sorted(t['t1'] for t in tg if t['divName'] == 'U12 MIXED' and ' Group ' in t['t1'])
    assert places == ['3rd Group A', '4th Group B']


def test_every_saved_result_has_a_validate_request():
    for name in ssr.SAVED:
        req = json.loads((ssr.RESULTS / (name + '.validate-request.json')).read_text(encoding='utf-8'))
        assert set(req) == {'config', 'games', 'originalGames'}
        assert req['games'] and req['originalGames']
