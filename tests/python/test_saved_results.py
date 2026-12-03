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

# Rule breaks the referee finds in each saved result. All are known bracket
# problems (story 3.8, #51): places that do not exist, one group place in both
# semi-finals, and a 9-team division without playoffs.
KNOWN_BREAKS = {
    'awkward-a': {'bracket_shape': 5, 'team_double_booked': 1, 'max_per_day': 1},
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


def test_every_saved_result_has_a_validate_request():
    for name in ssr.SAVED:
        req = json.loads((ssr.RESULTS / (name + '.validate-request.json')).read_text(encoding='utf-8'))
        assert set(req) == {'config', 'games', 'originalGames'}
        assert req['games'] and req['originalGames']
