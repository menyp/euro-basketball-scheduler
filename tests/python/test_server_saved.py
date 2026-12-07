"""Story 2.8: server tests on a saved schedule. Nothing is solved.

The saved run of awkward-a (tests/fixtures/results/) is replayed: the two
solver phases return what they returned when the result was saved, and
CP-SAT itself is switched off. Everything else runs for real: building the
setup, assembling the schedule, blank-day rotation, training games, the
validator, the health report and the API routes.

The validate and health-report requests are the exact request the page
sends (saved by tests/flow-tests.js), so the page and the server are
tested against each other.
"""
import copy
import importlib.util
import json
import pathlib

import pytest
from ortools.sat.python import cp_model

import referee
import scheduler
from app import app as flask_app
from test_saved_results import KNOWN_BREAKS

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location('save_solver_result', ROOT / 'tools' / 'save_solver_result.py')
ssr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ssr)

NAME = 'awkward-a'
KNOWN = KNOWN_BREAKS[NAME]   # the two layouts with no working bracket yet (story 3.8, #51)
# The tests below run one step after the solve on its own. How many games a
# team plays depends on every step, so they switch the 4-game minimum off
# (minGamesPerTeam 0: no training games for it, and no check of it); the
# 5-game maximum is still checked. The whole run is checked in
# test_saved_results.py and test_check_every_result.py.
KNOWN_ONE_STEP = {rule: n for rule, n in KNOWN.items() if rule != 'games_per_team'}
# What the validator says about the unchanged schedule: nothing. Before #51
# the U12 MIXED semi-finals paired the same two group winners twice, which
# showed up as a team in two games at once and short rest.
KNOWN_VALIDATE_FAILS = {}
HEALTH_RULES = {'Blanes saturation', 'Rest fairness', 'Early-slot preference',
                'Back-to-back older divisions', 'Finals-day atmosphere', 'Shuttle balance'}


@pytest.fixture
def client():
    flask_app.config['TESTING'] = True
    return flask_app.test_client()


def _config(**extra):
    cfg = dict(ssr.load(NAME), solverSettings=ssr.SETTINGS)
    cfg.update(extra)
    return cfg


def _one_step_config(**extra):
    cfg = _config(**extra)
    cfg['setupFields'] = dict(cfg['setupFields'], minGamesPerTeam=0)
    return cfg


def _validate_request():
    path = ssr.RESULTS / (NAME + '.validate-request.json')
    return json.loads(path.read_text(encoding='utf-8'))


def _assembled(cfg):
    """The schedule as the solver phases left it, before the post-solve steps."""
    ctx = scheduler._build_context(cfg)
    outputs = ssr.phase_outputs(NAME)
    assert [len(o) for o in outputs] == [4, 4], 'expected one phase 1 and one phase 2 run'
    return scheduler._assemble_sched(outputs[0][0], outputs[1][0], [], ctx, cfg), ctx


def _breaks(cfg, sched):
    report = referee.check(cfg, sched, [])
    return {rule: n for rule, n in report['counts'].items() if n}, report


def _taken(sched):
    """(day, time, court) of every placed game, both shapes."""
    out = set()
    for di, day in enumerate(sched.get('gameDays') or []):
        for d in day['divs']:
            games = [g for gk in (d.get('groups') or {}) for g in d['groups'][gk]['games']] + (d.get('games') or [])
            out |= {(di, g['time'], g['court']) for g in games}
    return out


def _group_pairs(sched):
    pairs = []
    for day in sched.get('gameDays') or []:
        for d in day['divs']:
            for gk, grp in (d.get('groups') or {}).items():
                pairs += [(gk, tuple(sorted((g['t1'], g['t2'])))) for g in grp['games'] if not g.get('lbl')]
    return sorted(pairs)


# ── The API routes, end to end ───────────────────────────────────────────────

def test_generate_route_rebuilds_the_saved_result_without_solving(client):
    with ssr.replay(scheduler, ssr.load_phases(NAME)) as unused:
        resp = client.post('/api/generate', json=_config())
    assert resp.status_code == 200
    assert not unused, 'the route did not use the whole recorded run'
    assert resp.get_json() == ssr.load_result(NAME)


