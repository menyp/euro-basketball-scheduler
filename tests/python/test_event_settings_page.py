"""Event settings, part 1: the screen (#58).

Since #58 the page always sends four settings it did not send before:
busSeats (the bus size Generate plans with), noMainVenue, mainVenueGroupGame
and lunchBreak. At their defaults (55, no, 'mandatory', yes) they are the
rules as they were, so the solver must be asked exactly the same thing: for
every test setup, a config with the defaults written out gives the same
solver input as the same config without them. Fast: the solver's context.
Slow: the CP-SAT model itself (the solver-input fingerprint, against the
baseline in tests/fixtures/fingerprints.json).

With shuttles or zones off the page sends no zones, people counts or zone
rules (teamZones, teamPax, zoneVenueRules all empty), so the engine has no
shuttle balance to make, whatever the bus size.
"""
import copy
import importlib.util
import json
import pathlib

import pytest

import scheduler
from helpers import make_config, make_division

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location('solver_fingerprint', ROOT / 'tools' / 'solver_fingerprint.py')
fp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fp)

# What the page sends with every new setting at its default (index.html,
# _buildSolverConfig and _setupKey's EVENT_SETTING_DEFAULTS).
PAGE_DEFAULTS = {'busSeats': 55, 'noMainVenue': False, 'mainVenueGroupGame': 'mandatory', 'lunchBreak': True}


def _with_defaults(cfg):
    """The config as the page sends it now: a setting the setup already has
    (no-main-venue has noMainVenue) is kept as it is."""
    out = copy.deepcopy(cfg)
    for key, value in PAGE_DEFAULTS.items():
        out['setupFields'].setdefault(key, value)
    return out


def _solver_context(cfg):
    ctx = scheduler._build_context(copy.deepcopy(cfg))
    ctx.pop('config')          # the request itself, which of course differs
    return ctx


def _baseline():
    with open(fp.BASELINE, encoding='utf-8') as f:
        return json.load(f)['fixtures']


def test_the_page_defaults_are_the_engine_defaults():
    """The page and the engine agree on the default of every new setting."""
    cfg = make_config([make_division('U14 BOYS', [3, 3])])
    ctx = scheduler._build_context(copy.deepcopy(cfg))
    assert (ctx['bus_seats'], ctx['has_main_venue'], ctx['main_group_game'], ctx['lunch_break']) == (55, True, 'mandatory', True)
    assert _solver_context(_with_defaults(cfg)) == _solver_context(cfg)


@pytest.mark.parametrize('name', fp.fixture_names())
def test_explicit_defaults_give_the_same_solver_context(name):
    cfg = fp._load(name)
    assert _solver_context(_with_defaults(cfg)) == _solver_context(cfg)


@pytest.mark.slow
@pytest.mark.parametrize('name', sorted(_baseline()))
def test_explicit_defaults_give_the_same_model(name):
    """The same CP-SAT model as the baseline (phase 1, and phase 2 where it is
    fingerprinted): the defaults the page now sends change nothing."""
    expected = _baseline()[name]
    cfg = _with_defaults(fp._load(name))
    assert fp.fingerprint(cfg) == expected['phase1'], name
    if 'phase2' in expected:
        assert fp.fingerprint_phase2(cfg, fp.load_phase1(name)) == expected['phase2'], name


def _with_shuttles():
    """sample-default with white and black teams, people counts and a zone
    rule: the shuttle balance the bus size is for."""
    cfg = fp._load('sample-default')
    zones, pax = [], []
    for d in cfg['divisions']:
        for i, team in enumerate(d['teams']):
            zones.append({'div': d['name'], 'team': team, 'zone': 'white' if i % 2 else 'black'})
            pax.append({'div': d['name'], 'team': team, 'pax': 18 + (i % 4) * 6})
    cfg['teamZones'], cfg['teamPax'] = zones, pax
    cfg['zoneVenueRules'] = [{'zone': 'black', 'venues': ['Pineda'], 'mode': 'high-priority'}]
    return cfg


def test_the_bus_size_reaches_the_solver_only_with_zones():
    cfg = _with_shuttles()
    ctx = _solver_context(cfg)
    assert ctx['bus_seats'] == 55 and ctx['team_zone'] and ctx['team_pax']
    assert _solver_context(_with_defaults(cfg)) == ctx
    smaller = _with_defaults(cfg)
    smaller['setupFields']['busSeats'] = 40
    assert _solver_context(smaller)['bus_seats'] == 40


def test_zones_off_sends_no_shuttle_balance():
    """Shuttles or zones off: the page sends the three lists empty. The
    engine then has no zone for any team, so nothing to balance, and the
    bus size no longer matters."""
    off = _with_defaults(_with_shuttles())
    off['teamZones'], off['teamPax'], off['zoneVenueRules'] = [], [], []
    ctx = _solver_context(off)
    assert ctx['team_zone'] == {} and ctx['team_pax'] == {}
    other_bus = copy.deepcopy(off)
    other_bus['setupFields']['busSeats'] = 12
    without = _solver_context(other_bus)
    without.pop('bus_seats')
    ctx.pop('bus_seats')
    assert without == ctx


@pytest.mark.slow
def test_the_bus_size_changes_the_model_with_zones_and_not_without():
    """The fingerprint notices the bus size when there is a shuttle balance
    to make, and only then: with zones off the model is the one without any
    shuttle data, for any bus size."""
    cfg = _with_defaults(_with_shuttles())
    base = fp.fingerprint(cfg)
    assert fp.fingerprint(fp._load('sample-default')) == _baseline()['sample-default']['phase1']
    assert fp.fingerprint(_with_defaults(_with_shuttles())) == base   # repeatable
    cfg['setupFields']['busSeats'] = 40
    assert fp.fingerprint(cfg) != base
    for bus in (12, 55):
        off = _with_defaults(_with_shuttles())
        off['teamZones'], off['teamPax'], off['zoneVenueRules'] = [], [], []
        off['setupFields']['busSeats'] = bus
        assert fp.fingerprint(off) == _baseline()['sample-default']['phase1']
