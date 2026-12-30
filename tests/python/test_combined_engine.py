"""V2.3a (#60): the new engine (combined_engine.py), behind a switch that is off.

- It wants what today's engine wants: every weight is the same number as in
  scheduler.py, checked here so the two cannot drift apart.
- Each hard rule of the model binds: a game put where the rule forbids it
  makes the model impossible, and the same game put where the rule allows it
  does not (so a test fails when the rule is taken out; tools/bug_drill.py
  plants each one).
- Its schedules keep every hard rule: the referee checks small setups that use
  each rule (venue rules, team blocks and avoids, late arrivals, blackouts,
  zones), and the test setup awkward-a has only the breaks already known for
  today's engine (two group layouts with no working bracket).
- Its preferences work: Finals at the target time, 3rd place one slot earlier,
  show courts, the main venue for older divisions first.
- "Place what fits": when not every group game fits, group games may use the
  last day, a division's playoffs are held back unless all its group games
  are placed, every team with a game keeps one at the main venue, every game
  left out truly has no free slot (the referee agrees), and no team short of
  games is said to play the most games allowed.
- A planted bug in its output is caught by the referee before the page gets it.
- The switch: off, the server uses today's engine; on, the new one.
- The organiser's buttons (#47): "Use the best so far" only for the full
  model's plans (or, after a long wait, the plan in hand, named in a
  warning), cancel; a stage without a plan never loses the plan in hand.
"""
import importlib.util
import inspect
import os
import pathlib
import threading
import time
from types import SimpleNamespace

import pytest
from ortools.sat.python import cp_model

import combined_engine as CE
import referee
import scheduler
from app import app as flask_app
import app as app_module
from helpers import make_division, make_config, load_fixture, iter_sched_games
from solve_control import SolveControl
from test_saved_results import KNOWN_BREAKS

ROOT = pathlib.Path(__file__).resolve().parents[2]
REPEATABLE = {'randomSeed': 7, 'numWorkers': 1}


def _games(result):
    return list(iter_sched_games(result['sched']))


def _broken(report):
    return {rule: n for rule, n in report['counts'].items() if n}


def _solve(cfg, budget=20, limit=90, workers=1, **kw):
    cfg = dict(cfg, solverSettings=dict(REPEATABLE, numWorkers=workers, deterministicTime=budget))
    return CE.solve_schedule(cfg, time_limit=limit, **kw)


def _small(setup=None, sites=None, **extra):
    """Two divisions in two groups of four, one venue with show courts and
    one other venue: 24 group games and 12 playoff games."""
    return make_config(
        [make_division('U18 BOYS', [4, 4]), make_division('U14 GIRLS', [4, 4])],
        sites=sites if sites is not None else [{'name': 'Blanes', 'numCourts': 4}, {'name': 'Palafolls', 'numCourts': 2}],
        setup=dict({'nDays': 3, 'finalTimes': '17:30',
                    'dayHours': [{'start': '09:00', 'end': '19:00'}, {'start': '09:00', 'end': '19:00'},
                                 {'start': '09:00', 'end': '17:30'}]}, **(setup or {})),
        **extra)


# ── The same weights as today's engine ───────────────────────────────────────

def test_the_weights_are_the_same_numbers_as_todays_engine():
    phase1 = inspect.getsource(scheduler._solve_phase1)
    phase2 = inspect.getsource(scheduler._solve_phase2)
    assert (CE.BLANK_DAY_WEIGHT, CE.BLANK_DAY_AGE_PREF) == (scheduler.NBD_PH1_WEIGHT, scheduler.NBD_AGE_PREF)
    for line in ('TEAM_AVOID_WEIGHT = %d' % CE.TEAM_AVOID_WEIGHT,
                 'BTB_WEIGHT = %d' % CE.BTB_WEIGHT,
                 'SHUTTLE_WEIGHT = %d' % CE.SHUTTLE_WEIGHT,
                 'SEAT_OVERFLOW_WEIGHT = %d' % CE.SEAT_OVERFLOW_WEIGHT,
                 'OLDER_DIVS = {%s}' % ', '.join("'%s'" % d for d in ('U16 BOYS', 'U16 GIRLS', 'U18 BOYS',
                                                                      'U18 GIRLS'))):
        assert line in phase1, line
    assert CE.OLDER_DIVS == {'U16 BOYS', 'U16 GIRLS', 'U18 BOYS', 'U18 GIRLS'}
    for line in ('NBD_PH2_WEIGHT = %s' % format(CE.BLANK_DAY_WEIGHT, '_'),
                 'NBD_PH2_AGE_PREF = %s' % format(CE.BLANK_DAY_AGE_PREF, '_'),
                 'SECONDARY_PENALTY = %d' % CE.SECONDARY_PENALTY,
                 'ELSEWHERE_PENALTY = %d' % CE.ELSEWHERE_PENALTY,
                 'PENALTY_3RD_AFTER_FINAL = %d' % CE.THIRD_AFTER_FINAL_WEIGHT,
                 'soft += %d' % CE.FINAL_SLOT_TAKEN_WEIGHT,
                 'w *= 100', 'w *= 10',
                 "if 'champ' in b:\n            return 3",
                 "if 'silver' in b or '5th' in b or '7th' in b:\n            return 2",
                 "if 'bronze' in b or '9th' in b or '11th' in b:\n            return 1",
                 'soft += _age_weight(dn) * (abs(m - FINAL_TARGET) // 5)',
                 'soft += _age_weight(dn) * (abs(m - THIRD_TARGET) // 5)',
                 'soft += _age_weight(dn) * max(0, m - %d) // 15' % CE.SF_EARLY_FROM):
        assert line in phase2, line
    assert CE.UNPLACED_WEIGHT == scheduler.UNPLACED_WEIGHT
    assert CE.SHOW_COURT_WEIGHT == scheduler.SHOW_COURT_WEIGHT


@pytest.mark.parametrize('bracket, bonus', [('Championship', 3), ('Championship (1st–4th)', 3),
                                            ('Silver (5th–8th)', 2), ('5th Place', 2), ('7th Place', 2),
                                            ('Bronze (9th–12th)', 1), ('13th Place', 0), ('', 0)])
def test_the_championship_is_kept_at_the_main_venue_first(bracket, bonus):
    assert CE.bracket_blanes_bonus(bracket) == bonus


def test_boys_divisions():
    assert CE.is_boys_division('U16 BOYS') and not CE.is_boys_division('U16 GIRLS')
    assert not CE.is_boys_division('U12 MIXED')


# ── The model, without solving ───────────────────────────────────────────────

def test_group_games_never_use_the_last_day():
    ctx = scheduler._build_context(_small())
    built = CE.build_model(ctx)
    assert CE.group_game_days(ctx) == [0, 1]
    assert {d for (_g, d, _s, _c) in built.x} == {0, 1}
    assert {d for (_p, d, _s, _c) in built.y} <= set().union(*ctx['po_days_per_div'].values())


def test_place_what_fits_may_use_the_last_day_for_group_games():
    ctx = scheduler._build_context(_small())
    assert CE.group_game_days(ctx, partial=True) == [0, 1, 2]
    assert {d for (_g, d, _s, _c) in CE.build_model(ctx, partial=True).x} == {0, 1, 2}


