"""Stories 2.3 and 2.4: the referee, and a planted break for every rule.

A small, hand-made clean schedule must pass every rule. Each test then breaks
exactly one thing and checks the referee names the right rule. The playoff
tests also check that the referee does not raise false alarms for games a
team cannot play both of (1st and 2nd of a group; winner and loser of a semi).
"""
import ast
import copy
import pathlib

import pytest

import referee

ROOT = pathlib.Path(__file__).resolve().parents[2]
DIV = 'U14 BOYS'
A1, A2, A3 = 'U14 BOYS A1', 'U14 BOYS A2', 'U14 BOYS A3'
COURTS = [{'court': 'Blanes Court 1', 'loc': 'Blanes'}, {'court': 'Blanes Court 2', 'loc': 'Blanes'},
          {'court': 'Pineda', 'loc': 'Pineda'}]


def config(**setup):
    # The hand-made schedule is tiny (2 or 3 games a team), so the 4-game minimum
    # is switched off here; the games_per_team tests switch it back on.
    return {
        'divisions': [{'name': DIV, 'teams': [A1, A2, A3], 'manualGroups': [[A1, A2, A3]]}],
        'sites': [{'name': 'Blanes', 'numCourts': 2}, {'name': 'Pineda', 'numCourts': 1}],
        'setupFields': dict({'nDays': 2, 'maxGPD': 2, 'lS': '13:30', 'lE': '14:30', 'mainVenue': 'Blanes',
                             'ruleRest': True, 'ruleVenueRest': True, 'venueRestMandatory': True,
                             'dayHours': [{'start': '09:00', 'end': '19:00'}, {'start': '09:00', 'end': '17:30'}],
                             'minGamesPerTeam': 0},
                            **setup),
    }


def game(t1, t2, time, court='Blanes Court 1', lbl=None):
    g = {'t1': t1, 't2': t2, 'time': time, 'court': court,
         'loc': 'Pineda' if court == 'Pineda' else 'Blanes'}
    if lbl:
        g['lbl'] = lbl
    return g


def schedule(day1=None, day2=None, training=None):
    """Day 1: the three group games. Day 2: the Final (1st vs 2nd of the group)."""
    day1 = day1 if day1 is not None else [game(A1, A2, '09:00'), game(A1, A3, '12:00'), game(A2, A3, '16:00')]
    day2 = day2 if day2 is not None else [game('1st Group A', '2nd Group A', '12:00', lbl='FINAL')]
    return {
        'gameDays': [
            {'label': 'Day 1', 'divs': [{'name': DIV, 'groups': {DIV + ' Group A': {'games': day1}}}]},
            {'label': 'Day 2', 'divs': [{'name': DIV, 'groups': {DIV + ' — Playoffs': {'games': day2}}}]},
        ],
        'courts': copy.deepcopy(COURTS),
        'trainingGames': training or [],
    }


def rules(report):
    return {r for r, n in report['counts'].items() if n}


