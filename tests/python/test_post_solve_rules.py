"""Story 3.7: the steps after the solve obey the rules.

After the solver, the server adds training games (games the page asks for,
and fillers for a team with a day without a game) and may move one group game
so that a better-placed team takes a forced day off (the blank-day rotation).
The December 2026 review found these steps skipping rules the solver keeps:
venues, late arrivals, rest before a playoff game the team may reach, one
court one game, the games-per-day limit on a playoff day, the hours kept for
group games, and the main-venue group game.

Each test builds a small schedule shaped like the solver's, runs one step and
asks the referee whether the step added a rule break. The referee follows
every team that could end up in a playoff game ("1st Group A").
"""
import copy

import pytest

import referee
import scheduler
from helpers import make_config

DIV = 'U16 BOYS'
OTHER = 'U12 MIXED'
TWO_GROUPS = [['A1', 'A2', 'A3'], ['B1', 'B2', 'B3']]
BLANES_PALAFOLLS = [{'name': 'Blanes', 'numCourts': 2}, {'name': 'Palafolls', 'numCourts': 2}]
COURT = {'Blanes': ['Court 1', 'Court 2'], 'Palafolls': ['Court 7', 'Court 8'], 'Pineda': ['Court 11']}


def _config(groups=TWO_GROUPS, n_days=3, max_gpd=2, sites=BLANES_PALAFOLLS, last_day_end='19:00',
            other=None, min_games=None, **extra):
    divs = [{'name': DIV, 'color': '#888', 'teams': [t for g in groups for t in g],
             'manualGroups': [list(g) for g in groups]}]
    if other:
        divs.append({'name': OTHER, 'color': '#777', 'teams': [t for g in other for t in g],
                     'manualGroups': [list(g) for g in other]})
    hours = [{'start': '09:00', 'end': '19:00'}] * (n_days - 1) + [{'start': '09:00', 'end': last_day_end}]
    setup = {'nDays': n_days, 'maxGPD': max_gpd, 'ruleNoBlankDay': True, 'dayHours': hours}
    if min_games is not None:
        setup['minGamesPerTeam'] = min_games
    return make_config(divs, sites=[dict(s) for s in sites], setup=setup, **extra)


def _game(day, t1, t2, time, venue, court=0, lbl=None, div=DIV, group=None):
    g = {'t1': t1, 't2': t2, 'time': time, 'court': COURT[venue][court], 'loc': venue,
         'score1': None, 'score2': None, 'locked': False}
    if lbl:
        g['lbl'] = lbl
        group = div + ' — Playoffs'
    return day, div, group, g


def _sched(n_days, games):
    """[(day, div, group key, game)] -> {'sched': ...} shaped like the solver's."""
    days = []
    for d in range(n_days):
        divs = {}
        for day, div, gk, g in games:
            if day == d:
                groups = divs.setdefault(div, {'name': div, 'color': '#888', 'groups': {}})['groups']
                groups.setdefault(gk, {'group': gk, 'games': []})['games'].append(copy.deepcopy(g))
        days.append({'dayIndex': d, 'label': 'Day %d' % (d + 1), 'divs': list(divs.values())})
    return {'sched': {'gameDays': days, 'bracketDays': []}}


def _counts(cfg, sched):
    return referee.check(cfg, sched, [])['counts']


def _added(cfg, before, after):
    """Rule breaks the step added: {rule: how many more}, with the referee's text."""
    was = _counts(cfg, before)
    report = referee.check(cfg, after, [])
    more = {r: n - was[r] for r, n in report['counts'].items() if n > was[r]}
    return more, referee.summary(report)


def _group_pairs(sched):
    return sorted(tuple(sorted((g['t1'], g['t2'])))
                  for day in sched['gameDays'] for d in day['divs']
                  for gk, grp in d['groups'].items() if not gk.endswith('Playoffs') for g in grp['games'])


# ── Training games ───────────────────────────────────────────────────────────