def test_a_one_day_event_plays_its_group_games_that_day():
    ctx = scheduler._build_context(_small({'nDays': 1, 'dayHours': [{'start': '09:00', 'end': '19:00'}]}))
    assert CE.group_game_days(ctx) == [0]


def test_mandatory_rules_take_cells_away():
    """A Mandatory division venue rule, a team block, a late arrival and a
    blackout leave no variable where the game may not be."""
    cfg = _small(
        venueRules=[{'divName': 'U14 GIRLS', 'venues': ['Blanes'], 'mode': 'mandatory'}],
        teamVenueRules=[{'teams': [{'div': 'U18 BOYS', 'team': 'U18 BOYS A1'}], 'venues': ['Palafolls'],
                         'mode': 'mandatory'}],
        teamAvailability=[{'teams': [{'div': 'U18 BOYS', 'team': 'U18 BOYS B1'}], 'day': 0,
                           'notBefore': '12:00'}],
        venueBlackouts=[{'venue': 'Palafolls', 'day': 1, 'afterTime': '', 'beforeTime': '12:00'}])
    ctx = scheduler._build_context(cfg)
    built = CE.build_model(ctx)
    palafolls = {i for i, c in enumerate(ctx['courts']) if c['venue'] == 'Palafolls'}
    for (g, d, s, c) in built.x:
        div, _grp, a, b = ctx['rr_matchups'][g]
        mins = ctx['day_slots'][d][s]
        if div == 'U14 GIRLS':
            assert c not in palafolls
        if 'U18 BOYS A1' in (a, b):
            assert c not in palafolls
        if 'U18 BOYS B1' in (a, b) and d == 0:
            assert mins >= 12 * 60
        if c in palafolls and d == 1:
            assert mins >= 12 * 60
    for (p, d, s, c) in built.y:
        if ctx['po_games'][p]['type'] in ('Final', '3rd'):
            assert c in ctx['blanes_courts']             # Finals and 3rd place: main venue, Mandatory


def test_the_first_plan_is_smaller_than_the_full_model():
    ctx = scheduler._build_context(_small())
    quick, full = CE.build_model(ctx, quick=True), CE.build_model(ctx)
    assert len(quick.model.proto.variables) < len(full.model.proto.variables)
    assert set(quick.x) == set(full.x) and set(quick.y) == set(full.y)   # the plan is a hint for the model
    assert not quick.slacks and full.slacks


def test_candidate_groups():
    assert CE.candidate_groups({'t1': '1st Group A', 't2': '2nd Group B', 'groups': ['A', 'B', 'C', 'D']}) == ['A', 'B']
    assert CE.candidate_groups({'t1': '', 't2': '', 'groups': ['A', 'B']}) == ['A', 'B']


# ── Each hard rule binds ─────────────────────────────────────────────────────
# A schedule that keeps the rules proves little when the setup has room to
# spare: it may keep a rule by luck. So each rule is tried on the model itself:
# games are put where the rule forbids it (the model must then be impossible)
# and where it allows it (the model must still have a plan). Taking a rule out
# of combined_engine.py makes one of these fail (tools/bug_drill.py, CE1-CE15).

A1, A2, A3, A4 = ('U18 BOYS A%d' % i for i in range(1, 5))
DAY2, DAY3, LAST = 1, 2, 3     # day 2: group games only; day 3: group games and playoffs; day 4: the last day
H09, H1030, H12, H1430, H16 = range(5)             # the day's slots: 09:00, 10:30, 12:00, 14:30, 16:00


def _four_days():
    """One division in two groups of four over four days, at the main venue
    (2 courts) and another venue (2 courts)."""
    return make_config(
        [make_division('U18 BOYS', [4, 4])],
        sites=[{'name': 'Blanes', 'numCourts': 2}, {'name': 'Palafolls', 'numCourts': 2}],
        setup={'nDays': 4, 'finalTimes': '17:30',
               'dayHours': [{'start': '09:00', 'end': '19:00'}] * 3 + [{'start': '09:00', 'end': '17:30'}]})


@pytest.fixture(scope='module')
def rules_ctx():
    ctx = scheduler._build_context(_four_days())
    assert [scheduler._min_to_time(m) for m in ctx['day_slots'][DAY3][:5]] == ['09:00', '10:30', '12:00', '14:30',
                                                                             '16:00']
    assert ctx['finals_day'] == LAST and ctx['po_days_per_div']['U18 BOYS'] == {DAY3, LAST}
    return ctx


def _game(ctx, t1, t2):
    return next(g for g, (_div, _grp, a, b) in enumerate(ctx['rr_matchups']) if {a, b} == {t1, t2})


def _playoff(ctx, lbl):
    return next(p for p, pg in enumerate(ctx['po_games']) if pg['lbl'] == lbl)


def _has_a_plan(model):
    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 4
    solver.parameters.random_seed = 7
    solver.parameters.max_time_in_seconds = 60
    solver.parameters.stop_after_first_solution = True
    status = solver.solve(model)
    assert status != cp_model.UNKNOWN, 'no answer in 60 seconds'
    return status in (cp_model.OPTIMAL, cp_model.FEASIBLE)


def _keeps_rules(ctx, *placed, partial=False, left_out=()):
    """Whether every hard rule of the model can be kept with each game of
    `placed`, (kind, index, day, slot, venue or None), put there, and the
    group games `left_out` not placed (place what fits)."""
    built = CE.build_model(ctx, partial=partial, aims='place')
    m = built.model
    for kind, i, d, s, venue in placed:
        cells = built.x if kind == 'group' else built.y
        lits = [v for (k, dd, ss, c), v in cells.items()
                if k == i and dd == d and ss == s and venue in (None, ctx['courts'][c]['venue'])]
        assert lits, 'no cell for %s game %d on day %d, slot %d, %s' % (kind, i, d + 1, s, venue)
        m.add(sum(lits) == 1)
    for g in left_out:
        m.add(built.rr_placed[g] == 0)
    return _has_a_plan(m)


def test_rest_between_group_games_at_one_venue(rules_ctx):
    ctx = rules_ctx
    g1, g2 = _game(ctx, A1, A2), _game(ctx, A1, A3)
    assert _keeps_rules(ctx, ('group', g1, DAY2, H09, 'Blanes'), ('group', g2, DAY2, H12, 'Blanes'))        # 180 min
    assert not _keeps_rules(ctx, ('group', g1, DAY2, H09, 'Blanes'), ('group', g2, DAY2, H1030, 'Blanes'))  # 90


def test_rest_after_a_venue_change_between_group_games(rules_ctx):
    ctx = rules_ctx
    g1, g2 = _game(ctx, A1, A2), _game(ctx, A1, A3)
    assert _keeps_rules(ctx, ('group', g1, DAY2, H09, 'Blanes'), ('group', g2, DAY2, H1430, 'Palafolls'))   # 330
    assert not _keeps_rules(ctx, ('group', g1, DAY2, H09, 'Blanes'), ('group', g2, DAY2, H12, 'Palafolls'))  # 180


def test_games_per_day_for_group_games(rules_ctx):
    """On a day without playoffs, where only this rule counts the games."""
    ctx = rules_ctx
    g1, g2, g3 = _game(ctx, A1, A2), _game(ctx, A1, A3), _game(ctx, A1, A4)
    assert not _keeps_rules(ctx, ('group', g1, DAY2, H09, 'Blanes'), ('group', g2, DAY2, H12, 'Blanes'),
                            ('group', g3, DAY2, H16, 'Blanes'))                                          # 3 > 2


