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

A switch that is off keeps what was set under it on the page, for when it is
switched on again, and some of it is still sent: the lunch times with lunch
off, the main-venue settings with "No main venue", a team or zone block that
takes in the main venue while every team must play a group game there. The
tests below show the engine does not use any of it: the same solver context
(and, on a small setup, the same CP-SAT model) as without it.
"""
import copy
import importlib.util
import json
import pathlib
import re

import pytest

import scheduler
import test_server_saved as saved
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


def _with_shuttles(name='sample-default', venue='Pineda'):
    """A test setup with white and black teams, people counts and a zone
    rule: the shuttle balance the bus size is for."""
    cfg = fp._load(name)
    zones, pax = [], []
    for d in cfg['divisions']:
        for i, team in enumerate(d['teams']):
            zones.append({'div': d['name'], 'team': team, 'zone': 'white' if i % 2 else 'black'})
            pax.append({'div': d['name'], 'team': team, 'pax': 18 + (i % 4) * 6})
    cfg['teamZones'], cfg['teamPax'] = zones, pax
    cfg['zoneVenueRules'] = [{'zone': 'black', 'venues': [venue], 'mode': 'high-priority'}]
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


# ── The four defaults, as index.html has them ─────────────────────────────────

def test_the_page_defaults_in_index_html_are_the_ones_tested_here():
    """PAGE_DEFAULTS is what index.html sends at the defaults
    (EVENT_SETTING_DEFAULTS, DEFAULT_BUS_SEATS), and the Setup screen starts
    there: the bus size box says 55, "No main venue" is not ticked, lunch is
    on, Mandatory is chosen, shuttles and zones are on."""
    page = (ROOT / 'index.html').read_text(encoding='utf-8')
    bus = re.search(r'var DEFAULT_BUS_SEATS = (\d+);', page)
    assert bus and int(bus.group(1)) == PAGE_DEFAULTS['busSeats']
    m = re.search(r"var EVENT_SETTING_DEFAULTS = \{ busSeats: DEFAULT_BUS_SEATS, noMainVenue: (true|false), "
                  r"mainVenueGroupGame: '([a-z-]+)', lunchBreak: (true|false) \};", page)
    assert m, 'EVENT_SETTING_DEFAULTS has a new shape: update this test'
    assert (m.group(1) == 'true', m.group(2), m.group(3) == 'true') == (
        PAGE_DEFAULTS['noMainVenue'], PAGE_DEFAULTS['mainVenueGroupGame'], PAGE_DEFAULTS['lunchBreak'])

    def ticked(box_id):
        tag = re.search(r'<input type="checkbox" id="%s"[^>]*>' % box_id, page).group(0)
        return bool(re.search(r'\schecked[\s>]', tag))
    assert ticked('noMainVenue') is PAGE_DEFAULTS['noMainVenue']
    assert ticked('lunchBreak') is PAGE_DEFAULTS['lunchBreak']
    assert ticked('shuttlesOn') and ticked('zonesOn')
    box = re.search(r'<input type="number" id="busCapacity"[^>]*\svalue="(\d+)"', page)
    assert box and int(box.group(1)) == PAGE_DEFAULTS['busSeats']
    modes = re.findall(r'<input type="radio" name="mainVenueGroupGame" id="\w+" value="([a-z-]+)"( checked)?>', page)
    assert sorted(v for v, _ in modes) == sorted(scheduler.MAIN_GROUP_GAME_MODES)
    assert [v for v, on in modes if on] == [PAGE_DEFAULTS['mainVenueGroupGame']]


# ── A switch that is off: what it keeps is not used ───────────────────────────

def _sf(cfg, **changes):
    out = copy.deepcopy(cfg)
    out['setupFields'].update(changes)
    return out


def test_lunch_off_ignores_the_lunch_times():
    """4 Days, lunch off: the page keeps the lunch times for when lunch is
    switched on again and still sends them (lS, lE). The engine has no lunch
    window then, and the times change nothing."""
    on = _with_defaults(fp._load('sample-default'))
    off = _sf(on, lunchBreak=False)
    ctx = _solver_context(off)
    assert (ctx['lunch_break'], ctx['lunch_start'], ctx['lunch_end']) == (False, -1, -1)
    for start, end in (('12:00', '15:00'), ('13:00', '13:45'), ('11:15', '16:40')):
        assert _solver_context(_sf(off, lS=start, lE=end)) == ctx, (start, end)
    # The control: with lunch on, the same times do move the day's slots.
    assert _solver_context(_sf(on, lS='12:00', lE='15:00'))['day_slots'] != _solver_context(on)['day_slots']


@pytest.mark.slow
def test_lunch_off_gives_one_model_whatever_the_lunch_times():
    off = _sf(_with_defaults(fp._load('venue-rest-off')), lunchBreak=False)
    base = fp.fingerprint(off)
    assert base != _baseline()['venue-rest-off']['phase1']     # no lunch break is another model
    assert fp.fingerprint(_sf(off, lS='12:00', lE='15:00')) == base


# With no main venue the solver context still carries these, as written, but
# nothing reads them: the main venue's name is read only where there is a
# main venue (has_main_venue), the three modes only where their switch is on
# (all three are off with no main venue), and the second venue only by the
# High Priority choice of those three.
NO_MAIN_VENUE_UNREAD = {'main_venue', 'main_venue_final_mode', 'main_venue_3rd_mode', 'main_venue_sf_mode',
                        'secondary_venue', 'secondary_courts'}
NO_MAIN_VENUE_OFF = {'has_main_venue': False, 'main_group_game': 'off', 'blanes_courts': [],
                     'show_courts': [], 'show_court_divs': set(),
                     'main_venue_final': False, 'main_venue_3rd': False, 'main_venue_sf': False}


def _every_main_venue_setting(cfg):
    """no-main-venue with every main-venue setting set, and away from what
    the fixture has."""
    return _sf(cfg, mainVenue='South Hall', mainVenueGroupGame='high-priority',
               mainVenueFinal=True, mainVenueFinalMode='high-priority',
               mainVenue3rd=True, mainVenue3rdMode='high-priority',
               mainVenueSF=True, mainVenueSFMode='high-priority',
               showCourts=True, showCourtDivs=[d['name'] for d in cfg['divisions']],
               secondaryVenue='East Hall')


def test_no_main_venue_ignores_every_main_venue_setting():
    """3 Venues, "No main venue: all venues are equal": the page keeps the
    main-venue settings (the main venue, the Final / 3rd place / semi-final
    venue rules, the show courts, the second venue, the group-game choice) and
    still sends them. With no main venue none of them is used."""
    base = _with_defaults(fp._load('no-main-venue'))
    ctx = _solver_context(base)
    assert {k: ctx[k] for k in NO_MAIN_VENUE_OFF} == NO_MAIN_VENUE_OFF
    variants = {
        'another main venue': dict(mainVenue='South Hall'),
        'a main venue that is not there': dict(mainVenue='Nowhere'),
        'no Final / 3rd place rule': dict(mainVenueFinal=False, mainVenue3rd=False),
        'semi-finals at the main venue': dict(mainVenueSF=True),
        'show courts off': dict(showCourts=False),
        'group game Off': dict(mainVenueGroupGame='off'),
        'group game High Priority': dict(mainVenueGroupGame='high-priority'),
        'everything at once': None,
    }
    for name, changes in variants.items():
        cfg = _every_main_venue_setting(base) if changes is None else _sf(base, **changes)
        other = _solver_context(cfg)
        assert {k: other[k] for k in NO_MAIN_VENUE_OFF} == NO_MAIN_VENUE_OFF, name
        changed = {k for k in set(ctx) | set(other) if ctx.get(k) != other.get(k)}
        assert changed <= NO_MAIN_VENUE_UNREAD, (name, changed)


def test_no_main_venue_lists_the_settings_it_does_not_use():
    """What is kept and not used is listed by the setup check (the 'mainVenue'
    note the page shows as "Not used: there is no main venue")."""
    cfg = _every_main_venue_setting(_with_defaults(fp._load('no-main-venue')))
    notes = [n['text'] for n in scheduler._unmatched_items(cfg, scheduler._build_context(copy.deepcopy(cfg)))
             if n['kind'] == 'mainVenue']
    assert len(notes) == 1, notes
    for what in ('"every team plays a group game at the main venue" (High Priority)', 'Finals at the main venue',
                 '3rd place games at the main venue', 'semi-finals at the main venue',
                 'the show courts for the Finals of', 'the second venue "East Hall"'):
        assert what in notes[0], what


@pytest.mark.slow
def test_no_main_venue_gives_the_same_model_whatever_the_main_venue_settings():
    expected = _baseline()['no-main-venue']
    cfg = _every_main_venue_setting(_with_defaults(fp._load('no-main-venue')))
    assert fp.fingerprint(cfg) == expected['phase1']
    assert fp.fingerprint_phase2(cfg, fp.load_phase1('no-main-venue')) == expected['phase2']


def _blocks(cfg, venues, mode='mandatory'):
    """A team block for the first team and a zone block for the black zone
    (the first team is black), both on `venues`."""
    out = copy.deepcopy(cfg)
    d = out['divisions'][0]
    out['teamVenueRules'] = [{'teams': [{'div': d['name'], 'team': d['teams'][0]}], 'venues': list(venues),
                              'mode': mode}]
    out['zoneVenueRules'] = [{'zone': 'black', 'venues': list(venues), 'mode': mode}]
    return out


@pytest.mark.parametrize('mode', ['mandatory', 'high-priority'])
def test_a_block_on_the_main_venue_is_not_used_while_every_team_must_play_there(mode):
    """6 Rules, a team or zone block that takes in the main venue while every
    team must play a group game there (Mandatory): the page keeps the main
    venue ticked ("kept, not used") and sends the block as it is. The engine
    leaves the main venue out of it (keep_main_open): the solver context of
    the same block without the main venue. With that rule High Priority or
    Off the block is used as written."""
    cfg = _with_defaults(_with_shuttles())
    key = (cfg['divisions'][0]['name'], cfg['divisions'][0]['teams'][0])
    with_main, without = _blocks(cfg, ['Blanes', 'Pineda'], mode), _blocks(cfg, ['Pineda'], mode)
    assert _solver_context(with_main) == _solver_context(without)
    where = 'team_blocked_courts' if mode == 'mandatory' else 'team_avoided_courts'
    for rule in ('high-priority', 'off'):
        ctx = _solver_context(_sf(with_main, mainVenueGroupGame=rule))
        assert set(ctx['blanes_courts']) <= ctx[where][key], rule
        assert ctx != _solver_context(_sf(without, mainVenueGroupGame=rule)), rule


@pytest.mark.slow
def test_a_block_on_the_main_venue_gives_the_model_without_it_while_every_team_must_play_there():
    cfg = _with_defaults(_with_shuttles('venue-rest-off', 'Hill Court'))
    main = cfg['setupFields']['mainVenue']
    assert main == 'Central Arena'
    assert fp.fingerprint(_blocks(cfg, [main, 'Hill Court'])) == fp.fingerprint(_blocks(cfg, ['Hill Court']))


def test_shuttles_off_sends_the_solver_nothing_about_shuttles():
    """1 Event, shuttles off (zones go with them): the page keeps the zones,
    people counts, zone rules and bus size (here 40), and sends the three
    lists empty and the bus size at 55 (busSeatsToSend). The solver context
    is the one of the same setup with no shuttle data at all."""
    kept = _with_defaults(_with_shuttles())
    kept['setupFields']['busSeats'] = 40
    sent = _with_defaults(_with_shuttles())
    sent['teamZones'], sent['teamPax'], sent['zoneVenueRules'] = [], [], []
    never = _with_defaults(fp._load('sample-default'))
    never['teamZones'], never['teamPax'], never['zoneVenueRules'] = [], [], []
    ctx = _solver_context(sent)
    assert ctx == _solver_context(never) != _solver_context(kept)
    assert (ctx['team_zone'], ctx['team_pax'], ctx['bus_seats']) == ({}, {}, 55)
    assert ctx['shuttle_exempt_venues'] == {c['venue'] for c in ctx['courts']}     # nothing to balance


# ── A required training game asks for the main venue by its name ─────────────

def _required_training_game(**request):
    """Where the required training game of U14 GIRLS T01 goes on awkward-a,
    after the saved solve (no solve here)."""
    req = dict({'divName': 'U14 GIRLS', 't1': 'U14 GIRLS T01', 't2': 'TBD', 'day': 'last'}, **request)
    cfg = saved._one_step_config(requiredTrainingGames=[req])
    asm, ctx = saved._assembled(cfg)
    placed = scheduler._place_required_training_games(asm, ctx)
    assert len(placed) == 1
    asm['sched']['trainingGames'] = placed
    found, report = saved._breaks(cfg, asm['sched'])
    assert found == saved.KNOWN_ONE_STEP, saved.referee.summary(report)
    return {k: placed[0][k] for k in ('day', 'time', 'court', 'loc')}


def test_a_training_game_request_for_no_venue_prefers_none():
    """With no main venue the page asks for the game at no venue
    (preferredVenue ''): no court comes first for its venue, so the game goes
    where the day has most room, as for a venue the setup does not have or a
    request with no venue at all. Asked for at the main venue, it goes there."""
    none = _required_training_game(preferredVenue='')
    assert none == _required_training_game(preferredVenue='No Such Hall') == _required_training_game()
    assert none['loc'] != 'Blanes'
    assert _required_training_game(preferredVenue='Blanes')['loc'] == 'Blanes'


def test_a_training_game_request_prefers_a_renamed_main_venue():
    """The page asks for the main venue by its name (not "Blanes"): a renamed
    main venue gets its games first, and '' (no main venue) puts none first."""
    sites = [{'name': 'Side Hall', 'numCourts': 2}, {'name': 'Costa Hall', 'numCourts': 2}]
    div = make_division('U14 BOYS', [3, 3])

    def placed(preferred, **setup):
        req = {'divName': 'U14 BOYS', 't1': 'U14 BOYS A1', 't2': 'TBD', 'preferredVenue': preferred, 'day': 'last'}
        cfg = make_config([div], sites=sites, setup=dict(minGamesPerTeam=0, **setup), requiredTrainingGames=[req])
        ctx = scheduler._build_context(cfg)
        assert [r['t1'] for r in ctx['required_training_games']] == ['U14 BOYS A1']
        games = scheduler._place_required_training_games({'sched': {}}, ctx)
        assert len(games) == 1
        return games[0]['loc']
    assert placed('Costa Hall', mainVenue='Costa Hall') == 'Costa Hall'
    assert placed('', mainVenue='Costa Hall', noMainVenue=True) == 'Side Hall'    # the first court with room
    assert placed('Blanes', mainVenue='Costa Hall') == 'Side Hall'      # "Blanes" is no venue here
