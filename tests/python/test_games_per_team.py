"""Story 3.8c (#108): games per team become two Setup settings.

"At least" (minGamesPerTeam, 0 = no minimum) and "At most" (maxGamesPerTeam)
count every game of a team in the whole tournament, training games included.
The engine adds training games up to "At least" and never takes a team above
"At most": not for a place the bracket leaves short, not for a place the page
asks for, and not to fill a day without a game. A team kept off a training
game for that reason keeps its blank day, and the organiser is told why.

The setups here are those of test_post_solve_rules: two groups of three, so
1st and 2nd of a group play 2 group games, a semi-final and the Final or 3rd
place (4 games), and 3rd plays 2 group games and the 5th-place game (3).
"""
import copy

import pytest

import referee
import scheduler
from test_post_solve_rules import DIV, _added, _config, _sched


def _requests(ctx, t1):
    return [r for r in ctx['required_training_games'] if r['divName'] == DIV and r['t1'] == t1]


def test_the_solver_and_the_referee_have_the_same_defaults():
    assert (scheduler.MIN_GAMES_PER_TEAM, scheduler.MAX_GAMES_PER_TEAM) == (4, 5)
    assert (referee.MIN_GAMES_PER_TEAM, referee.MAX_GAMES_PER_TEAM) == (4, 5)


@pytest.mark.parametrize('extra, expected', [
    ({}, (4, 5)),                                                   # a setup from before the settings
    ({'minGamesPerTeam': '3', 'maxGamesPerTeam': '6'}, (3, 6)),     # as text
    ({'minGamesPerTeam': 0, 'maxGamesPerTeam': 4}, (0, 4)),         # 0 = no minimum
])
def test_setup_values_reach_the_engine(extra, expected):
    cfg = _config()
    cfg['setupFields'].update(extra)
    ctx = scheduler._build_context(cfg)
    assert (ctx['min_games'], ctx['max_games']) == expected


def test_the_bracket_gives_each_place_its_games():
    ctx = scheduler._build_context(_config())
    assert {k[1:]: n for k, n in ctx['place_games'].items() if k[0] == DIV} == {
        ('A', 1): 4, ('A', 2): 4, ('A', 3): 3, ('B', 1): 4, ('B', 2): 4, ('B', 3): 3}


@pytest.mark.parametrize('min_games, max_games, per_place', [
    (4, 5, 1),     # the owner rule: 3rd place gets one training game
    (0, 5, 0),     # no minimum: none
    (5, 5, 2),     # at least 5: two
    (5, 4, 1),     # sent by something other than the page (it stops Generate): never above 4
])
def test_the_places_left_short_get_training_games_up_to_at_least_never_above_at_most(min_games, max_games, per_place):
    cfg = _config()
    cfg['setupFields'].update({'minGamesPerTeam': min_games, 'maxGamesPerTeam': max_games})
    ctx = scheduler._build_context(cfg)
    assert len(_requests(ctx, '3rd Group A')) == len(_requests(ctx, '3rd Group B')) == per_place
    assert not _requests(ctx, '1st Group A')


def test_a_training_game_the_page_asks_for_a_place_already_at_at_most_is_left_out():
    req = [{'divName': DIV, 't1': '3rd Group A', 't2': 'TBD', 'preferredVenue': 'Blanes', 'day': 'last'}]
    kept = scheduler._build_context(_config(requiredTrainingGames=req))
    assert [r['preferredVenue'] for r in _requests(kept, '3rd Group A')] == ['Blanes']     # the page's, kept
    cfg = _config(min_games=0, requiredTrainingGames=req)
    cfg['setupFields']['maxGamesPerTeam'] = 3
    assert not _requests(scheduler._build_context(cfg), '3rd Group A')


def _fill(cfg, blanks, training=()):
    """Run the blank-day filler on an empty schedule (plus `training`)."""
    ctx = scheduler._build_context(cfg)
    before = _sched(3, [])
    before['sched']['trainingGames'] = [dict(t) for t in training]
    after = copy.deepcopy(before)
    games, left = scheduler._place_training_games(after, blanks, ctx)
    after['sched']['trainingGames'] = list(training) + games
    return before, after, games, left


def _at_most(n):
    cfg = _config()
    cfg['setupFields']['maxGamesPerTeam'] = n
    return cfg


def test_a_team_already_at_at_most_keeps_its_blank_day_and_is_told_why():
    blank = [{'divName': DIV, 'team': 'A1', 'day': 0}]
    _b, _a, games, left = _fill(_at_most(4), blank)             # A1 may play 4: its place's games
    assert games == [] and left == [dict(blank[0], reason='maxGamesPerTeam')]
    _b, _a, games, left = _fill(_at_most(5), blank)             # room for one more
    assert [(g['t1'], g['t2']) for g in games] == [('A1', 'TBD')] and left == []


def test_a_team_at_at_most_is_not_paired_and_its_partner_still_gets_a_game():
    # A1 already has a training game (5 games in all), A2 has 4. Both have no
    # game on day 1: A2 gets a game with an opponent picked later; A1 none.
    earlier = [{'day': 2, 'divName': DIV, 't1': 'A1', 't2': 'TBD', 'time': '09:00', 'court': 'Court 7',
                'loc': 'Palafolls', 'isTraining': True}]
    blanks = [{'divName': DIV, 'team': t, 'day': 0} for t in ('A1', 'A2')]
    before, after, games, left = _fill(_at_most(5), blanks, earlier)
    assert [(g['t1'], g['t2']) for g in games] == [('A2', 'TBD')]
    assert left == [{'divName': DIV, 'team': 'A1', 'day': 0, 'reason': 'maxGamesPerTeam'}]
    more, text = _added(_at_most(5), before['sched'], after['sched'])
    assert not more, text


def test_a_training_game_just_placed_counts_for_the_next_blank_day():
    # A1 may play 4 games and has no game on day 1 nor on day 2: at most 5 allows one.
    blanks = [{'divName': DIV, 'team': 'A1', 'day': d} for d in (0, 1)]
    before, after, games, left = _fill(_at_most(5), blanks)
    assert len(games) == 1 and games[0]['day'] == 0
    assert left == [{'divName': DIV, 'team': 'A1', 'day': 1, 'reason': 'maxGamesPerTeam'}]
    more, text = _added(_at_most(5), before['sched'], after['sched'])
    assert not more, text


def test_the_whole_step_after_the_solve_keeps_every_team_within_the_range():
    # Nothing placed yet: every team has a day without a game on each day. The
    # step adds the 3rd places' training games and fills blank days, and the
    # referee then finds no team above "At most" whatever place it finishes in.
    cfg = _at_most(5)
    ctx = scheduler._build_context(cfg)
    after = scheduler._apply_no_blank_day_check(_sched(3, []), ctx)
    report = referee.check(cfg, after['sched'], [])
    assert not [b for b in report['breaks'] if b['rule'] == 'games_per_team' and b['kind'] == 'over'], \
        referee.summary(report)
    assert any(w.get('reason') == 'maxGamesPerTeam' for w in after['sched']['noBlankDayWarnings'])