def test_rest_between_a_group_game_and_a_playoff_game(rules_ctx):
    ctx = rules_ctx
    g1, sf1 = _game(ctx, A1, A2), _playoff(ctx, 'SF 1')            # A1 may finish 1st or 2nd of Group A
    assert _keeps_rules(ctx, ('group', g1, DAY3, H12, 'Blanes'), ('playoff', sf1, DAY3, H16, 'Blanes'))       # 240
    assert not _keeps_rules(ctx, ('group', g1, DAY3, H12, 'Blanes'), ('playoff', sf1, DAY3, H1430, 'Blanes'))  # 150
    assert not _keeps_rules(ctx, ('group', g1, DAY3, H12, 'Blanes'), ('playoff', sf1, DAY3, H16, 'Palafolls'))


def test_rest_from_a_semi_final_to_the_final(rules_ctx):
    ctx = rules_ctx
    sf1, final = _playoff(ctx, 'SF 1'), _playoff(ctx, 'FINAL')
    assert _keeps_rules(ctx, ('playoff', sf1, LAST, H09, 'Blanes'), ('playoff', final, LAST, H12, 'Blanes'))      # 180
    assert not _keeps_rules(ctx, ('playoff', sf1, LAST, H09, 'Blanes'), ('playoff', final, LAST, H1030, 'Blanes'))
    assert not _keeps_rules(ctx, ('playoff', sf1, LAST, H09, 'Palafolls'), ('playoff', final, LAST, H12, 'Blanes'))


def test_a_semi_final_comes_before_the_final(rules_ctx):
    ctx = rules_ctx
    sf1, final = _playoff(ctx, 'SF 1'), _playoff(ctx, 'FINAL')
    assert not _keeps_rules(ctx, ('playoff', final, DAY3, H16, 'Blanes'), ('playoff', sf1, LAST, H09, 'Blanes'))


def test_the_final_and_3rd_place_are_played_only_with_both_semi_finals(rules_ctx):
    ctx = rules_ctx
    for fed in ('FINAL', '3rd Place'):
        built = CE.build_model(ctx, aims='place')
        built.model.add(built.po_placed[_playoff(ctx, fed)] == 1)
        assert _has_a_plan(built.model)
        for sf in ('SF 1', 'SF 2'):
            built = CE.build_model(ctx, aims='place')
            built.model.add(built.po_placed[_playoff(ctx, fed)] == 1)
            built.model.add(built.po_placed[_playoff(ctx, sf)] == 0)
            assert not _has_a_plan(built.model), (fed, sf)


def test_the_semi_finals_of_a_bracket_are_on_one_day(rules_ctx):
    ctx = rules_ctx
    sf1, sf2 = _playoff(ctx, 'SF 1'), _playoff(ctx, 'SF 2')
    assert _keeps_rules(ctx, ('playoff', sf1, LAST, H09, None), ('playoff', sf2, LAST, H09, None))
    assert not _keeps_rules(ctx, ('playoff', sf1, DAY3, H16, None), ('playoff', sf2, LAST, H09, None))


def test_games_per_day_along_a_playoff_path(rules_ctx):
    ctx = rules_ctx
    g1, g2 = _game(ctx, A1, A2), _game(ctx, A1, A3)
    sf1, final = _playoff(ctx, 'SF 1'), _playoff(ctx, 'FINAL')
    # A semi-final and the Final on one day: fine when no group game is that day.
    assert _keeps_rules(ctx, ('playoff', sf1, DAY3, H12, 'Blanes'), ('playoff', final, DAY3, H16, 'Blanes'))
    # With a group game too, A1 could play 3 games that day (the limit is 2).
    assert not _keeps_rules(ctx, ('group', g1, DAY3, H09, 'Blanes'), ('playoff', sf1, DAY3, H12, 'Blanes'),
                            ('playoff', final, DAY3, H16, 'Blanes'))
    # Two group games and a semi-final on one day: 3 games as well.
    assert _keeps_rules(ctx, ('group', g1, DAY3, H09, 'Blanes'), ('playoff', sf1, DAY3, H12, 'Blanes'))
    assert not _keeps_rules(ctx, ('group', g1, DAY3, H09, 'Blanes'), ('group', g2, DAY3, H12, 'Blanes'),
                            ('playoff', sf1, DAY3, H16, 'Blanes'))


def test_group_games_come_before_the_playoffs(rules_ctx):
    ctx = rules_ctx
    g = _game(ctx, 'U18 BOYS B1', 'U18 BOYS B2')
    sf1 = _playoff(ctx, 'SF 1')
    assert _keeps_rules(ctx, ('group', g, DAY3, H09, 'Blanes'), ('playoff', sf1, DAY3, H16, 'Blanes'))
    assert not _keeps_rules(ctx, ('playoff', sf1, DAY3, H09, 'Blanes'), ('group', g, DAY3, H16, 'Blanes'))


def test_every_team_plays_a_group_game_at_the_main_venue(rules_ctx):
    ctx = rules_ctx
    g1, g2, g3 = _game(ctx, A1, A2), _game(ctx, A1, A3), _game(ctx, A1, A4)
    away = [('group', g, d, H09, 'Palafolls') for g, d in ((g1, 0), (g2, 1))]
    assert _keeps_rules(ctx, *away)
    assert not _keeps_rules(ctx, *away, ('group', g3, DAY3, H09, 'Palafolls'))


def test_place_what_fits_holds_back_the_playoffs_of_a_division_with_a_game_missing(rules_ctx):
    ctx = rules_ctx
    g, sf1 = _game(ctx, A1, A2), _playoff(ctx, 'SF 1')
    assert _keeps_rules(ctx, ('playoff', sf1, LAST, H09, None), partial=True)
    assert not _keeps_rules(ctx, ('playoff', sf1, LAST, H09, None), partial=True, left_out=[g])


def test_place_what_fits_keeps_a_main_venue_game_for_every_team_with_a_game(rules_ctx):
    ctx = rules_ctx
    g1, g2, g3 = _game(ctx, A1, A2), _game(ctx, A1, A3), _game(ctx, A1, A4)
    assert _keeps_rules(ctx, ('group', g1, 0, H09, 'Blanes'), partial=True, left_out=[g2, g3])
    assert not _keeps_rules(ctx, ('group', g1, 0, H09, 'Palafolls'), partial=True, left_out=[g2, g3])


def test_place_what_fits_plays_group_games_on_the_last_day_before_the_playoffs(rules_ctx):
    ctx = rules_ctx
    g, sf1 = _game(ctx, 'U18 BOYS B1', 'U18 BOYS B2'), _playoff(ctx, 'SF 1')
    assert not any(d == LAST for (_g, d, _s, _c) in CE.build_model(ctx, aims='place').x)   # strict: never
    assert _keeps_rules(ctx, ('group', g, LAST, H09, 'Blanes'), ('playoff', sf1, LAST, H16, 'Blanes'), partial=True)
    assert not _keeps_rules(ctx, ('playoff', sf1, LAST, H09, 'Blanes'), ('group', g, LAST, H16, 'Blanes'),
                            partial=True)


def _first_plan(model):
    solver = cp_model.CpSolver()
    solver.parameters.num_workers = 4
    solver.parameters.random_seed = 7
    solver.parameters.max_time_in_seconds = 60
    assert solver.solve(model) in (cp_model.OPTIMAL, cp_model.FEASIBLE)
    return solver