PINEDA_FIRST = [{'name': 'Pineda', 'numCourts': 1}, {'name': 'Blanes', 'numCourts': 2}]


@pytest.mark.parametrize('rule, extra', [
    ('division_venue', {'venueRules': [{'divName': DIV, 'venues': ['Blanes'], 'mode': 'mandatory'}]}),
    ('team_venue_block', {'teamVenueRules': [{'teams': [{'div': DIV, 'team': 'A1'}], 'venues': ['Pineda'],
                                              'mode': 'mandatory'}]}),
    ('late_arrival', {'teamAvailability': [{'day': 0, 'notBefore': '12:00', 'teams': [{'div': DIV, 'team': 'A1'}]}]}),
])
def test_a_training_game_with_an_open_opponent_keeps_the_teams_rules(rule, extra):
    # A1 has a day without a game and no partner, so it gets a training game
    # against an opponent the organiser picks later. Pineda sorts first and
    # 09:00 is the first slot, so a step that skips the rule lands there.
    cfg = _config(sites=PINEDA_FIRST, **extra)
    ctx = scheduler._build_context(cfg)
    before = _sched(3, [])
    after = copy.deepcopy(before)
    games, left = scheduler._place_training_games(after, [{'divName': DIV, 'team': 'A1', 'day': 0}], ctx)
    assert [(g['t1'], g['t2']) for g in games] == [('A1', 'TBD')] and left == []
    after['sched']['trainingGames'] = games
    more, text = _added(cfg, before['sched'], after['sched'])
    assert rule not in more and not more, text


def test_training_games_keep_their_rest_before_a_semi_final_the_team_may_play():
    # Day 2: the semi-finals take 1st and 2nd of each group at 10:30 at Blanes.
    # Nobody has a game of their own that day and 3rd place has nothing, so
    # every team gets a training game. A team that finishes 1st or 2nd plays
    # both, so the training game must keep the rest rules from 10:30.
    cfg = _config()
    ctx = scheduler._build_context(cfg)
    before = _sched(3, [
        _game(1, '1st Group A', '2nd Group B', '10:30', 'Blanes', 0, lbl='SF 1'),
        _game(1, '1st Group B', '2nd Group A', '10:30', 'Blanes', 1, lbl='SF 2'),
    ])
    blanks = [b for b in scheduler._detect_blank_days(before, ctx['divisions'], ctx['n_days']) if b['day'] == 1]
    assert len(blanks) == 6
    after = copy.deepcopy(before)
    games, left = scheduler._place_training_games(after, blanks, ctx)
    assert len(games) == 3 and left == []
    after['sched']['trainingGames'] = games
    more, text = _added(cfg, before['sched'], after['sched'])
    assert not more, text


def test_a_requested_training_game_and_the_fillers_never_share_a_court():
    # One court. The page asks for a training game for 4th of Group A on the
    # last day; the fillers for days without a game come after it and must see it.
    groups = [['A1', 'A2', 'A3', 'A4'], ['B1', 'B2', 'B3']]
    req = [{'divName': DIV, 't1': '4th Group A', 't2': 'TBD', 'preferredVenue': 'Blanes', 'day': 'last'}]
    cfg = _config(groups=groups, n_days=2, sites=[{'name': 'Blanes', 'numCourts': 1}], requiredTrainingGames=req)
    ctx = scheduler._build_context(cfg)
    before = _sched(2, [])
    after = scheduler._apply_no_blank_day_check(copy.deepcopy(before), ctx)
    training = after['sched']['trainingGames']
    assert any(t['t1'] == '4th Group A' for t in training)
    more, text = _added(cfg, before['sched'], after['sched'])
    assert not more, text