def test_referee_does_not_import_the_solver():
    tree = ast.parse((ROOT / 'referee.py').read_text(encoding='utf-8'))
    imported = {a.name.split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {(n.module or '').split('.')[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    assert not imported & {'scheduler', 'validator', 'app', 'ortools'}


def test_clean_schedule_passes_every_rule():
    report = referee.check(config(), schedule())
    assert report['ok'], referee.summary(report)
    assert report['stats']['games'] == 4
    assert len(report['counts']) == len(referee.RULES)


# ── one planted break per rule ─────────────────────────────────────────────────

def test_missing_group_game():
    s = schedule(day1=[game(A1, A2, '09:00'), game(A1, A3, '12:00')])
    assert rules(referee.check(config(), s)) == {'all_group_games'}


def test_group_game_placed_twice():
    s = schedule(day1=[game(A1, A2, '09:00'), game(A1, A3, '12:00'), game(A2, A3, '16:00'),
                       game(A2, A1, '19:00', court='Blanes Court 2')])
    assert 'all_group_games' in rules(referee.check(config(), s))


def test_unplaced_games_are_reported():
    report = referee.check(config(), schedule(), unscheduled=[{'divName': DIV, 'lbl': '5th Place'}])
    assert rules(report) == {'not_placed'}


def test_playoff_slot_for_a_group_place_that_does_not_exist():
    s = schedule(day2=[game('1st Group A', '4th Group A', '12:00', lbl='FINAL')])
    assert 'bracket_shape' in rules(referee.check(config(), s))


def test_unknown_court():
    s = schedule(day1=[game(A1, A2, '09:00', court='Blanes Court 9'), game(A1, A3, '12:00'), game(A2, A3, '16:00')])
    assert rules(referee.check(config(), s)) == {'known_court'}


def test_more_courts_used_than_the_venue_has():
    s = schedule(day1=[game(A1, A2, '09:00'), game(A1, A3, '12:00', court='Blanes Court 2'),
                       game(A2, A3, '16:00', court='Blanes Court 3')])
    s.pop('courts')
    assert rules(referee.check(config(), s)) == {'known_court'}


def test_start_time_off_the_grid():
    s = schedule(day1=[game(A1, A2, '09:00'), game(A1, A3, '12:00'), game(A2, A3, '16:15')])
    assert rules(referee.check(config(), s)) == {'valid_start'}


def test_game_during_lunch():
    s = schedule(day1=[game(A1, A2, '09:00'), game(A1, A3, '13:30'), game(A2, A3, '17:30')])
    assert rules(referee.check(config(), s)) == {'lunch'}


def test_court_double_booked():
    guests = [{'day': 0, 'time': '09:00', 'court': 'Blanes Court 1', 'loc': 'Blanes',
               'divName': DIV, 't1': 'Guest X', 't2': 'Guest Y'}]
    assert rules(referee.check(config(), schedule(training=guests))) == {'court_double_booked'}


def test_team_double_booked():
    s = schedule(day1=[game(A1, A2, '09:00'), game(A1, A3, '09:00', court='Blanes Court 2'), game(A2, A3, '16:00')])
    assert 'team_double_booked' in rules(referee.check(config(), s))


def test_team_plays_itself():
    t = [{'day': 1, 'time': '09:00', 'court': 'Pineda', 'loc': 'Pineda', 'divName': DIV, 't1': A1, 't2': A1}]
    assert 'self_play' in rules(referee.check(config(), schedule(training=t)))


def test_too_many_games_in_a_day():
    assert rules(referee.check(config(maxGPD=1), schedule())) == {'max_per_day'}


def test_rest_at_the_same_venue():
    s = schedule(day1=[game(A1, A2, '09:00'), game(A1, A3, '10:30', court='Blanes Court 2'), game(A2, A3, '16:00')])
    assert rules(referee.check(config(), s)) == {'rest_same_venue'}


def test_rest_after_a_venue_change():
    s = schedule(day1=[game(A1, A2, '09:00'), game(A1, A3, '12:00', court='Pineda'), game(A2, A3, '16:00')])
    assert rules(referee.check(config(), s)) == {'rest_venue_change'}


@pytest.mark.parametrize('second, broken', [('11:30', True), ('12:00', False)])
def test_rest_at_the_same_venue_is_exactly_180_minutes(second, broken):
    s = schedule(day1=[game(A1, A2, '09:00'), game(A1, A3, second, court='Blanes Court 2'), game(A2, A3, '16:00')])
    assert ('rest_same_venue' in rules(referee.check(config(), s))) is broken


@pytest.mark.parametrize('second, broken', [('14:30', True), ('15:00', False)])
def test_rest_after_a_venue_change_is_exactly_270_minutes(second, broken):
    s = schedule(day1=[game(A1, A2, '10:30'), game(A1, A3, second, court='Pineda'), game(A2, A3, '19:30')])
    assert ('rest_venue_change' in rules(referee.check(config(), s))) is broken


def test_venue_change_rest_set_to_high_priority_is_a_note_not_a_break():
    s = schedule(day1=[game(A1, A2, '09:00'), game(A1, A3, '12:00', court='Pineda'), game(A2, A3, '16:00')])
    report = referee.check(config(venueRestMandatory=False), s)
    assert report['ok'] and report['notes']


def test_rest_rule_switched_off():
    s = schedule(day1=[game(A1, A2, '09:00'), game(A1, A3, '10:30', court='Blanes Court 2'), game(A2, A3, '16:00')])
    assert referee.check(config(ruleRest=False), s)['ok']


def test_division_venue_rule():
    cfg = config()
    cfg['venueRules'] = [{'divName': DIV, 'venues': ['Pineda'], 'mode': 'mandatory'}]
    assert rules(referee.check(cfg, schedule())) == {'division_venue'}
    cfg['venueRules'][0]['mode'] = 'high-priority'
    assert referee.check(cfg, schedule())['ok']


def test_team_venue_block():
    cfg = config()
    cfg['teamVenueRules'] = [{'teams': [{'div': DIV, 'team': A3}], 'venues': ['Pineda'], 'mode': 'mandatory'}]
    s = schedule(day1=[game(A1, A2, '09:00'), game(A1, A3, '12:00'), game(A2, A3, '19:00', court='Pineda')])
    assert rules(referee.check(cfg, s)) == {'team_venue_block'}


def test_zone_venue_block():
    cfg = config()
    cfg['teamZones'] = [{'div': DIV, 'team': A3, 'zone': 'white'}]
    cfg['zoneVenueRules'] = [{'zone': 'white', 'venues': ['Pineda'], 'mode': 'mandatory'}]
    s = schedule(day1=[game(A1, A2, '09:00'), game(A1, A3, '12:00'), game(A2, A3, '19:00', court='Pineda')])
    assert rules(referee.check(cfg, s)) == {'team_venue_block'}


def test_the_main_venue_is_never_blocked():
    cfg = config()
    cfg['teamVenueRules'] = [{'teams': [{'div': DIV, 'team': A1}], 'venues': ['Blanes'], 'mode': 'mandatory'}]
    assert referee.check(cfg, schedule())['ok']


def test_team_block_applies_to_playoff_slots_the_team_could_fill():
    cfg = config()
    cfg['teamVenueRules'] = [{'teams': [{'div': DIV, 'team': A2}], 'venues': ['Pineda'], 'mode': 'mandatory'}]
    s = schedule(day2=[game('1st Group A', '2nd Group A', '12:00', court='Pineda', lbl='FINAL')])
    report = referee.check(cfg, s)
    assert rules(report) == {'team_venue_block'}
    assert report['breaks'][0]['teams'] == [A2]


def test_a_team_without_a_group_game_at_the_main_venue():
    s = schedule(day1=[game(A1, A2, '09:00'), game(A1, A3, '14:30', court='Pineda'),
                       game(A2, A3, '19:00', court='Pineda')])
    report = referee.check(config(), s)
    assert rules(report) == {'main_venue_group_game'}
    assert [b['teams'] for b in report['breaks']] == [[A3]]


def test_the_main_venue_game_is_not_asked_of_a_division_kept_away_from_it():
    cfg = config()
    cfg['venueRules'] = [{'divName': DIV, 'venues': ['Pineda'], 'mode': 'mandatory'}]
    s = schedule(day1=[game(A1, A2, '09:00', court='Pineda'), game(A1, A3, '12:00', court='Pineda'),
                       game(A2, A3, '16:00', court='Pineda')],
                 day2=[game('1st Group A', '2nd Group A', '12:00', court='Pineda', lbl='FINAL')])
    assert rules(referee.check(cfg, s)) == set()


def test_late_arrival():
    cfg = config()
    cfg['teamAvailability'] = [{'teams': [{'div': DIV, 'team': A1}], 'day': 0, 'notBefore': '10:00'}]
    assert rules(referee.check(cfg, schedule())) == {'late_arrival'}


def test_late_arrival_applies_to_playoff_slots_the_team_could_fill():
    cfg = config()
    cfg['teamAvailability'] = [{'teams': [{'div': DIV, 'team': A2}], 'day': 1, 'notBefore': '13:00'}]
    assert rules(referee.check(cfg, schedule())) == {'late_arrival'}


def test_venue_blackout_after_and_before():
    cfg = config()
    cfg['venueBlackouts'] = [{'venue': 'Blanes', 'day': 0, 'afterTime': '15:00', 'beforeTime': ''}]
    assert rules(referee.check(cfg, schedule())) == {'blackout'}
    cfg['venueBlackouts'] = [{'venue': 'Blanes', 'day': 1, 'afterTime': '', 'beforeTime': '14:30'}]
    assert rules(referee.check(cfg, schedule())) == {'blackout'}


def test_group_game_after_the_first_playoff_game():
    s = schedule(day1=[game(A1, A2, '09:00'), game(A1, A3, '12:00')],
                 day2=[game(A2, A3, '14:30'), game('1st Group A', '2nd Group A', '09:00', lbl='FINAL')])
    s['gameDays'][1]['divs'][0]['groups'][DIV + ' Group A'] = {'games': [s['gameDays'][1]['divs'][0]['groups']
                                                                           [DIV + ' — Playoffs']['games'].pop(0)]}
    assert 'groups_before_playoffs' in rules(referee.check(config(), s))


def test_final_at_the_main_venue():
    s = schedule(day2=[game('1st Group A', '2nd Group A', '12:00', court='Pineda', lbl='FINAL')])
    assert rules(referee.check(config(mainVenueFinal=True, mainVenueFinalMode='mandatory'), s)) == {'finals_venue'}
    assert referee.check(config(mainVenueFinal=True, mainVenueFinalMode='high-priority'), s)['ok']
    assert referee.check(config(mainVenueFinal=False), s)['ok']


# ── playoff paths: real problems found, impossible ones ignored ─────────────────

FOUR = ['U14 BOYS %s%d' % (g, i) for g in 'AB' for i in (1, 2)]


def bracket_config():
    return {
        'divisions': [{'name': DIV, 'teams': FOUR, 'manualGroups': [FOUR[:2], FOUR[2:]]}],
        'sites': [{'name': 'Blanes', 'numCourts': 2}, {'name': 'Pineda', 'numCourts': 1}],
        'setupFields': {'nDays': 2, 'maxGPD': 2, 'lS': '13:30', 'lE': '14:30', 'mainVenue': 'Blanes',
                        'dayHours': [{'start': '09:00', 'end': '19:00'}, {'start': '09:00', 'end': '19:00'}],
                        'minGamesPerTeam': 0},
    }


def bracket_schedule(day2):
    day1 = [game(FOUR[0], FOUR[1], '09:00'), game(FOUR[2], FOUR[3], '09:00', court='Blanes Court 2')]
    s = schedule(day1=day1, day2=day2)
    s['gameDays'][0]['divs'][0]['groups'] = {DIV + ' Group A': {'games': day1[:1]},
                                             DIV + ' Group B': {'games': day1[1:]}}
    return s


SF = [game('1st Group A', '2nd Group B', '09:00', lbl='SF 1'),
      game('1st Group B', '2nd Group A', '09:00', court='Blanes Court 2', lbl='SF 2')]


def test_final_and_third_place_at_the_same_time_is_fine():
    # Winners play the Final, losers the 3rd place game: nobody can play both.
    day2 = SF + [game('', '', '12:00', lbl='FINAL'), game('', '', '12:00', court='Blanes Court 2', lbl='3rd Place')]
    report = referee.check(bracket_config(), bracket_schedule(day2))
    assert report['ok'], referee.summary(report)


def test_final_too_soon_after_its_semi_finals():
    day2 = SF + [game('', '', '10:30', lbl='FINAL'), game('', '', '12:00', court='Blanes Court 2', lbl='3rd Place')]
    report = referee.check(bracket_config(), bracket_schedule(day2))
    assert rules(report) == {'rest_same_venue'}
    assert 'whoever reaches both' in report['breaks'][0]['message']
    assert len(report['breaks'][0]['teams']) == 4


def test_first_and_second_of_a_group_in_separate_games_at_once_is_fine():
    day2 = [game('1st Group A', '1st Group B', '12:00', lbl='FINAL'),
            game('2nd Group A', '2nd Group B', '12:00', court='Blanes Court 2', lbl='3rd Place')]
    assert referee.check(bracket_config(), bracket_schedule(day2))['ok']


def test_the_same_semi_final_pairing_twice_is_caught():
    # The bug in today's two-group bracket: SF 1 = 1st A v 1st B, SF 2 = 1st B v 1st A.
    day2 = [game('1st Group A', '1st Group B', '09:00', lbl='SF 1'),
            game('1st Group B', '1st Group A', '09:00', court='Blanes Court 2', lbl='SF 2'),
            game('', '', '12:00', lbl='FINAL'), game('', '', '12:00', court='Blanes Court 2', lbl='3rd Place')]
    found = rules(referee.check(bracket_config(), bracket_schedule(day2)))
    assert {'bracket_shape', 'team_double_booked'} <= found


def test_a_division_without_any_playoff_game_is_caught():
    # Today's bracket builder makes nothing for 5 groups (17-20 teams).
    s = schedule(day2=[])
    report = referee.check(config(), s)
    assert rules(report) == {'bracket_shape'}
    assert 'no playoff games' in report['breaks'][0]['message']


def test_a_final_with_nothing_feeding_it_is_caught():
    day2 = [game('', '', '12:00', lbl='FINAL')]
    assert 'bracket_shape' in rules(referee.check(bracket_config(), bracket_schedule(day2)))


def test_scores_entered_named_teams_are_checked_directly():
    # After seeding, playoff games carry real names.
    day2 = [game(FOUR[0], FOUR[3], '09:00', lbl='SF 1'), game(FOUR[2], FOUR[1], '09:00', court='Blanes Court 2', lbl='SF 2'),
            game(FOUR[0], FOUR[2], '10:30', lbl='FINAL'), game(FOUR[3], FOUR[1], '12:00', court='Blanes Court 2', lbl='3rd Place')]
    report = referee.check(bracket_config(), bracket_schedule(day2))
    assert rules(report) == {'rest_same_venue'}
    assert 'whoever reaches both' not in report['breaks'][0]['message']


# ── story 3.8: semi-finals on one day, 4 to 5 games per team ───────────────────

def test_semi_finals_on_different_days_are_caught():
    s = bracket_schedule(SF[1:] + [game('', '', '12:00', lbl='FINAL'),
                                   game('', '', '12:00', court='Blanes Court 2', lbl='3rd Place')])
    s['gameDays'][0]['divs'][0]['groups'][DIV + ' Group A']['games'].append(dict(SF[0], time='16:00'))
    assert 'semis_same_day' in rules(referee.check(bracket_config(), s))


def test_semi_finals_on_the_same_day_pass():
    day2 = SF + [game('', '', '12:00', lbl='FINAL'), game('', '', '12:00', court='Blanes Court 2', lbl='3rd Place')]
    assert 'semis_same_day' not in rules(referee.check(bracket_config(), bracket_schedule(day2)))


def test_a_team_with_too_few_games_is_caught_by_its_place():
    # 3 teams, one group: 2 group games each, the Final for 1st and 2nd. With a
    # minimum of 3, whoever finishes 3rd is one game short.
    report = referee.check(config(minGamesPerTeam=3), schedule())
    assert rules(report) == {'games_per_team'}
    msg = report['breaks'][0]['message']
    assert 'finishing 3rd' in msg and 'would play 2 games' in msg and 'fewer than 3' in msg
    assert sorted(report['breaks'][0]['teams']) == [A1, A2, A3]


def test_a_training_game_for_the_short_place_fills_the_gap():
    training = [{'day': 1, 'divName': DIV, 't1': '3rd Group A', 't2': 'TBD', 'time': '12:00',
                 'court': 'Blanes Court 2', 'loc': 'Blanes'}]
    report = referee.check(config(minGamesPerTeam=3), schedule(training=training))
    assert report['ok'], referee.summary(report)


def test_a_team_with_too_many_games_is_caught():
    report = referee.check(config(maxGamesPerTeam=2), schedule())
    assert rules(report) == {'games_per_team'}
    assert {b['message'].split(': ')[1].split(' would')[0] for b in report['breaks']} == {'3 teams (%s)' % ', '.join([A1, A2, A3])}
    assert all('more than 2' in b['message'] for b in report['breaks'])


def test_a_games_per_team_break_names_the_place_for_the_page():
    # Story 3.8c (#108): the page's note on the Schedule tab reads these fields.
    under = referee.check(config(minGamesPerTeam=3), schedule())['breaks'][0]
    assert {k: under[k] for k in ('div', 'group', 'place', 'kind', 'games', 'limit')} == \
        {'div': DIV, 'group': 'A', 'place': 3, 'kind': 'under', 'games': 2, 'limit': 3}
    over = referee.check(config(maxGamesPerTeam=2), schedule())['breaks']
    assert sorted((b['place'], b['kind'], b['games'], b['limit']) for b in over) == \
        [(1, 'over', 3, 2), (2, 'over', 3, 2)]


def test_the_default_is_4_to_5_games():
    setup = referee.Setup({'setupFields': {}})
    assert (setup.min_games, setup.max_games) == (4, 5)


# ── story 3.8e (#113): each team's games, for the Edit Mode opponent picker ──

def per_team(report):
    return {t['team']: (t['fewest'], t['most']) for t in report['teams']}


def test_games_per_team_counts_group_games_and_the_playoff_games_of_each_place():
    # 2 group games each; 1st and 2nd play the Final, 3rd does not.
    report = referee.games_per_team(config(), schedule())
    assert per_team(report) == {A1: (2, 3), A2: (2, 3), A3: (2, 3)}
    assert all(t['div'] == DIV for t in report['teams'])


def test_games_per_team_counts_a_named_training_game_for_that_team_only():
    training = [{'day': 1, 'divName': DIV, 't1': A1, 't2': 'TBD', 'time': '16:00',
                 'court': 'Blanes Court 2', 'loc': 'Blanes'}]
    assert per_team(referee.games_per_team(config(), schedule(training=training))) == \
        {A1: (3, 4), A2: (2, 3), A3: (2, 3)}


def test_games_per_team_counts_a_training_game_of_a_place_for_whoever_finishes_there():
    training = [{'day': 1, 'divName': DIV, 't1': '3rd Group A', 't2': 'TBD', 'time': '16:00',
                 'court': 'Blanes Court 2', 'loc': 'Blanes'}]
    assert per_team(referee.games_per_team(config(), schedule(training=training))) == \
        {A1: (3, 3), A2: (3, 3), A3: (3, 3)}


def test_games_per_team_gives_the_setup_limits():
    report = referee.games_per_team(config(minGamesPerTeam=3, maxGamesPerTeam=6), schedule())
    assert (report['min'], report['max']) == (3, 6)


def test_games_per_team_counts_a_group_with_a_game_missing():
    # A hand-edited schedule may be on its way to complete: still counted.
    day1 = [game(A1, A2, '09:00'), game(A1, A3, '12:00')]
    assert per_team(referee.games_per_team(config(), schedule(day1=day1))) == \
        {A1: (2, 3), A2: (1, 2), A3: (1, 2)}


def test_games_per_team_and_the_rule_check_agree():
    # The picker's count and the games_per_team rule are one count (#113):
    # every team whose most is above "At most" is a break, and only those.
    training = [{'day': 1, 'divName': DIV, 't1': A1, 't2': 'TBD', 'time': '16:00',
                 'court': 'Blanes Court 2', 'loc': 'Blanes'}]
    cfg, s = config(maxGamesPerTeam=3), schedule(training=training)
    over = {t['team'] for t in referee.games_per_team(cfg, s)['teams'] if t['most'] > 3}
    broken = {team for b in referee.check(cfg, s)['breaks'] if b['rule'] == 'games_per_team' for team in b['teams']}
    assert over == broken == {A1}


def test_a_training_game_for_a_place_before_its_group_has_finished_is_caught():
    training = [{'day': 0, 'divName': DIV, 't1': '3rd Group A', 't2': 'TBD', 'time': '10:30',
                 'court': 'Blanes Court 2', 'loc': 'Blanes'}]
    assert 'groups_before_playoffs' in rules(referee.check(config(), schedule(training=training)))


def test_an_unplaced_final_is_still_found_a_free_slot_when_teams_are_short():
    # The free-slot test compares breaks before and after; the games_per_team
    # count changes when the Final is added, which must not count as a new break.
    report = referee.check(config(minGamesPerTeam=4), schedule(day2=[]),
                           unscheduled=[{'divName': DIV, 'lbl': 'FINAL', 't1': '1st Group A', 't2': '2nd Group A'}])
    not_placed = [b for b in report['breaks'] if b['rule'] == 'not_placed']
    assert not_placed and not_placed[0]['freeSlot'] is not None


def test_summary_lists_every_rule():
    text = referee.summary(referee.check(config(), schedule()))
    assert text.count('PASS') == len(referee.RULES)
