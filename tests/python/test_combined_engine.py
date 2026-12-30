"""V2.3a (#60): the new engine (combined_engine.py), behind a switch that is off.

- It wants what today's engine wants: every weight is the same number as in
  scheduler.py, checked here so the two cannot drift apart.
- Its schedules keep every hard rule: the referee checks small setups that use
  each rule (venue rules, team blocks and avoids, late arrivals, blackouts,
  zones), and the test setup awkward-a has only the breaks already known for
  today's engine (two group layouts with no working bracket).
- Its preferences work: Finals at the target time, 3rd place one slot earlier,
  show courts, the main venue for older divisions first.
- "Place what fits": when not every group game fits, a division's playoffs
  are held back and every team with a game keeps one at the main venue.
- A planted bug in its output is caught by the referee before the page gets it.
- The switch: off, the server uses today's engine; on, the new one.
- The organiser's buttons (#47): use the best so far, cancel.
"""
import importlib.util
import inspect
import os
import pathlib

import pytest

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


def _solve(cfg, budget=20, limit=90, **kw):
    cfg = dict(cfg, solverSettings=dict(REPEATABLE, deterministicTime=budget))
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
    for line in ('NBD_PH1_WEIGHT = %s' % format(CE.BLANK_DAY_WEIGHT, '_'),
                 'NBD_AGE_PREF = %s' % format(CE.BLANK_DAY_AGE_PREF, '_'),
                 'TEAM_AVOID_WEIGHT = %d' % CE.TEAM_AVOID_WEIGHT,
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
                 'soft += _age_weight(dn) * max(0, m - 540) // 15'):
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
    """24 group games but only 12 court slots before the last day."""
    return _small({'dayHours': [{'start': '09:00', 'end': '10:30'}, {'start': '09:00', 'end': '10:30'},
                                {'start': '09:00', 'end': '17:30'}]},
                  sites=[{'name': 'Blanes', 'numCourts': 2}, {'name': 'Palafolls', 'numCourts': 1}])


@pytest.fixture(scope='module')
def fits_result():
    return _solve(_too_small(), budget=6)


@pytest.mark.slow
def test_place_what_fits_holds_back_the_playoffs(fits_result):
    r = fits_result
    assert r['status'] == 'partial' and r['solveInfo']['mode'] == 'place-what-fits'
    group_missing = {u['divName'] for u in r['unscheduledGames'] if not u.get('lbl')}
    assert group_missing
    for g, div, _day in iter_sched_games(r['sched']):
        if g.get('lbl'):
            assert div not in group_missing, 'a division with group games missing has no playoffs'
    held = [u for u in r['unscheduledGames'] if u.get('lbl')]
    assert held and all(u['reason'].startswith('Held back') for u in held if u['divName'] in group_missing)
    assert any('do not fit' in w for w in r.get('warnings', []))


@pytest.mark.slow
def test_place_what_fits_keeps_every_rule_for_what_it_places(fits_result):
    report = referee.check(_too_small(), fits_result['sched'], fits_result['unscheduledGames'])
    allowed = {'all_group_games', 'not_placed', 'bracket_shape', 'games_per_team'}
    assert set(_broken(report)) <= allowed, referee.summary(report)
    assert report['counts']['main_venue_group_game'] == 0


# ── A planted bug is caught before the page gets the schedule ────────────────

@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv(app_module.ENGINE_SETTING, 'combined')
    flask_app.config['TESTING'] = True
    return flask_app.test_client()


def _double_book(real):
    """The engine's output with one bug planted: a team's second group game
    moved into the slot of its first one, on another court."""
    def planted(ctx, built, values):
        rr_res, po_res, unscheduled = real(ctx, built, values)
        first = rr_res[0]
        for g in rr_res[1:]:
            if g['divName'] == first['divName'] and {g['t1'], g['t2']} & {first['t1'], first['t2']}:
                used = {(x['day'], x['slotIdx'], x['courtIdx']) for x in rr_res + po_res}
                free = [c for c in range(ctx['num_courts']) if (first['day'], first['slotIdx'], c) not in used]
                g.update(day=first['day'], slotIdx=first['slotIdx'], time=first['time'], minutes=first['minutes'],
                         courtIdx=free[0], court=ctx['courts'][free[0]]['name'], loc=ctx['courts'][free[0]]['venue'])
                break
        return rr_res, po_res, unscheduled
    return planted


@pytest.mark.slow
def test_a_planted_bug_in_the_new_engine_is_caught_by_the_rule_check(client, monkeypatch):
    monkeypatch.setattr(CE, 'extract', _double_book(CE.extract))
    cfg = dict(_small(), solverSettings=dict(REPEATABLE, deterministicTime=5), solverTimeLimit=60)
    body = client.post('/api/generate', json=cfg).get_json()
    assert body['engine'] == 'combined'
    counts = {r['id']: r['breaks'] for r in body['check']['rules']}
    assert body['check']['ok'] is False and counts['team_double_booked'] >= 1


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
    """An organiser who presses "Use the best so far" as soon as every game is placed."""

    def better(self, placed=None):
        super().better(placed)
        if placed == self._total:
            self.use_best()
            return True
        return False


class _CancelAtOnce(SolveControl):
    def better(self, placed=None):
        super().better(placed)
        self.cancel()
        return True


@pytest.mark.slow
def test_use_the_best_so_far_during_the_first_plan():
    result = _solve(_small(), budget=12, control=_UseAtOnce('r'))
    assert 'sched' in result
    assert [st['stage'] for st in result['solveInfo']['stages']] == ['place']
    assert not result['unscheduledGames']
    report = referee.check(_small(), result['sched'], [])
    assert report['ok'], referee.summary(report)


@pytest.mark.slow
def test_cancel():
    result = _solve(_small(), budget=12, control=_CancelAtOnce('r'))
    assert result.get('cancelled') is True and 'sched' not in result


@pytest.mark.slow
def test_no_schedule_says_why():
    """No time for group games at all: the answer the page explains in plain words (#48)."""
    closed = {'start': '09:00', 'end': '08:00'}
    cfg = _small({'dayHours': [closed, closed, {'start': '09:00', 'end': '17:30'}]})
    result = _solve(cfg, budget=5)
    assert 'error' in result and result['status'] == 'INFEASIBLE'
    assert result['groupGames'] == 24 and result['groupSlots'] == 0
    assert result['stoppedByUser'] is False