def test_a_requested_training_game_never_goes_where_a_team_of_its_group_is_barred():
    # 4th of Group A could be any team of Group A, and A1's zone is barred from
    # Pineda. On the last day Blanes is free only at 17:30, the Finals time.
    # The game must still not go to Pineda.
    groups = [['A1', 'A2', 'A3', 'A4'], ['B1', 'B2', 'B3']]
    req = [{'divName': DIV, 't1': '4th Group A', 't2': 'TBD', 'preferredVenue': 'Blanes', 'day': 'last'}]
    zones = {'teamZones': [{'div': DIV, 'team': 'A1', 'zone': 'white'}],
             'zoneVenueRules': [{'zone': 'white', 'venues': ['Pineda'], 'mode': 'mandatory'}]}
    other = [['C1', 'C2', 'C3', 'C4']]
    cfg = _config(groups=groups, sites=[{'name': 'Blanes', 'numCourts': 1}, {'name': 'Pineda', 'numCourts': 1}],
                  last_day_end='17:30', other=other, min_games=0, requiredTrainingGames=req, **zones)
    ctx = scheduler._build_context(cfg)
    busy = [_game(2, '', '', t, 'Blanes', lbl=lbl, div=OTHER)
            for t, lbl in [('09:00', '7th/8th'), ('10:30', '5th/6th'), ('12:00', '3rd Place'),
                           ('14:30', 'FINAL'), ('16:00', 'FINAL')]]
    before = _sched(3, busy)
    after = copy.deepcopy(before)
    placed = scheduler._place_required_training_games(after, ctx)
    assert [(t['t1'], t['loc'], t['time']) for t in placed] == [('4th Group A', 'Blanes', '17:30')]
    after['sched']['trainingGames'] = placed
    more, text = _added(cfg, before['sched'], after['sched'])
    assert not more, text


def test_a_requested_training_game_waits_for_the_latest_arrival_in_its_group():
    groups = [['A1', 'A2', 'A3', 'A4'], ['B1', 'B2', 'B3']]
    req = [{'divName': DIV, 't1': '4th Group A', 't2': 'TBD', 'preferredVenue': 'Blanes', 'day': 'last'}]
    late = [{'day': 2, 'notBefore': '12:00', 'teams': [{'div': DIV, 'team': 'A4'}]}]
    cfg = _config(groups=groups, min_games=0, requiredTrainingGames=req, teamAvailability=late)
    ctx = scheduler._build_context(cfg)
    before = _sched(3, [])
    after = copy.deepcopy(before)
    placed = scheduler._place_required_training_games(after, ctx)
    assert len(placed) == 1 and placed[0]['time'] >= '12:00'
    after['sched']['trainingGames'] = placed
    more, text = _added(cfg, before['sched'], after['sched'])
    assert not more, text


def test_a_training_game_for_a_group_place_waits_until_the_group_has_finished():
    # Group A's last game is at 14:30 on the last day. Who finishes 4th is
    # known only after it, so the training game for '4th Group A' comes later,
    # although 09:00 would keep every rest rule.
    groups = [['A1', 'A2', 'A3', 'A4'], ['B1', 'B2', 'B3']]
    req = [{'divName': DIV, 't1': '4th Group A', 't2': 'TBD', 'preferredVenue': 'Blanes', 'day': 'last'}]
    cfg = _config(groups=groups, min_games=0, requiredTrainingGames=req)
    ctx = scheduler._build_context(cfg)
    before = _sched(3, [_game(2, 'A1', 'A2', '14:30', 'Blanes', group='%s Group A' % DIV)])
    after = copy.deepcopy(before)
    placed = scheduler._place_required_training_games(after, ctx)
    assert [(t['t1'], t['time']) for t in placed] == [('4th Group A', '17:30')]
    after['sched']['trainingGames'] = placed
    more, text = _added(cfg, before['sched'], after['sched'])
    assert not more, text