def test_generate_route_reports_a_failed_solve(client):
    infeasible = [{'phase': 1, 'rr_result': [], 'rr_occupied': [], 'nbd_violations': [],
                   'status': int(cp_model.INFEASIBLE)}]
    with ssr.replay(scheduler, infeasible):
        resp = client.post('/api/generate', json=_config())
    assert resp.status_code == 422
    body = resp.get_json()
    assert body['status'] == 'INFEASIBLE' and 'error' in body
    # The numbers the page's plain-words message uses (#48).
    assert isinstance(body['groupGames'], int) and body['groupGames'] > 0
    assert isinstance(body['groupSlots'], int) and body['groupSlots'] > 0
    assert f"{body['groupGames']} RR games, {body['groupSlots']} court-slots open to them" in body['error']


def test_validate_route_on_the_request_the_page_sends(client):
    resp = client.post('/api/validate', json=_validate_request())
    assert resp.status_code == 200
    body = resp.get_json()
    fails = {c['rule']: len(c['violations']) for c in body['checks'] if not c['passed']}
    assert fails == KNOWN_VALIDATE_FAILS
    assert body['valid'] is True
    assert body['health']['pct'] == 100       # the Excel file was not changed


def _rr_games(req):
    return [g for g in req['games'] if not g['lbl']]


def test_validate_route_catches_a_court_double_booking(client):
    req = _validate_request()
    a, b = next((a, b) for a in _rr_games(req) for b in _rr_games(req)
                if a['day'] == b['day'] and a['time'] != b['time']
                and not {a['t1'], a['t2']} & {b['t1'], b['t2']})
    a['time'], a['court'], a['loc'] = b['time'], b['court'], b['loc']
    body = client.post('/api/validate', json=req).get_json()
    court = next(c for c in body['checks'] if c['rule'] == 'No court double-booked')
    assert not court['passed'] and any(b['court'] in v for v in court['violations'])


def test_validate_route_catches_a_team_double_booking(client):
    req = _validate_request()
    a, b = next((a, b) for a in _rr_games(req) for b in _rr_games(req)
                if a is not b and a['day'] == b['day'] and a['time'] != b['time']
                and a['t1'] in (b['t1'], b['t2']))
    a['time'] = b['time']
    body = client.post('/api/validate', json=req).get_json()
    team = next(c for c in body['checks'] if c['rule'] == 'No team double-booked')
    assert len(team['violations']) > KNOWN_VALIDATE_FAILS.get('No team double-booked', 0)
    assert any(a['t1'].lower() in v.lower() for v in team['violations'])


def test_health_report_route_on_the_request_the_page_sends(client):
    req = _validate_request()
    resp = client.post('/api/health-report', json={'config': req['config'], 'games': req['games']})
    assert resp.status_code == 200
    metrics = {m['rule']: m for m in resp.get_json()['metrics']}
    assert set(metrics) == HEALTH_RULES
    # Blanes saturation, counted independently from the games sent.
    sat = metrics['Blanes saturation']['divisions']
    assert sum(d['total'] for d in sat) == len(req['games'])
    assert sum(d['at_main'] for d in sat) == sum(1 for g in req['games'] if g['loc'].lower() == 'blanes')
    assert {d['div'] for d in sat} == {d['name'] for d in req['config']['divisions']}


# ── The steps after the solver ───────────────────────────────────────────────

def test_blank_day_training_games_follow_every_rule():
    cfg = _one_step_config()
    asm, ctx = _assembled(cfg)
    blanks = scheduler._detect_blank_days(asm, ctx['divisions'], ctx['n_days'])
    scheduler._rotate_structural_blanks(asm, blanks, ctx)
    blanks = scheduler._detect_blank_days(asm, ctx['divisions'], ctx['n_days'])
    training, left = scheduler._place_training_games(asm, blanks, ctx)
    assert len(training) == 8 and left == []
    blank = {(b['divName'], b['team'], b['day']) for b in blanks}
    taken = _taken(asm['sched'])
    teams = {d['name']: set(d['teams']) for d in cfg['divisions']}
    seen = set()
    for tg in training:
        for team in (tg['t1'], tg['t2']):
            if team == 'TBD':          # a blank with no partner: the organiser picks the opponent
                continue
            assert team in teams[tg['divName']], tg
            assert (tg['divName'], team, tg['day']) in blank, 'trains on a day it already plays: %s' % tg
        slot = (tg['day'], tg['time'], tg['court'])
        assert slot not in taken and slot not in seen, 'training game on a used court: %s' % tg
        seen.add(slot)
    asm['sched']['trainingGames'] = training
    found, report = _breaks(cfg, asm['sched'])
    assert found == KNOWN_ONE_STEP, referee.summary(report)


