"""Story 3.6, part 2: an unplaced game is checked against every free slot.

First the rule the free-slot search depends on: a Final (or any game played by
the winners or losers of semi-finals) starts only after its semi-finals have
finished. Without it, "this game fits here" could point at a slot before the
semi-finals.

Then the search itself: every unplaced game is tried in every free slot
(court and start time) with the whole referee run again. The break says
either that no free slot keeps every rule, or the first slot that does.
"""
import copy
import json
import pathlib

import referee
from test_referee import DIV, FOUR, SF, A2, A3, bracket_config, bracket_schedule, config, game, rules, schedule

ROOT = pathlib.Path(__file__).resolve().parents[2]
FIXTURES = ROOT / 'tests' / 'fixtures'
FINAL = {'divName': DIV, 'lbl': 'FINAL', 't1': '', 't2': ''}
THIRD = {'divName': DIV, 'lbl': '3rd Place', 't1': '', 't2': ''}


def unplaced_breaks(report):
    return [b for b in report['breaks'] if b['rule'] == 'not_placed']


# ── the playoff order ──────────────────────────────────────────────────────────

def test_final_and_third_place_before_their_semi_finals():
    # Long enough apart for the rest rules, but in the wrong order.
    day2 = [game('', '', '09:00', lbl='FINAL'), game('', '', '09:00', court='Blanes Court 2', lbl='3rd Place'),
            game('1st Group A', '2nd Group B', '14:30', lbl='SF 1'),
            game('1st Group B', '2nd Group A', '14:30', court='Blanes Court 2', lbl='SF 2')]
    report = referee.check(bracket_config(), bracket_schedule(day2))
    assert rules(report) == {'playoff_order'}
    assert report['counts']['playoff_order'] == 4          # each game, against each of its two semi-finals
    first = report['breaks'][0]['message']
    assert first.startswith('FINAL: ? vs ? [U14 BOYS] (day 2, 09:00) starts before SF 1')
    assert '(day 2, 14:30) has finished' in first


def test_final_while_a_semi_final_is_still_being_played():
    # The other semi-final ends in time, this one does not.
    day2 = [game('1st Group A', '2nd Group B', '09:00', lbl='SF 1'),
            game('1st Group B', '2nd Group A', '14:30', court='Blanes Court 2', lbl='SF 2'),
            game('', '', '12:00', lbl='FINAL')]
    report = referee.check(bracket_config(), bracket_schedule(day2))
    order = [b for b in report['breaks'] if b['rule'] == 'playoff_order']
    assert len(order) == 1 and 'SF 2' in order[0]['message']


def test_final_at_the_same_time_as_its_semi_finals():
    day2 = [game('1st Group A', '2nd Group B', '09:00', lbl='SF 1'),
            game('1st Group B', '2nd Group A', '09:00', court='Blanes Court 2', lbl='SF 2'),
            game('', '', '09:00', court='Pineda', lbl='FINAL')]
    assert 'playoff_order' in rules(referee.check(bracket_config(), bracket_schedule(day2)))


def test_final_after_its_semi_finals_keeps_the_rule():
    day2 = SF + [game('', '', '12:00', lbl='FINAL'), game('', '', '12:00', court='Blanes Court 2', lbl='3rd Place')]
    assert referee.check(bracket_config(), bracket_schedule(day2))['counts']['playoff_order'] == 0


def test_named_playoff_games_have_no_semi_finals_to_wait_for():
    # After seeding (or for 1st Group A vs 1st Group B) the teams are known.
    day2 = [game('1st Group A', '1st Group B', '09:00', lbl='FINAL'),
            game('2nd Group A', '2nd Group B', '09:00', court='Blanes Court 2', lbl='3rd Place')]
    assert referee.check(bracket_config(), bracket_schedule(day2))['ok']


# ── an unplaced game, tried in every free slot ─────────────────────────────────