def test_the_training_games_the_bracket_needs_are_placed_with_the_others():
    # Groups of 4 and 3 (7 teams): 4th of A and 3rd of B would play 3 games.
    # Nothing asked for them; the whole step after the solve places both.
    groups = [['A1', 'A2', 'A3', 'A4'], ['B1', 'B2', 'B3']]
    cfg = _config(groups=groups, n_days=2, sites=[{'name': 'Blanes', 'numCourts': 2}])
    ctx = scheduler._build_context(cfg)
    before = _sched(2, [])
    after = scheduler._apply_no_blank_day_check(copy.deepcopy(before), ctx)
    places = sorted(t['t1'] for t in after['sched']['trainingGames'] if ' Group ' in t['t1'])
    assert places == ['3rd Group B', '4th Group A']
    more, text = _added(cfg, before['sched'], after['sched'])
    assert not more, text


@pytest.mark.parametrize('req_teams', [['3rd Group A', '3rd Group A'], ['A1', 'A1']])
def test_two_training_games_for_the_same_team_keep_its_rules(req_teams):
    # Found by the nightly random setups (seed 20): a division of 3 teams needs
    # two training games for its 3rd place, and both went to 12:00 on the last
    # day. Each placed game must count for the next: one team, one game at a
    # time, rest between them, the games-per-day limit.
    groups = [['A1', 'A2', 'A3']]
    req = [{'divName': DIV, 't1': t, 't2': 'TBD', 'preferredVenue': 'Blanes', 'day': 'last'} for t in req_teams]
    cfg = _config(groups=groups, min_games=0, requiredTrainingGames=req)
    ctx = scheduler._build_context(cfg)
    before = _sched(3, [])
    after = copy.deepcopy(before)
    placed = scheduler._place_required_training_games(after, ctx)
    assert len(placed) == 2
    after['sched']['trainingGames'] = placed
    more, text = _added(cfg, before['sched'], after['sched'])
    assert not more, text


def test_no_extra_game_on_a_day_every_place_of_the_group_already_plays():
    # Found by random setups (seed 101): a division of 3 teams. On the last
    # day the Final takes 1st and 2nd, and the training games for 4 games each
    # take 1st, 2nd and 3rd (twice). Whoever finishes where, every team plays
    # that day, so no team has a day without a game; a filler game on top gave
    # a team 3 games that day.
    groups = [['A1', 'A2', 'A3']]
    cfg = _config(groups=groups)
    ctx = scheduler._build_context(cfg)
    assert sorted(r['t1'] for r in ctx['required_training_games']) == [
        '1st Group A', '2nd Group A', '3rd Group A', '3rd Group A']
    grp = '%s Group A' % DIV
    before = _sched(3, [
        _game(0, 'A1', 'A2', '09:00', 'Blanes', 0, group=grp),
        _game(0, 'A1', 'A3', '12:00', 'Blanes', 0, group=grp),
        _game(1, 'A2', 'A3', '09:00', 'Blanes', 0, group=grp),
        _game(2, '1st Group A', '2nd Group A', '17:30', 'Blanes', 0, lbl='FINAL'),
    ])
    after = scheduler._apply_no_blank_day_check(copy.deepcopy(before), ctx)
    tg = after['sched']['trainingGames']
    assert not [t for t in tg if t['day'] == 2 and ' Group ' not in t['t1']], tg     # no filler on day 3
    assert not [w for w in after['sched']['noBlankDayWarnings'] if w['day'] == 2]
    more, text = _added(cfg, before['sched'], after['sched'])
    assert not more, text


def test_the_most_games_a_team_can_play_counts_the_games_of_one_place():
    def e(place, time, named=False):
        return {'time': time, 'loc': 'Blanes', 'named': named, 'place': place}
    # 1st of A: a training game and the Final; 2nd of A: the Final only.
    entries = [e('1st Group A', '09:00'), e('1st Group A', '17:30'), e('2nd Group A', '17:30')]
    assert scheduler._most_games(entries) == 2
    assert scheduler._most_games(entries + [e(None, '12:00', named=True)]) == 3
    # One game per place, and a Final no one is named in yet: one at most, as before.
    assert scheduler._most_games([e('1st Group A', '09:00'), e('2nd Group A', '09:00'), e(None, '17:30')]) == 1