def test_blank_day_rotation_moves_a_blank_away_from_a_late_arrival():
    # U12 MIXED Group A has 3 teams over 2 group days, so one team must sit a
    # day out. The solver blanked T05 on day 2. A late arrival for T05 on that
    # day makes T05 a worse choice (fewer slots for its training game), so the
    # rotation hands the blank to another team of the group. T01 then plays
    # twice on day 2 (09:00 at Santa Susanna), so the moved game must keep the
    # rest rules: without its rest checks the rotation picks 10:30 at Blanes.
    late = [{'day': 1, 'notBefore': '10:30', 'teams': [{'div': 'U12 MIXED', 'team': 'U12 MIXED T05'}]}]
    cfg = _one_step_config(teamAvailability=late)
    asm, ctx = _assembled(cfg)
    pairs_before = _group_pairs(asm['sched'])
    blanks = scheduler._detect_blank_days(asm, ctx['divisions'], ctx['n_days'])
    assert ('U12 MIXED T05', 1) in [(b['team'], b['day']) for b in blanks if b['divName'] == 'U12 MIXED']
    scheduler._rotate_structural_blanks(asm, blanks, ctx)
    after = scheduler._detect_blank_days(asm, ctx['divisions'], ctx['n_days'])
    u12 = [(b['team'], b['day']) for b in after if b['divName'] == 'U12 MIXED']
    assert len(u12) == 1 and u12[0] != ('U12 MIXED T05', 1)
    assert _group_pairs(asm['sched']) == pairs_before, 'a group game was lost or duplicated'
    found, report = _breaks(cfg, asm['sched'])
    assert found == KNOWN_ONE_STEP, referee.summary(report)      # includes the late-arrival rule


@pytest.mark.parametrize('venue', ['Blanes', 'Palafolls', 'Pineda'])
def test_requested_training_game_goes_to_the_preferred_venue(venue):
    req = [{'divName': 'U14 GIRLS', 't1': 'U14 GIRLS T01', 't2': 'TBD', 'preferredVenue': venue, 'day': 'last'}]
    cfg = _one_step_config(requiredTrainingGames=req)
    asm, ctx = _assembled(cfg)
    placed = scheduler._place_required_training_games(asm, ctx)
    assert len(placed) == 1
    tg = placed[0]
    assert (tg['day'], tg['loc'], tg['t1'], tg['t2']) == (ctx['n_days'] - 1, venue, 'U14 GIRLS T01', 'TBD')
    assert (tg['day'], tg['time'], tg['court']) not in _taken(asm['sched'])
    asm['sched']['trainingGames'] = placed
    found, report = _breaks(cfg, asm['sched'])
    assert found == KNOWN_ONE_STEP, referee.summary(report)


def test_requested_training_game_avoids_a_blacked_out_venue():
    req = [{'divName': 'U14 GIRLS', 't1': 'U14 GIRLS T01', 't2': 'TBD', 'preferredVenue': 'Pineda', 'day': 'last'}]
    blackout = [{'venue': 'Pineda', 'day': 2, 'afterTime': '08:00', 'beforeTime': ''}]
    cfg = _one_step_config(requiredTrainingGames=req, venueBlackouts=blackout)
    asm, ctx = _assembled(cfg)
    placed = scheduler._place_required_training_games(asm, ctx)
    assert len(placed) == 1 and placed[0]['loc'] != 'Pineda' and placed[0]['day'] == ctx['n_days'] - 1
    asm['sched']['trainingGames'] = placed
    found, report = _breaks(cfg, asm['sched'])
    assert found == KNOWN_ONE_STEP, referee.summary(report)      # includes the blackout rule


def test_requested_training_games_are_placed_with_the_no_blank_day_rule_off():
    req = [{'divName': 'U14 GIRLS', 't1': 'U14 GIRLS T01', 't2': 'TBD', 'preferredVenue': 'Blanes', 'day': 'last'}]
    cfg = _one_step_config(requiredTrainingGames=req)
    cfg['setupFields'] = dict(cfg['setupFields'], ruleNoBlankDay=False)
    asm, ctx = _assembled(cfg)
    out = scheduler._apply_no_blank_day_check(copy.deepcopy(asm), ctx)
    assert [(t['t1'], t['loc']) for t in out['sched']['trainingGames']] == [('U14 GIRLS T01', 'Blanes')]
    assert 'noBlankDayWarnings' not in out['sched']