def test_an_unplaced_final_that_fits_says_where():
    day2 = SF + [game('', '', '12:00', court='Blanes Court 2', lbl='3rd Place')]
    report = referee.check(bracket_config(), bracket_schedule(day2), unscheduled=[FINAL])
    assert rules(report) == {'not_placed'}
    b = unplaced_breaks(report)[0]
    # Day 1 is before the semi-finals; 09:00 is during them; 10:30 is too soon after them.
    assert b['freeSlot'] == {'day': 1, 'time': '12:00', 'court': 'Blanes Court 1', 'venue': 'Blanes'}
    assert b['message'] == ('Not placed: FINAL [U14 BOYS], but it fits on day 2 at 12:00 on Blanes Court 1 '
                            '(Blanes) without breaking a rule.')
    assert b['div'] == DIV
    assert '1 unplaced game would fit in a free slot without breaking a rule.' in report['notes']


def test_the_slot_found_really_keeps_every_rule():
    day2 = SF + [game('', '', '12:00', court='Blanes Court 2', lbl='3rd Place')]
    s = bracket_schedule(day2)
    found = unplaced_breaks(referee.check(bracket_config(), s, unscheduled=[FINAL]))[0]['freeSlot']
    s['gameDays'][found['day']]['divs'][0]['groups'][DIV + ' — Playoffs']['games'].append(
        game('', '', found['time'], court=found['court'], lbl='FINAL'))
    report = referee.check(bracket_config(), s)
    assert report['ok'], referee.summary(report)


def test_no_free_slot_keeps_every_rule():
    # Day 2 ends at 10:30, straight after the semi-finals: the Final and the 3rd
    # place game cannot be played after them with enough rest.
    cfg = bracket_config()
    cfg['setupFields']['dayHours'][1]['end'] = '10:30'
    report = referee.check(cfg, bracket_schedule(list(SF)), unscheduled=[FINAL, THIRD])
    breaks = unplaced_breaks(report)
    assert [b['freeSlot'] for b in breaks] == [None, None]
    # Free slots: day 1 has 3 courts x 7 start times, less the 2 group games at
    # 09:00 (19); day 2 has Pineda at 09:00 and all 3 courts at 10:30 (4).
    assert [b['freeSlotsTried'] for b in breaks] == [23, 23]
    assert breaks[0]['message'] == 'Not placed: FINAL [U14 BOYS]. None of the 23 free slots keeps every rule.'
    assert not any('would fit' in n for n in report['notes'])


def test_with_no_free_court_at_all():
    cfg = config(nDays=1)
    cfg['sites'] = [{'name': 'Blanes', 'numCourts': 1}]
    cfg['setupFields']['dayHours'] = [{'start': '09:00', 'end': '10:30'}]
    s = schedule(day1=[game('U14 BOYS A1', A2, '09:00'), game('U14 BOYS A1', A3, '10:30')], day2=[])
    s['gameDays'] = s['gameDays'][:1]
    s['courts'] = [{'court': 'Blanes Court 1', 'loc': 'Blanes'}]
    report = referee.check(cfg, s, unscheduled=[{'divName': DIV, 't1': A2, 't2': A3}])
    b = unplaced_breaks(report)[0]
    assert b['freeSlotsTried'] == 0 and b['freeSlot'] is None
    assert b['message'].endswith('There is no free slot (court and time) at all.')


def test_an_unplaced_group_game_from_the_page():
    # The page's own scheduler writes `div` and `group`, and lbl null.
    day1 = [game('U14 BOYS A1', A2, '09:00'), game('U14 BOYS A1', A3, '12:00')]
    u = {'div': DIV, 'group': DIV + ' Group A', 't1': A2, 't2': A3, 'lbl': None}
    b = unplaced_breaks(referee.check(config(), schedule(day1=day1), unscheduled=[u]))[0]
    # Earlier slots clash with A2's or A3's game or leave too little rest.
    assert b['freeSlot'] == {'day': 0, 'time': '16:00', 'court': 'Blanes Court 1', 'venue': 'Blanes'}
    assert b['message'].startswith('Not placed: U14 BOYS A2 vs U14 BOYS A3 [U14 BOYS], but it fits on day 1 at 16:00')