def test_a_requested_training_game_goes_to_an_earlier_day_when_the_last_day_is_full():
    # Found by random setups (seed 404): one venue, a full last day, and the
    # 3rd places short of 4 games. Group A finishes on day 2 at 10:30; the last
    # day has no court left, so the game goes to day 2 after the group is over.
    groups = [['A1', 'A2', 'A3', 'A4'], ['B1', 'B2', 'B3']]
    req = [{'divName': DIV, 't1': '4th Group A', 't2': 'TBD', 'preferredVenue': 'Blanes', 'day': 'last'}]
    cfg = _config(groups=groups, sites=[{'name': 'Blanes', 'numCourts': 1}], last_day_end='17:30',
                  min_games=0, requiredTrainingGames=req)
    ctx = scheduler._build_context(cfg)
    grp = '%s Group A' % DIV
    full = [_game(2, '', '', t, 'Blanes', 0, lbl=lbl, div=OTHER)        # another division's playoffs
            for t, lbl in [('09:00', '7th/8th'), ('10:30', '5th/6th'), ('12:00', '3rd Place'),
                           ('14:30', 'FINAL'), ('16:00', 'FINAL'), ('17:30', 'FINAL')]]
    before = _sched(3, [_game(1, 'A1', 'A2', '10:30', 'Blanes', 0, group=grp)] + full)
    after = copy.deepcopy(before)
    placed = scheduler._place_required_training_games(after, ctx)
    assert [(t['day'], t['time']) for t in placed] == [(1, '14:30')]
    after['sched']['trainingGames'] = placed
    more, text = _added(cfg, before['sched'], after['sched'])
    assert not more, text


def test_a_requested_training_game_with_no_legal_slot_is_reported_not_dropped():
    # A1 may not play at Pineda; Blanes is blacked out every day.
    groups = [['A1', 'A2', 'A3', 'A4'], ['B1', 'B2', 'B3']]
    req = [{'divName': DIV, 't1': '4th Group A', 't2': 'TBD', 'preferredVenue': 'Blanes', 'day': 'last'}]
    block = [{'teams': [{'div': DIV, 'team': 'A1'}], 'venues': ['Pineda'], 'mode': 'mandatory'}]
    blackout = [{'venue': 'Blanes', 'day': d, 'afterTime': '08:00', 'beforeTime': ''} for d in range(3)]
    cfg = _config(groups=groups, sites=[{'name': 'Blanes', 'numCourts': 1}, {'name': 'Pineda', 'numCourts': 1}],
                  min_games=0, requiredTrainingGames=req, teamVenueRules=block, venueBlackouts=blackout)
    cfg['setupFields']['ruleNoBlankDay'] = False
    ctx = scheduler._build_context(cfg)
    out = scheduler._apply_no_blank_day_check(_sched(3, []), ctx)
    assert not out['sched'].get('trainingGames')
    assert out['sched']['noBlankDayWarnings'] == [{'divName': DIV, 'team': '4th Group A', 'day': 2}]


# ── Blank-day rotation ───────────────────────────────────────────────────────
# Two groups of three. Day 1: A1 plays both its group games. Day 2: A2-A3 at
# 09:00 at Blanes, so A1 has the day off; a late arrival for A1 on day 2
# makes the rotation hand the day off to A2 or A3 by moving A1's game with
# them to day 2.

def _day_one(venue='Blanes'):
    return [
        _game(0, 'A1', 'A2', '09:00', venue, 0, group='%s Group A' % DIV),
        _game(0, 'A1', 'A3', '12:00', venue, 0, group='%s Group A' % DIV),
        _game(0, 'B1', 'B2', '09:00', 'Blanes', 1, group='%s Group B' % DIV),
        _game(0, 'B1', 'B3', '12:00', 'Blanes', 1, group='%s Group B' % DIV),
    ]


