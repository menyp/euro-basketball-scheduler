"""Story 2.9: the nightly run's own rules, checked without solving.

The nightly run (tools/nightly.py) fails the night when a schedule breaks a
hard rule. Known bracket problems (story 3.8, #51) are excused, but only for
the playoff games of a division whose bracket is already reported broken.
These tests make sure that rule cannot quietly become more lenient.
"""
import copy
import importlib.util
import pathlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'tools' / (name + '.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


nightly = _load('nightly')
ssr = _load('save_solver_result')


def _saved():
    return ssr.load('awkward-a'), copy.deepcopy(ssr.load_result('awkward-a'))


def _group_games(sched, div):
    return [g for day in sched['gameDays'] for d in day['divs'] if d['name'] == div
            for grp in (d.get('groups') or {}).values() for g in grp['games'] if not g.get('lbl')]


def test_the_saved_result_passes_with_its_bracket_problems_excused():
    cfg, result = _saved()
    row = nightly.judge(cfg, result)
    assert row['schedule'] and row['unexpected'] == []
    assert row['known'] == 2                   # U14 GIRLS (3 groups), U16 BOYS (a group of 2)
    assert row['placed'] == 45 and row['unplaced'] == 0   # 7th Place 4th A v 4th B (no 4th in B) is gone


def test_too_few_games_fails_in_a_division_whose_layout_has_a_bracket():
    # U12 MIXED (4+3) has a working bracket since #51: drop its training games
    # and the teams that needed them fall short, which fails the night.
    cfg, result = _saved()
    result['sched']['trainingGames'] = [t for t in result['sched']['trainingGames'] if t['divName'] != 'U12 MIXED']
    row = nightly.judge(cfg, result)
    assert any(m.startswith('[games_per_team] U12 MIXED') for m in row['unexpected'])


def test_too_few_games_is_excused_only_where_the_layout_has_no_bracket_yet():
    cfg, _ = _saved()
    assert nightly.unsupported_divisions(cfg) == {'U14 GIRLS', 'U16 BOYS'}


def test_a_group_game_clash_in_a_division_with_a_broken_bracket_still_fails():
    cfg, result = _saved()
    a, b = _group_games(result['sched'], 'U12 MIXED')[:2]
    b['time'], b['court'], b['loc'] = a['time'], a['court'], a['loc']   # two games on one court
    row = nightly.judge(cfg, result)
    assert any('court_double_booked' in m for m in row['unexpected'])


def test_a_lost_group_game_fails():
    cfg, result = _saved()
    groups = [grp for day in result['sched']['gameDays'] for d in day['divs'] if d['name'] == 'U16 BOYS'
              for grp in (d.get('groups') or {}).values() if grp['games'] and not grp['games'][0].get('lbl')]
    groups[0]['games'].pop(0)
    row = nightly.judge(cfg, result)
    assert any('all_group_games' in m for m in row['unexpected'])


def test_a_solver_error_is_no_schedule_not_a_rule_break():
    cfg, _ = _saved()
    row = nightly.judge(cfg, {'error': 'RR phase INFEASIBLE.', 'status': 'INFEASIBLE'})
    assert not row['schedule'] and row['status'] == 'INFEASIBLE' and row['unexpected'] == []


def test_without_playoffs_keeps_group_and_training_games():
    _, result = _saved()
    trimmed = nightly._without_playoffs(result['sched'], {'U12 MIXED'})
    for day in trimmed['gameDays']:
        for d in day['divs']:
            games = [g for grp in (d.get('groups') or {}).values() for g in grp['games']] + (d.get('games') or [])
            if d['name'] == 'U12 MIXED':
                assert not any(g.get('lbl') for g in games)
    assert _group_games(trimmed, 'U12 MIXED') == _group_games(result['sched'], 'U12 MIXED')
    assert trimmed['trainingGames'] == result['sched']['trainingGames']
    assert all(d['name'] != 'U12 MIXED' for day in trimmed['bracketDays'] for d in day['divs'])


@pytest.mark.parametrize('index', range(20))
def test_random_setups_are_valid_and_repeatable(index):
    cfg = nightly.random_setup(20261202, index)
    assert cfg == nightly.random_setup(20261202, index)
    for d in cfg['divisions']:
        flat = [t for g in d['manualGroups'] for t in g]
        assert sorted(flat) == sorted(d['teams']) and len(set(flat)) == len(flat)
        assert all(1 <= len(g) <= 4 for g in d['manualGroups'])
    assert cfg['sites'][0]['name'] == cfg['setupFields']['mainVenue'] == 'Blanes'
    assert len(cfg['setupFields']['dayHours']) == int(cfg['setupFields']['nDays'])


@pytest.mark.parametrize('seed', [1, 2147483646, 46939606107])
def test_any_run_seed_fits_the_solver(seed):
    from scheduler import _configure_solver
    from ortools.sat.python import cp_model
    solver = cp_model.CpSolver()
    ctx = {'solver_settings': {'random_seed': nightly.solver_seed(seed), 'num_workers': 1}}
    _configure_solver(solver, ctx, 1)          # a seed out of range raises here
    assert 0 <= solver.parameters.random_seed < 2 ** 31


def test_random_setups_differ_by_seed():
    assert nightly.random_setup(1, 0) != nightly.random_setup(2, 0)


def test_groups_are_as_even_as_the_page_makes_them():
    teams = ['T%02d' % i for i in range(13)]
    assert [len(g) for g in nightly._groups(teams)] == [3, 3, 3, 4]
    assert [len(g) for g in nightly._groups(teams[:8])] == [4, 4]



def _bracket(end_of_day_2, day2_extra):
    import test_referee as tr
    import test_unplaced_free_slot as tu
    cfg = tr.bracket_config()
    cfg['setupFields']['dayHours'][1]['end'] = end_of_day_2
    sched = tr.bracket_schedule(list(tr.SF) + [tr.game('', '', t, court=c, lbl=lbl) for t, c, lbl in day2_extra])
    return cfg, {'sched': sched, 'unscheduledGames': [tu.FINAL], 'status': 'partial'}


def test_an_unplaced_game_that_would_fit_fails():
    # Story 3.6: the solver must not leave a game out while a free slot keeps every rule.
    cfg, result = _bracket('19:00', [('12:00', 'Blanes Court 2', '3rd Place')])
    row = nightly.judge(cfg, result)
    assert row['unplaced'] == 1
    assert row['unexpected'] == ['[not_placed] Not placed: FINAL [U14 BOYS], but it fits on day 2 at 12:00 '
                                 'on Blanes Court 1 (Blanes) without breaking a rule.']


def test_an_honestly_unplaced_game_is_reported_not_failed():
    cfg, result = _bracket('10:30', [])                    # no room after the semi-finals
    row = nightly.judge(cfg, result)
    assert row['unexpected'] == [] and row['unplaced'] == 1