def test_a_later_stage_keeps_what_the_plan_in_hand_has(rules_ctx):
    """Each stage after the first keeps, as hard bounds, what the plan in hand
    has: no fewer games placed, no more days without a game. Without them the
    solver's first plan of a stage often placed no playoff game at all."""
    ctx = rules_ctx
    first = CE.build_model(ctx, aims='place')
    solver = _first_plan(first.model)
    plan = CE._values(first, solver)
    assert sum(solver.value(v) for v in first.po_placed) == len(ctx['po_games'])
    # The next stage may not place fewer games than the plan in hand...
    fewer = CE.build_model(ctx, aims='days')
    CE.keep_the_plan_in_hand(ctx, fewer, plan)
    fewer.model.add(fewer.po_placed[_playoff(ctx, '7th Place')] == 0)
    assert not _has_a_plan(fewer.model)
    days = CE.build_model(ctx, aims='days')
    CE.keep_the_plan_in_hand(ctx, days, plan)
    solver = _first_plan(days.model)
    second, blanks = CE._values(days, solver), sum(solver.value(v) for v in days.slacks)
    # ... and the full model may not have more days without a game than it.
    full = CE.build_model(ctx, aims='all')
    CE.keep_the_plan_in_hand(ctx, full, second, blanks)
    assert _has_a_plan(full.model)
    more = CE.build_model(ctx, aims='all')
    CE.keep_the_plan_in_hand(ctx, more, second, blanks)
    more.model.add(sum(more.slacks) >= blanks + 1)
    assert not _has_a_plan(more.model)


def test_place_what_fits_keeps_the_group_games_of_the_plan_in_hand(rules_ctx):
    ctx = rules_ctx
    first = CE.build_model(ctx, partial=True, aims='place')
    plan = CE._values(first, _first_plan(first.model))
    groups_only = {'x': plan['x'], 'y': {}}          # its group games, not its playoffs
    assert len({g for (g, _d, _s, _c), v in plan['x'].items() if v}) == len(ctx['rr_matchups'])
    later = CE.build_model(ctx, partial=True, aims='all')
    CE.keep_the_plan_in_hand(ctx, later, groups_only)
    assert _has_a_plan(later.model)
    fewer = CE.build_model(ctx, partial=True, aims='all')
    CE.keep_the_plan_in_hand(ctx, fewer, groups_only)
    fewer.model.add(fewer.rr_placed[_game(ctx, A1, A2)] == 0)
    assert not _has_a_plan(fewer.model)


def test_a_later_stage_starts_from_the_whole_plan_in_hand(rules_ctx):
    """The plan in hand is handed to the next stage in full, helper variables
    included, so CP-SAT can take it as its first plan at once (with the games
    alone it needed 6 to 30 seconds on 2 workers): the hint covers every
    variable, its games are the plan's, and it keeps every rule of the stage."""
    ctx = rules_ctx
    first = CE.build_model(ctx, aims='place')
    plan = CE._values(first, _first_plan(first.model))
    full = CE.build_model(ctx, aims='all')
    CE.keep_the_plan_in_hand(ctx, full, plan)
    CE.start_from_the_plan_in_hand(ctx, full, plan, 10)
    hint = full.model.proto.solution_hint
    assert sorted(hint.vars) == list(range(len(full.model.proto.variables)))
    given = dict(zip(hint.vars, hint.values))
    assert all(given[v.index] == plan['x'][k] for k, v in full.x.items())
    assert all(given[v.index] == plan['y'][k] for k, v in full.y.items())
    solver = cp_model.CpSolver()
    solver.parameters.fix_variables_to_their_hinted_value = True
    solver.parameters.max_time_in_seconds = 60
    assert solver.solve(full.model) in (cp_model.OPTIMAL, cp_model.FEASIBLE)


# ── Solving: hard rules, preferences, the answer's shape ─────────────────────

@pytest.fixture(scope='module')
def small_result():
    return _solve(_small(), budget=12)


@pytest.mark.slow
def test_the_answer_has_the_shape_of_todays_engine(small_result):
    r = small_result
    for key in ('sched', 'divisions', 'venueRules', 'venueBlackouts', 'unscheduledGames', 'sites',
                'setupFields', 'status', 'stats', 'unmatchedRules'):
        assert key in r, key
    for key in ('gameDays', 'bracketDays', 'totalCourts', 'courts', 'daySlots', 'trainingGames',
                'noBlankDayWarnings', 'venueRestMandatory'):
        assert key in r['sched'], key
    assert r['engine'] == 'combined' and r['solveInfo']['stages']
    assert r['status'] == 'optimal' and r['stats']['total'] == 36 and not r['unscheduledGames']


@pytest.mark.slow
def test_the_referee_finds_no_break(small_result):
    report = referee.check(_small(), small_result['sched'], small_result['unscheduledGames'])
    assert report['ok'], referee.summary(report)


@pytest.mark.slow
def test_finals_at_the_target_time_and_3rd_place_one_slot_earlier(small_result):
    last = len(small_result['sched']['gameDays']) - 1
    po = [g for g, _div, day in iter_sched_games(small_result['sched']) if g.get('lbl') and day == last]
    finals = [g for g in po if g['lbl'] == 'FINAL']
    thirds = [g for g in po if g['lbl'] == '3rd Place']
    assert len(finals) == 2 and all(g['time'] == '17:30' for g in finals)
    assert len(thirds) == 2 and all(g['time'] == '16:00' for g in thirds)
    # Nothing else takes the Final's slot on the last day.
    assert all(g['lbl'] == 'FINAL' for g in po if g['time'] == '17:30')


@pytest.mark.slow
def test_the_u18_final_is_on_a_show_court(small_result):
    ctx = scheduler._build_context(_small())
    show = {ctx['courts'][i]['name'] for i in ctx['show_courts']}
    for g, div, _day in iter_sched_games(small_result['sched']):
        if g.get('lbl') == 'FINAL' and div == 'U18 BOYS':
            assert g['court'] in show


def _cost(built, var):
    """The objective coefficient of one variable of the model."""
    obj = built.model.proto.objective
    return dict(zip(obj.vars, obj.coeffs)).get(var.index, 0)


def test_the_older_division_pays_more_away_from_the_main_venue():
    """Older divisions get the main venue first: a group game away from it
    costs the division's rank weight (U18 BOYS more than U14 GIRLS), and the
    same slot at the main venue costs only the early-slot preference."""
    ctx = scheduler._build_context(_small())
    built = CE.build_model(ctx)
    pri = ctx['div_priority']
    assert pri['U18 BOYS'] > pri['U14 GIRLS']
    for (g, d, s, c), v in built.x.items():
        div = ctx['rr_matchups'][g][0]
        away = c not in ctx['blanes_courts']
        assert _cost(built, v) == s + (pri[div] if away else 0)


