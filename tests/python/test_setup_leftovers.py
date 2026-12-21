"""Nothing hidden (#34): Generate uses only what today's setup has.

An entry for a team, division, venue or day the setup does not have (a zone,
a people count or a rule left over from an older file) never changes what the
solver is asked to do, and the server lists it for the panel above Generate
(/api/setup-check), with the same notes as the rule check box.
"""
import copy
import importlib.util
import json
import pathlib

import pytest

from app import app as flask_app
import scheduler

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location('solver_fingerprint', ROOT / 'tools' / 'solver_fingerprint.py')
fp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fp)

GONE_VENUE = 'Nowhere Hall'


def _gone(cfg):
    div = cfg['divisions'][1]['name']
    return [{'div': div, 'team': 'OLD CLUB (ENG)'}, {'div': 'U19 BOYS', 'team': 'OLD CLUB 2 (ENG)'}]


def plant(cfg):
    """The setup plus one leftover of every kind, none of which matches it."""
    c = copy.deepcopy(cfg)
    gone = _gone(c)
    real = {'div': c['divisions'][1]['name'], 'team': c['divisions'][1]['teams'][0]}
    n_days = int((c.get('setupFields') or {}).get('nDays') or 3)
    c['teamZones'] = list(c.get('teamZones') or []) + [dict(g, zone='white') for g in gone]
    c['teamPax'] = list(c.get('teamPax') or []) + [dict(g, pax=30) for g in gone]
    c['venueRules'] = list(c.get('venueRules') or []) + [
        {'divName': 'U19 BOYS', 'venues': [GONE_VENUE], 'mode': 'mandatory'},
        {'divName': 'U19 BOYS', 'prio': 'blanes-only'}]
    c['teamVenueRules'] = list(c.get('teamVenueRules') or []) + [
        {'teams': gone, 'venues': [GONE_VENUE], 'mode': 'mandatory'},
        {'teams': [real], 'venues': [GONE_VENUE], 'mode': 'mandatory'}]
    c['zoneVenueRules'] = list(c.get('zoneVenueRules') or []) + [
        {'zone': 'white', 'venues': [GONE_VENUE], 'mode': 'mandatory'}]
    c['venueBlackouts'] = list(c.get('venueBlackouts') or []) + [
        {'venue': GONE_VENUE, 'day': 0, 'afterTime': '', 'beforeTime': '12:00'},
        {'venue': c['sites'][0]['name'], 'day': n_days + 2, 'afterTime': '', 'beforeTime': '12:00'}]
    c['teamAvailability'] = list(c.get('teamAvailability') or []) + [
        {'teams': gone, 'day': 0, 'notBefore': '16:00'},
        {'teams': [real], 'day': n_days + 2, 'notBefore': '16:00'}]
    return c


def with_zones(cfg, zone_of):
    c = copy.deepcopy(cfg)
    c['teamZones'] = []
    i = 0
    for d in c['divisions']:
        for t in d['teams']:
            c['teamZones'].append({'div': d['name'], 'team': t, 'zone': zone_of(i)})
            i += 1
    return c


def add(cfg, key, entry):
    c = copy.deepcopy(cfg)
    c[key] = list(c.get(key) or []) + [entry]
    return c


@pytest.fixture
def client():
    flask_app.config['TESTING'] = True
    return flask_app.test_client()


# ── The server's list ──────────────────────────────────────────────────────────

def test_setup_check_needs_a_setup(client):
    assert client.post('/api/setup-check', json={}).status_code == 400
    assert client.post('/api/setup-check', json={'config': 'x'}).status_code == 400


def test_a_clean_setup_has_no_leftovers(client):
    resp = client.post('/api/setup-check', json={'config': fp._load('sample-default')})
    assert resp.status_code == 200
    assert resp.get_json() == {'leftovers': []}


def test_every_kind_of_leftover_is_listed(client):
    resp = client.post('/api/setup-check', json={'config': plant(fp._load('sample-default'))})
    assert resp.status_code == 200
    items = resp.get_json()['leftovers']
    kinds = {i['kind'] for i in items}
    assert {'teamZone', 'peopleCount', 'venueRule', 'teamVenueRule', 'zoneVenueRule',
            'closedTime', 'lateArrival'} <= kinds
    assert all(isinstance(i['text'], str) and i['text'] for i in items)
    people = [i['text'] for i in items if i['kind'] == 'peopleCount']
    assert len(people) == 2 and all('so that people count does nothing' in t for t in people)


def test_the_rule_check_box_says_the_same_sentences():
    cfg = plant(fp._load('sample-default'))
    ctx = scheduler._build_context(cfg)
    assert scheduler._unmatched_rules(cfg, ctx) == [i['text'] for i in scheduler._unmatched_items(cfg, ctx)]


def test_zones_and_people_counts_are_kept_for_teams_in_the_setup_only():
    cfg = with_zones(fp._load('sample-default'), lambda i: 'white')
    cfg['teamPax'] = [{'div': z['div'], 'team': z['team'], 'pax': 20} for z in cfg['teamZones']]
    ctx = scheduler._build_context(plant(cfg))
    teams = set(ctx['team_div'])
    assert set(ctx['team_zone']) == teams
    assert set(ctx['team_pax']) == teams


# ── What the solver is asked: the same with or without leftovers ─────────────

@pytest.mark.slow
@pytest.mark.parametrize('name', fp.fixture_names())
def test_leftovers_never_change_the_group_stage_model(name):
    cfg = fp._load(name)
    assert fp.fingerprint(plant(cfg)) == fp.fingerprint(cfg)


@pytest.mark.slow
@pytest.mark.parametrize('name', fp.PHASE2)
def test_leftovers_never_change_the_playoff_model(name):
    cfg = fp._load(name)
    phase1 = fp.load_phase1(name)
    assert fp.fingerprint_phase2(plant(cfg), phase1) == fp.fingerprint_phase2(cfg, phase1)


@pytest.mark.slow
def test_a_leftover_people_count_does_not_switch_the_shuttle_balance():
    # Zones but no people counts: the shuttle balance counts teams. One people
    # count left over for a team that is not playing used to switch it to
    # counting seats, where every team without a count weighs nothing.
    cfg = with_zones(fp._load('sample-default'), lambda i: 'white' if i % 2 else 'black')
    gone = {'div': cfg['divisions'][1]['name'], 'team': 'OLD CLUB (ENG)'}
    assert fp.fingerprint(add(cfg, 'teamPax', dict(gone, pax=30))) == fp.fingerprint(cfg)


@pytest.mark.slow
def test_a_leftover_zone_does_not_decide_which_venues_are_balanced():
    # Every team White: no venue needs balancing. A Black zone left over for a
    # team that is not playing used to make every venue need it.
    cfg = with_zones(fp._load('sample-default'), lambda i: 'white')
    gone = {'div': 'U19 BOYS', 'team': 'OLD CLUB (ENG)'}
    assert fp.fingerprint(add(cfg, 'teamZones', dict(gone, zone='black'))) == fp.fingerprint(cfg)


def test_fixtures_have_no_leftovers():
    # The baseline fingerprints are for clean setups; a leftover in a fixture
    # would hide behind them.
    for name in fp.fixture_names():
        cfg = fp._load(name)
        ctx = scheduler._build_context(cfg)
        kinds = [i['kind'] for i in scheduler._unmatched_items(cfg, ctx)]
        assert not [k for k in kinds if k in ('teamZone', 'peopleCount')], name


if __name__ == '__main__':
    print(json.dumps(plant(fp._load('sample-default'))['teamZones'], indent=1))