def _group_day_two(day=1, venue='Blanes'):
    return [
        _game(day, 'A2', 'A3', '09:00', venue, 0, group='%s Group A' % DIV),
        _game(day, 'B2', 'B3', '09:00', venue, 1, group='%s Group B' % DIV),
    ]


def _bracket(sf_day, sf_time, final_day, final_times=('09:00', '12:00')):
    # 3rd of each group plays on the final day, so on the semi-final day
    # 3rd place has nothing and a group's teams can still have a day off.
    return [
        _game(sf_day, '1st Group A', '2nd Group B', sf_time, 'Blanes', 0, lbl='SF 1'),
        _game(sf_day, '1st Group B', '2nd Group A', sf_time, 'Blanes', 1, lbl='SF 2'),
        _game(final_day, '3rd Group A', '3rd Group B', '10:30', 'Palafolls', 0, lbl='5th/6th'),
        _game(final_day, '', '', final_times[0], 'Blanes', 0, lbl='3rd Place'),
        _game(final_day, '', '', final_times[1], 'Blanes', 0, lbl='FINAL'),
    ]


def _rotate(cfg, games, n_days):
    ctx = scheduler._build_context(cfg)
    before = _sched(n_days, games)
    after = copy.deepcopy(before)
    blanks = scheduler._detect_blank_days(after, ctx['divisions'], ctx['n_days'])
    scheduler._rotate_structural_blanks(after, blanks, ctx)
    assert _group_pairs(after['sched']) == _group_pairs(before['sched']), 'a group game was lost or duplicated'
    return ctx, before, after


def _late(team, day, time):
    return [{'day': day, 'notBefore': time, 'teams': [{'div': DIV, 'team': team}]}]


def _a1_day_two(sched):
    return [(g['t1'], g['t2'], g['time'], g['loc']) for g in sched['gameDays'][1]['divs'][0]['groups']['%s Group A' % DIV]['games']]


def test_the_rotation_scenario_moves_a_game_when_every_rule_allows_it():
    # Four days, so day 2 is a group day only: the move is allowed, and made.
    cfg = _config(n_days=4, teamAvailability=_late('A1', 1, '10:30'))
    games = _day_one() + _group_day_two() + [
        _game(2, '1st Group A', '2nd Group B', '17:30', 'Blanes', 0, lbl='SF 1'),
        _game(2, '1st Group B', '2nd Group A', '17:30', 'Blanes', 1, lbl='SF 2'),
        _game(2, '3rd Group A', '3rd Group B', '17:30', 'Palafolls', 0, lbl='5th/6th'),
        _game(3, '', '', '09:00', 'Blanes', 0, lbl='3rd Place'),
        _game(3, '', '', '12:00', 'Blanes', 0, lbl='FINAL'),
    ]
    _ctx, before, after = _rotate(cfg, games, 4)
    assert len(_a1_day_two(after['sched'])) == 2, 'the rotation should move A1-A2 to day 2'
    more, text = _added(cfg, before['sched'], after['sched'])
    assert not more, text


def test_the_rotation_keeps_the_games_limit_of_a_playoff_day():
    # Day 2 is a playoff day: 2nd of Group A plays a semi-final at 17:30. The
    # solver lets a team play only one group game on such a day, so that a
    # team never plays three games. Moving A1-A2 to day 2 would give A2 two.
    cfg = _config(teamAvailability=_late('A1', 1, '10:30'))
    _ctx, before, after = _rotate(cfg, _day_one() + _group_day_two() + _bracket(1, '17:30', 2), 3)
    more, text = _added(cfg, before['sched'], after['sched'])
    assert not more, text
    assert len(_a1_day_two(after['sched'])) == 1


def test_the_rotation_keeps_rest_before_a_semi_final_the_teams_may_play():
    # Three games a day are allowed here, so only the rest rule stands in the
    # way: A1 arrives at 16:00 and the semi-finals start at 17:30 at Blanes.
    cfg = _config(max_gpd=3, teamAvailability=_late('A1', 1, '16:00'))
    _ctx, before, after = _rotate(cfg, _day_one() + _group_day_two() + _bracket(1, '17:30', 2), 3)
    more, text = _added(cfg, before['sched'], after['sched'])
    assert not more, text