def test_semi_finals_on_the_last_day_cost_from_09_00_as_in_todays_engine():
    """The last day starts at 10:00 here: a semi-final at 10:00 still pays for
    the hour after 09:00, as in today's engine (scheduler._solve_phase2 counts
    from 540 minutes whatever time the day starts)."""
    hours = [{'start': '09:00', 'end': '19:00'}, {'start': '09:00', 'end': '19:00'},
             {'start': '10:00', 'end': '17:30'}]
    ctx = scheduler._build_context(_small({'dayHours': hours}))
    built = CE.build_model(ctx)
    last = ctx['finals_day']
    assert ctx['day_slots'][last][0] == 600 and CE.SF_EARLY_FROM == 540
    checked = 0
    for (p, d, s, c), v in built.y.items():
        pg = ctx['po_games'][p]
        if pg.get('type') != 'SF' or d != last:
            continue
        dn, mins = pg['divName'], ctx['day_slots'][d][s]
        away = c not in ctx['blanes_courts']
        want = ((ctx['div_priority'][dn] + CE.bracket_blanes_bonus(pg.get('bracket', ''))) if away else 0) \
            + scheduler._age_weight(dn) * max(0, mins - 540) // 15 \
            + (CE.FINAL_SLOT_TAKEN_WEIGHT if mins == ctx['final_target'] else 0) + s
        assert _cost(built, v) == want, (pg['lbl'], dn, mins, c)
        if s == 0:
            assert want >= scheduler._age_weight(dn) * 4         # 10:00 is not free: an hour after 09:00
        checked += 1
    assert checked


def test_a_high_priority_avoid_costs_like_todays_engine():
    plain = _small()
    avoid = _small(teamVenueRules=[{'teams': [{'div': 'U14 GIRLS', 'team': 'U14 GIRLS B1'}],
                                    'venues': ['Palafolls'], 'mode': 'high-priority'}])
    ctx_a, ctx_b = scheduler._build_context(plain), scheduler._build_context(avoid)
    a, b = CE.build_model(ctx_a), CE.build_model(ctx_b)
    w = ctx_a['div_priority']['U14 GIRLS']
    checked = 0
    for (g, d, s, c), v in b.x.items():
        div, _grp, t1, t2 = ctx_b['rr_matchups'][g]
        if 'U14 GIRLS B1' not in (t1, t2):
            continue
        extra = CE.TEAM_AVOID_WEIGHT * w if ctx_b['courts'][c]['venue'] == 'Palafolls' else 0
        assert _cost(b, v) == _cost(a, a.x[g, d, s, c]) + extra
        checked += 1
    assert checked


def test_high_priority_finals_venue_tiers():
    cfg = _small({'mainVenueFinalMode': 'high-priority', 'secondaryVenue': 'Palafolls'},
                 sites=[{'name': 'Blanes', 'numCourts': 4}, {'name': 'Palafolls', 'numCourts': 2},
                        {'name': 'Pineda', 'numCourts': 1}])
    ctx = scheduler._build_context(cfg)
    built = CE.build_model(ctx)
    base = {}
    for (p, d, s, c), v in built.y.items():
        pg = ctx['po_games'][p]
        if pg['lbl'] != 'FINAL' or pg['divName'] != 'U14 GIRLS':
            continue
        venue = ctx['courts'][c]['venue']
        base.setdefault((d, s), {})[venue] = _cost(built, v)
    for (d, s), by_venue in base.items():
        if {'Blanes', 'Palafolls', 'Pineda'} <= set(by_venue):
            # The same division and time: only the venue tier (and the venue
            # preference and Championship tie-breaker, the same off the main venue) differs.
            assert by_venue['Pineda'] - by_venue['Palafolls'] == CE.ELSEWHERE_PENALTY - CE.SECONDARY_PENALTY
            assert by_venue['Palafolls'] > by_venue['Blanes']


def test_shuttle_zones_add_a_balance_term():
    teams = ['U18 BOYS A%d' % i for i in range(1, 5)] + ['U18 BOYS B%d' % i for i in range(1, 5)]
    zones = [{'div': 'U18 BOYS', 'team': t, 'zone': 'white' if i % 2 else 'black'} for i, t in enumerate(teams)]
    plain = CE.build_model(scheduler._build_context(_small()))
    zoned = CE.build_model(scheduler._build_context(_small(teamZones=zones)))
    seats = CE.build_model(scheduler._build_context(_small(
        teamZones=zones, teamPax=[{'div': 'U18 BOYS', 'team': t, 'pax': 30} for t in teams])))
    n = len(plain.model.proto.variables)
    assert len(zoned.model.proto.variables) > n and len(seats.model.proto.variables) > n


@pytest.mark.slow
def test_every_rule_kind_together_keeps_the_rules():
    """Division venue rules (Mandatory and High Priority), team blocks and
    avoids, zone rules and shuttle zones, late arrivals and a blackout, all in
    one setup: everything is placed and the referee finds nothing."""
    teams = ['U18 BOYS A%d' % i for i in range(1, 5)] + ['U18 BOYS B%d' % i for i in range(1, 5)]
    zones = [{'div': 'U18 BOYS', 'team': t, 'zone': 'white' if i % 2 else 'black'} for i, t in enumerate(teams)]
    cfg = _small(
        {'mainVenueSF': True, 'mainVenueSFMode': 'high-priority', 'secondaryVenue': 'Palafolls'},
        venueRules=[{'divName': 'U18 BOYS', 'venues': ['Blanes'], 'mode': 'high-priority'}],
        teamVenueRules=[{'teams': [{'div': 'U14 GIRLS', 'team': 'U14 GIRLS A1'}], 'venues': ['Palafolls'],
                         'mode': 'mandatory'},
                        {'teams': [{'div': 'U14 GIRLS', 'team': 'U14 GIRLS B1'}], 'venues': ['Palafolls'],
                         'mode': 'high-priority'}],
        teamZones=zones,
        zoneVenueRules=[{'zone': 'black', 'venues': ['Palafolls'], 'mode': 'high-priority'}],
        teamAvailability=[{'teams': [{'div': 'U18 BOYS', 'team': 'U18 BOYS A2'}], 'day': 0,
                           'notBefore': '14:30'}],
        venueBlackouts=[{'venue': 'Palafolls', 'day': 0, 'afterTime': '16:00', 'beforeTime': ''}])
    result = _solve(cfg, budget=12)
    report = referee.check(cfg, result['sched'], result['unscheduledGames'])
    assert report['ok'], referee.summary(report)
    assert not result['unscheduledGames']


