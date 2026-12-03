"""Story 3.6 (server part): every result is checked before the page gets it.

- /api/generate sends the referee's verdict with every schedule.
- A step after the solve that fails never loses the finished solve.
- Rules that match nothing (a venue, team, division, group or day the setup
  does not have) are listed in every response, so a rule the organiser thinks
  is active but is not can be seen.

Nothing is solved: the recorded solver run of awkward-a is replayed.
"""
import importlib.util
import pathlib

import pytest

import referee
import scheduler
from app import app as flask_app
from helpers import make_config
from test_saved_results import KNOWN_BREAKS

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location('save_solver_result', ROOT / 'tools' / 'save_solver_result.py')
ssr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ssr)

NAME = 'awkward-a'
# awkward-a keeps a venue rule for a division it does not have.
AWKWARD_A_NOTE = 'Venue rule for division "U18 BOYS": there is no division of that name, so the rule does nothing.'


@pytest.fixture
def client():
    flask_app.config['TESTING'] = True
    return flask_app.test_client()


def _config(**extra):
    cfg = dict(ssr.load(NAME), solverSettings=ssr.SETTINGS)
    cfg.update(extra)
    return cfg


def _generate(client, cfg):
    with ssr.replay(scheduler, ssr.load_phases(NAME)):
        return client.post('/api/generate', json=cfg)


# ── The referee's verdict comes with every schedule ──────────────────────────

def test_generate_sends_the_referees_verdict(client):
    body = _generate(client, _config()).get_json()
    check = body['check']
    assert check['ok'] is False
    assert [r['id'] for r in check['rules']] == [rid for rid, _t in referee.RULES]
    assert {r['id']: r['breaks'] for r in check['rules'] if r['breaks']} == KNOWN_BREAKS[NAME]
    assert len(check['breaks']) == sum(KNOWN_BREAKS[NAME].values()) and check['moreBreaks'] == 0
    assert all(b['title'] == referee.RULE_TITLES[b['rule']] for b in check['breaks'])


def test_the_verdict_matches_the_referee_run_on_the_returned_schedule(client):
    body = _generate(client, _config()).get_json()
    report = referee.check(_config(), body['sched'], body.get('unscheduledGames'))
    assert body['check']['breaks'] == report['breaks']


def test_a_failing_check_never_loses_the_schedule(client, monkeypatch):
    def broken(*_a, **_k):
        raise RuntimeError('boom')
    monkeypatch.setattr(referee, 'check', broken)
    resp = _generate(client, _config())
    assert resp.status_code == 200
    body = resp.get_json()
    assert body['sched']['gameDays'] and body['check'] == {'error': 'The rule check could not run: boom'}


# ── A failed step after the solve keeps the solve ────────────────────────────

def test_a_failed_step_after_the_solve_keeps_the_schedule(client, monkeypatch):
    def broken(*_a, **_k):
        raise IndexError('list index out of range')
    monkeypatch.setattr(scheduler, '_apply_no_blank_day_check', broken)
    resp = _generate(client, _config())
    assert resp.status_code == 200
    body = resp.get_json()
    saved = ssr.load_result(NAME)
    assert body['sched']['gameDays'] == saved['sched']['gameDays']     # nothing lost, nothing moved
    assert not body['sched'].get('trainingGames')
    assert len(body['warnings']) == 1 and 'list index out of range' in body['warnings'][0]
    assert body['check']['ok'] is False                                  # still checked


def test_a_step_that_fails_half_way_leaves_no_half_done_changes():
    cfg = _config()
    ctx = scheduler._build_context(cfg)
    outputs = ssr.phase_outputs(NAME)
    assembled = scheduler._assemble_sched(outputs[0][0], outputs[1][0], [], ctx, cfg)
    before = scheduler.json.dumps(assembled, sort_keys=True)
    real = scheduler._apply_no_blank_day_check

    def half_way(asm, c):
        asm['sched']['gameDays'][0]['divs'].pop()      # changes something, then fails
        raise RuntimeError('half way')
    scheduler._apply_no_blank_day_check = half_way
    try:
        out = scheduler._finish(assembled, ctx, cfg)
    finally:
        scheduler._apply_no_blank_day_check = real
    out.pop('warnings')
    out.pop('unmatchedRules')
    assert scheduler.json.dumps(out, sort_keys=True) == before


# ── Rules that match nothing ─────────────────────────────────────────────────

DIV = 'U14 BOYS'
TEAMS = [['A1', 'A2', 'A3', 'A4'], ['B1', 'B2', 'B3', 'B4']]
SITES = [{'name': 'Blanes', 'numCourts': 2}, {'name': 'Pineda', 'numCourts': 1}]


def _small(**extra):
    div = {'name': DIV, 'teams': [t for g in TEAMS for t in g], 'manualGroups': TEAMS}
    return make_config([div], sites=[dict(s) for s in SITES], **extra)


def _notes(cfg):
    return scheduler._unmatched_rules(cfg, scheduler._build_context(cfg))


def _team(t, div=DIV):
    return {'div': div, 'team': t}