def test_the_rotation_never_moves_a_group_game_after_the_divisions_playoffs_began():
    # Three groups. On day 2 the 5th-place game of Groups B and C starts at
    # 12:00; nothing of Group A plays then, so only the order rule stands in
    # the way of moving A1-A2 to 14:30.
    groups = [['A1', 'A2', 'A3'], ['B1', 'B2', 'B3'], ['C1', 'C2', 'C3']]
    cfg = _config(groups=groups, max_gpd=3, teamAvailability=_late('A1', 1, '14:30'))
    games = _day_one() + _group_day_two() + [
        _game(0, 'C1', 'C2', '09:00', 'Palafolls', 0, group='%s Group C' % DIV),
        _game(0, 'C1', 'C3', '12:00', 'Palafolls', 0, group='%s Group C' % DIV),
        _game(1, 'C2', 'C3', '09:00', 'Palafolls', 0, group='%s Group C' % DIV),
        _game(1, '3rd Group B', '3rd Group C', '12:00', 'Palafolls', 1, lbl='5th/6th'),
        _game(2, '1st Group A', '1st Group B', '09:00', 'Blanes', 0, lbl='SF 1'),
        _game(2, '1st Group C', '2nd Group A', '09:00', 'Blanes', 1, lbl='SF 2'),
        _game(2, '', '', '14:30', 'Blanes', 0, lbl='FINAL'),
        _game(2, '', '', '14:30', 'Blanes', 1, lbl='3rd Place'),
    ]
    _ctx, before, after = _rotate(cfg, games, 3)
    more, text = _added(cfg, before['sched'], after['sched'])
    assert not more, text


def test_the_rotation_keeps_group_games_in_the_hours_the_solver_keeps_for_them():
    # The last two slots of day 2 are kept for playoffs; no playoff game is
    # there yet, so no rule of the referee is at stake, but the solver never
    # puts a group game there and the rotation must not either.
    cfg = _config(max_gpd=3, teamAvailability=_late('A1', 1, '17:30'))
    ctx, _before, after = _rotate(cfg, _day_one() + _group_day_two() + _bracket(2, '09:00', 2, ('14:30', '16:00')), 3)
    window = [ctx['day_slots'][1][s] for s in sorted(ctx['rr_slot_mask'][1])]
    for t1, t2, time, _loc in _a1_day_two(after['sched']):
        assert scheduler._time_to_min(time) in window, '%s-%s moved to %s' % (t1, t2, time)


def test_the_rotation_never_takes_away_a_teams_only_group_game_at_the_main_venue():
    # A2 plays at Blanes only in A1-A2. Blanes is closed on day 2 from 14:00
    # and A1 arrives at 14:30, so the moved game could only go to Palafolls.
    cfg = _config(n_days=4, teamAvailability=_late('A1', 1, '14:30'),
                  venueBlackouts=[{'venue': 'Blanes', 'day': 1, 'afterTime': '14:00', 'beforeTime': ''}])
    games = _day_one() + _group_day_two(venue='Palafolls') + [
        _game(2, '1st Group A', '2nd Group B', '17:30', 'Blanes', 0, lbl='SF 1'),
        _game(2, '1st Group B', '2nd Group A', '17:30', 'Blanes', 1, lbl='SF 2'),
        _game(2, '3rd Group A', '3rd Group B', '17:30', 'Palafolls', 0, lbl='5th/6th'),
        _game(3, '', '', '09:00', 'Blanes', 0, lbl='3rd Place'),
        _game(3, '', '', '12:00', 'Blanes', 0, lbl='FINAL'),
    ]
    _ctx, before, after = _rotate(cfg, games, 4)
    more, text = _added(cfg, before['sched'], after['sched'])
    assert not more, text