def test_a_slot_that_only_a_barred_venue_offers_is_not_offered():
    # Only Pineda is free after the semi-finals, and the division may not play there.
    cfg = bracket_config()
    cfg['venueRules'] = [{'divName': DIV, 'venues': ['Blanes'], 'mode': 'mandatory'}]
    s = bracket_schedule(list(SF))
    s['trainingGames'] = [{'divName': 'Guests', 'day': 1, 'time': t, 'court': c, 'loc': 'Blanes',
                           't1': 'Guest 1', 't2': 'Guest 2'}
                          for t in ('10:30', '12:00', '14:30', '16:00', '17:30', '19:00')
                          for c in ('Blanes Court 1', 'Blanes Court 2')]
    assert referee.check(cfg, s)['ok']
    report = referee.check(cfg, s, unscheduled=[FINAL])
    b = unplaced_breaks(report)[0]
    assert b['freeSlot'] is None
    assert rules(report) == {'not_placed'}


def test_a_game_of_a_division_that_is_not_in_the_setup():
    report = referee.check(config(), schedule(), unscheduled=[{'divName': 'U99', 'lbl': 'FINAL'}])
    b = unplaced_breaks(report)[0]
    assert b['freeSlotsTried'] is None and b['freeSlot'] is None
    assert 'is not in the setup, so no slot was tried' in b['message']


def test_beyond_the_limit_unplaced_games_are_listed_without_trying(monkeypatch):
    monkeypatch.setattr(referee, 'MAX_UNPLACED_TRIED', 1)
    day2 = list(SF)
    report = referee.check(bracket_config(), bracket_schedule(day2), unscheduled=[FINAL, THIRD])
    first, second = unplaced_breaks(report)
    assert first['freeSlotsTried'] is not None
    assert second['freeSlotsTried'] is None and second['message'] == 'Not placed: 3rd Place [U14 BOYS].'
    assert 'Only the first 1 of 2 unplaced games were tried in the free slots.' in report['notes']


# ── on a real solver result ────────────────────────────────────────────────────

def _awkward():
    with open(FIXTURES / 'awkward-a.config.json', encoding='utf-8') as f:
        cfg = json.load(f)
    with open(FIXTURES / 'results' / 'awkward-a.result.json', encoding='utf-8') as f:
        res = json.load(f)
    return cfg, res['sched']


def _take_out(sched, div, lbl):
    """Remove one playoff game from a schedule; return it."""
    for day in sched['gameDays']:
        for d in day['divs']:
            if d['name'] != div:
                continue
            for grp in (d.get('groups') or {}).values():
                for g in grp['games']:
                    if g.get('lbl') == lbl:
                        grp['games'].remove(g)
                        return g
    raise AssertionError('%s %s not found' % (div, lbl))


def test_a_final_taken_out_of_a_solver_schedule_fits_back():
    cfg, sched = _awkward()
    base = referee.check(cfg, sched)
    # Every awkward-a division has a known bracket problem (story 3.8); the one
    # in U16 BOYS is in its 9th-12th bracket, away from the Final.
    div = 'U16 BOYS'
    assert not [b for b in base['breaks'] if b['div'] == div and 'FINAL' in b['message']]
    s = copy.deepcopy(sched)
    taken = _take_out(s, div, 'FINAL')
    report = referee.check(cfg, s, unscheduled=[{'divName': div, 'lbl': 'FINAL', 't1': taken.get('t1', ''),
                                                 't2': taken.get('t2', '')}])
    b = unplaced_breaks(report)[0]
    assert b['freeSlot'] is not None, b['message']
    # Put it where the referee says: nothing new may break.
    found = b['freeSlot']
    divs = s['gameDays'][found['day']]['divs']
    entry = next((d for d in divs if d['name'] == div), None)
    if entry is None:
        entry = {'name': div, 'groups': {}}
        divs.append(entry)
    entry.setdefault('groups', {}).setdefault('placed back', {'games': []})['games'].append(
        dict(taken, time=found['time'], court=found['court'], loc=found['venue']))
    again = referee.check(cfg, s)
    assert again['stats']['games'] == base['stats']['games']
    assert again['counts'] == base['counts'], referee.summary(again)