@pytest.mark.parametrize('extra, note', [
    ({'venueBlackouts': [{'venue': 'pineda', 'day': 0, 'afterTime': '08:00', 'beforeTime': ''}]},
     'Blackout for "pineda": no venue has exactly that name (did you mean "Pineda"?), so the blackout does nothing.'),
    ({'venueBlackouts': [{'venue': 'Pineda', 'day': '0', 'afterTime': '08:00', 'beforeTime': ''}]},
     'Blackout for "Pineda": its day is written as text ("0"), so the blackout does nothing.'),
    ({'teamAvailability': [{'day': 5, 'notBefore': '12:00', 'teams': [_team('A1')]}]},
     'Late arrival (not before 12:00): day 6 is not a day of this tournament (days 1 to 3), so the rule does nothing.'),
    ({'teamAvailability': [{'day': 0, 'notBefore': '12:00', 'teams': [_team('a1 ')]}]},
     'Late arrival (not before 12:00): "a1" is not a team of U14 BOYS, so the rule does nothing for that entry.'),
    ({'teamVenueRules': [{'teams': [_team('A1', 'U16 BOYS')], 'venues': ['Pineda'], 'mode': 'mandatory'}]},
     'Team venue rule: division "U16 BOYS" does not exist, so the rule does nothing for that entry.'),
    ({'venueRules': [{'divName': DIV, 'venues': ['Blanes', 'Tordera'], 'mode': 'mandatory'}]},
     'Venue rule for U14 BOYS names "Tordera", which is not one of your venues; the rule uses only Blanes.'),
    ({'venueRules': [{'divName': DIV, 'venues': ['Tordera'], 'mode': 'mandatory'}]},
     'Venue rule for U14 BOYS names "Tordera", which is not one of your venues, so the rule does nothing.'),
    ({'zoneVenueRules': [{'zone': 'grey', 'venues': ['Pineda'], 'mode': 'mandatory'}]},
     'Zone venue rule for zone "grey": only the White and Black zones exist, so the rule does nothing.'),
    ({'teamZones': [{'div': DIV, 'team': 'C1', 'zone': 'white'}]},
     'Shuttle zone: "C1" is not a team of U14 BOYS, so that zone setting does nothing.'),
    ({'requiredTrainingGames': [{'divName': DIV, 't1': '4th Group C', 't2': 'TBD'}]},
     'Training game asked for 4th Group C in U14 BOYS: that division has no Group C, so it is not placed.'),
    ({'setup': {'mainVenue': 'Blanez'}},
     'The main venue "Blanez" is not one of your venues, so no game counts as played at the main venue and Finals '
     'cannot be kept there.'),
])
def test_a_rule_that_matches_nothing_is_listed(extra, note):
    assert _notes(_small(**extra)) == [note]


def test_rules_that_match_are_not_listed():
    cfg = _small(
        venueBlackouts=[{'venue': 'Pineda', 'day': 0, 'afterTime': '16:00', 'beforeTime': ''}],
        teamAvailability=[{'day': 1, 'notBefore': '12:00', 'teams': [_team('A1')]}],
        teamVenueRules=[{'teams': [_team('B2')], 'venues': ['Pineda'], 'mode': 'mandatory'}],
        venueRules=[{'divName': DIV, 'venues': ['blanes', 'PINEDA'], 'mode': 'mandatory'}],
        teamZones=[{'div': DIV, 'team': 'A2', 'zone': 'black'}],
        zoneVenueRules=[{'zone': 'Black', 'venues': ['Pineda'], 'mode': 'mandatory'}],
        requiredTrainingGames=[{'divName': DIV, 't1': '4th Group B', 't2': 'TBD'}],
    )
    assert _notes(cfg) == []


def test_a_listed_blackout_is_really_ignored_by_the_solver():
    # The note must tell the truth: the solver does not apply this blackout.
    cfg = _small(venueBlackouts=[{'venue': 'pineda', 'day': 0, 'afterTime': '08:00', 'beforeTime': ''}])
    ctx = scheduler._build_context(cfg)
    pineda = next(i for i, c in enumerate(ctx['courts']) if c['venue'] == 'Pineda')
    assert not scheduler._is_blacked_out(ctx, pineda, 0, 600)
    fixed = _small(venueBlackouts=[{'venue': 'Pineda', 'day': 0, 'afterTime': '08:00', 'beforeTime': ''}])
    assert scheduler._is_blacked_out(scheduler._build_context(fixed), pineda, 0, 600)


def test_every_response_lists_them(client):
    body = _generate(client, _config()).get_json()
    assert body['unmatchedRules'] == [AWKWARD_A_NOTE]
    req = ssr.json.loads((ssr.RESULTS / (NAME + '.validate-request.json')).read_text(encoding='utf-8'))
    assert client.post('/api/validate', json=req).get_json()['unmatchedRules'] == [AWKWARD_A_NOTE]
    health = client.post('/api/health-report', json={'config': req['config'], 'games': req['games']}).get_json()
    assert health['unmatchedRules'] == [AWKWARD_A_NOTE]


def test_a_failed_solve_lists_them_too(client):
    from ortools.sat.python import cp_model
    infeasible = [{'phase': 1, 'rr_result': [], 'rr_occupied': [], 'nbd_violations': [],
                   'status': int(cp_model.INFEASIBLE)}]
    with ssr.replay(scheduler, infeasible):
        body = client.post('/api/generate', json=_config()).get_json()
    assert 'error' in body and body['unmatchedRules'] == [AWKWARD_A_NOTE]