def _nightly():
    spec = importlib.util.spec_from_file_location('nightly', ROOT / 'tools' / 'nightly.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.slow
def test_awkward_a_has_only_the_known_breaks():
    """Only the kinds of break today's engine also has on this setup: two group
    layouts with no working bracket yet (test_saved_results.py). How many teams
    then miss their games-per-team range depends on the schedule (Windows and
    Linux differ), so the night run's own rule judges it: nothing else breaks."""
    cfg = load_fixture('awkward-a')
    # With one worker the first plan needs a few seconds here; 10 leaves room.
    result = _solve(cfg, budget=10)
    assert not result['unscheduledGames']
    report = referee.check(cfg, result['sched'], [])
    assert set(_broken(report)) == set(KNOWN_BREAKS['awkward-a']), referee.summary(report)
    verdict = _nightly().judge(cfg, result)
    assert verdict['unexpected'] == [], verdict['unexpected']


# ── Place what fits ──────────────────────────────────────────────────────────

def _too_small():
    """24 group games but only 12 court slots before the last day: the group
    games fit only with half of them on the last day, and then not every
    playoff game does."""
    return _small({'dayHours': [{'start': '09:00', 'end': '10:30'}, {'start': '09:00', 'end': '10:30'},
                                {'start': '09:00', 'end': '17:30'}]},
                  sites=[{'name': 'Blanes', 'numCourts': 2}, {'name': 'Palafolls', 'numCourts': 1}])


def _far_too_small():
    """The same with a last day of 09:00 to 12:00: not even the group games all fit."""
    return _small({'dayHours': [{'start': '09:00', 'end': '10:30'}, {'start': '09:00', 'end': '10:30'},
                                {'start': '09:00', 'end': '12:00'}]},
                  sites=[{'name': 'Blanes', 'numCourts': 2}, {'name': 'Palafolls', 'numCourts': 1}])


def test_the_steps_after_the_solve_leave_out_a_division_with_a_game_missing():
    """Place what fits: the setup the steps after the solve get
    (_post_solve_context). One U14 GIRLS group game is missing and only the
    U18 BOYS semi-finals are placed."""
    ctx = scheduler._build_context(_small())
    rr_res = [{'divName': div} for (div, _grp, _a, _b) in ctx['rr_matchups']]
    rr_res.remove({'divName': 'U14 GIRLS'})
    semis = [pg for pg in ctx['po_games'] if pg['divName'] == 'U18 BOYS' and pg.get('type') == 'SF']
    post, missing = CE._post_solve_context(ctx, rr_res, semis)
    assert [d['name'] for d in post['divisions']] == ['U18 BOYS'] and [d['name'] for d in missing] == ['U14 GIRLS']
    # "At most" is counted with the playoff games placed: 3 group games and a
    # semi-final, not the Final or 3rd place that did not fit.
    assert ctx['place_games'][('U18 BOYS', 'A', 1)] == 5 and post['place_games'][('U18 BOYS', 'A', 1)] == 4
    assert post['place_games'][('U18 BOYS', 'A', 3)] == 3
    # The blank-day rotation moves nothing (a slot it frees could take a game left out).
    assert any(ctx['rr_slot_mask'].values()) and not any(post['rr_slot_mask'].values())
    assert [d['name'] for d in ctx['divisions']] == ['U18 BOYS', 'U14 GIRLS']    # the solve's own is unchanged


@pytest.fixture(scope='module')
def fits_result():
    return _solve(_too_small(), budget=6)


@pytest.fixture(scope='module')
def held_result():
    return _solve(_far_too_small(), budget=6)


@pytest.fixture(params=['too small', 'far too small'])
def fits_case(request):
    if request.param == 'too small':
        return _too_small(), request.getfixturevalue('fits_result')
    return _far_too_small(), request.getfixturevalue('held_result')


@pytest.mark.slow
def test_place_what_fits_plays_group_games_on_the_last_day(fits_result):
    """Not every group game fits before the last day: with some of them on the
    last day (before the playoffs) they all fit, and the playoffs get what is
    left."""
    r = fits_result
    assert r['status'] == 'partial' and r['solveInfo']['mode'] == 'place-what-fits'
    last = len(r['sched']['gameDays']) - 1
    days = [day for g, _div, day in iter_sched_games(r['sched']) if not g.get('lbl')]
    assert len(days) == 24 and last in days
    assert r['unscheduledGames'] and all(u.get('lbl') for u in r['unscheduledGames'])
    assert any('do not fit' in w for w in r['warnings'])


@pytest.mark.slow
def test_every_game_left_out_truly_has_no_room(fits_case):
    """Each reason given for a game left out is true. "No free slot": the
    referee tries the game in every free slot and finds none that keeps every
    rule. "Held back": its division has a group game left out."""
    cfg, r = fits_case
    unplaced = r['unscheduledGames']
    assert unplaced and len(unplaced) <= referee.MAX_UNPLACED_TRIED
    assert r['solveInfo']['fill']['cp_status'] == 'OPTIMAL'
    report = referee.check(cfg, r['sched'], unplaced)
    misses = [b for b in report['breaks'] if b['rule'] == 'not_placed']
    assert len(misses) == len(unplaced)
    missing = {u['divName'] for u in unplaced if not u.get('lbl')}
    for u, b in zip(unplaced, misses):
        if u['reason'] == CE.REASON_HELD_BACK:
            assert u.get('lbl') and u['divName'] in missing, u
        else:
            assert u['reason'] in (CE.REASON_GROUP_NO_ROOM, CE.REASON_PLAYOFF_NO_ROOM), u
            assert b['freeSlot'] is None, b['message']


@pytest.mark.slow
def test_place_what_fits_keeps_every_rule_for_what_it_places(fits_case):
    cfg, r = fits_case
    report = referee.check(cfg, r['sched'], r['unscheduledGames'])
    allowed = {'all_group_games', 'not_placed', 'bracket_shape', 'games_per_team'}
    assert set(_broken(report)) <= allowed, referee.summary(report)
    shape = [b['message'] for b in report['breaks'] if b['rule'] == 'bracket_shape']
    assert all('has no playoff games at all' in m for m in shape), shape
    assert report['counts']['main_venue_group_game'] == 0


@pytest.mark.slow
def test_no_team_short_of_games_is_said_to_play_the_most_allowed(fits_case):
    """A day without a game is kept with the reason "maxGamesPerTeam" only for
    a team that truly plays "At most" games (the referee's count of the
    schedule as made), never for a team whose playoff or group games did not
    fit."""
    cfg, r = fits_case
    most = {(t['div'], t['team']): t['most'] for t in referee.games_per_team(cfg, r['sched'])['teams']}
    top = referee.Setup(cfg).max_games
    assert r['sched']['noBlankDayWarnings']
    for w in r['sched']['noBlankDayWarnings']:
        if w.get('reason') == 'maxGamesPerTeam':
            assert most[(w['divName'], w['team'])] >= top, w


@pytest.mark.slow
def test_place_what_fits_holds_back_the_playoffs(held_result):
    r = held_result
    assert r['status'] == 'partial'
    missing = {u['divName'] for u in r['unscheduledGames'] if not u.get('lbl')}
    assert missing
    for g, div, _day in iter_sched_games(r['sched']):
        if g.get('lbl'):
            assert div not in missing, 'a division with group games missing has no playoffs'
    held = [u for u in r['unscheduledGames'] if u.get('lbl') and u['divName'] in missing]
    assert held and all(u['reason'] == CE.REASON_HELD_BACK for u in held)
    # The steps after the solve leave such a division alone: no training
    # games, and its days without a game say why.
    assert not [tg for tg in r['sched']['trainingGames'] if tg['divName'] in missing]
    blanks = [w for w in r['sched']['noBlankDayWarnings'] if w['divName'] in missing]
    assert blanks and all(w['reason'] == CE.BLANK_GROUP_GAMES_MISSING for w in blanks)
    assert any('held back' in w for w in r['warnings'])


# ── A planted bug is caught before the page gets the schedule ────────────────

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv(app_module.ENGINE_SETTING, 'combined')
    flask_app.config['TESTING'] = True
    return flask_app.test_client()


def _double_book(real):
    """The engine's output with one bug planted: a group game of a team moved
    into the slot of another game of that team, on a court free at that time
    (the first such pair, whatever plan the solver found)."""
    def planted(ctx, built, values):
        rr_res, po_res, unscheduled = real(ctx, built, values)
        used = {(x['day'], x['slotIdx'], x['courtIdx']) for x in rr_res + po_res}
        for first in rr_res:
            free = [c for c in range(ctx['num_courts']) if (first['day'], first['slotIdx'], c) not in used]
            other = next((g for g in rr_res if g is not first and g['divName'] == first['divName']
                          and {g['t1'], g['t2']} & {first['t1'], first['t2']}), None)
            if free and other is not None:
                other.update(day=first['day'], slotIdx=first['slotIdx'], time=first['time'],
                             minutes=first['minutes'], courtIdx=free[0], court=ctx['courts'][free[0]]['name'],
                             loc=ctx['courts'][free[0]]['venue'])
                return rr_res, po_res, unscheduled
        raise AssertionError('no game could be double-booked')
    return planted


@pytest.mark.slow
def test_a_planted_bug_in_the_new_engine_is_caught_by_the_rule_check(client, monkeypatch):
    monkeypatch.setattr(CE, 'extract', _double_book(CE.extract))
    cfg = dict(_small(), solverSettings=dict(REPEATABLE, deterministicTime=5), solverTimeLimit=60)
    body = client.post('/api/generate', json=cfg).get_json()
    assert body['engine'] == 'combined'
    counts = {r['id']: r['breaks'] for r in body['check']['rules']}
    assert body['check']['ok'] is False and counts['team_double_booked'] >= 1


# ── The settings of #141 this engine does not have yet ───────────────────────

@pytest.mark.parametrize('setup, named', [
    ({'noMainVenue': True}, 'no main venue'),
    ({'mainVenueGroupGame': 'high-priority'}, 'the group game at the main venue set to High Priority'),
    ({'mainVenueGroupGame': 'off'}, 'the group game at the main venue set to Off'),
    ({'ruleVenueRest': False}, 'venue-change rest off'),
])
def test_generate_stops_for_a_setting_it_does_not_have_yet(setup, named):
    """Story #147 adds these. Until then Generate says so, in plain words,
    instead of making a schedule that ignores them."""
    result = CE.solve_schedule(_small(setup), time_limit=30)
    assert 'sched' not in result and result['status'] == 'NOT_IN_NEW_ENGINE'
    assert named in result['error'] and '#147' in result['error'] and result['stoppedByUser'] is False
    assert result['solveInfo']['stages'] == []


@pytest.mark.parametrize('setup', [{}, {'mainVenueGroupGame': 'mandatory'}, {'lunchBreak': False},
                                   {'ruleRest': False, 'ruleVenueRest': False}])
def test_the_settings_it_follows_are_not_stopped(setup):
    """The defaults, no lunch break (it only changes the time slots) and both
    rest rules off (no rest at all, in both engines)."""
    assert CE.settings_not_here_yet(scheduler._build_context(_small(setup))) == []


@pytest.mark.slow
def test_no_lunch_break_keeps_the_rules():
    """No lunch break (#141) only changes the time slots, which this engine
    reads from the same context: games may start in the lunch hour, and the
    referee (which knows the setting) finds no break."""
    cfg = _small({'lunchBreak': False})
    result = _solve(cfg, budget=12)
    assert not result['unscheduledGames']
    report = referee.check(cfg, result['sched'], [])
    assert report['ok'], referee.summary(report)
    assert '13:30' in result['sched']['daySlots'][0]


# ── The switch ───────────────────────────────────────────────────────────────

def test_the_switch_is_off_by_default(monkeypatch):
    monkeypatch.delenv(app_module.ENGINE_SETTING, raising=False)
    assert app_module.engine_name() == 'today'
    assert app_module._engine() is scheduler.solve_schedule


@pytest.mark.parametrize('value, engine', [('combined', 'combined'), (' Combined ', 'combined'),
                                           ('today', 'today'), ('', 'today'), ('v2', 'today')])
def test_the_switch(monkeypatch, value, engine):
    monkeypatch.setenv(app_module.ENGINE_SETTING, value)
    assert app_module.engine_name() == engine
    assert (app_module._engine() is CE.solve_schedule) == (engine == 'combined')


def test_generate_uses_the_engine_the_switch_names(monkeypatch):
    calls = []

    def fake(name):
        def solve(config, time_limit=0, control=None):
            calls.append(name)
            return {'error': 'stop here', 'status': 'INFEASIBLE'}
        return solve
    monkeypatch.setattr(app_module, 'solve_schedule', fake('today'))
    monkeypatch.setattr(CE, 'solve_schedule', fake('combined'))
    flask_app.config['TESTING'] = True
    c = flask_app.test_client()
    monkeypatch.delenv(app_module.ENGINE_SETTING, raising=False)
    c.post('/api/generate', json=_small())
    monkeypatch.setenv(app_module.ENGINE_SETTING, 'combined')
    c.post('/api/generate', json=_small())
    assert calls == ['today', 'combined']


def test_health_says_which_engine(monkeypatch):
    flask_app.config['TESTING'] = True
    monkeypatch.delenv(app_module.ENGINE_SETTING, raising=False)
    assert flask_app.test_client().get('/api/health').get_json()['engine'] == 'today'
    monkeypatch.setenv(app_module.ENGINE_SETTING, 'combined')
    assert flask_app.test_client().get('/api/health').get_json()['engine'] == 'combined'


def test_the_hosted_copy_gets_the_new_engine():
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    with open(os.path.join(root, '.dockerignore'), encoding='utf-8') as f:
        assert '!combined_engine.py' in f.read().split()


# ── The organiser's buttons (#47) ────────────────────────────────────────────

class _UseAtOnce(SolveControl):
    """An organiser who presses "Use the best so far" as soon as it is
    offered. It notes what the page would see: the phase when the step is
    shown, and each call."""

    def __init__(self, run_id):
        super().__init__(run_id)
        self.shown_in, self.calls = [], []

    def begin_step(self, step, solver, iteration=1, total=None):
        self.shown_in.append(scheduler._progress_state.get('phase'))
        self.calls.append('begin')
        super().begin_step(step, solver, iteration, total)

    def better(self, placed=None):
        self.calls.append('better')
        super().better(placed)
        self.use_best()
        return True

    def end_step(self):
        self.calls.append('end')
        super().end_step()


class _CancelAtOnce(SolveControl):
    def better(self, placed=None):
        super().better(placed)
        self.cancel()
        return True


@pytest.mark.slow
def test_use_the_best_so_far_is_offered_with_the_full_models_first_plan():
    """The step is shown once, with the full model's first plan: never while
    the first two plans are made, so "use it" always means a plan with every
    preference worked on, and the page never says "no schedule yet" while
    there is one."""
    control = _UseAtOnce('r')
    seen, done = [], threading.Event()

    def poll():                                   # what the page sees, every 20 ms
        while not done.is_set():
            snap = control.snapshot()
            if snap['step'] is not None and not snap['found']:
                time.sleep(0.01)                  # begin_step and better are two calls
                snap = control.snapshot()
            seen.append((snap['step'], snap['found']))
            time.sleep(0.02)
    watcher = threading.Thread(target=poll, daemon=True)
    watcher.start()
    try:
        result = _solve(_small(), budget=12, workers=4, control=control)
    finally:
        done.set()
        watcher.join()
    assert control.shown_in == ['New engine: improving every preference...']
    assert control.calls == ['begin', 'better', 'end']
    assert ('playoffs', False) not in seen and (None, False) in seen
    stages = result['solveInfo']['stages']
    assert [st['stage'] for st in stages] == ['place', 'days', 'all']
    assert stages[-1]['shown_to_organiser'] and not stages[-1]['shown_with_plan_in_hand']
    # Every plan of the later stages keeps what the plan before it had.
    assert all(row['rr'] == 24 and row['po'] == 12 for st in stages[1:] for row in st['progress'])
    assert all(row['blank'] <= stages[1]['blank_slacks'] for row in stages[2]['progress'])
    assert not [w for w in result.get('warnings') or [] if w.startswith("This schedule is the new engine's")]
    assert not result['unscheduledGames']
    report = referee.check(_small(), result['sched'], [])
    assert report['ok'], referee.summary(report)


@pytest.mark.slow
def test_cancel():
    result = _solve(_small(), budget=12, control=_CancelAtOnce('r'))
    assert result.get('cancelled') is True and 'sched' not in result


class _FakeSolver:
    def __init__(self):
        self.stopped = 0

    def stop_search(self):
        self.stopped += 1


def _watch(control, report=True):
    built = SimpleNamespace(po_placed=[None] * 12, rr_placed=[], slacks=[])
    solver = _FakeSolver()
    return CE._Watch(built, 24, solver, control, report=report), solver


def test_the_plan_in_hand_is_offered_once():
    control = SolveControl('r')
    watch, solver = _watch(control)
    assert control.snapshot()['step'] is None
    assert watch.offer(12) is False                         # shown; nobody asked to stop
    snap = control.snapshot()
    assert (snap['step'], snap['found'], snap['placed'], snap['total']) == ('playoffs', True, 12, 12)
    assert watch.begun and watch.offered
    assert watch.offer(12) is False and control.snapshot()['betterCount'] == 1
    assert control.use_best() is True and solver.stopped == 1


def test_only_the_full_models_stage_is_shown_to_the_organiser():
    control = SolveControl('r')
    watch, _solver = _watch(control, report=False)
    assert watch.offer(12) is False and control.snapshot()['step'] is None and not watch.begun


def test_the_watchdog_offers_the_plan_in_hand_after_a_long_wait(monkeypatch):
    monkeypatch.setattr(CE, 'OFFER_AFTER_SECONDS', 0)
    control = SolveControl('r')
    watch, solver = _watch(control)
    done = threading.Event()
    guard = threading.Thread(target=CE._watchdog, args=(solver, watch, done, control, None, 12))
    guard.start()
    deadline = time.time() + 10
    while control.snapshot()['step'] is None and time.time() < deadline:
        time.sleep(0.05)
    done.set()
    guard.join()
    snap = control.snapshot()
    assert snap['step'] == 'playoffs' and snap['found'] and watch.offered and solver.stopped == 0


def test_the_watchdog_stops_a_cancelled_stage():
    """The first two stages are not shown to SolveControl, so its cancel
    cannot reach their solver: the watchdog stops it."""
    control = SolveControl('r')
    watch, solver = _watch(control, report=False)
    done = threading.Event()
    guard = threading.Thread(target=CE._watchdog, args=(solver, watch, done, control))
    guard.start()
    control.cancel()
    guard.join(timeout=10)
    done.set()
    assert not guard.is_alive() and solver.stopped == 1


def test_the_watchdog_stops_a_first_stage_that_has_gone_quiet():
    watch, solver = _watch(None, report=False)
    watch.last = time.time() - 60
    done = threading.Event()
    guard = threading.Thread(target=CE._watchdog, args=(solver, watch, done, None, 30))
    guard.start()
    guard.join(timeout=10)
    done.set()
    assert not guard.is_alive() and solver.stopped == 1


def test_the_warning_says_which_plan_it_is():
    assert CE.plan_note('all', True, 'FEASIBLE') is None
    used = CE.plan_note('days', True, 'UNKNOWN')
    assert used.startswith("This schedule is the new engine's second plan, with as few days without a game")
    assert 'because you chose "Use the best so far" before the full model had a plan of its own' in used
    first = CE.plan_note('place', False, 'UNKNOWN')
    assert first.startswith("This schedule is the new engine's first plan, which only places the games")
    assert 'because the full model found no plan of its own in the time it had' in first
    assert '(the solver said INFEASIBLE)' in CE.plan_note('days', False, 'INFEASIBLE')


def _stage_without_a_plan(real, which, status, use=False):
    """_solve, but the stage `which` ends with no plan of its own (status),
    after the organiser chose the plan in hand (use)."""
    def fake(ctx, built, time_limit, control, t0, stage='all', **kw):
        if stage != which:
            return real(ctx, built, time_limit, control, t0, stage=stage, **kw)
        if use:
            control.begin_step('playoffs', _FakeSolver(), total=len(built.po_placed))
            control.better(kw['offer'])
            assert control.use_best()
            control.end_step()
        name = {cp_model.INFEASIBLE: 'INFEASIBLE', cp_model.UNKNOWN: 'UNKNOWN'}[status]
        return None, status, {'stage': stage, 'mode': 'strict', 'cp_status': name, 'solve_s': 0.0,
                              'solutions': 0, 'all_placed_at_s': None, 'progress': []}
    return fake


@pytest.mark.slow
@pytest.mark.parametrize('status, use, why', [
    (cp_model.INFEASIBLE, False, 'the full model ended without a plan of its own (the solver said INFEASIBLE)'),
    (cp_model.UNKNOWN, False, 'the full model found no plan of its own in the time it had'),
    (cp_model.UNKNOWN, True, 'you chose "Use the best so far" before the full model had a plan of its own')])
def test_a_full_model_without_a_plan_keeps_the_plan_in_hand(monkeypatch, status, use, why):
    """A plan is never thrown away: the second plan is used, and a warning
    says plainly which plan it is."""
    monkeypatch.setattr(CE, '_solve', _stage_without_a_plan(CE._solve, 'all', status, use))
    result = _solve(_small(), budget=8, control=SolveControl('r'))
    assert [st['stage'] for st in result['solveInfo']['stages']] == ['place', 'days', 'all']
    assert not result['unscheduledGames'] and result['stats']['total'] == 36
    notes = [w for w in result['warnings'] if w.startswith("This schedule is the new engine's second plan")]
    assert len(notes) == 1 and why in notes[0], result['warnings']
    report = referee.check(_small(), result['sched'], [])
    assert report['ok'], referee.summary(report)


@pytest.mark.slow
def test_a_first_plan_without_time_lets_the_next_stage_go_on(monkeypatch):
    """The first stage has only a share of the time: when that is not enough
    for a plan, the next stages (with more time) still run."""
    monkeypatch.setattr(CE, '_solve', _stage_without_a_plan(CE._solve, 'place', cp_model.UNKNOWN))
    result = _solve(_small(), budget=8, control=SolveControl('r'))
    assert [st['stage'] for st in result['solveInfo']['stages']] == ['place', 'days', 'all']
    assert result['status'] == 'optimal' and not result['unscheduledGames']
    assert not [w for w in result.get('warnings') or [] if w.startswith("This schedule is the new engine's")]


@pytest.mark.slow
def test_no_schedule_says_why():
    """No time for any game: the answer the page explains in plain words (#48)."""
    closed = {'start': '09:00', 'end': '08:00'}
    cfg = _small({'dayHours': [closed, closed, closed]})
    result = _solve(cfg, budget=5)
    assert 'error' in result and result['status'] == 'INFEASIBLE'
    assert result['groupGames'] == 24 and result['groupSlots'] == 0
    assert result['stoppedByUser'] is False
