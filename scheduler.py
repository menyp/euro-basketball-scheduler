"""
EYBC Tournament Scheduler — CP-SAT Constraint Solver

Iterative two-phase model using Google OR-Tools CP-SAT:
  Phase 1: RR placement — assign every RR game to (day, slot, court).
  Phase 2: PO placement — assign playoff games with RR frozen.
           Partial placement allowed; blocked games reported.

If Phase 2 can't place all PO games, the iterative wrapper extracts a
conflict certificate (which RR-occupied cells block which PO games),
feeds it back as forbidden cells for Phase 1, and re-solves. Up to 4
iterations before bailing out with whatever partial schedule we have.

Usage:
  from scheduler import solve_schedule
  result = solve_schedule(config)  # config dict from the frontend
"""

from ortools.sat.python import cp_model
from itertools import combinations
from collections import Counter, defaultdict
import copy
import json
import os
import time
import re

from rule_numbers import (SLOT_MINUTES, REST_SAME_VENUE, REST_VENUE_CHANGE, PREFERRED_REST,
                          MIN_GAMES_PER_TEAM, MAX_GAMES_PER_TEAM, SHOW_COURT_COUNT,
                          SHOW_COURT_DIVISIONS)


MAX_ITERATIONS = 4
UNPLACED_WEIGHT = 1_000_000  # dominates any soft-preference penalty
# Games per team over the whole tournament, training games included (owner
# rule, 4 December 2026: 4 to 5). Setup sends `minGamesPerTeam` ("At least",
# 0 = no minimum) and `maxGamesPerTeam` ("At most") since story 3.8c (#108); a
# config without them gets the defaults MIN_GAMES_PER_TEAM and
# MAX_GAMES_PER_TEAM, from the shared list (rule_numbers.json, #46).

# Show courts (story #107): the Finals of the ticked divisions try to use the
# main venue's last SHOW_COURT_COUNT courts. Setup sends `showCourts` (on/off)
# and `showCourtDivs` (the ticked divisions); a config without them gets the
# defaults (SHOW_COURT_COUNT and SHOW_COURT_DIVISIONS, from the shared list,
# rule_numbers.json, #46), which match the old fixed U18 rule.
# It is a preference, never a reason to leave a Final out. Owner decision of
# 6 December 2026: when more ticked Finals want the Final time than there are
# show courts, the time wins. So the penalty for a Final off the show courts
# (this weight x the division's age weight, 1..4: at most 16) stays below the
# cost of moving a Final one slot away from its target time (18 x age weight
# per 90 minutes, minus 1 for the earlier slot: at least 17). Older divisions
# pay more, so they get the show courts first.
SHOW_COURT_WEIGHT = 4

# Global court numbering used by the Basketball Complex signage:
# Blanes 1-6, Palafolls 7-8, Tordera 9-10, Pineda 11. Applied per-venue
# (case-insensitive). Unrecognised venues fall back to "<Venue> Court N".
GLOBAL_COURT_START = {'blanes': 1, 'palafolls': 7, 'tordera': 9, 'pineda': 11}


def _global_court_name(venue, idx):
    start = GLOBAL_COURT_START.get((venue or '').lower())
    if start is not None:
        return f'Court {start + idx}'
    return f'{venue} Court {idx + 1}'


# ── Live progress state (read by /api/progress for UI banner) ────────────────
_progress_state = {
    'active': False,
    'iteration': 0,
    'max_iterations': MAX_ITERATIONS,
    'phase': '',
    'last_result': '',
    'started_at': None,
    'elapsed': 0,
}


def _progress(phase, **fields):
    """Update _progress_state and mirror the message to stdout."""
    _progress_state['phase'] = phase
    _progress_state.update(fields)
    if _progress_state.get('started_at'):
        _progress_state['elapsed'] = int(time.time() - _progress_state['started_at'])
    print(f"[Scheduler] {phase}")


def _progress_reset():
    _progress_state.update({
        'active': True,
        'iteration': 0,
        'max_iterations': MAX_ITERATIONS,
        'phase': 'Initializing...',
        'last_result': '',
        'started_at': time.time(),
        'elapsed': 0,
    })


def _progress_done(phase='Done'):
    _progress_state['active'] = False
    _progress_state['phase'] = phase


def _detect_blank_days(assembled, divisions, n_days):
    """Walk an assembled schedule and return blank (team, day) pairs.

    A team T in group X with positions 1..k is non-blank on day d iff:
      (a) Concrete: a game on d names T as t1 or t2.
      (b) Position-covered: ALL k positions of group X are covered by
          placeholder games on day d (regardless of which position T
          ends up at, T plays).
      (c) Downstream TBD: a game on d in T's division has empty t1/t2
          (Final / 3rd Place / medal final waiting on SF results).

    Mirrors tools/measure_blank_days.measure() exactly so verification scripts
    and live solver runs agree on what constitutes a blank.
    """
    import re
    placeholder_re = re.compile(
        r'^(?:1st|2nd|3rd|4th|5th|6th|7th|8th)\s+Group\s+([A-Z])$'
    )

    sched = assembled.get('sched', {})
    team_to_group = {}
    group_to_size = {}
    all_teams = []
    for div in divisions:
        div_name = div.get('name', '')
        mg = div.get('manualGroups') or []
        for gi, grp in enumerate(mg):
            letter = chr(65 + gi)
            group_to_size[(div_name, letter)] = len(grp)
            for t in grp:
                team_to_group[(div_name, t)] = letter
                all_teams.append((div_name, t))

    concrete = {}
    position_coverage = {}
    div_tbd = {}

    # (division, day, game) for every game: the solver's, and the training
    # games already in the schedule. A training game for a group place counts
    # like a playoff game for that place (#51: a division of 3 teams gets
    # training games for its 1st, 2nd and 3rd place on the Final's day, so
    # nobody there has a day without a game).
    day_games = []
    for d_blk in sched.get('gameDays', []):
        d_idx = d_blk.get('dayIndex')
        if d_idx is None or d_idx >= n_days:
            continue
        for divb in d_blk.get('divs', []):
            dn = divb.get('name', '')
            buckets = []
            if divb.get('groups'):
                for gv in divb['groups'].values():
                    buckets.append(gv.get('games', []))
            elif divb.get('games'):
                buckets.append(divb['games'])
            for games in buckets:
                day_games.extend((dn, d_idx, g) for g in games)
    for tg in sched.get('trainingGames') or []:
        if isinstance(tg.get('day'), int) and 0 <= tg['day'] < n_days:
            day_games.append((tg.get('divName', ''), tg['day'], tg))

    for dn, d_idx, g in day_games:
        t1 = g.get('t1', '')
        t2 = g.get('t2', '')
        if not t1 and not t2:
            div_tbd.setdefault(dn, [0] * n_days)[d_idx] += 1
            continue
        for raw in (t1, t2):
            if not raw:
                continue
            m = placeholder_re.match(raw)
            if m:
                position = raw.split(' Group ', 1)[0].strip()
                position_coverage.setdefault(
                    (dn, m.group(1), d_idx), set()
                ).add(position)
            else:
                if (dn, raw) in team_to_group:
                    concrete.setdefault(
                        (dn, raw), [0] * n_days
                    )[d_idx] += 1

    POSITION_LABELS = ['1st', '2nd', '3rd', '4th', '5th', '6th', '7th', '8th']
    blank_pairs = []
    for div_name, team in all_teams:
        letter = team_to_group.get((div_name, team), '')
        group_size = group_to_size.get((div_name, letter), 1)
        required = set(POSITION_LABELS[:group_size])
        counts = concrete.get((div_name, team), [0] * n_days)
        tbd = div_tbd.get(div_name, [0] * n_days)
        for d_idx in range(n_days):
            if counts[d_idx] > 0 or tbd[d_idx] > 0:
                continue
            covered = position_coverage.get((div_name, letter, d_idx), set())
            if required.issubset(covered):
                continue
            blank_pairs.append({'divName': div_name, 'team': team, 'day': d_idx})
    return blank_pairs


# ── What a team plays, or may play, on a day ─────────────────────────────────
# The steps after the solve (training games, blank-day rotation) must keep the
# rules the solver keeps. A playoff game often names a group place ("2nd Group
# B") or nobody yet (a Final), so it counts for every team that could end up
# in it, as the referee counts it.

_GROUP_PLACE_RE = re.compile(r'^\d+(?:st|nd|rd|th)\s+Group\s+([A-Z])$')
_GROUP_POS_RE = re.compile(r'^(\d+)(?:st|nd|rd|th)\s+Group\s+([A-Z])$')     # place, group letter


def _ordinal(n):
    return '%d%s' % (n, 'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th'))


def _div_game_lists(divb):
    """The game lists of one division on one day: d.groups[...].games (group
    games, and playoffs stored the same way) and d.games (the other playoff shape)."""
    lists = [gv.get('games') or [] for gv in (divb.get('groups') or {}).values()]
    if divb.get('games'):
        lists.append(divb['games'])
    return lists


def _occupied_cells(sched):
    """{(day, time, court)} of every game in the schedule, training games
    included: one court, one game."""
    occupied = set()
    for d_blk in sched.get('gameDays', []):
        d = d_blk.get('dayIndex')
        if d is None:
            continue
        for divb in d_blk.get('divs', []):
            for games in _div_game_lists(divb):
                for g in games:
                    occupied.add((d, g.get('time', ''), g.get('court', '')))
    for tg in sched.get('trainingGames') or []:
        occupied.add((tg.get('day'), tg.get('time', ''), tg.get('court', '')))
    return occupied


def _team_day_load(sched, ctx):
    """(div, team, day) -> [{'time', 'loc', 'named'}] for every game the team
    plays or may play that day, training games already in the schedule included.

    named is True for a game that names the team. It is False for a game the
    team may end up in: a side such as '2nd Group B' or '4th Group B' could be
    any team of Group B, and a playoff game with no teams named yet (a Final)
    could be any team of the division.
    """
    members, div_teams = {}, {}
    for d in ctx.get('divisions') or []:
        mg = d.get('manualGroups') or []
        div_teams[d.get('name')] = [t for grp in mg for t in grp]
        for gi, grp in enumerate(mg):
            members[(d.get('name'), chr(65 + gi))] = list(grp)

    load = defaultdict(list)

    def add(div, day, g):
        entry = {'time': g.get('time', ''), 'loc': g.get('loc', '')}
        sides = [s for s in (g.get('t1'), g.get('t2')) if s and s != 'TBD']
        if not sides:
            if g.get('lbl'):
                for t in div_teams.get(div, []):
                    load[(div, t, day)].append(dict(entry, named=False, place=None))
            return
        for s in sides:
            m = _GROUP_PLACE_RE.match(s)
            if m:
                # place: the group place this game is for ('3rd Group A'), so a
                # training game for that same place can keep rest from it.
                for t in members.get((div, m.group(1)), []):
                    load[(div, t, day)].append(dict(entry, named=False, place=s))
            else:
                load[(div, s, day)].append(dict(entry, named=True, place=None))

    for d_blk in sched.get('gameDays') or []:
        day = d_blk.get('dayIndex')
        if day is None:
            continue
        for divb in d_blk.get('divs', []):
            for games in _div_game_lists(divb):
                for g in games:
                    add(divb.get('name', ''), day, g)
    for tg in sched.get('trainingGames') or []:
        add(tg.get('divName', ''), tg.get('day'), tg)
    return load


def _keeps_rest(entries, s_min, venue, ctx):
    """True when a game starting at s_min at `venue` keeps the rest rules against
    every game in `entries` (start to start: never in the same slot,
    REST_SAME_VENUE at the same venue, _venue_change_rest after a venue change)."""
    venue_change_rest = _venue_change_rest(ctx)
    for e in entries:
        if not e.get('time'):
            continue
        gap = abs(_time_to_min(e['time']) - s_min)
        same_v = (e.get('loc') or '').lower() == (venue or '').lower()
        if gap < SLOT_MINUTES:
            return False
        if ctx['rule_rest'] and same_v and gap < REST_SAME_VENUE:
            return False
        if not same_v and gap < venue_change_rest:
            return False
    return True


def _most_games(entries):
    """The most games a team can play on a day, from its _team_day_load entries:
    every game that names it, plus the games of the one group place it finishes
    in (a place can have two that day since #51: a training game and the Final,
    say), and at least one for a game no one is named in yet (a Final waiting
    for its semi-finals): a team that may reach the playoffs that day can only
    reach the games of its group, and it takes one place in its group."""
    named = sum(1 for e in entries if e['named'])
    per_place = Counter((e['place'], e['time'], e['loc']) for e in entries if not e['named'] and e.get('place'))
    by_place = Counter(place for place, _t, _l in per_place)
    open_game = any(not e['named'] and not e.get('place') for e in entries)
    return named + max(max(by_place.values(), default=0), 1 if open_game else 0)


def _tournament_games(sched, ctx):
    """(div, team) -> the most games the team can play in the whole
    tournament, whatever place it finishes in its group: its group games and
    the playoff games of that place (ctx['place_games'], from the bracket),
    plus the training games already in the schedule, for the team itself or
    for a group place it may finish in. The steps after the solve add to it
    as they place training games, so none takes a team above "At most"
    (maxGamesPerTeam, story 3.8c, #108)."""
    named, per_place = Counter(), Counter()
    for tg in sched.get('trainingGames') or []:
        div = tg.get('divName', '')
        for side in (tg.get('t1'), tg.get('t2')):
            m = _GROUP_POS_RE.match(side or '')
            if m:
                per_place[(div, m.group(2), int(m.group(1)))] += 1
            elif side and side != 'TBD':
                named[(div, side)] += 1
    place_games = ctx.get('place_games') or {}
    out = Counter()
    for (div, letter), members in (ctx.get('groups') or {}).items():
        most = max((n + per_place[(dv, lt, place)] for (dv, lt, place), n in place_games.items()
                    if dv == div and lt == letter), default=len(members) - 1)
        for team in members:
            out[(div, team)] = named[(div, team)] + most
    return out


def _place_training_games(assembled, blank_pairs, ctx):
    """Pair blank teams within the same division on the same day into
    training games and place each pair in a free (court, time) slot.

    Returns (training_games, remaining_blanks).

    Pairing policy: same-division only. Odd-team-out stays blank (no
    cross-division fallback to avoid age/skill mismatches).
    Slot policy: a free, non-blacked-out (court, time) on the blank day that
    keeps both teams' rules: division venues, team and zone venue blocks, late
    arrival, the games-per-day limit, and rest from every game either team
    plays or may play that day (a playoff game of its group, a training game
    already in the schedule, such as one the page asked for).
    Games-per-team policy (story 3.8c, #108): a team that already plays "At
    most" games in the tournament (maxGamesPerTeam) gets no training game and
    keeps its blank day, marked reason 'maxGamesPerTeam' for the organiser.
    """
    if not blank_pairs:
        return [], []

    sched = assembled.get('sched', {})
    courts = ctx['courts']
    day_slots = ctx['day_slots']
    max_gpd = ctx['max_gpd']
    div_allowed_courts = ctx.get('div_allowed_courts', {})
    team_blocked_courts = ctx.get('team_blocked_courts', {})
    team_arrival_min = ctx.get('team_arrival_min', {})

    # Courts already taken, training games already in the schedule included.
    occupied = _occupied_cells(sched)
    # What each team plays, or may play, on each day.
    load = _team_day_load(sched, ctx)
    # The most games each team can play in the tournament, and the limit.
    totals = _tournament_games(sched, ctx)
    max_games = ctx.get('max_games', MAX_GAMES_PER_TEAM)

    # Bucket blank teams by (divName, day).
    buckets = {}
    for b in blank_pairs:
        buckets.setdefault((b['divName'], b['day']), []).append(b['team'])

    training_games = []
    remaining = []
    full = []        # already at "At most": they keep the blank day

    # Iterate buckets in deterministic order for reproducibility.
    for (div_name, day) in sorted(buckets.keys()):
        teams_sorted = []
        for t in sorted(buckets[(div_name, day)]):
            if totals[(div_name, t)] >= max_games:
                full.append({'divName': div_name, 'team': t, 'day': day, 'reason': 'maxGamesPerTeam'})
            else:
                teams_sorted.append(t)
        # Pre-compute the effective allowed-court set for each team in this
        # bucket so we can intersect at placement time. Honors:
        # - div_allowed_courts (division mandatory venues)
        # - team_blocked_courts (per-team venue blocks, including zone rules
        #   lowered in by _build_context)
        all_idx = set(range(len(courts)))
        div_allowed = div_allowed_courts.get(div_name)
        if div_allowed is None:
            div_allowed = all_idx
        i = 0
        while i + 1 < len(teams_sorted):
            t1, t2 = teams_sorted[i], teams_sorted[i + 1]
            i += 2
            t1_blocked = team_blocked_courts.get((div_name, t1), set())
            t2_blocked = team_blocked_courts.get((div_name, t2), set())
            eff_allowed = div_allowed - t1_blocked - t2_blocked
            loads = (load[(div_name, t1, day)], load[(div_name, t2, day)])
            if not eff_allowed or any(_most_games(tl) >= max_gpd for tl in loads):
                # No legal court for this pair, or a team is already at its
                # games limit that day — drop to remaining.
                remaining.append({'divName': div_name, 'team': t1, 'day': day})
                remaining.append({'divName': div_name, 'team': t2, 'day': day})
                continue
            t1_arr = team_arrival_min.get((div_name, t1, day), -1)
            t2_arr = team_arrival_min.get((div_name, t2, day), -1)
            min_start = max(t1_arr, t2_arr)

            placed = False
            for s_min in day_slots[day]:
                if min_start > 0 and s_min < min_start:
                    continue
                t_str = _min_to_time(s_min)
                for c_idx in sorted(eff_allowed):
                    c = courts[c_idx]
                    if (day, t_str, c['name']) in occupied:
                        continue
                    if _is_blacked_out(ctx, c_idx, day, s_min):
                        continue
                    if not all(_keeps_rest(tl, s_min, c['venue'], ctx) for tl in loads):
                        continue
                    occupied.add((day, t_str, c['name']))
                    training_games.append({
                        'day': day,
                        'divName': div_name,
                        't1': t1, 't2': t2,
                        'time': t_str,
                        'court': c['name'],
                        'loc': c['venue'],
                        'isTraining': True,
                    })
                    for tl in loads:
                        tl.append({'time': t_str, 'loc': c['venue'], 'named': True})
                    totals[(div_name, t1)] += 1
                    totals[(div_name, t2)] += 1
                    placed = True
                    break
                if placed:
                    break

            if not placed:
                # No free slot: both teams stay blank.
                remaining.append({'divName': div_name, 'team': t1, 'day': day})
                remaining.append({'divName': div_name, 'team': t2, 'day': day})

        if i < len(teams_sorted):
            # Odd team — no partner in this division on this day.
            remaining.append({'divName': div_name, 'team': teams_sorted[i], 'day': day})

    # Unpaired blanks: instead of leaving them as warnings, place a TBD
    # training game on the optimal slot — the (time, court) on the blank day
    # that maximizes the number of viable same-division opponents the admin
    # can pick later. The picker UI lets them choose; we just put the slot in
    # the spot that gives them the most (and best) options.
    extra, still_unhandled = _place_tbd_for_unpaired(remaining, sched, occupied, ctx, load, totals)
    training_games.extend(extra)
    return training_games, full + still_unhandled


def _gather_team_day_games(sched, training_games=None):
    """Build {(div, team, day): [game_dict_with_time_court_loc, ...]} from the
    assembled schedule plus any already-placed training games. Used by the
    opponent-viability scoring below."""
    out = defaultdict(list)
    for d_blk in (sched.get('gameDays') or []):
        d = d_blk.get('dayIndex')
        if d is None:
            continue
        for divb in d_blk.get('divs', []):
            game_lists = []
            if divb.get('groups'):
                for gv in divb['groups'].values():
                    game_lists.append(gv.get('games', []))
            elif divb.get('games'):
                game_lists.append(divb['games'])
            for games in game_lists:
                for g in games:
                    for tm in (g.get('t1'), g.get('t2')):
                        if not tm:
                            continue
                        out[(divb.get('name'), tm, d)].append({
                            'time': g.get('time', ''),
                            'court': g.get('court', ''),
                            'loc':   g.get('loc', ''),
                        })
    for tg in (training_games or []):
        for tm in (tg.get('t1'), tg.get('t2')):
            if not tm or tm == 'TBD':
                continue
            out[(tg.get('divName'), tm, tg.get('day'))].append({
                'time': tg.get('time', ''),
                'court': tg.get('court', ''),
                'loc':   tg.get('loc', ''),
            })
    return out


def _count_viable_opponents(div, exclude_team, day, slot_min, court_idx, ctx,
                            team_day_games, occupied, division_teams):
    """For a candidate (day, slot, court), count same-division teams that
    could be a viable opponent for `exclude_team`. Returns (count, total_gap)
    so callers can tie-break on rest quality.

    Viable = not at maxGPD, not already in this slot, and meets the configured
    rest threshold vs each of their existing same-day games."""
    courts = ctx['courts']
    max_gpd = ctx['max_gpd']
    rule_rest = ctx['rule_rest']
    venue_change_rest = _venue_change_rest(ctx)
    slot_venue = courts[court_idx]['venue']
    slot_court_name = courts[court_idx]['name']

    count = 0
    total_gap = 0
    SENTINEL_FREE_DAY = 24 * 60  # rest gap treated as "max" when team has no games on the day

    for team in division_teams:
        if team == exclude_team:
            continue
        games = team_day_games.get((div, team, day), [])
        # Skip if team is already in the exact slot (would be double-booked).
        if any(g['time'] == _min_to_time(slot_min) and g['court'] == slot_court_name for g in games):
            continue
        # Skip if at or above maxGPD on this day (training games count).
        if len(games) >= max_gpd:
            continue
        # Check rest vs each of team's games on this day.
        min_gap = SENTINEL_FREE_DAY
        rest_ok = True
        for g in games:
            other_min = _time_to_min(g['time']) if g['time'] else None
            if other_min is None:
                continue
            gap = abs(other_min - slot_min)
            same_v = (g['loc'] or '').lower() == slot_venue.lower()
            if rule_rest and same_v and gap < REST_SAME_VENUE:
                rest_ok = False
                break
            if not same_v and gap < venue_change_rest:
                rest_ok = False
                break
            if gap < min_gap:
                min_gap = gap
        if not rest_ok:
            continue
        count += 1
        total_gap += min_gap
    return count, total_gap


def _place_tbd_for_unpaired(remaining, sched, occupied, ctx, load=None, totals=None):
    """For each unpaired blank-day team, place a single training game on their
    blank day at the slot that maximizes viable same-division opponents.

    The slot keeps the team's own rules: division venues, team and zone venue
    blocks, late arrival, the games-per-day limit, and rest from every game it
    plays or may play that day (`load`, from _team_day_load). The opponent's
    rules are checked when the organiser picks one. A team already at "At
    most" games in the tournament (`totals`, from _tournament_games) gets none.

    `occupied`, `load` and `totals` are mutated as each TBD game is placed so
    subsequent placements see the slot as taken. Returns (placed_games,
    still_unhandled). If a team has no legal free slot on its day at all, or
    is at "At most", it falls through to still_unhandled (the warning path).
    """
    if not remaining:
        return [], []
    courts = ctx['courts']
    day_slots = ctx['day_slots']
    max_gpd = ctx['max_gpd']
    all_courts = set(range(len(courts)))
    div_allowed_courts = ctx.get('div_allowed_courts', {})
    team_blocked_courts = ctx.get('team_blocked_courts', {})
    team_arrival_min = ctx.get('team_arrival_min', {})
    if load is None:
        load = _team_day_load(sched, ctx)
    if totals is None:
        totals = _tournament_games(sched, ctx)
    max_games = ctx.get('max_games', MAX_GAMES_PER_TEAM)
    placed = []
    still = []

    # Pre-compute team-day game lists ONCE; subsequent placements add to it.
    team_day_games = _gather_team_day_games(sched, training_games=None)

    # Sort by day, division, team for determinism.
    for entry in sorted(remaining, key=lambda r: (r['day'], r['divName'], r['team'])):
        team = entry['team']
        day = entry['day']
        div = entry['divName']
        if totals[(div, team)] >= max_games:
            still.append(dict(entry, reason='maxGamesPerTeam'))
            continue
        # Same-division roster (skip self).
        division_teams = []
        for d_obj in ctx.get('divisions', []):
            if d_obj.get('name') == div:
                division_teams = list(d_obj.get('teams') or [])
                break
        allowed = div_allowed_courts.get(div)
        team_courts = (all_courts if allowed is None else set(allowed)) - team_blocked_courts.get((div, team), set())
        arrival = team_arrival_min.get((div, team, day), -1)
        own = load[(div, team, day)]

        best = None  # (count, total_gap, slot_min, court_idx, t_str, court_name, court_venue)
        if _most_games(own) < max_gpd:
            for s_min in day_slots[day]:
                if arrival > 0 and s_min < arrival:
                    continue
                t_str = _min_to_time(s_min)
                for c_idx in sorted(team_courts):
                    c = courts[c_idx]
                    if (day, t_str, c['name']) in occupied or _is_blacked_out(ctx, c_idx, day, s_min):
                        continue
                    if not _keeps_rest(own, s_min, c['venue'], ctx):
                        continue
                    cnt, gap_sum = _count_viable_opponents(
                        div, team, day, s_min, c_idx, ctx,
                        team_day_games, occupied, division_teams
                    )
                    key = (cnt, gap_sum, -s_min)  # higher viable, higher rest, earlier slot
                    if best is None or key > (best[0], best[1], -best[2]):
                        best = (cnt, gap_sum, s_min, c_idx, t_str, c['name'], c['venue'])

        if best is None:
            # No legal free slot on this day — leave as a warning.
            still.append(entry)
            continue

        cnt, gap_sum, s_min, c_idx, t_str, c_name, c_venue = best
        occupied.add((day, t_str, c_name))
        tg = {
            'day':       day,
            'divName':   div,
            't1':        team,
            't2':        'TBD',
            'time':      t_str,
            'court':     c_name,
            'loc':       c_venue,
            'isTraining': True,
        }
        placed.append(tg)
        # Make the new training game visible to subsequent viability checks.
        team_day_games[(div, team, day)].append({'time': t_str, 'court': c_name, 'loc': c_venue})
        own.append({'time': t_str, 'loc': c_venue, 'named': True})
        totals[(div, team)] += 1

    return placed, still


def _place_required_training_games(assembled, ctx, unplaced=None):
    """Place explicit training-game requests from the frontend (asymmetric
    [4,3,3,3] divisions where the 4th team in the oversized group has no
    PO slot and needs a training game with a TBD opponent).

    Each request is placed on its requested day (default: last day) preferring
    its requested venue. If the preferred venue has no free slot on the day,
    falls back to the venue with the most empty slots on that day.

    The game keeps the rules of every team that could fill it (for '4th Group
    X', every team of Group X): division venues, team and zone venue blocks,
    late arrival, the games-per-day limit and rest from their other games that
    day. It keeps off the last slot of the last day (the Finals) when it can.
    A request with no slot that keeps the rules is not placed; it is added to
    `unplaced` as {'divName', 'team', 'day'} so the organiser sees it.

    Returns list of training-game dicts (same shape as _place_training_games).
    """
    required = ctx.get('required_training_games') or []
    if not required:
        return []
    if unplaced is None:
        unplaced = []

    sched = assembled.get('sched', {})
    courts = ctx['courts']
    day_slots = ctx['day_slots']
    n_days = ctx['n_days']
    max_gpd = ctx['max_gpd']
    div_allowed_courts = ctx.get('div_allowed_courts', {})
    team_blocked_courts = ctx.get('team_blocked_courts', {})
    team_arrival_min = ctx.get('team_arrival_min', {})
    divisions_cfg = ctx.get('divisions', [])

    occupied = _occupied_cells(sched)
    load = _team_day_load(sched, ctx)

    def _placeholder_group_teams(div_name, placeholder):
        """If t1 is a placeholder like '4th Group X', return the list of
        teams in that group so we can union-check their venue blocks. Empty
        list when t1 is a concrete team name."""
        m = re.match(r'^(?:\d+(?:st|nd|rd|th))\s+Group\s+([A-Z])$', placeholder or '')
        if not m:
            return []
        idx = ord(m.group(1)) - ord('A')
        for d_cfg in divisions_cfg:
            if d_cfg.get('name') == div_name:
                mg = d_cfg.get('manualGroups') or []
                if 0 <= idx < len(mg):
                    return list(mg[idx])
                break
        return []

    def _place_one(req, day):
        """The training game for one request on one day, or None when no
        court and slot that day keep every rule."""
        pref_venue = (req.get('preferredVenue') or '').lower()
        div_name = req.get('divName', '')

        # Every team that could fill this game: the teams of the group a
        # placeholder such as '4th Group X' names, or the named teams. If ANY
        # of them is blocked from a court, the court is out — the 4th-place
        # finisher might be that team and we can't tell upfront.
        all_idx = set(range(len(courts)))
        div_allowed = div_allowed_courts.get(div_name)
        if div_allowed is None:
            div_allowed = all_idx
        group_teams = (_placeholder_group_teams(div_name, req.get('t1'))
                       or [t for t in (req.get('t1'), req.get('t2')) if t and t != 'TBD'])
        blocked_union = set()
        for tm in group_teams:
            blocked_union |= team_blocked_courts.get((div_name, tm), set())
        eff_allowed = div_allowed - blocked_union
        latest_arrival = max([team_arrival_min.get((div_name, tm, day), -1) for tm in group_teams] or [-1])
        # Rest from the games those teams play that day: their named games, and
        # for a group place ('3rd Group A') the playoff games of that same place
        # (the 5th-place game, say). Other places of the group are left out:
        # whoever finishes 3rd plays none of them.
        place = req.get('t1') if _GROUP_PLACE_RE.match(req.get('t1') or '') else None

        def _theirs(tm, d):
            return [e for e in load[(div_name, tm, d)] if e['named'] or (place and e.get('place') == place)]
        their_games = [e for tm in group_teams for e in _theirs(tm, day)]
        at_limit = any(len({(e['time'], e['loc']) for e in _theirs(tm, day)}) >= max_gpd for tm in group_teams)
        # A game for a group place can only be played once the group is over,
        # so it starts after the group's last game that day, and there may be
        # none on a later day.
        group_done_after = -1
        if place:
            named_today = [_time_to_min(e['time']) for tm in group_teams for e in load[(div_name, tm, day)]
                           if e['named'] and e['time']]
            group_done_after = max(named_today or [-1])
            if any(e['named'] for tm in group_teams for d2 in range(day + 1, n_days) for e in load[(div_name, tm, d2)]):
                eff_allowed = set()
        if not eff_allowed or at_limit:
            return None

        # Choose a court + slot. Required training games keep off the final
        # slot of the last day when they can — that's the Finals /
        # closing-ceremony slot — but never break a rule to do it: a game for
        # '4th Group X' does not go to a venue a team of Group X is barred
        # from (an earlier version relaxed the blocks here).
        is_last_day = (day == n_days - 1)
        last_slot = day_slots[day][-1] if day_slots[day] else None

        def _pick(allowed_set, avoid_last):
            def _skip(s_min):
                if latest_arrival > 0 and s_min < latest_arrival:
                    return True
                if s_min <= group_done_after:
                    return True
                return avoid_last and is_last_day and s_min == last_slot

            def _fits(s_min, c):
                return _keeps_rest(their_games, s_min, c['venue'], ctx)
            ranked = []
            for c_idx in allowed_set:
                c = courts[c_idx]
                free = 0
                for s_min in day_slots[day]:
                    if _skip(s_min): continue
                    t_str = _min_to_time(s_min)
                    if (day, t_str, c['name']) in occupied: continue
                    if not _fits(s_min, c): continue
                    if _is_blacked_out(ctx, c_idx, day, s_min): continue
                    free += 1
                if free > 0:
                    tier = 0 if c['venue'].lower() == pref_venue else 1
                    ranked.append((tier, -free, c_idx, c))
            ranked.sort()
            for _, _, c_idx, c in ranked:
                for s_min in day_slots[day]:
                    if _skip(s_min): continue
                    t_str = _min_to_time(s_min)
                    if (day, t_str, c['name']) in occupied: continue
                    if not _fits(s_min, c): continue
                    if _is_blacked_out(ctx, c_idx, day, s_min): continue
                    return (c_idx, c, t_str)
            return None

        pick = _pick(eff_allowed, True) or _pick(eff_allowed, False)
        if not pick:
            return None
        c_idx, c, t_str = pick
        return {
            'day':      day,
            'divName':  div_name,
            't1':       req['t1'],
            't2':       req['t2'],
            'time':     t_str,
            'court':    c['name'],
            'loc':      c['venue'],
            'isTraining': True,
        }

    placed = []
    for req in required:
        last = req.get('day', 'last') == 'last'
        day = n_days - 1 if last else int(req['day'])
        not_placed = {'divName': req.get('divName', ''), 'team': req.get('t1', ''), 'day': day}
        # 'last' means the last day when it has room. When it has none, an
        # earlier day is tried, latest first, with every rule kept (for a group
        # place: only once its group is over). A full last day left places short
        # of 4 games in random setups (#51).
        game = None
        for try_day in (range(day, -1, -1) if last else [day]):
            game = _place_one(req, try_day)
            if game:
                break
        if not game:
            unplaced.append(not_placed)
            continue
        occupied.add((game['day'], game['time'], game['court']))
        placed.append(game)
        # The next requests see this game: a second training game for the
        # same place or team keeps one game at a time, rest and the daily
        # limit (a division of 3 needs two for its 3rd place, #51).
        for key, entries in _team_day_load({'trainingGames': [game]}, ctx).items():
            load[key].extend(entries)

    return placed


_COUNTRY_TAG_RE = re.compile(r'\s*\([A-Za-z]+\)\s*$')


def _club_stem(team_name):
    """Strip a trailing country tag like ' (USA)' so that 'ST. JOSEPHS
    BASKETBALL CLUB (IRE)' and 'ST. JOSEPHS BASKETBALL CLUB (USA)' map to
    the same club. Used by blank-rotation to spread blanks across orgs."""
    return _COUNTRY_TAG_RE.sub('', team_name or '').strip()


def _rotate_structural_blanks(assembled, blank_pairs, ctx):
    """In a 3-team round-robin group over 2 RR days, exactly one team is
    mathematically forced to have a blank day (C(3,2)=3 games can't be
    split 1+1+1 across 2 days). The solver picks WHICH team gets blanked
    fairly arbitrarily; this pass rotates the blank to a better-positioned
    candidate when possible.

    Scoring (higher = better blank choice):
      +1 per free (slot, court) on the candidate's blank day in their
         division-allowed courts (more = the auto-TBD picker has more
         viable opponents)
      +10 if the candidate's club isn't already blanked elsewhere in the
         tournament (spreads blanks across orgs)
      -5  if the candidate has a late-arrival rule on their blank day

    Mutates ``assembled.sched`` in place. Only applies a swap if the best
    feasible alternative beats the current blank's score by ``MIN_IMPROVEMENT``
    AND a constraint-safe target slot exists on the destination day.
    """
    if not blank_pairs:
        return
    MIN_IMPROVEMENT = 3

    sched = assembled.get('sched', {})
    courts = ctx['courts']
    day_slots = ctx['day_slots']
    n_days = ctx['n_days']
    max_gpd = ctx['max_gpd']
    lunch_start = ctx.get('lunch_start', -1)
    lunch_end = ctx.get('lunch_end', -1)
    div_allowed_courts = ctx.get('div_allowed_courts', {})
    team_blocked_courts = ctx.get('team_blocked_courts', {})
    team_arrival_min = ctx.get('team_arrival_min', {})
    divisions_cfg = ctx['divisions']
    po_days_per_div = ctx.get('po_days_per_div', {})
    rr_slot_mask = ctx.get('rr_slot_mask', {})
    # The main-venue group game is kept while that rule is Mandatory or High
    # Priority (#141): the rotation never undoes it. Off or no main venue: none.
    main_courts = set(ctx.get('blanes_courts') or []) if ctx.get('main_group_game', 'mandatory') != 'off' else set()
    court_idx_of = {c['name']: i for i, c in enumerate(courts)}

    # Map team -> group letter, group -> teams.
    team_to_letter = {}
    group_teams = {}
    for d_cfg in divisions_cfg:
        dn = d_cfg.get('name')
        mg = d_cfg.get('manualGroups', [])
        if not mg:
            continue
        for idx, group in enumerate(mg):
            letter = chr(ord('A') + idx)
            group_teams[(dn, letter)] = list(group)
            for t in group:
                team_to_letter[(dn, t)] = letter

    # Build sched index: occupied slots, team-day games, game locator.
    occupied = set()
    team_day_games = defaultdict(list)
    game_at = {}  # (div, frozenset({t1,t2})) -> {'day','group_key','game_ref'}
    group_games = defaultdict(list)  # (div, team) -> its group games (no playoffs)
    load = {}  # (div, team, day) -> what it plays or may play (_team_day_load)

    def _rebuild_indices():
        occupied.clear()
        team_day_games.clear()
        game_at.clear()
        group_games.clear()
        load.clear()
        # Every court taken, playoffs in both shapes and training games too.
        occupied.update(_occupied_cells(sched))
        load.update(_team_day_load(sched, ctx))
        for d_blk in (sched.get('gameDays') or []):
            d_idx = d_blk.get('dayIndex')
            if d_idx is None:
                continue
            for divb in d_blk.get('divs', []):
                dn = divb.get('name', '')
                if not divb.get('groups'):
                    continue
                for gk, gv in divb['groups'].items():
                    for g in (gv.get('games') or []):
                        time = g.get('time', '')
                        court = g.get('court', '')
                        loc = g.get('loc', '')
                        t1 = g.get('t1', '')
                        t2 = g.get('t2', '')
                        if not time or not court:
                            continue
                        if t1:
                            team_day_games[(dn, t1, d_idx)].append(
                                {'time': time, 'court': court, 'loc': loc})
                        if t2:
                            team_day_games[(dn, t2, d_idx)].append(
                                {'time': time, 'court': court, 'loc': loc})
                        if t1 and t2:
                            game_at[(dn, frozenset([t1, t2]))] = {
                                'day': d_idx,
                                'group_key': gk,
                                'game_ref': g,
                            }
                        if not g.get('lbl'):
                            for t in (t1, t2):
                                if t:
                                    group_games[(dn, t)].append(g)
    _rebuild_indices()

    # When each division's playoffs begin: (day, start minute).
    first_playoff = {}
    for d_blk in (sched.get('gameDays') or []):
        d_idx = d_blk.get('dayIndex')
        if d_idx is None:
            continue
        for divb in d_blk.get('divs', []):
            dn = divb.get('name', '')
            for games in _div_game_lists(divb):
                for g in games:
                    if g.get('lbl') and g.get('time'):
                        key = (d_idx, _time_to_min(g['time']))
                        if dn not in first_playoff or key < first_playoff[dn]:
                            first_playoff[dn] = key

    # Group blanks by (div, letter).
    blanks_by_group = defaultdict(list)
    for bp in blank_pairs:
        letter = team_to_letter.get((bp['divName'], bp['team']))
        if letter is None:
            continue
        blanks_by_group[(bp['divName'], letter)].append(bp)

    # Cross-tournament club blank counts. Updated as we apply swaps so later
    # groups in the iteration see the latest state.
    blanked_clubs = defaultdict(int)
    for bp in blank_pairs:
        blanked_clubs[_club_stem(bp['team'])] += 1

    def score_blank(div, team, blank_day, is_current_blank=False,
                    current_blank_club=None):
        # Free-slot count
        allowed = div_allowed_courts.get(div)
        if allowed is None:
            allowed = set(range(len(courts)))
        blocked = team_blocked_courts.get((div, team), set())
        eff_allowed = allowed - blocked
        arr_min = team_arrival_min.get((div, team, blank_day), -1)
        free_count = 0
        for s_min in day_slots[blank_day]:
            if lunch_start <= s_min < lunch_end:
                continue
            if arr_min > 0 and s_min < arr_min:
                continue
            for c_idx in eff_allowed:
                court = courts[c_idx]
                if (blank_day, _min_to_time(s_min), court['name']) in occupied:
                    continue
                if _is_blacked_out(ctx, c_idx, blank_day, s_min):
                    continue
                free_count += 1
        # Club rotation: count blanks of this team's club EXCLUDING this team
        # in the hypothetical post-swap state.
        club = _club_stem(team)
        other_blanks = blanked_clubs.get(club, 0)
        if is_current_blank:
            # This team is in the current count; subtract 1 to get "other".
            other_blanks -= 1
        elif current_blank_club is not None and current_blank_club == club:
            # Post-swap the current_blank loses its blank, which was a hit
            # against this same club. Net -1 for this club.
            other_blanks -= 1
        club_bonus = 10 if other_blanks <= 0 else 0
        late_penalty = -5 if (div, team, blank_day) in team_arrival_min else 0
        return free_count + club_bonus + late_penalty

    def find_feasible_slot(div, t1, t2, dest_day, moved):
        """A slot on dest_day for moved (t1 vs t2) that keeps every rule the
        solver keeps for a group game."""
        allowed = div_allowed_courts.get(div)
        if allowed is None:
            allowed = set(range(len(courts)))
        eff_allowed = (allowed
                       - team_blocked_courts.get((div, t1), set())
                       - team_blocked_courts.get((div, t2), set()))
        if not eff_allowed:
            return None
        arr_t1 = team_arrival_min.get((div, t1, dest_day), -1)
        arr_t2 = team_arrival_min.get((div, t2, dest_day), -1)
        arr_min = max(arr_t1, arr_t2)
        t1_games = team_day_games.get((div, t1, dest_day), [])
        t2_games = team_day_games.get((div, t2, dest_day), [])
        # Games per day. On a playoff day of the division the solver keeps one
        # game free for a playoff game; and no team may reach more than the
        # limit counting the playoff and training games it may play that day.
        day_limit = max_gpd
        if dest_day in po_days_per_div.get(div, set()):
            day_limit = max(max_gpd - 1, 1)
        if len(t1_games) >= day_limit or len(t2_games) >= day_limit:
            return None
        t1_load = load.get((div, t1, dest_day), [])
        t2_load = load.get((div, t2, dest_day), [])
        if _most_games(t1_load) >= max_gpd or _most_games(t2_load) >= max_gpd:
            return None
        # A game leaving the main venue must not take away a team's only group
        # game there (the solver guarantees every team one).
        must_stay_main = court_idx_of.get(moved.get('court')) in main_courts and any(
            not any(g is not moved and court_idx_of.get(g.get('court')) in main_courts
                    for g in group_games.get((div, t), []))
            for t in (t1, t2))
        window = rr_slot_mask.get(dest_day, set())
        first_po = first_playoff.get(div)
        for s_idx, s_min in enumerate(day_slots[dest_day]):
            if s_idx not in window:
                continue  # the solver keeps these slots for playoffs
            if first_po is not None and (dest_day, s_min) >= first_po:
                continue  # group games come before the division's playoffs
            if lunch_start <= s_min < lunch_end:
                continue
            if arr_min > 0 and s_min < arr_min:
                continue
            for c_idx in sorted(eff_allowed):
                if must_stay_main and c_idx not in main_courts:
                    continue
                court = courts[c_idx]
                t_str = _min_to_time(s_min)
                if (dest_day, t_str, court['name']) in occupied:
                    continue
                if _is_blacked_out(ctx, c_idx, dest_day, s_min):
                    continue
                slot_venue = court['venue']
                if not _keeps_rest(t1_load + t2_load, s_min, slot_venue, ctx):
                    continue
                return (t_str, c_idx, court['name'], slot_venue)
        return None

    # Process each rotatable group.
    for (dn, letter), bps in list(blanks_by_group.items()):
        teams = group_teams.get((dn, letter), [])
        if len(teams) != 3 or len(bps) != 1:
            continue
        current_blank = bps[0]['team']
        blank_day = bps[0]['day']
        if current_blank not in teams:
            continue
        others = [t for t in teams if t != current_blank]
        if len(others) != 2:
            continue
        u, v = others
        g_tu = game_at.get((dn, frozenset([current_blank, u])))
        g_tv = game_at.get((dn, frozenset([current_blank, v])))
        g_uv = game_at.get((dn, frozenset([u, v])))
        if not (g_tu and g_tv and g_uv):
            continue
        busy_day = g_tu['day']
        if g_tv['day'] != busy_day or g_uv['day'] != blank_day:
            continue  # solver state isn't the canonical T-T / U-V layout

        current_score = score_blank(dn, current_blank, blank_day,
                                     is_current_blank=True)
        current_blank_club = _club_stem(current_blank)

        # Two alternatives: blank U on busy_day (by moving T-U to blank_day),
        # or blank V on busy_day (by moving T-V to blank_day).
        candidates = []
        for new_blank, move in [(u, g_tu), (v, g_tv)]:
            slot = find_feasible_slot(dn, current_blank, new_blank, blank_day, move['game_ref'])
            if slot is None:
                continue
            score = score_blank(dn, new_blank, busy_day,
                                current_blank_club=current_blank_club)
            candidates.append((score, new_blank, move, slot))
        if not candidates:
            continue
        candidates.sort(key=lambda c: -c[0])
        best_score, new_blank, move, slot = candidates[0]
        if best_score < current_score + MIN_IMPROVEMENT:
            continue

        # Apply the swap: relocate `move`'s game from busy_day to blank_day.
        new_time, new_court_idx, new_court_name, new_venue = slot
        old_day = move['day']
        gk = move['group_key']
        g_ref = move['game_ref']

        # Pop from old day's container.
        moved = None
        for divb in sched['gameDays'][old_day].get('divs', []):
            if divb.get('name') != dn or not divb.get('groups'):
                continue
            grp = divb['groups'].get(gk)
            if not grp:
                continue
            games = grp.get('games') or []
            for i, g in enumerate(games):
                if g is g_ref:
                    moved = games.pop(i)
                    break
            if moved is not None:
                break
        if moved is None:
            continue

        # Update game fields to the new slot.
        moved['time'] = new_time
        moved['court'] = new_court_name
        moved['loc'] = new_venue

        # Push into new day's container, creating the div / group containers
        # if missing.
        new_day_blk = sched['gameDays'][blank_day]
        target_divb = None
        for divb in new_day_blk.get('divs', []):
            if divb.get('name') == dn:
                target_divb = divb
                break
        if target_divb is None:
            # Build a minimal divb shell. Pick the colour from any other day's
            # divb for visual consistency.
            div_color = ''
            for any_d in (sched.get('gameDays') or []):
                for divb in any_d.get('divs', []):
                    if divb.get('name') == dn:
                        div_color = divb.get('color', '') or div_color
                        break
                if div_color:
                    break
            target_divb = {'name': dn, 'color': div_color, 'groups': {}}
            new_day_blk.setdefault('divs', []).append(target_divb)
        if not target_divb.get('groups'):
            target_divb['groups'] = {}
        if gk not in target_divb['groups']:
            target_divb['groups'][gk] = {'group': gk, 'games': []}
        target_divb['groups'][gk]['games'].append(moved)

        # Update bookkeeping for downstream iterations.
        blanked_clubs[_club_stem(current_blank)] -= 1
        blanked_clubs[_club_stem(new_blank)] += 1
        _rebuild_indices()  # cheap; tournaments are small


def _apply_no_blank_day_check(assembled, ctx):
    """Run post-hoc no-blank-day detection on the assembled schedule.

    Single flow: solver runs with hard NBD weights to minimize blanks; any
    surviving blanks are auto-filled by training games where pairable
    (same-division, same-day). Leftover unpairable blanks (odd-team-out
    or no free slot) are attached as warnings for manual admin handling.

    Also places explicit training-game requests from the frontend (asymmetric
    group cases) — those run unconditionally, regardless of rule_no_blank_day.
    They go into the schedule straight away, so the rotation and the fillers
    see their courts and times. A request with no slot that keeps the rules
    becomes a warning too.
    """
    sched = assembled.setdefault('sched', {})
    unplaced = []
    required_games = _place_required_training_games(assembled, ctx, unplaced)
    if required_games:
        sched['trainingGames'] = list(required_games)
    if not ctx.get('rule_no_blank_day', False):
        if unplaced:
            sched['noBlankDayWarnings'] = unplaced
        return assembled
    blank_pairs = _detect_blank_days(assembled, ctx['divisions'], ctx['n_days'])
    # Rotate structural blanks (3-team groups) to better-positioned teams
    # BEFORE placing training games, so the resulting TBD lands cleanly.
    _rotate_structural_blanks(assembled, blank_pairs, ctx)
    blank_pairs = _detect_blank_days(assembled, ctx['divisions'], ctx['n_days'])
    training_games, remaining = _place_training_games(assembled, blank_pairs, ctx)
    sched['trainingGames'] = required_games + training_games
    sched['noBlankDayWarnings'] = unplaced + remaining
    return assembled


def _unused_without_main_venue(sf, ctx):
    """With no main venue (#141): the main-venue settings that are set and so
    not used, in organiser words, for the setup check. A setting counts as set
    when its key is there and on, read as the solver reads it."""
    out = []
    mode = _mode_text(sf.get('mainVenueGroupGame'))
    if mode and mode != 'off':
        out.append('"every team plays a group game at the main venue" (%s)'
                   % ('High Priority' if mode == 'high-priority' else 'Mandatory'))
    for key, what in (('mainVenueFinal', 'Finals at the main venue'),
                      ('mainVenue3rd', '3rd place games at the main venue'),
                      ('mainVenueSF', 'semi-finals at the main venue')):
        if sf.get(key):
            out.append(what)
    if sf.get('showCourts'):
        ticked = sf.get('showCourtDivs')
        ticked = set(SHOW_COURT_DIVISIONS if ticked is None else ticked)
        divs = [d.get('name') for d in ctx['divisions'] if d.get('name') in ticked]
        if divs:
            out.append('the show courts for the Final%s of %s' % ('' if len(divs) == 1 else 's', ' and '.join(divs)))
    secondary = (sf.get('secondaryVenue') or '').strip()
    if secondary:
        out.append('the second venue "%s"' % secondary)
    return out


def _main_venue_block_clashes(config, ctx):
    """Playoff games a venue block leaves no place for (#141), as setup-check
    notes, one per division.

    While "every team plays a group game at the main venue" is Mandatory, a
    Mandatory team or zone venue block never takes in the main venue. With it
    High Priority or Off the block applies as written, and the playoff step
    keeps every playoff game a blocked team could reach (its group's) away
    from the blocked venue (_solve_phase2). A Final, 3rd place or semi-final
    that must be at the main venue (Mandatory) then has nowhere to go. The
    stop before Generate comes with #53; this is the note."""
    if not ctx.get('has_main_venue', True) or ctx.get('main_group_game', 'mandatory') == 'mandatory':
        return []
    main_courts = set(ctx['blanes_courts'])
    must = {kind for kind, on, mode in (('Final', ctx['main_venue_final'], ctx['main_venue_final_mode']),
                                         ('3rd', ctx['main_venue_3rd'], ctx['main_venue_3rd_mode']),
                                         ('SF', ctx['main_venue_sf'], ctx['main_venue_sf_mode']))
            if on and mode == 'mandatory'}
    if not main_courts or not must:
        return []
    courts = ctx['courts']
    team_div = ctx['team_div']
    main = ctx['main_venue']

    def blocks_main(rule):
        # Mandatory, and its venues (matched without case, as _build_context
        # does) take in every court of the main venue.
        if rule.get('mode', 'high-priority') != 'mandatory':
            return False
        names = {v.lower() for v in rule.get('venues') or [] if v}
        return main_courts <= {ci for ci, c in enumerate(courts) if c['venue'].lower() in names}

    why = {}            # (div, team) -> why it may not play at the main venue
    for rule in config.get('teamVenueRules') or []:
        if not blocks_main(rule):
            continue
        for e in rule.get('teams') or []:
            if isinstance(e, dict):
                key = ((e.get('div') or '').strip(), (e.get('team') or '').strip())
                if key in team_div:
                    why[key] = 'Team Venue Block'
    for rule in config.get('zoneVenueRules') or []:
        zone = (rule.get('zone') or '').strip().lower()
        if zone not in ('white', 'black') or not blocks_main(rule):
            continue
        for key, z in ctx['team_zone'].items():
            if z == zone and key not in why:
                why[key] = '%s zone: Zone Venue Block' % zone.capitalize()

    rounds, teams, order = defaultdict(list), defaultdict(set), []
    for pg in ctx['po_games']:
        div = pg['divName']
        if pg.get('type') not in must:
            continue
        hit = {k for k in why if k[0] == div and team_div[k] in (pg.get('groups') or [])}
        if not hit:
            continue
        bracket = pg.get('bracket') or ''
        name = pg['lbl'] if bracket.startswith('Championship') else '%s of %s' % (pg['lbl'], bracket)
        if div not in order:
            order.append(div)
        if name not in rounds[div]:
            rounds[div].append(name)
        teams[div] |= hit
    notes = []
    for div in order:
        names = rounds[div]
        listed = sorted(teams[div])
        notes.append('%s: the %s can\'t be placed. %s must be at the main venue %s (Mandatory), but %s that could '
                     'reach %s may not play at %s: %s.' % (
                         div, names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1],
                         'It' if len(names) == 1 else 'They', main,
                         'a team' if len(listed) == 1 else 'teams', 'it' if len(names) == 1 else 'them', main,
                         ', '.join('%s (%s)' % (t, why[(d, t)]) for d, t in listed)))
    return notes


def _unmatched_items(config, ctx):
    """Plain-language notes for every rule in the setup that matches nothing and
    so does nothing: a venue, division, team, group or day the setup does not
    have. Each note comes with its kind (venueRule, teamZone, peopleCount...),
    so the page can group them (#34). It follows the matching _build_context uses (venue names in rules
    without case; blackout venues and team names exactly as written), so a note
    here means the solver really ignored that rule or that part of it.

    Since #141 also: the main-venue settings that are not used because there
    is no main venue, and playoff games a venue block leaves no place for
    (_main_venue_block_clashes, kind 'mainVenueClash')."""
    notes = []

    def add(kind, text):
        notes.append({'kind': kind, 'text': text})
    n_days = ctx['n_days']
    venues = []
    for c in ctx['courts']:
        if c['venue'] not in venues:
            venues.append(c['venue'])
    by_lower = {v.lower(): v for v in venues}
    div_teams = defaultdict(set)
    div_groups = defaultdict(set)
    for (dn, letter), teams in ctx['groups'].items():
        div_teams[dn] |= set(teams)
        div_groups[dn].add(letter)
    main = ctx['main_venue']
    has_main = ctx.get('has_main_venue', True)

    def day_text(day):
        if isinstance(day, int) and not isinstance(day, bool) and 0 <= day < n_days:
            return None
        if isinstance(day, str):
            return 'its day is written as text ("%s")' % day
        return 'day %s is not a day of this tournament (days 1 to %d)' % (
            day + 1 if isinstance(day, int) else day, n_days)

    def unknown_venues(names, skip_main=False):
        # skip_main: a team or zone block that names the main venue when it is
        # not one of the venues is covered by the note on the main venue. With
        # no main venue (#141) there is no such note, and the name is like any
        # other venue name.
        skip = skip_main and has_main
        return [v for v in names if v and v.lower() not in by_lower
                and not (skip and v.lower() == main.lower())]

    def team_missing(entry):
        dn = (entry.get('div') or '').strip()
        tm = (entry.get('team') or '').strip()
        if not dn or not tm:
            return None
        if dn not in div_teams:
            return 'division "%s" does not exist' % dn
        if tm not in div_teams[dn]:
            return '"%s" is not a team of %s' % (tm, dn)
        return None

    sf = config.get('setupFields') or {}
    if has_main and not ctx['blanes_courts']:
        # Matched by the whole name since #141: say which venue was probably meant.
        close = [v for v in venues if main.strip().lower() and main.strip().lower() in v.lower()]
        add('mainVenue', 'The main venue "%s" is not one of your venues%s, so no game counts as played at the '
                     'main venue and Finals cannot be kept there.'
            % (main, ' (the main venue is matched by its whole name: did you mean "%s"?)' % close[0] if close else ''))
    asked = sf.get('mainVenueGroupGame')
    if has_main and _mode_text(asked) and _mode_text(asked) not in MAIN_GROUP_GAME_MODES:
        add('mainVenue', '"Every team plays a group game at the main venue" is set to "%s", which is not Off, '
                     'High Priority or Mandatory, so Mandatory is used.' % asked)
    secondary = (sf.get('secondaryVenue') or '').strip()
    if not has_main:
        unused = _unused_without_main_venue(sf, ctx)
        if unused:
            add('mainVenue', 'There is no main venue ("No main venue: all venues are equal"), so these settings '
                         'are not used: %s.' % ', '.join(unused))
    elif secondary and secondary.lower() not in by_lower:
        add('secondVenue', 'The second venue "%s" is not one of your venues, so it is not used.' % secondary)
    for text in _main_venue_block_clashes(config, ctx):
        add('mainVenueClash', text)

    for vr in config.get('venueRules') or []:
        dn = vr.get('divName', '')
        if 'venues' in vr and 'mode' in vr:
            names = [v for v in vr.get('venues') or [] if v]
        else:
            prio = vr.get('prio', 'any')
            if prio in ('blanes-only', 'blanes-pref-1'):
                names = [main]
            elif isinstance(prio, str) and ',' in prio:
                names = [v.strip() for v in prio.split(',') if v.strip()]
            else:
                continue
        if dn not in div_teams:
            add('venueRule', 'Venue rule for division "%s": there is no division of that name, so the rule '
                         'does nothing.' % dn)
            continue
        bad = unknown_venues(names)
        if bad:
            good = [by_lower[v.lower()] for v in names if v.lower() in by_lower]
            add('venueRule', 'Venue rule for %s names %s, which is not one of your venues%s.' % (
                dn, ', '.join('"%s"' % v for v in bad),
                '; the rule uses only ' + ', '.join(good) if good else ', so the rule does nothing'))

    for rule in config.get('teamVenueRules') or []:
        bad = unknown_venues([v for v in rule.get('venues') or [] if v], skip_main=True)
        if bad:
            add('teamVenueRule', 'Team venue rule names %s, which is not one of your venues.'
                         % ', '.join('"%s"' % v for v in bad))
        for entry in rule.get('teams') or []:
            why = team_missing(entry) if isinstance(entry, dict) else None
            if why:
                add('teamVenueRule', 'Team venue rule: %s, so the rule does nothing for that entry.' % why)

    for rule in config.get('zoneVenueRules') or []:
        zone = (rule.get('zone') or '').strip()
        if zone.lower() not in ('white', 'black'):
            add('zoneVenueRule', 'Zone venue rule for zone "%s": only the White and Black zones exist, so the rule '
                         'does nothing.' % zone)
            continue
        bad = unknown_venues([v for v in rule.get('venues') or [] if v], skip_main=True)
        if bad:
            add('zoneVenueRule', 'Zone venue rule for %s names %s, which is not one of your venues.'
                         % (zone.capitalize(), ', '.join('"%s"' % v for v in bad)))
    for entry in config.get('teamZones') or []:
        why = team_missing(entry) if isinstance(entry, dict) else None
        if why:
            add('teamZone', 'Shuttle zone: %s, so that zone setting does nothing.' % why)

    for entry in config.get('teamPax') or []:
        why = team_missing(entry) if isinstance(entry, dict) else None
        if why:
            add('peopleCount', 'People count: %s, so that people count does nothing.' % why)

    for bo in config.get('venueBlackouts') or []:
        name = bo.get('venue') or ''
        if name not in venues:
            close = by_lower.get(name.strip().lower())
            add('closedTime', 'Blackout for "%s": no venue has exactly that name%s, so the blackout does nothing.'
                         % (name, ' (did you mean "%s"?)' % close if close else ''))
        why = day_text(bo.get('day'))
        if why:
            add('closedTime', 'Blackout for "%s": %s, so the blackout does nothing.' % (name, why))

    for rule in config.get('teamAvailability') or []:
        nb = rule.get('notBefore')
        if not nb:
            continue
        try:
            _time_to_min(nb)
        except Exception:
            add('lateArrival', 'Late arrival: "%s" is not a time, so the rule does nothing.' % nb)
            continue
        why = day_text(rule.get('day', 0))
        if why:
            add('lateArrival', 'Late arrival (not before %s): %s, so the rule does nothing.' % (nb, why))
        for entry in rule.get('teams') or []:
            why = team_missing(entry) if isinstance(entry, dict) else None
            if why:
                add('lateArrival', 'Late arrival (not before %s): %s, so the rule does nothing for that entry.'
                             % (nb, why))

    for req in ctx.get('required_training_games') or []:
        dn = req['divName']
        if dn not in div_teams:
            add('trainingGame', 'Training game asked for %s: there is no division "%s", so it is not placed.'
                         % (req['t1'], dn))
            continue
        m = _GROUP_PLACE_RE.match(req['t1'])
        if m and m.group(1) not in div_groups[dn]:
            add('trainingGame', 'Training game asked for %s in %s: that division has no Group %s, so it is not '
                         'placed.' % (req['t1'], dn, m.group(1)))
        elif not m and req['t1'] not in div_teams[dn]:
            add('trainingGame', 'Training game asked for "%s": not a team of %s, so it is not placed.' % (req['t1'], dn))
    return notes


def _unmatched_rules(config, ctx):
    """The notes of _unmatched_items, as plain sentences (the rule check box)."""
    return [n['text'] for n in _unmatched_items(config, ctx)]


def _finish(assembled, ctx, config):
    """The steps after the solve (training games, the blank-day rotation), and
    the notes on rules that match nothing. A finished solve is never lost: if a
    step fails, the schedule comes back as the solver left it, with a warning."""
    try:
        out = _apply_no_blank_day_check(copy.deepcopy(assembled), ctx)
    except Exception as e:
        import traceback
        traceback.print_exc()
        out = assembled
        out.setdefault('warnings', []).append(
            'The steps after the solve (training games, days without a game) failed: %s. The schedule is '
            'shown as the solver made it, without training games.' % e)
    try:
        out['unmatchedRules'] = _unmatched_rules(config, ctx)
    except Exception as e:
        out['unmatchedRules'] = ['The rules could not be checked for names that match nothing: %s' % e]
    return out


def solve_schedule(config, time_limit=120, control=None):
    """Iterative two-phase solver. Returns frontend-compatible schedule dict.

    time_limit is the most seconds each solver call may run. control (a
    solve_control.SolveControl, optional) lets the organiser end a step early
    or cancel the Generate while it runs (#47); without it nothing changes.
    """
    start_time = time.time()
    _progress_reset()
    ctx = _build_context(config)

    forbidden_cells = set()      # {(day, slot, court)} RR must avoid
    po_excluded_cells = set()    # {(p_idx, day, slot, court)} PO must avoid
    last_rr_result = None
    last_rr_occupied = None
    last_po_result = None
    last_blocked = None
    # Lever B: hints carried across iterations (None on iter 1).
    rr_hints = None  # {g: (d, s, c)} from previous iteration's RR placements
    po_hints = None  # {p: (d, s, c)} from previous iteration's PO placements
    # Lever C: detect plateau in blocked count → early bail.
    last_blocked_count = None

    for iteration in range(MAX_ITERATIONS):
        iter_start = time.time()
        _progress(
            f"=== Iteration {iteration+1}/{MAX_ITERATIONS} "
            f"(forbidden RR: {len(forbidden_cells)}, "
            f"PO exclusions: {len(po_excluded_cells)}) ===",
            iteration=iteration + 1,
        )

        rr_result, rr_occupied, p1_status, nbd_violations = _solve_phase1(
            ctx, forbidden_cells, time_limit, hints=rr_hints,
            control=control, iteration=iteration + 1)
        if control is not None and control.cancelled:
            _progress_done('Cancelled')
            return _cancelled_result()

        if p1_status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            # Phase 1 infeasible — can't satisfy RR with these forbidden cells.
            # If this is the first iteration, it's a genuine infeasibility.
            # If later, we over-constrained Phase 1 via feedback — fall back.
            if iteration == 0:
                total_slots = sum(len(s) * ctx['num_courts'] for s in ctx['day_slots'])
                rr_slots = sum(len(ctx['rr_slot_mask'].get(d, set())) * ctx['num_courts']
                               for d in range(ctx['n_days']))
                _progress_done('Infeasible')
                return {'error': f"RR phase {ctx['status_names'].get(p1_status, 'INFEASIBLE')}. "
                                 f"{ctx['num_rr']} RR games, {rr_slots} court-slots open to them "
                                 f"(total capacity: {total_slots}).",
                        'status': ctx['status_names'].get(p1_status, 'INFEASIBLE'),
                        # For the page's plain-words message (#48).
                        'groupGames': ctx['num_rr'],
                        'groupSlots': rr_slots,
                        # The organiser pressed Stop before a schedule was found (#47).
                        'stoppedByUser': bool(control is not None and control.last_step_stopped),
                        'unmatchedRules': _unmatched_rules(config, ctx)}
            # Later iteration: use the last good result we have
            print(f"[Scheduler] Phase 1 became infeasible at iteration {iteration+1} — "
                  f"using last good result from iteration {iteration}")
            break

        # No-Blank-Day check now happens post-hoc (after Phase 2 places PO
        # games), in this function below the iterative loop.

        po_result, blocked, p2_status, po_placements = _solve_phase2(
            ctx, rr_result, rr_occupied, time_limit, po_excluded_cells,
            hints=po_hints, control=control, iteration=iteration + 1)
        if control is not None and control.cancelled:
            _progress_done('Cancelled')
            return _cancelled_result()
        # The organiser chose "Use this schedule" for the playoffs (#47): no
        # further rounds, even if some playoff games could not be placed.
        playoffs_chosen = control is not None and control.last_step_stopped

        iter_summary = (f"Iteration {iteration+1} done in {time.time()-iter_start:.1f}s: "
                        f"{len(rr_result)} RR placed, {len(po_result)} PO placed, "
                        f"{len(blocked)} PO blocked")
        _progress(iter_summary,
                  last_result=f"{len(rr_result)} RR, {len(po_result)} PO, "
                              f"{len(blocked)} blocked")

        last_rr_result = rr_result
        last_rr_occupied = rr_occupied
        last_po_result = po_result
        last_blocked = blocked

        if not blocked:
            # All games placed.
            total_elapsed = time.time() - start_time
            _progress(f"Done: {len(rr_result)} RR + {len(po_result)} PO "
                      f"in {total_elapsed:.1f}s ({iteration+1} iteration(s))")
            _progress_done()
            assembled = _assemble_sched(rr_result, po_result, [], ctx, config)
            return _finish(assembled, ctx, config)

        if playoffs_chosen:
            _progress("The organiser chose this schedule: no further rounds")
            break

        # Lever C: plateau detection — if blocked count didn't shrink, we're
        # not making progress. Bail before wasting another full iteration.
        if last_blocked_count is not None and len(blocked) >= last_blocked_count:
            _progress(f"No improvement vs previous iteration "
                      f"({last_blocked_count} → {len(blocked)} blocked) — bailing out")
            break
        last_blocked_count = len(blocked)

        # Derive feedback: RR cells to free up + PO games to evict from
        # cells that block lower/equal-priority PO games.
        new_forbidden, new_po_exclusions = _extract_conflict_cells(
            blocked, rr_occupied, po_placements, ctx)
        added_rr = new_forbidden - forbidden_cells
        added_po = new_po_exclusions - po_excluded_cells
        if not added_rr and not added_po:
            # No progress possible — bail with current partial schedule.
            _progress("No new feedback cells available — bailing out")
            break
        _progress(f"Adding {len(added_rr)} RR-forbid + "
                  f"{len(added_po)} PO-exclusion cell(s) for next iteration")
        forbidden_cells |= new_forbidden
        po_excluded_cells |= new_po_exclusions

        # Lever B: build hints for next iteration from this iter's placements.
        # The forbidden/exclusion sets above ensure the hinted cells will be
        # filtered by add_hint() calls in the next phases, so stale hints get
        # silently dropped.
        rr_hints = {g: (rg['day'], rg['slotIdx'], rg['courtIdx'])
                    for g, rg in enumerate(rr_result)}
        po_hints = dict(po_placements)  # already {p: (d, s, c)}

    # Exhausted iterations (or bailed) with blocked games — return best attempt.
    total_elapsed = time.time() - start_time
    n_rr = len(last_rr_result or [])
    n_po = len(last_po_result or [])
    n_blocked = len(last_blocked or [])
    _progress(f"Exhausted iterations: {n_rr} RR + {n_po} PO placed, "
              f"{n_blocked} PO blocked, total {total_elapsed:.1f}s")
    _progress_done()

    if last_rr_result is None:
        return {'error': 'Solver produced no schedule after iterative feedback.',
                'status': 'INFEASIBLE',
                'unmatchedRules': _unmatched_rules(config, ctx)}

    unscheduled = [_blocked_to_unsched(pg) for pg in (last_blocked or [])]
    assembled = _assemble_sched(last_rr_result, last_po_result or [], unscheduled, ctx, config)
    return _finish(assembled, ctx, config)


def _cancelled_result():
    """The answer when the organiser cancelled Generate (#47). The page has
    already stopped waiting, so nobody reads it."""
    return {'error': 'Generate was cancelled.', 'status': 'CANCELLED', 'cancelled': True}


# ══════════════════════════════════════════════════════════════════════════════
# CONTEXT BUILDER — shared setup used by both phases
# ══════════════════════════════════════════════════════════════════════════════

# A day without a game in the group-stage step (phase 1): each team-day costs
# NBD_PH1_WEIGHT, plus NBD_AGE_PREF for each age step (U12 1 ... U18 4), so
# blank days go to the youngest divisions first. See _solve_phase1.
NBD_PH1_WEIGHT = 100_000
NBD_AGE_PREF = 5_000  # << NBD_PH1_WEIGHT; biased tie-breaker

# "Every team plays at least 1 group game at the main venue" (#141): the
# setting's values, and the cost of one team missing it when it is High
# Priority. Where 10,000 sits among the other costs of the group-stage step:
#   below it: a venue preference (the division priority, 2^(divisions-1) a
#     game at most: 64 with 7 divisions); a team's two games one empty slot
#     apart (rest fairness: (240-180)^2 = 3,600 a pair); one age step of a
#     day without a game (NBD_AGE_PREF, 5,000). So the solver would rather
#     move a day without a game one age step up than let a team miss it.
#   above it: a team's two games back to back, possible only with the
#     same-venue rest off ((240-90)^2 = 22,500 a pair); a day without a game
#     (NBD_PH1_WEIGHT, 100,000 or more). The solver gives the main-venue game
#     up for those, and when no main-venue game is possible at all (a block).
MAIN_GROUP_GAME_MODES = ('mandatory', 'high-priority', 'off')
MAIN_GROUP_GAME_MISS_WEIGHT = 10_000


def _setting_on(value, default):
    """A yes/no setting: missing, null or empty ('' or spaces) means the
    default, like a key that is not there; false, 0, 'false', '0', 'no' and
    'off' mean no; anything else means yes. The referee reads it the same
    way (referee._truthy)."""
    if value is None:
        return default
    if isinstance(value, str):
        v = value.strip().lower()
        if not v:
            return default
        return v not in ('0', 'false', 'no', 'off')
    return bool(value)


def _main_group_game_mode(value):
    """'mandatory', 'high-priority' or 'off'. Missing (or null or empty) means
    'mandatory', the rule as it always was. A value that is none of the three
    also means 'mandatory' (the strictest), and the setup check lists it."""
    v = _mode_text(value)
    return v if v in MAIN_GROUP_GAME_MODES else 'mandatory'


def _mode_text(value):
    """A mode as written, made comparable: 'High Priority' -> 'high-priority'.
    '' when missing or empty."""
    return '' if value is None else str(value).strip().lower().replace('_', '-').replace(' ', '-')


def _is_main_venue(venue, main_venue):
    """True when `venue` is the main venue: exactly that name, upper/lower
    case and outer spaces aside (#141). "Blanes Annex" is not "Blanes"."""
    return (venue or '').strip().lower() == (main_venue or '').strip().lower()


def _venue_change_rest(ctx):
    """Start-to-start minutes a team needs between two games at different
    venues on one day. Venue-change rest on: REST_VENUE_CHANGE. Off (#141): a
    venue change counts like two games at one venue, so the same-venue rest
    still applies (REST_SAME_VENUE, or none when that rule is off too). Before
    #141, off allowed no gap at all."""
    if ctx['rule_venue_rest']:
        return REST_VENUE_CHANGE
    return REST_SAME_VENUE if ctx['rule_rest'] else 0


def _build_context(config):
    """Parse config once; return a context dict used by both phases."""
    divisions = config.get('divisions', [])
    sites_cfg = config.get('sites', [])
    sf = config.get('setupFields', {})
    venue_rules = config.get('venueRules', [])
    venue_blackouts = config.get('venueBlackouts', [])

    n_days = int(sf.get('nDays', 3))
    max_gpd = int(sf.get('maxGPD', 2))
    # Seats on one away-venue shuttle bus — the capacity the seat-balance term
    # penalises overflow against. Configurable; defaults to the real fleet's 55.
    bus_seats = int(sf.get('busSeats', 55))
    # ── Event settings (#141, the engine side of #58) ─────────────────────────
    # Each has a default that keeps past events exactly as they were. The page
    # does not send the new keys yet, so a missing key means today's rule (and
    # so does a null or empty value, _setting_on).
    #   noMainVenue (yes/no, default no): "No main venue: all venues are
    #     equal". Then mainVenue is ignored: no group game at the main venue,
    #     no Final / 3rd place / semi-final at the main venue, no show courts,
    #     and no division goes first at the main venue.
    #   mainVenueGroupGame ('mandatory' | 'high-priority' | 'off', default
    #     'mandatory'): "every team plays at least 1 group game at the main
    #     venue" (_main_group_game_mode).
    #   lunchBreak (yes/no, default yes): no = no lunch break; lS / lE unused.
    #   ruleVenueRest switched off (an existing key): a venue change still
    #     needs the same-venue rest (_venue_change_rest).
    # The main venue is the venue with exactly that name (upper/lower case and
    # outer spaces aside, like every venue rule), never one whose name only
    # contains it: "Blanes" is not "Blanes Annex". Missing or empty: "Blanes",
    # as the page and the referee read it.
    has_main_venue = not _setting_on(sf.get('noMainVenue'), False)
    main_venue = (sf.get('mainVenue') or 'Blanes').strip()
    main_group_game = _main_group_game_mode(sf.get('mainVenueGroupGame')) if has_main_venue else 'off'
    lunch_break = _setting_on(sf.get('lunchBreak'), True)
    secondary_venue = (sf.get('secondaryVenue') or '').strip()
    # The two rest switches, read like the referee reads them (#141): a
    # missing, null or empty value means on; false, 0, "false", "0", "no"
    # and "off" mean off. (Before, null meant off here and on in the referee,
    # and the text "false" meant on.)
    rule_rest = _setting_on(sf.get('ruleRest'), True)
    rule_venue_rest = _setting_on(sf.get('ruleVenueRest'), True)
    # Daily Game Distribution (no blank days) — every team plays >=1 game per day.
    # Single flow: solver runs with hard NBD weights to minimize blanks;
    # any surviving blanks are auto-filled by training games (paired
    # within the same division on the same day) post-hoc. Unpairable
    # leftovers (odd-team-out or no free slot) become warnings for
    # manual admin handling.
    rule_no_blank_day = sf.get('ruleNoBlankDay', True)
    main_venue_final = sf.get('mainVenueFinal', True)
    main_venue_3rd = sf.get('mainVenue3rd', True)
    main_venue_sf = sf.get('mainVenueSF', False)
    # Per-category mode when toggle is ON: 'mandatory' (hard) or
    # 'high-priority' (soft, prefers main → secondary → anywhere).
    main_venue_final_mode = sf.get('mainVenueFinalMode', 'mandatory')
    main_venue_3rd_mode = sf.get('mainVenue3rdMode', 'mandatory')
    main_venue_sf_mode = sf.get('mainVenueSFMode', 'mandatory')
    if not has_main_venue:
        # No main venue: no Final, 3rd place or semi-final is kept there.
        main_venue_final = main_venue_3rd = main_venue_sf = False
    if lunch_break:
        lunch_start = _time_to_min(sf.get('lS', '13:30'))
        lunch_end = _time_to_min(sf.get('lE', '14:30'))
    else:
        lunch_start = lunch_end = -1      # no lunch window: no slot falls in it

    # Finals target slot — drives FINAL_TARGET in _solve_phase2's soft objective.
    # The UI is now a single-slot dropdown but legacy snapshots may still send a
    # comma-separated list ("16:00, 14:30, 17:30"); pick the latest entry to best
    # match the "as late as possible" intent.
    final_times_str = (sf.get('finalTimes') or '17:30').strip()
    _ft_parts = [p.strip() for p in final_times_str.split(',') if p.strip()]
    try:
        final_target = max(_time_to_min(p) for p in _ft_parts) if _ft_parts else 1050
    except Exception:
        final_target = 1050
    third_target = max(0, final_target - SLOT_MINUTES)  # one slot earlier than the Final

    day_hours = sf.get('dayHours', [])
    if not day_hours:
        day_hours = [{'start': '09:00', 'end': '19:00' if i < n_days - 1 else '17:30'}
                     for i in range(n_days)]

    courts = []
    for site in sites_cfg:
        n = int(site.get('numCourts', 1))
        name = site.get('name', 'Unnamed')
        for i in range(n):
            courts.append({'name': _global_court_name(name, i), 'venue': name})
    num_courts = len(courts)
    main_venue_lower = main_venue.lower()
    # The main venue's courts: the venue with exactly that name (#141). None
    # when there is no main venue.
    blanes_courts = ([i for i, c in enumerate(courts) if _is_main_venue(c['venue'], main_venue)]
                     if has_main_venue else [])
    # A Mandatory team or zone venue block never takes in the main venue while
    # every team must play a group game there (the rule stays satisfiable).
    # With that rule High Priority or off, or no main venue, the block applies
    # as written.
    keep_main_open = has_main_venue and main_group_game == 'mandatory'
    # Show courts (#107): the main venue's last SHOW_COURT_COUNT courts, used
    # as a preference for the Finals of the ticked divisions. None when the
    # switch is off, there is no main venue or it has too few courts.
    show_courts_on = bool(sf.get('showCourts', True))
    show_court_divs = sf.get('showCourtDivs')
    if show_court_divs is None:
        show_court_divs = SHOW_COURT_DIVISIONS
    show_courts = (blanes_courts[-SHOW_COURT_COUNT:]
                   if show_courts_on and len(blanes_courts) >= SHOW_COURT_COUNT else [])
    show_court_divs = set(show_court_divs) if show_courts else set()
    # Secondary venue courts (only used by the High-Priority tier).
    secondary_courts = []
    if secondary_venue and secondary_venue.lower() != main_venue_lower:
        sv_lower = secondary_venue.lower()
        secondary_courts = [i for i, c in enumerate(courts)
                            if c['venue'].lower() == sv_lower]

    day_slots = []
    for d in range(n_days):
        if d < len(day_hours):
            start_m = _time_to_min(day_hours[d].get('start', '09:00'))
            end_m = _time_to_min(day_hours[d].get('end', '19:00'))
        else:
            start_m, end_m = 540, 1140
        slots = []
        t = start_m
        while t <= end_m:
            if t < lunch_end and t + SLOT_MINUTES > lunch_start:
                t = lunch_end
                continue
            slots.append(t)
            t += SLOT_MINUTES
        day_slots.append(slots)

    groups = {}
    team_div = {}
    all_teams = []
    for div in divisions:
        mg = div.get('manualGroups', [])
        if not mg:
            teams = div.get('teams', [])
            mg = [teams[i:i+4] for i in range(0, len(teams), 4)]
        for gi, grp in enumerate(mg):
            letter = chr(65 + gi)
            groups[(div['name'], letter)] = list(grp)
            for t in grp:
                team_div[(div['name'], t)] = letter
                all_teams.append((div['name'], t))

    rr_matchups = []
    for (div, grp), teams in groups.items():
        for a, b in combinations(teams, 2):
            rr_matchups.append((div, grp, a, b))
    num_rr = len(rr_matchups)

    # ── Division venue rules (Mandatory hard-gate + High Priority soft-pref) ──
    # Supports two shapes:
    #   NEW: {divName, venues: [...], mode: 'mandatory' | 'high-priority'}
    #   LEGACY: {divName, prio: 'blanes-only' | 'blanes-pref-1' | 'any' | 'V1,V2,...'}
    # Legacy rules are migrated transparently.
    mandatory_divs = set()
    div_allowed_courts = {}      # hard gate (Mandatory)
    div_preferred_courts = {}    # soft preference (High Priority)

    def _migrate_rule(vr):
        """Return a dict {divName, venues, mode} or None to drop the rule."""
        if 'venues' in vr and 'mode' in vr:
            return vr
        prio = vr.get('prio', 'any')
        dn = vr.get('divName', '')
        if not dn:
            return None
        if prio == 'blanes-only':
            return {'divName': dn, 'venues': [main_venue], 'mode': 'mandatory'}
        if prio == 'blanes-pref-1':
            return {'divName': dn, 'venues': [main_venue], 'mode': 'high-priority'}
        if isinstance(prio, str) and ',' in prio:
            return {'divName': dn,
                    'venues': [v.strip() for v in prio.split(',') if v.strip()],
                    'mode': 'mandatory'}
        return None  # 'any' or unknown → flexible (no rule)

    for raw in venue_rules:
        vr = _migrate_rule(raw)
        if vr is None:
            continue
        dn = vr['divName']
        venues_lower = {v.lower() for v in vr.get('venues', []) if v}
        if not venues_lower:
            continue
        court_set = {ci for ci, c in enumerate(courts)
                     if c['venue'].lower() in venues_lower}
        if not court_set:
            continue
        mode = vr.get('mode', 'high-priority')
        if mode == 'mandatory':
            div_allowed_courts[dn] = court_set
            mandatory_divs.add(dn)
        elif mode == 'high-priority':
            div_preferred_courts[dn] = court_set

    # ── Per-team venue rules (RR only) — BLOCKLIST semantic ─────────────────
    # Shape per rule: {teams: [{div, team}], venues: [str], mode: 'mandatory'
    # | 'high-priority'}. The selected venues are BLOCKED for the selected
    # teams during round-robin placement.
    #
    # Mandatory: the team CANNOT play at the blocked venues (hard).
    # High Priority: the team SHOULD AVOID the blocked venues (soft penalty).
    #
    # Main venue (Blanes) is silently stripped from the blocked set so the
    # at-least-one-Blanes-RR guarantee always remains satisfiable.
    # Multiple rules for the same team union their blocked sets.
    # Applies to Phase 1 (RR) only — Phase 2 ignores these.
    team_venue_rules = config.get('teamVenueRules', [])
    team_blocked_courts = {}     # (div, team) -> set(court_idx)  Mandatory (hard block)
    team_avoided_courts = {}     # (div, team) -> set(court_idx)  High Priority (soft avoid)
    for rule in team_venue_rules:
        rule_venues = [v for v in (rule.get('venues') or []) if v]
        if not rule_venues:
            continue
        rule_mode = rule.get('mode', 'high-priority')
        venues_lower = {v.lower() for v in rule_venues}
        # Strip main venue from blocked set — Blanes guarantee requires every
        # team to play >=1 RR there (only while that rule is Mandatory, #141).
        if keep_main_open:
            venues_lower.discard(main_venue_lower)
        if not venues_lower:
            continue  # only Blanes was selected → effectively no rule
        court_set = {ci for ci, c in enumerate(courts)
                     if c['venue'].lower() in venues_lower}
        if not court_set:
            continue
        for entry in (rule.get('teams') or []):
            div = (entry.get('div') or '').strip()
            team = (entry.get('team') or '').strip()
            if not div or not team:
                continue
            key = (div, team)
            if rule_mode == 'mandatory':
                # Multiple rules for same team: union the blocked courts.
                prev = team_blocked_courts.get(key)
                team_blocked_courts[key] = court_set if prev is None else (prev | court_set)
            else:
                prev = team_avoided_courts.get(key)
                team_avoided_courts[key] = court_set if prev is None else (prev | court_set)

    blackout_map = defaultdict(list)
    for bo in venue_blackouts:
        key = (bo['venue'], bo['day'])
        after = _time_to_min(bo['afterTime']) if bo.get('afterTime') else -1
        before = _time_to_min(bo['beforeTime']) if bo.get('beforeTime') else -1
        blackout_map[key].append((after, before))

    # ── Team late-arrival rules (Mandatory, RR + PO) ────────────────────────
    # Shape per rule: {teams: [{div, team}], day: int, notBefore: 'HH:MM'}.
    # Hard constraint: the listed teams cannot be scheduled on `day` at any
    # slot whose start time is earlier than `notBefore`. Applies to both RR
    # (Phase 1) and playoff (Phase 2) games.
    # Multiple rules for the same (team, day) → take the latest notBefore.
    team_arrival_min = {}  # (div, team, day_idx) -> minimum slot-start minute
    for rule in (config.get('teamAvailability') or []):
        nb = rule.get('notBefore')
        if not nb:
            continue
        try:
            min_start = _time_to_min(nb)
        except Exception:
            continue
        day_idx = rule.get('day', 0)
        if not isinstance(day_idx, int) or day_idx < 0 or day_idx >= n_days:
            continue
        for entry in (rule.get('teams') or []):
            dn = (entry.get('div') or '').strip()
            tm = (entry.get('team') or '').strip()
            if not dn or not tm:
                continue
            key = (dn, tm, day_idx)
            prev = team_arrival_min.get(key, 0)
            if min_start > prev:
                team_arrival_min[key] = min_start

    # Lever D helper: contiguous court-index groups for each multi-court venue.
    # Courts are appended sequentially per site in build order, so courts of
    # the same venue have consecutive indices. Within a venue all courts are
    # functionally interchangeable in the model (div_allowed_courts and
    # blackout_map both operate at venue granularity), so we can break the
    # search-tree symmetry safely. Single-court venues are skipped.
    venue_court_groups = []
    i = 0
    while i < num_courts:
        venue = courts[i]['venue']
        grp = [i]
        j = i + 1
        while j < num_courts and courts[j]['venue'] == venue:
            grp.append(j)
            j += 1
        if len(grp) >= 2:
            venue_court_groups.append(grp)
        i = j

    po_games = _build_po_structure(divisions, groups)

    finals_day = n_days - 1
    po_start_day = max(0, n_days - 2)

    total_rr_slots_needed = (num_rr + num_courts - 1) // num_courts
    day1_slots = len(day_slots[0]) if n_days > 0 else 0
    day2_slots = len(day_slots[1]) if n_days > 1 else 0

    if n_days >= 3:
        rr_capacity_with_2 = day1_slots * num_courts + (day2_slots - 2) * num_courts
        rr_capacity_with_1 = day1_slots * num_courts + (day2_slots - 1) * num_courts
        if num_rr <= rr_capacity_with_2:
            reserve = 2
        elif num_rr <= rr_capacity_with_1:
            reserve = 1
            print(f"[Scheduler] Reduced PO reservation to 1 slot")
        else:
            reserve = 0
            print(f"[Scheduler] WARNING: No PO reservation possible")
    else:
        reserve = min(2, day1_slots)

    rr_slot_mask = {}
    for d in range(n_days):
        if d < po_start_day:
            rr_slot_mask[d] = set(range(len(day_slots[d])))
        elif d == po_start_day and d < finals_day:
            n_slots = len(day_slots[d])
            rr_slot_mask[d] = set(range(n_slots - reserve))
        else:
            rr_slot_mask[d] = set()
    if n_days <= 2:
        rr_slot_mask[0] = set(range(len(day_slots[0]) - 2)) if len(day_slots[0]) > 2 else set()
        if n_days > 1:
            rr_slot_mask[1] = set()

    div_last_rr_day = {}
    for div in divisions:
        max_gs = max((len(g) for g in div.get('manualGroups', [[]])), default=1)
        div_last_rr_day[div['name']] = 0 if max_gs <= 1 else (((max_gs - 1) + max_gpd - 1) // max_gpd) - 1

    po_days_per_div = defaultdict(set)
    for div in divisions:
        div_name = div['name']
        last_rr = div_last_rr_day.get(div_name, 0)
        for d in range(n_days):
            if d >= po_start_day:
                if last_rr < d:
                    po_days_per_div[div_name].add(d)
                elif d == finals_day:
                    po_days_per_div[div_name].add(d)

    # Rank divisions (oldest → youngest, boys before girls on ties) and assign
    # exponentially-growing weights so the solver strongly favors Blanes for
    # top-priority divisions. Linear formula (age*2+boys) gave range 25..37,
    # which is too flat to overcome the search's other preferences.
    def _age_num(d):
        m = re.search(r'[Uu](\d+)', d['name'])
        return int(m.group(1)) if m else 0
    def _is_girls(d):
        n = d['name'].upper()
        return 'GIRL' in n or 'WOMEN' in n
    ranked = sorted(divisions, key=lambda d: (-_age_num(d), 1 if _is_girls(d) else 0))
    n_div = max(1, len(ranked))
    div_priority = {d['name']: 2 ** (n_div - 1 - idx) for idx, d in enumerate(ranked)}

    # ── Shuttle-zone soft rule (Phase 1 + Phase 2) ──────────────────────────
    # Each team can be tagged 'white' or 'black' (the hotel meeting point its
    # shuttle leaves from). The rule penalises concentration of one zone in
    # the same (venue, day, slot), proxying for "the zone's shuttle can carry
    # at most half the teams at that slot." Unset teams are excluded from the
    # count (they contribute 0 to either side). See _solve_phase1 /
    # _solve_phase2 for the squared-diff penalty term.
    team_zones_cfg = config.get('teamZones', []) or []
    team_zone = {}          # (div, team) -> 'white' | 'black'
    for entry in team_zones_cfg:
        dn = (entry.get('div') or '').strip()
        tn = (entry.get('team') or '').strip()
        zn = (entry.get('zone') or '').strip().lower()
        # Only teams in today's setup (#34): a zone left over for a team that
        # is not playing would still decide which venues need balancing.
        if dn and tn and zn in ('white', 'black') and (dn, tn) in team_div:
            team_zone[(dn, tn)] = zn

    # Per-team PAX (passenger count) — sibling to team_zone. Powers the
    # seat-capacity shuttle penalty (balance bus SEATS, not just team count).
    # Missing / non-positive entries are skipped: those teams are excluded from
    # the seat term, exactly like unset zones are excluded from balance.
    team_pax = {}            # (div, team) -> int passengers
    for entry in (config.get('teamPax', []) or []):
        if not isinstance(entry, dict):
            continue
        dn = (entry.get('div') or '').strip()
        tn = (entry.get('team') or '').strip()
        try:
            px = int(entry.get('pax'))
        except (TypeError, ValueError):
            continue
        # Only teams in today's setup (#34): one people count left over for a
        # team that is not playing would switch the shuttle balance to seats.
        if dn and tn and px > 0 and (dn, tn) in team_div:
            team_pax[(dn, tn)] = px

    # ── Zone-level venue rules (Mandatory or High Priority, RR only) ────────
    # Shape per rule: {zone: 'white'|'black', venues: [str], mode: 'mandatory'
    # | 'high-priority'}. Lowered into the SAME team_blocked_courts /
    # team_avoided_courts dicts populated above for per-team rules, so the
    # solver + validator paths stay unchanged. Teams with no zone set are
    # silently skipped. Main venue is stripped from the effective blocklist
    # (matches teamVenueRules behaviour). Multiple rules — zone + team —
    # union their blocked sets.
    for rule in (config.get('zoneVenueRules') or []):
        zone = (rule.get('zone') or '').strip().lower()
        if zone not in ('white', 'black'):
            continue
        rule_venues = [v for v in (rule.get('venues') or []) if v]
        if not rule_venues:
            continue
        rule_mode = rule.get('mode', 'high-priority')
        venues_lower = {v.lower() for v in rule_venues}
        if keep_main_open:
            venues_lower.discard(main_venue_lower)
        if not venues_lower:
            continue
        court_set = {ci for ci, c in enumerate(courts)
                     if c['venue'].lower() in venues_lower}
        if not court_set:
            continue
        target = team_blocked_courts if rule_mode == 'mandatory' \
                 else team_avoided_courts
        for (dn, tn), tz in team_zone.items():
            if tz != zone:
                continue
            key = (dn, tn)
            prev = target.get(key)
            target[key] = court_set if prev is None else (prev | court_set)

    # Per-venue exemption: if every team that can legally play at venue v
    # has the same zone (or all teams there are unset), the rule is vacuous
    # for v and we skip the penalty entirely. Pineda — where the existing
    # team-venue-blocks shrink the reachable pool to a single-zone group —
    # is auto-exempted this way.
    venue_names = []
    for c in courts:
        if c['venue'] not in venue_names:
            venue_names.append(c['venue'])
    venue_zones = {v: set() for v in venue_names}
    for (dn, tn), zone in team_zone.items():
        div_allowed = div_allowed_courts.get(dn)
        if div_allowed is None:
            allowed = set(range(num_courts))
        else:
            allowed = set(div_allowed)
        allowed -= team_blocked_courts.get((dn, tn), set())
        for ci in allowed:
            venue_zones[courts[ci]['venue']].add(zone)
    shuttle_exempt_venues = {v for v, zs in venue_zones.items() if len(zs) < 2}

    # Per-division training-game requests sent by the frontend for asymmetric
    # group cases (a 4-team group beside three 3-team groups produces a 4th
    # team with no slot in the tiered playoff bracket — it gets a training
    # game on the last day with a TBD opponent). Validated lightly here;
    # placement happens in _apply_no_blank_day_check.
    _req_in = config.get('requiredTrainingGames') or []
    required_training_games = []
    for r in _req_in:
        if not isinstance(r, dict): continue
        t1 = (r.get('t1') or '').strip()
        if not t1: continue
        required_training_games.append({
            'divName':         (r.get('divName') or '').strip(),
            't1':              t1,
            't2':              (r.get('t2') or 'TBD').strip() or 'TBD',
            'preferredVenue':  (r.get('preferredVenue') or '').strip(),
            'day':             r.get('day', 'last'),
        })

    # Games per team over the whole tournament (story 3.8c, #108): Setup's
    # "At least" (0 = no minimum) and "At most".
    raw_min = sf.get('minGamesPerTeam')
    min_games = MIN_GAMES_PER_TEAM if raw_min is None or raw_min == '' else int(raw_min)
    raw_max = sf.get('maxGamesPerTeam')
    max_games = MAX_GAMES_PER_TEAM if raw_max is None or raw_max == '' else int(raw_max)
    # (division, group letter, place) -> the games a team finishing in that
    # place plays from the bracket: its group games and its playoff games.
    place_games = {(d['name'], letter, place): n for d in divisions
                   for (letter, place), n in _games_per_place(d, po_games).items()}

    # A training game never takes a team above "At most": a request for a
    # group place that already plays that many games is left out.
    def _place_full(r):
        m = _GROUP_POS_RE.match(r['t1'])
        return bool(m) and place_games.get((r['divName'], m.group(2), int(m.group(1))), 0) >= max_games
    required_training_games = [r for r in required_training_games if not _place_full(r)]

    # Every team plays at least `min_games` (owner rule, story 3.8): the places
    # the bracket leaves short get a training game, never more than "At most"
    # allows. The page already asks for some of these (the 13-team case), so
    # only the missing ones are added.
    asked = defaultdict(int)
    for r in required_training_games:
        asked[(r['divName'], r['t1'])] += 1
    for r in _bracket_shortfall(divisions, po_games, min(min_games, max_games)):
        key = (r['divName'], r['t1'])
        if asked[key]:
            asked[key] -= 1
        else:
            required_training_games.append(r)

    return {
        'config': config, 'divisions': divisions, 'sites_cfg': sites_cfg,
        'courts': courts, 'num_courts': num_courts,
        'blanes_courts': blanes_courts, 'main_venue': main_venue,
        'has_main_venue': has_main_venue, 'main_group_game': main_group_game,
        'lunch_break': lunch_break,
        'show_courts': show_courts, 'show_court_divs': show_court_divs,
        'day_slots': day_slots, 'n_days': n_days,
        'max_gpd': max_gpd,
        'min_games': min_games, 'max_games': max_games, 'place_games': place_games,
        'rule_rest': rule_rest, 'rule_venue_rest': rule_venue_rest,
        'rule_no_blank_day': rule_no_blank_day,
        'solver_settings': _parse_solver_settings(config.get('solverSettings')),
        'required_training_games': required_training_games,
        'main_venue_final': main_venue_final, 'main_venue_3rd': main_venue_3rd,
        'main_venue_sf': main_venue_sf,
        'main_venue_final_mode': main_venue_final_mode,
        'main_venue_3rd_mode': main_venue_3rd_mode,
        'main_venue_sf_mode': main_venue_sf_mode,
        'secondary_venue': secondary_venue,
        'secondary_courts': secondary_courts,
        'lunch_start': lunch_start, 'lunch_end': lunch_end,
        'groups': groups, 'team_div': team_div, 'all_teams': all_teams,
        'rr_matchups': rr_matchups, 'num_rr': num_rr,
        'mandatory_divs': mandatory_divs, 'div_allowed_courts': div_allowed_courts,
        'div_preferred_courts': div_preferred_courts,
        'team_blocked_courts': team_blocked_courts,
        'team_avoided_courts': team_avoided_courts,
        'team_arrival_min': team_arrival_min,
        'blackout_map': blackout_map,
        'po_games': po_games,
        'div_last_rr_day': div_last_rr_day, 'po_days_per_div': po_days_per_div,
        'rr_slot_mask': rr_slot_mask, 'finals_day': finals_day,
        'po_start_day': po_start_day, 'reserve': reserve,
        'div_priority': div_priority,
        'team_zone': team_zone, 'team_pax': team_pax, 'bus_seats': bus_seats,
        'shuttle_exempt_venues': shuttle_exempt_venues,
        'final_target': final_target, 'third_target': third_target,
        'venue_court_groups': venue_court_groups,
        'status_names': {cp_model.OPTIMAL: 'OPTIMAL', cp_model.FEASIBLE: 'FEASIBLE',
                         cp_model.INFEASIBLE: 'INFEASIBLE', cp_model.UNKNOWN: 'UNKNOWN',
                         cp_model.MODEL_INVALID: 'MODEL_INVALID'},
    }


def _is_blacked_out(ctx, court_idx, day_idx, slot_min):
    venue = ctx['courts'][court_idx]['venue']
    for after, before in ctx['blackout_map'].get((venue, day_idx), []):
        if after >= 0 and slot_min >= after:
            return True
        if before >= 0 and slot_min < before:
            return True
    return False


def _age_weight(divname):
    """Older brackets get higher priority weight. Used by:
      - Finals/3rd Place target-time soft objectives (older divs get the
        17:30 prime slot first when it saturates).
      - SF-position bias on finals day (older divs anchored earliest).
      - No-Blank-Day slack penalties (older divs are protected from blanks
        first; younger divs absorb structurally-unavoidable blanks).
    Returns 1..4 so the existing weight constants stay in sensible ranges.
    """
    m_age = re.search(r'U(\d{2})', divname or '')
    if not m_age:
        return 1
    return {18: 4, 16: 3, 14: 2, 12: 1}.get(int(m_age.group(1)), 1)


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 1 — RR PLACEMENT
# ══════════════════════════════════════════════════════════════════════════════

def _parse_solver_settings(raw):
    """Optional `solverSettings` from the config, for tests and quality runs.

    {"randomSeed": int, "numWorkers": int, "deterministicTime": seconds}
    Returns None when absent, so real solves keep their usual settings.
    """
    if not isinstance(raw, dict) or not raw:
        return None
    out = {'random_seed': int(raw.get('randomSeed', 0)),
           'num_workers': max(1, int(raw.get('numWorkers', 1)))}
    if raw.get('deterministicTime') is not None:
        out['deterministic_time'] = float(raw['deterministicTime'])
    return out


def _configure_solver(solver, ctx, time_limit):
    """Set the CP-SAT parameters for one solve phase.

    Real solves (no `solverSettings`): every core up to 16 and a wall-clock
    limit, exactly as before.
    With `solverSettings` (tests, quality runs): a fixed seed, a fixed number
    of workers, and a work budget in CP-SAT's deterministic time, which does
    not depend on the machine's speed. With one worker the same setup then
    gives the same schedule every time on the same kind of machine; Windows
    and Linux can give different schedules (measured 2026-12-03). The
    wall-clock limit stays as a safety net and should be set well above the
    budget.
    """
    solver.parameters.max_time_in_seconds = time_limit
    settings = ctx.get('solver_settings')
    if not settings:
        # Lever A: scale workers to available cores (CP-SAT scales near-linearly).
        solver.parameters.num_workers = min(16, os.cpu_count() or 8)
        return
    solver.parameters.num_workers = settings['num_workers']
    solver.parameters.random_seed = settings['random_seed']
    if settings.get('deterministic_time') is not None:
        solver.parameters.max_deterministic_time = settings['deterministic_time']


class _BetterSchedule(cp_model.CpSolverSolutionCallback):
    """Tells the organiser's SolveControl each time CP-SAT finds a better
    schedule, and stops the search when the organiser asked to (#47)."""

    def __init__(self, control, placed_vars=None):
        super().__init__()
        self._control = control
        self._placed_vars = placed_vars

    def on_solution_callback(self):
        placed = None
        if self._placed_vars is not None:
            placed = sum(self.value(v) for v in self._placed_vars)
        if self._control.better(placed):
            self.stop_search()


def _run_solver(solver, model, control, step, iteration, placed_vars=None):
    """solver.solve(model), reporting to the organiser's SolveControl if there
    is one (#47). step is 'group' or 'playoffs'."""
    if control is None:
        return solver.solve(model)
    total = len(placed_vars) if placed_vars is not None else None
    control.begin_step(step, solver, iteration=iteration, total=total)
    try:
        return solver.solve(model, _BetterSchedule(control, placed_vars))
    finally:
        control.end_step()


def _solve_phase1(ctx, forbidden_cells, time_limit, hints=None, control=None, iteration=1):
    """
    Place RR games. forbidden_cells is a set of (day, slot, court) triples
    RR must avoid (passed from the iterative feedback loop).
    Returns (rr_result, rr_occupied, status).
    """
    divisions = ctx['divisions']
    courts = ctx['courts']
    num_courts = ctx['num_courts']
    blanes_courts = ctx['blanes_courts']
    day_slots = ctx['day_slots']
    n_days = ctx['n_days']
    max_gpd = ctx['max_gpd']
    rule_rest = ctx['rule_rest']
    venue_change_rest = _venue_change_rest(ctx)
    rr_matchups = ctx['rr_matchups']
    num_rr = ctx['num_rr']
    div_allowed_courts = ctx['div_allowed_courts']
    rr_slot_mask = ctx['rr_slot_mask']
    po_days_per_div = ctx['po_days_per_div']
    div_priority = ctx['div_priority']

    _progress(f"Phase 1: placing {num_rr} RR games...")
    model = cp_model.CpModel()

    x = {}
    for g in range(num_rr):
        for d in range(n_days):
            for s in range(len(day_slots[d])):
                for c in range(num_courts):
                    x[g, d, s, c] = model.new_bool_var(f'x_{g}_{d}_{s}_{c}')

    # Lever B: warm-start with previous iteration's placements. Hints are
    # advisory — solver verifies them against constraints and ignores any
    # that don't satisfy. They speed convergence on iter 2+.
    if hints:
        for g, (d, s, c) in hints.items():
            key = (g, d, s, c)
            if key in x:
                model.add_hint(x[key], 1)

    for g in range(num_rr):
        model.add_exactly_one([
            x[g, d, s, c]
            for d in range(n_days) for s in range(len(day_slots[d])) for c in range(num_courts)
        ])

    # Ban RR from PO-reserved slots AND from forbidden cells (feedback loop).
    for g in range(num_rr):
        for d in range(n_days):
            allowed = rr_slot_mask.get(d, set())
            for s in range(len(day_slots[d])):
                if s not in allowed:
                    for c in range(num_courts):
                        model.add(x[g, d, s, c] == 0)
                else:
                    for c in range(num_courts):
                        if (d, s, c) in forbidden_cells:
                            model.add(x[g, d, s, c] == 0)

    # Court capacity.
    for d in range(n_days):
        for s in range(len(day_slots[d])):
            for c in range(num_courts):
                model.add_at_most_one([x[g, d, s, c] for g in range(num_rr)])

    # No team in two games at same (day, slot).
    team_games = defaultdict(list)
    for g, (div, grp, a, b) in enumerate(rr_matchups):
        team_games[(div, a)].append(g)
        team_games[(div, b)].append(g)

    for d in range(n_days):
        for s in range(len(day_slots[d])):
            for (div, team), g_list in team_games.items():
                if len(g_list) < 2:
                    continue
                terms = [x[g, d, s, c] for g in g_list for c in range(num_courts)]
                if terms:
                    model.add_at_most_one(terms)

    # Max games per team per day (Rule 10c on PO days).
    for d in range(n_days):
        for (div, team), g_list in team_games.items():
            terms = [x[g, d, s, c]
                     for g in g_list
                     for s in range(len(day_slots[d]))
                     for c in range(num_courts)]
            if not terms:
                continue
            effective_gpd = max_gpd
            if d in po_days_per_div.get(div, set()):
                effective_gpd = max(max_gpd - 1, 1)
            model.add(sum(terms) <= effective_gpd)

    # Phase 1 No-Blank-Day prevention (RR-only days). Day 0 (and any other
    # RR-only day, when n_days > 3) has no PO slots. If a team ends up with
    # 0 RR on such a day, the day is structurally blank and Phase 2 cannot
    # cover it. Force ≥1 RR per team on every RR-only day to eliminate the
    # 0+N distributions that would otherwise be unrecoverable.
    #
    # For 3-team groups: this combines with max-games-per-day=2 to force a
    # 2+1 distribution where one team plays both their games on the RR-only
    # day (a 2+0 pattern). That team's blank day (the mixed RR/PO day) is
    # then the only one Phase 2 needs to cover via the cross-phase
    # constraint. For 4-team and 5-team groups, the max-gpd rule already
    # forces ≥1 per team per day, so this constraint is a no-op.
    nbd_phase1_slack_terms = []
    rule_no_blank_day_p1 = ctx.get('rule_no_blank_day', False)
    # Base weight dominates the objective so total blank-count is minimized
    # first. The age-priority tie-breaker (NBD_AGE_PREF) is much smaller so
    # it only differentiates between solutions with the same blank count:
    # when blanks are unavoidable, push them to younger divisions (U12 < U14
    # < U16 < U18) so older "showcase" divisions stay full.
    # Calibration: NBD_AGE_PREF must be (a) large enough to override
    # competing soft objectives (rest-fairness, SF placement bias) which
    # can be in the 10k-100k range, but (b) small enough that BIG_K (the
    # base weight) × min_blanks > AGE_PREF × max_age_weight_diff × total_blanks
    # so total-blank minimization stays primary. NBD_PH1_WEIGHT and
    # NBD_AGE_PREF are module constants, so a test can compare them with the
    # High Priority main-venue weight (MAIN_GROUP_GAME_MISS_WEIGHT).
    po_start_day_p1 = ctx['po_start_day']
    if rule_no_blank_day_p1:
        for d in range(n_days):
            # RR-only days only: rr_slot_mask non-empty AND no PO scheduled.
            if not rr_slot_mask.get(d):
                continue
            if d >= po_start_day_p1:
                continue  # mixed RR/PO day — Phase 2 cross-phase covers
            for (div, team), g_list in team_games.items():
                terms = [x[g, d, s, c]
                         for g in g_list
                         for s in range(len(day_slots[d]))
                         for c in range(num_courts)]
                if not terms:
                    continue
                safe = (div + '_' + team + '_' + str(d)).replace(' ', '_')
                slack = model.new_bool_var('nbdph1_' + safe)
                model.add(sum(terms) + slack >= 1)
                weight_p1 = NBD_PH1_WEIGHT + NBD_AGE_PREF * _age_weight(div)
                nbd_phase1_slack_terms.append(weight_p1 * slack)

    # Daily Game Distribution (no blank days) — detection happens AFTER
    # both phases place games, in solve_schedule via _detect_blank_days().
    # The earlier Phase 1 slack-relaxed constraint here was incorrect (it
    # skipped days where the division had ANY PO game, on the wrong
    # assumption that PO covers every team in the division — but PO games
    # are group-specific). The post-hoc detection mirrors the helper logic
    # exactly: a team is non-blank on day d iff it has a concrete game on
    # day d, OR every position of its group has a placeholder PO game on
    # day d, OR there's a TBD downstream game (Final / 3rd Place / medal
    # final) in its division on day d.
    nbd_slacks = {}            # kept for return signature; always empty.
    nbd_penalty_terms = []     # kept for objective merge; always empty.

    # Rest between games (Rules 6 & 7).
    for (div, team), g_list in team_games.items():
        if len(g_list) < 2:
            continue
        for g1, g2 in combinations(g_list, 2):
            for d in range(n_days):
                for s1 in range(len(day_slots[d])):
                    m1 = day_slots[d][s1]
                    for s2 in range(len(day_slots[d])):
                        if s1 == s2:
                            continue
                        m2 = day_slots[d][s2]
                        gap = abs(m2 - m1)
                        for c1 in range(num_courts):
                            for c2 in range(num_courts):
                                same_v = courts[c1]['venue'] == courts[c2]['venue']
                                if rule_rest and same_v and gap < REST_SAME_VENUE:
                                    model.add(x[g1, d, s1, c1] + x[g2, d, s2, c2] <= 1)
                                elif not same_v and gap < venue_change_rest:
                                    model.add(x[g1, d, s1, c1] + x[g2, d, s2, c2] <= 1)

    # Every team ≥ 1 RR at main venue: a hard rule when Mandatory (the
    # default, as it always was), a cost per team that misses it when High
    # Priority, nothing when off or with no main venue (#141).
    main_group_game = ctx.get('main_group_game', 'mandatory')
    main_miss_terms = []
    for (div, team), g_list in team_games.items():
        if main_group_game == 'off':
            break
        blanes_terms = [x[g, d, s, c]
                        for g in g_list
                        for d in range(n_days) for s in range(len(day_slots[d]))
                        for c in blanes_courts]
        if not blanes_terms:
            continue
        if main_group_game == 'mandatory':
            model.add(sum(blanes_terms) >= 1)
        else:
            miss = model.new_bool_var('main_miss_' + (div + '_' + team).replace(' ', '_'))
            model.add(sum(blanes_terms) + miss >= 1)
            main_miss_terms.append(MAIN_GROUP_GAME_MISS_WEIGHT * miss)

    # Division Mandatory + per-team blocked venues (RR only).
    # For each game, allowed courts start from the division's Mandatory set
    # (or all courts if none) and then have any team-level blocked courts
    # subtracted. Both teams' blocks apply (union of blocks = subtracted).
    # If allowed becomes empty, every cell is forbidden → solver returns
    # INFEASIBLE, which the existing error path surfaces to the admin.
    team_blocked_courts = ctx['team_blocked_courts']
    all_courts_set = set(range(num_courts))
    for g, (div, grp, a, b) in enumerate(rr_matchups):
        allowed = set(div_allowed_courts[div]) if div in div_allowed_courts else set(all_courts_set)
        # Subtract blocked courts contributed by either team.
        for team in (a, b):
            tb = team_blocked_courts.get((div, team))
            if tb:
                allowed = allowed - tb
        if allowed == all_courts_set:
            continue  # no restriction applies to this matchup
        for d in range(n_days):
            for s in range(len(day_slots[d])):
                for c in range(num_courts):
                    if c not in allowed:
                        model.add(x[g, d, s, c] == 0)

    # Venue blackouts.
    for g in range(num_rr):
        for d in range(n_days):
            for s in range(len(day_slots[d])):
                for c in range(num_courts):
                    if _is_blacked_out(ctx, c, d, day_slots[d][s]):
                        model.add(x[g, d, s, c] == 0)

    # Team late-arrival rules (RR): forbid placements where the slot starts
    # earlier than either team's arrival cutoff on that day.
    team_arrival_min = ctx['team_arrival_min']
    if team_arrival_min:
        for g, (div, grp, a, b) in enumerate(rr_matchups):
            for team in (a, b):
                for d in range(n_days):
                    min_start = team_arrival_min.get((div, team, d), 0)
                    if min_start <= 0:
                        continue
                    for s, slot_start in enumerate(day_slots[d]):
                        if slot_start < min_start:
                            for c in range(num_courts):
                                model.add(x[g, d, s, c] == 0)

    # Lever D: symmetry breaking on interchangeable courts. Within each
    # multi-court venue, force courts to fill in canonical order at every
    # (day, slot): occupancy at court_k must be >= occupancy at court_{k+1}.
    # This collapses N! equivalent permutations of which game sits on which
    # court at the same venue, shrinking the search tree without excluding
    # any feasible schedule. We skip slots that are RR-forbidden (rr_slot_mask)
    # and pairs where forbidden_cells introduces asymmetry — applying the
    # constraint there would propagate forced zeros to free courts.
    for grp in ctx['venue_court_groups']:
        for d in range(n_days):
            allowed = rr_slot_mask.get(d, set())
            for s in range(len(day_slots[d])):
                if s not in allowed:
                    continue
                free = [c for c in grp if (d, s, c) not in forbidden_cells]
                if len(free) < 2:
                    continue
                for k in range(len(free) - 1):
                    c1, c2 = free[k], free[k + 1]
                    z1 = sum(x[g, d, s, c1] for g in range(num_rr))
                    z2 = sum(x[g, d, s, c2] for g in range(num_rr))
                    model.add(z1 >= z2)

    # Soft objective: prefer main venue for RR.
    outer_courts = [i for i in range(num_courts) if i not in blanes_courts]
    div_preferred_courts = ctx['div_preferred_courts']
    team_avoided_courts = ctx['team_avoided_courts']
    # Weight for per-team High Priority "avoid" penalty: same magnitude as
    # division priority so a team-level avoid is roughly as strong as a
    # division-level High Priority preference for the same matchup.
    TEAM_AVOID_WEIGHT = 1
    penalty_terms = []
    for g, (div, grp, a, b) in enumerate(rr_matchups):
        w = div_priority.get(div, 1)
        preferred = div_preferred_courts.get(div)
        if preferred is not None:
            # Division has an explicit High-Priority venue set — penalize
            # placements outside it.
            non_pref = [c for c in range(num_courts) if c not in preferred]
        elif ctx.get('has_main_venue', True):
            # Default: penalize placements off the main venue.
            non_pref = outer_courts
        else:
            # No main venue (#141): all venues are equal, no division goes first.
            non_pref = []
        for d in range(n_days):
            for s in range(len(day_slots[d])):
                for c in non_pref:
                    penalty_terms.append(w * x[g, d, s, c])
        # Per-team High Priority "avoid" penalty (RR only): for each team in
        # the matchup with a soft-avoid set, penalize placement at those
        # courts. Multiple teams in the matchup with avoid sets stack.
        for team in (a, b):
            ta = team_avoided_courts.get((div, team))
            if not ta:
                continue
            for d in range(n_days):
                for s in range(len(day_slots[d])):
                    for c in ta:
                        penalty_terms.append(TEAM_AVOID_WEIGHT * w * x[g, d, s, c])

    # Soft rest-fairness: prefer larger same-day gaps between a team's games.
    # For each (team, day, slot-pair) with gap < REST_TARGET_GAP, add a
    # convex (squared deficit) penalty. The squared shape means worst cases
    # (at the hard floor) dominate the objective — delivering
    # "fix the worst rest first" without the cost of true max-min.
    # See the plan file for the full rationale.
    REST_TARGET_GAP = PREFERRED_REST
    rest_terms = []
    for (div, team), g_list in team_games.items():
        if len(g_list) < 2:
            continue
        for d in range(n_days):
            slots_today = day_slots[d]
            # Per-(team, day, slot) indicator: sum of x[g, d, s, c] over the
            # team's games and all courts. The no-2-games-same-slot constraint
            # above guarantees this is 0 or 1, so we can use it directly.
            team_at = {}
            for s in range(len(slots_today)):
                terms = [x[g, d, s, c] for g in g_list for c in range(num_courts)]
                if terms:
                    team_at[s] = sum(terms)
            for s1 in range(len(slots_today)):
                for s2 in range(s1 + 1, len(slots_today)):
                    gap = slots_today[s2] - slots_today[s1]
                    if gap >= REST_TARGET_GAP:
                        continue  # adequate; no penalty
                    if s1 not in team_at or s2 not in team_at:
                        continue
                    deficit = REST_TARGET_GAP - gap
                    penalty = deficit * deficit  # squared = convex
                    safe = (div + '_' + team + '_' + str(d) + '_' + str(s1) + '_' + str(s2)).replace(' ', '_')
                    pair = model.new_bool_var('rest_' + safe)
                    # pair = 1 iff team plays at BOTH s1 and s2 on day d.
                    # Lower bound suffices under minimization with positive coeff.
                    model.add(team_at[s1] + team_at[s2] - 1 <= pair)
                    rest_terms.append(penalty * pair)

    # Soft: early-slot preference. Push games to earlier slots so empties
    # accumulate at the end of the day (lets admins shorten venue hours).
    # Weight is small (1 * slot_idx per placement) — subtle pressure that
    # breaks ties in favor of earlier slots but never overrides venue prefs
    # (which are in the 1..64 range per game).
    SLOT_TAIL_WEIGHT = 1
    tail_terms = []
    for g in range(num_rr):
        for d in range(n_days):
            for s in range(len(day_slots[d])):
                if s == 0:
                    continue  # slot 0 is free; only later slots cost
                for c in range(num_courts):
                    tail_terms.append(SLOT_TAIL_WEIGHT * s * x[g, d, s, c])

    # Soft: avoid back-to-back U16/U18 games on the same court (older-division
    # games tend to run longer; back-to-back same-court compounds delays).
    # For each (court, day, consecutive-slot pair), create a bool that's 1 iff
    # both slots host an older-div game on the same court, then penalize.
    OLDER_DIVS = {'U16 BOYS', 'U16 GIRLS', 'U18 BOYS', 'U18 GIRLS'}
    BTB_WEIGHT = 4  # ~= U14 division priority; calibrated to nudge, not force
    btb_terms = []
    older_g_list = [g for g, (div, _, _, _) in enumerate(rr_matchups) if div in OLDER_DIVS]
    if older_g_list:
        for d in range(n_days):
            for c in range(num_courts):
                # "older game placed at (d, s, c)" sum — 0 or 1 thanks to the
                # one-game-per-cell capacity constraint.
                older_at = {s: sum(x[g, d, s, c] for g in older_g_list)
                             for s in range(len(day_slots[d]))}
                for s in range(len(day_slots[d]) - 1):
                    # Only penalise true 90-min back-to-back. When slot s and
                    # s+1 are separated by the lunch break (slot interval > 90
                    # min), the natural 60-min buffer between the earlier
                    # game's end and the next slot's start absorbs typical
                    # overruns — no cascade risk, so no penalty.
                    if day_slots[d][s + 1] - day_slots[d][s] > SLOT_MINUTES:
                        continue
                    btb = model.new_bool_var(f'btb_d{d}_c{c}_s{s}')
                    # btb = 1 iff BOTH (d, s, c) AND (d, s+1, c) host older-div games.
                    # When neither cell has an older game, the LHS is -1 ≤ btb and the
                    # solver can set btb = 0 (no penalty).
                    model.add(older_at[s] + older_at[s + 1] - 1 <= btb)
                    btb_terms.append(BTB_WEIGHT * btb)

    # Soft: shuttle-zone balance. Two modes, chosen by whether per-team PAX was
    # provided:
    #   SEAT mode (team_pax present): penalise passenger load above one bus per
    #     zone at each AWAY (non-main) venue+slot — max(0, zonePAX - BUS_SEATS)².
    #     This balances real bus SEATS, so the solver won't put two big same-zone
    #     teams (e.g. 38 + 30 = 68) on one 55-seat shuttle. Blanes (main venue)
    #     is skipped: it has a multi-bus fleet, never the bottleneck.
    #   COUNT mode (no PAX): the original (whiteTeams - blackTeams)² per non-exempt
    #     venue+slot. Keeps behaviour unchanged for configs without PAX.
    # Pineda-style single-zone venues are auto-exempt at ctx-build time.
    SHUTTLE_WEIGHT = 8         # COUNT mode: weight on (W-B)^2
    SEAT_OVERFLOW_WEIGHT = 10  # SEAT mode: weight per passenger over one bus
    shuttle_terms = []
    team_zone_p1 = ctx['team_zone']
    team_pax_p1 = ctx.get('team_pax', {})
    bus_seats = ctx.get('bus_seats', 55)
    shuttle_exempt = ctx['shuttle_exempt_venues']
    use_pax = bool(team_pax_p1)
    main_venue_p1 = ctx['main_venue'] if ctx.get('has_main_venue', True) else None
    # Group courts by venue so we can sum across all courts of that venue.
    courts_by_venue = defaultdict(list)
    for ci, c in enumerate(courts):
        courts_by_venue[c['venue']].append(ci)
    # Per-game zone constants. Team counts (COUNT mode) and per-zone PAX (SEAT
    # mode) — each game has two individually-zoned teams.
    w_of_g = [0] * num_rr
    b_of_g = [0] * num_rr
    wpax_of_g = [0] * num_rr
    bpax_of_g = [0] * num_rr
    for g, (div, _, a, b) in enumerate(rr_matchups):
        za = team_zone_p1.get((div, a))
        zb = team_zone_p1.get((div, b))
        w_of_g[g] = (1 if za == 'white' else 0) + (1 if zb == 'white' else 0)
        b_of_g[g] = (1 if za == 'black' else 0) + (1 if zb == 'black' else 0)
        if za == 'white': wpax_of_g[g] += team_pax_p1.get((div, a), 0)
        elif za == 'black': bpax_of_g[g] += team_pax_p1.get((div, a), 0)
        if zb == 'white': wpax_of_g[g] += team_pax_p1.get((div, b), 0)
        elif zb == 'black': bpax_of_g[g] += team_pax_p1.get((div, b), 0)
    max_pax = max(team_pax_p1.values(), default=0)
    for venue, venue_courts in courts_by_venue.items():
        if venue in shuttle_exempt:
            continue
        is_main = main_venue_p1 is not None and _is_main_venue(venue, main_venue_p1)
        if use_pax and is_main:
            continue  # main venue has a multi-bus fleet — not the seat bottleneck
        for d in range(n_days):
            for s in range(len(day_slots[d])):
                if use_pax:
                    # SEAT mode: per-zone passenger overflow above one bus.
                    # LINEAR penalty (no squared product) — minimising total
                    # seat-overflow already drives every bus to <=capacity, and
                    # avoiding the multiplication keeps the model fast enough for
                    # the cloud's solve-time budget.
                    wp_terms, bp_terms = [], []
                    for g in range(num_rr):
                        if wpax_of_g[g] == 0 and bpax_of_g[g] == 0:
                            continue
                        placed_here = sum(x[g, d, s, c] for c in venue_courts)
                        if wpax_of_g[g]:
                            wp_terms.append(wpax_of_g[g] * placed_here)
                        if bpax_of_g[g]:
                            bp_terms.append(bpax_of_g[g] * placed_here)
                    if not wp_terms and not bp_terms:
                        continue
                    cap_bound = max(1, 2 * len(venue_courts) * max_pax)
                    for tag, terms in (('w', wp_terms), ('b', bp_terms)):
                        if not terms:
                            continue
                        over = model.new_int_var(0, cap_bound,
                                                 f'shuttle_over_{tag}_{venue}_{d}_{s}')
                        # over = max(0, zonePAX - bus_seats): lower-bounded here,
                        # pinned tight by minimisation.
                        model.add(over >= sum(terms) - bus_seats)
                        shuttle_terms.append(SEAT_OVERFLOW_WEIGHT * over)
                else:
                    # COUNT mode: white-vs-black team count diff, squared.
                    count_white_terms = []
                    count_black_terms = []
                    for g in range(num_rr):
                        if w_of_g[g] == 0 and b_of_g[g] == 0:
                            continue
                        placed_here = sum(x[g, d, s, c] for c in venue_courts)
                        if w_of_g[g]:
                            count_white_terms.append(w_of_g[g] * placed_here)
                        if b_of_g[g]:
                            count_black_terms.append(b_of_g[g] * placed_here)
                    if not count_white_terms and not count_black_terms:
                        continue
                    max_teams = 2 * len(venue_courts)
                    diff_var = model.new_int_var(-max_teams, max_teams,
                                                  f'shuttle_diff_{venue}_{d}_{s}')
                    model.add(diff_var == (sum(count_white_terms) - sum(count_black_terms)))
                    abs_diff = model.new_int_var(0, max_teams, f'shuttle_abs_{venue}_{d}_{s}')
                    model.add_abs_equality(abs_diff, diff_var)
                    sq = model.new_int_var(0, max_teams * max_teams,
                                            f'shuttle_sq_{venue}_{d}_{s}')
                    model.add_multiplication_equality(sq, [abs_diff, abs_diff])
                    shuttle_terms.append(SHUTTLE_WEIGHT * sq)

    # Combine venue-preference penalties with No-Blank-Day slack penalties,
    # the rest-fairness term, the early-slot preference, the back-to-back
    # older-division penalty, and the shuttle-zone balance penalty.
    all_penalty_terms = (penalty_terms + nbd_penalty_terms + nbd_phase1_slack_terms
                          + rest_terms + tail_terms + btb_terms + shuttle_terms + main_miss_terms)
    if all_penalty_terms:
        model.minimize(sum(all_penalty_terms))

    solver = cp_model.CpSolver()
    _configure_solver(solver, ctx, time_limit)
    status = _run_solver(solver, model, control, 'group', iteration)
    _progress(f"Phase 1 status: {ctx['status_names'].get(status, status)}")

    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return [], set(), status, []

    rr_result = []
    rr_occupied = set()
    for g, (div, grp, a, b) in enumerate(rr_matchups):
        for d in range(n_days):
            for s in range(len(day_slots[d])):
                for c in range(num_courts):
                    if solver.value(x[g, d, s, c]):
                        m = day_slots[d][s]
                        rr_result.append({
                            'day': d, 'slotIdx': s, 'courtIdx': c,
                            'time': _min_to_time(m), 'minutes': m,
                            'court': courts[c]['name'], 'loc': courts[c]['venue'],
                            'divName': div, 'group': f"{div} Group {grp}",
                            'color': _div_color(div, divisions),
                            't1': a, 't2': b,
                        })
                        rr_occupied.add((d, s, c))

    # Read No-Blank-Day slacks. Each non-zero slack means the rule could not
    # be satisfied for that (team, day) pair. The caller decides whether
    # this is a fatal error (Mandatory mode) or a soft warning (High Priority).
    nbd_violations = []
    for (div, team, d), slack in nbd_slacks.items():
        if solver.value(slack) > 0:
            nbd_violations.append({'divName': div, 'team': team, 'day': d})

    return rr_result, rr_occupied, status, nbd_violations


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 2 — PO PLACEMENT (partial-placement allowed)
# ══════════════════════════════════════════════════════════════════════════════

def _solve_phase2(ctx, rr_result, rr_occupied, time_limit, po_excluded_cells=None, hints=None,
                  control=None, iteration=1):
    """
    Place PO games given frozen RR. Uses at-most-one per PO (partial allowed)
    with a dominant placement-reward objective so the solver only skips a
    game when placement is strictly infeasible.

    po_excluded_cells: optional set of (p_idx, d, s, c) tuples — specific
    (PO game, cell) combinations that must NOT be used. Populated across
    iterations by the conflict-extraction feedback loop to force reshuffle
    when a blocked low-priority PO's legal cells are saturated by other PO
    games of same-or-lower priority.

    Returns (po_result, blocked, status, po_placements) where `blocked` is
    a list of po_games dicts that could not be placed, and `po_placements`
    is a dict mapping placed p_idx → (d, s, c).
    """
    divisions = ctx['divisions']
    courts = ctx['courts']
    num_courts = ctx['num_courts']
    blanes_courts = ctx['blanes_courts']
    day_slots = ctx['day_slots']
    n_days = ctx['n_days']
    finals_day = ctx['finals_day']
    div_allowed_courts = ctx['div_allowed_courts']
    rr_slot_mask = ctx['rr_slot_mask']
    po_days_per_div = ctx['po_days_per_div']
    div_priority = ctx['div_priority']
    groups = ctx['groups']
    po_games = ctx['po_games']
    num_po = len(po_games)
    # Show courts (#107): the ticked Finals in this phase prefer them.
    show_court_set = set(ctx.get('show_courts') or [])
    show_court_divs = ctx.get('show_court_divs') or set()
    show_court_finals = [p for p, pg in enumerate(po_games)
                         if show_court_set and pg.get('lbl') == 'FINAL' and pg['divName'] in show_court_divs]
    # Playoff rest is always kept (a semi-final and the games it decides, a
    # group game and a playoff game a team may play): the same-venue rest,
    # and after a venue change the venue-change rest, or the same-venue rest
    # when that rule is off (#141).
    po_venue_change_rest = max(_venue_change_rest(ctx), REST_SAME_VENUE)
    has_main_venue = ctx.get('has_main_venue', True)

    _progress(f"Phase 2: placing {num_po} PO games...")
    po_model = cp_model.CpModel()

    y = {}
    for p in range(num_po):
        for d in range(n_days):
            for s in range(len(day_slots[d])):
                for c in range(num_courts):
                    y[p, d, s, c] = po_model.new_bool_var(f'po_{p}_{d}_{s}_{c}')

    # Lever B: warm-start with previous iteration's PO placements. Hints
    # are advisory — solver verifies and silently drops any that no longer
    # satisfy current constraints (e.g. cells now blocked by feedback).
    if hints:
        for p, (d, s, c) in hints.items():
            key = (p, d, s, c)
            if key in y:
                po_model.add_hint(y[key], 1)

    # Each PO placed at most once (partial placement allowed).
    for p in range(num_po):
        po_model.add_at_most_one([
            y[p, d, s, c]
            for d in range(n_days) for s in range(len(day_slots[d])) for c in range(num_courts)
        ])

    # PO-level cell exclusions from iterative feedback (PO-blocks-PO fix).
    if po_excluded_cells:
        for (p_idx, d, s, c) in po_excluded_cells:
            if 0 <= p_idx < num_po and 0 <= d < n_days \
                    and 0 <= s < len(day_slots[d]) and 0 <= c < num_courts:
                po_model.add(y[p_idx, d, s, c] == 0)

    # Court capacity: no conflict with RR or other PO.
    for d in range(n_days):
        for s in range(len(day_slots[d])):
            for c in range(num_courts):
                terms = [y[p, d, s, c] for p in range(num_po)]
                if (d, s, c) in rr_occupied:
                    po_model.add(sum(terms) == 0)
                else:
                    po_model.add_at_most_one(terms)

    # PO only in PO window (after RR boundary for each division).
    for p, pg in enumerate(po_games):
        div = pg['divName']
        for d in range(n_days):
            if d not in po_days_per_div.get(div, set()):
                for s in range(len(day_slots[d])):
                    for c in range(num_courts):
                        po_model.add(y[p, d, s, c] == 0)
            else:
                allowed_rr = rr_slot_mask.get(d, set())
                for s in range(len(day_slots[d])):
                    if s in allowed_rr:
                        for c in range(num_courts):
                            po_model.add(y[p, d, s, c] == 0)

    # Restricted divisions PO — only allowed courts.
    for p, pg in enumerate(po_games):
        if pg['divName'] in div_allowed_courts:
            allowed = div_allowed_courts[pg['divName']]
            for d in range(n_days):
                for s in range(len(day_slots[d])):
                    for c in range(num_courts):
                        if c not in allowed:
                            po_model.add(y[p, d, s, c] == 0)

    # Team-block rules extended to PO: a blocked team could occupy any seed
    # from its own group, so forbid PO games involving that group from the
    # blocked venues. Conservative (over-restricts when only some teams in
    # a group are blocked) but safe — never violates the user-stated rule.
    team_blocked_courts = ctx['team_blocked_courts']
    if team_blocked_courts:
        team_div = ctx['team_div']
        # group_blocked[(div, group_letter)] = union of blocked courts.
        group_blocked = defaultdict(set)
        for (div, team), blocked in team_blocked_courts.items():
            grp_letter = team_div.get((div, team))
            if grp_letter is None:
                continue
            group_blocked[(div, grp_letter)] |= blocked
        for p, pg in enumerate(po_games):
            div = pg['divName']
            for grp_letter in pg.get('groups', []) or []:
                blocked = group_blocked.get((div, grp_letter), set())
                if not blocked:
                    continue
                for c in blocked:
                    for d in range(n_days):
                        for s in range(len(day_slots[d])):
                            po_model.add(y[p, d, s, c] == 0)

    # Team late-arrival rules (PO): a constrained team could occupy any seed
    # from its own group, so forbid PO games involving that group on the
    # constrained day at slots before the cutoff. Over-conservative but safe.
    team_arrival_min = ctx['team_arrival_min']
    if team_arrival_min:
        # Build: (div, group_letter, day) -> max cutoff across teams in that group on that day.
        team_div = ctx['team_div']
        group_cutoff = {}
        for (div, team, day_idx), min_start in team_arrival_min.items():
            grp_letter = team_div.get((div, team))
            if grp_letter is None:
                continue
            key = (div, grp_letter, day_idx)
            prev = group_cutoff.get(key, 0)
            if min_start > prev:
                group_cutoff[key] = min_start
        for p, pg in enumerate(po_games):
            div = pg['divName']
            for grp_letter in pg.get('groups', []) or []:
                for d in range(n_days):
                    cutoff = group_cutoff.get((div, grp_letter, d), 0)
                    if cutoff <= 0:
                        continue
                    for s, slot_start in enumerate(day_slots[d]):
                        if slot_start < cutoff:
                            for c in range(num_courts):
                                po_model.add(y[p, d, s, c] == 0)

    # Venue Exclusivity — driven by 3 toggles + per-toggle mode.
    # Toggle ON + mode='mandatory'  → hard constraint: must be at main venue.
    # Toggle ON + mode='high-priority' → soft tiers added below in the
    #   objective (main free, secondary medium penalty, elsewhere high).
    # Toggle OFF → no constraint, no penalty.
    venue_exclusivity_modes = {
        'Final': (ctx['main_venue_final'], ctx['main_venue_final_mode']),
        '3rd':   (ctx['main_venue_3rd'],   ctx['main_venue_3rd_mode']),
        'SF':    (ctx['main_venue_sf'],    ctx['main_venue_sf_mode']),
    }
    for p, pg in enumerate(po_games):
        t = pg.get('type')
        toggle_on, mode = venue_exclusivity_modes.get(t, (False, 'mandatory'))
        if toggle_on and mode == 'mandatory':
            # Hard: forbid all non-main-venue courts.
            for d in range(n_days):
                for s in range(len(day_slots[d])):
                    for c in range(num_courts):
                        if c not in blanes_courts:
                            po_model.add(y[p, d, s, c] == 0)

    # Show courts (#107) are a preference in the objective below, not a
    # constraint here: a Final is never left out because they are taken.

    # SF before Final/3rd with venue-aware gap (Rule 4 + 7).
    # Only enforced WHEN BOTH ARE PLACED: if SF is placed late, only Final cells
    # that are valid after it can be placed. If SF is unplaced, the constraint
    # collapses (both terms 0, sum<=1 trivially holds).
    for p1, pg1 in enumerate(po_games):
        if pg1.get('type') != 'SF':
            continue
        for p2, pg2 in enumerate(po_games):
            if pg2.get('type') == 'SF':
                continue
            if pg2['divName'] != pg1['divName']:
                continue
            if pg2.get('bracket') != pg1.get('bracket'):
                continue
            for d1 in range(n_days):
                for s1 in range(len(day_slots[d1])):
                    m1 = day_slots[d1][s1]
                    for d2 in range(n_days):
                        for s2 in range(len(day_slots[d2])):
                            m2 = day_slots[d2][s2]
                            for c1 in range(num_courts):
                                for c2 in range(num_courts):
                                    v1 = courts[c1]['venue']
                                    v2 = courts[c2]['venue']
                                    required = REST_SAME_VENUE if v1 == v2 else po_venue_change_rest
                                    ok = (d1 < d2) or (d1 == d2 and m2 - m1 >= required)
                                    if not ok:
                                        po_model.add(y[p1, d1, s1, c1] + y[p2, d2, s2, c2] <= 1)

    # Venue blackouts for PO.
    for p in range(num_po):
        for d in range(n_days):
            for s in range(len(day_slots[d])):
                for c in range(num_courts):
                    if _is_blacked_out(ctx, c, d, day_slots[d][s]):
                        po_model.add(y[p, d, s, c] == 0)

    # Lever D: symmetry breaking on interchangeable courts. Same idea as in
    # Phase 1, but here we must skip (d, s) pairs where ANY court in the
    # group is RR-occupied or has a per-cell PO exclusion — that asymmetry
    # would propagate forced zeros to free courts and exclude valid
    # placements. When all courts in the group are unrestricted at (d, s)
    # we add the lex-ordering constraint that collapses court permutations.
    _po_excluded_cell_set = set()
    if po_excluded_cells:
        for (_p, _d, _s, _c) in po_excluded_cells:
            _po_excluded_cell_set.add((_d, _s, _c))
    # Show courts (#107) are not interchangeable with the venue's other courts
    # when a ticked Final is in this phase: they get their own group, so the
    # ordering never pushes a Final off them.
    po_court_groups = ctx['venue_court_groups']
    if show_court_finals:
        po_court_groups = []
        for grp in ctx['venue_court_groups']:
            for part in ([c for c in grp if c not in show_court_set], [c for c in grp if c in show_court_set]):
                if len(part) >= 2:
                    po_court_groups.append(part)
    for grp in po_court_groups:
        for d in range(n_days):
            for s in range(len(day_slots[d])):
                symmetric = True
                for c in grp:
                    if (d, s, c) in rr_occupied or (d, s, c) in _po_excluded_cell_set:
                        symmetric = False
                        break
                if not symmetric:
                    continue
                for k in range(len(grp) - 1):
                    c1, c2 = grp[k], grp[k + 1]
                    z1 = sum(y[p, d, s, c1] for p in range(num_po))
                    z2 = sum(y[p, d, s, c2] for p in range(num_po))
                    po_model.add(z1 >= z2)

    # Rest between RR and PO for candidate teams.
    rr_by_team_day = defaultdict(list)
    for rg in rr_result:
        for t in (rg['t1'], rg['t2']):
            rr_by_team_day[(rg['divName'], t, rg['day'])].append(
                (rg['slotIdx'], rg['minutes'], rg['courtIdx'], rg['loc'])
            )
    for p, pg in enumerate(po_games):
        candidate_teams = []
        for grp_letter in pg.get('groups', []):
            candidate_teams.extend(groups.get((pg['divName'], grp_letter), []))
        for team in candidate_teams:
            for d in range(n_days):
                for rr_s, rr_m, rr_c, rr_v in rr_by_team_day.get((pg['divName'], team, d), []):
                    for po_s in range(len(day_slots[d])):
                        po_m = day_slots[d][po_s]
                        for po_c in range(num_courts):
                            po_v = courts[po_c]['venue']
                            gap = abs(po_m - rr_m)
                            if po_s == rr_s:
                                po_model.add(y[p, d, po_s, po_c] == 0)
                            else:
                                required = REST_SAME_VENUE if po_v == rr_v else po_venue_change_rest
                                if gap < required:
                                    po_model.add(y[p, d, po_s, po_c] == 0)

    # Objective: one placement indicator per PO (dominant), plus soft prefs on
    # cell-level y vars. Per-game indicators keep the objective compact and
    # give the solver a simple "maximize placements" signal.
    # Soft-pref 3 "showcase slot": Finals → admin-configured target slot,
    # 3rd Place → one 90-min slot earlier. The target comes from the Setup tab's
    # "Finals Target Time Slot" dropdown (sent as setupFields.finalTimes) and
    # is parsed in _build_context().
    # Distance-from-target penalty (symmetric) ensures Finals fill the target
    # slot first and 3rd Place fills one slot earlier, with 3rd-before-Final
    # reinforced. Per-division age weighting: when overflow forces medal games
    # to drop a slot, the YOUNGEST division gets pushed first (U18 keeps the
    # target slot, U12 accepts overflow). Older brackets are the showcase, by
    # tournament tradition.
    FINAL_TARGET = ctx['final_target']
    THIRD_TARGET = ctx['third_target']
    # _age_weight is now at module scope (used by Phase 1 NBD too).

    placed_vars = []
    for p in range(num_po):
        cell_vars = [y[p, d, s, c]
                     for d in range(n_days) for s in range(len(day_slots[d]))
                     for c in range(num_courts)]
        placed_p = po_model.new_bool_var(f'placed_{p}')
        po_model.add(sum(cell_vars) == placed_p)
        placed_vars.append(placed_p)

    # Semi-finals of one bracket are on the same day (story 3.8, #51), so both
    # finalists get the same rest before the Final. Enforced when both are placed.
    sf_by_bracket = defaultdict(list)
    for p, pg in enumerate(po_games):
        if pg.get('type') == 'SF':
            sf_by_bracket[(pg['divName'], pg.get('bracket'))].append(p)
    for sfs in sf_by_bracket.values():
        for p1, p2 in combinations(sfs, 2):
            for d in range(n_days):
                on1 = sum(y[p1, d, s, c] for s in range(len(day_slots[d])) for c in range(num_courts))
                on2 = sum(y[p2, d, s, c] for s in range(len(day_slots[d])) for c in range(num_courts))
                po_model.add(on1 <= on2 + 1 - placed_vars[p2])
                po_model.add(on2 <= on1 + 1 - placed_vars[p1])

    # ── Cross-phase No-Blank-Day constraint ────────────────────────────────
    # For each (div, group, day) where any team in the group has 0 RR games on
    # day d (per Phase 1's frozen placement), require ALL positions of that
    # group to have at least one PO game on day d. Whichever rank the team
    # ends up at, they will play a PO game and not be blank.
    #
    # Slack-relaxed: in Mandatory mode the slack pays a huge penalty so the
    # solver only sets it when truly infeasible. In High Priority mode the
    # penalty is moderate so the solver can trade NBD off against other soft
    # prefs (Blanes priority, finals timing). The post-hoc check in
    # _apply_no_blank_day_check decides whether surviving slack triggers a
    # generation failure (Mandatory) or just attaches as warnings (High).
    nbd_phase2_slack_terms = []
    rule_no_blank_day = ctx.get('rule_no_blank_day', False)
    # Same age-priority shape as Phase 1: base weight dominates total
    # blank-count minimization; per-age tie-breaker pushes unavoidable
    # blanks to younger divisions. The tie-breaker is sized to override
    # rest-fairness penalties (10k-100k range) which would otherwise
    # bias the solver toward placing PO games for divs with simpler RR
    # constellations (often the younger ones).
    NBD_PH2_WEIGHT = 100_000  # below UNPLACED_WEIGHT so placement still wins
    NBD_PH2_AGE_PREF = 5_000
    if rule_no_blank_day:
        # rr_count[(div, team, day)] = # of RR games for team on that day.
        rr_count = defaultdict(int)
        for rg in rr_result:
            rr_count[(rg['divName'], rg['t1'], rg['day'])] += 1
            rr_count[(rg['divName'], rg['t2'], rg['day'])] += 1
        # placeholder_games[(div, "Nth Group X")] = list of p indices.
        placeholder_games = defaultdict(list)
        for p, pg in enumerate(po_games):
            for slot in (pg.get('t1', ''), pg.get('t2', '')):
                if slot and ' Group ' in slot:
                    placeholder_games[(pg['divName'], slot)].append(p)
        POSITION_LABELS = ['1st', '2nd', '3rd', '4th', '5th', '6th', '7th', '8th']
        po_start_day = ctx['po_start_day']
        for (div_name, letter), teams in groups.items():
            k = len(teams)
            positions = POSITION_LABELS[:k]
            for d in range(n_days):
                # Only fire on mixed RR/PO days. Day 0 (RR-only) has no PO
                # slots — forcing coverage there is impossible. The finals
                # day has only TBD downstream games whose placeholders are
                # empty; the post-hoc check handles those structurally.
                if not (po_start_day <= d < finals_day):
                    continue
                # If every team in the group has at least one RR on day d,
                # they are already non-blank — no constraint needed.
                if all(rr_count.get((div_name, t, d), 0) > 0 for t in teams):
                    continue
                # Some team has 0 RR on d. Require coverage of every position
                # of the group on day d so that team plays regardless of rank.
                for pos in positions:
                    placeholder = pos + ' Group ' + letter
                    p_games = placeholder_games.get((div_name, placeholder), [])
                    if not p_games:
                        continue  # this position has no PO game in the bracket
                    terms = [y[p, d, s, c]
                             for p in p_games
                             for s in range(len(day_slots[d]))
                             for c in range(num_courts)]
                    if not terms:
                        continue
                    safe = (div_name + '_' + letter + '_' + pos + '_' + str(d)).replace(' ', '_')
                    slack = po_model.new_bool_var('nbdph2_' + safe)
                    po_model.add(sum(terms) + slack >= 1)
                    nbd_weight = NBD_PH2_WEIGHT + NBD_PH2_AGE_PREF * _age_weight(div_name)
                    nbd_phase2_slack_terms.append(nbd_weight * slack)

    obj_terms = []
    for p, pg in enumerate(po_games):
        w = UNPLACED_WEIGHT
        t = pg.get('type')
        if t in ('Final', '3rd'):
            w *= 100
        elif t == 'SF':
            w *= 10
        # Minimize -w * placed_p  ≡  reward placement.
        obj_terms.append(-w * placed_vars[p])

    # Tie-breaker helpers — both are tiny offsets that only matter when other
    # costs in the objective are equal, resolving previously-arbitrary
    # solver picks toward the user's stated preferences.
    def _bracket_blanes_bonus(bracket):
        """Bracket-importance tie-breaker for venue choice. Champ pays MORE
        for non-main-venue → solver prefers Champ at Blanes when capacity
        forces a same-division split. Tiny — only resolves ties."""
        b = (bracket or '').lower()
        if 'champ' in b:
            return 3
        if 'silver' in b or '5th' in b or '7th' in b:
            return 2
        if 'bronze' in b or '9th' in b or '11th' in b:
            return 1
        return 0  # 13th-place / consolation: lowest priority for Blanes

    def _is_boys_division(divname):
        n = (divname or '').upper()
        if 'GIRL' in n or 'WOMEN' in n:
            return False
        if 'MIX' in n:
            return False
        return True

    div_preferred_courts = ctx['div_preferred_courts']
    for p, pg in enumerate(po_games):
        t = pg.get('type')
        dn = pg['divName']
        preferred = div_preferred_courts.get(dn)
        for d in range(n_days):
            for s in range(len(day_slots[d])):
                m = day_slots[d][s]
                for c in range(num_courts):
                    soft = 0
                    # Venue soft-pref: honor division's High-Priority venue set
                    # when present; otherwise penalize non-main-venue (not
                    # with no main venue, #141: all venues are equal).
                    if preferred is not None:
                        if c not in preferred:
                            soft += div_priority.get(dn, 1)
                    elif has_main_venue and c not in blanes_courts:
                        soft += div_priority.get(dn, 1)
                    # Tie-breaker 1 (bracket importance): Championship pays
                    # extra to be at non-Blanes, Bronze pays a little, etc.
                    # Resolves the case where two same-division SFs (one
                    # Champ + one Bronze) compete for Blanes courts and the
                    # solver was picking arbitrarily.
                    if has_main_venue and c not in blanes_courts:
                        soft += _bracket_blanes_bonus(pg.get('bracket', ''))
                    if t == 'Final' and d == finals_day:
                        # Symmetric distance from 17:30, weighted by age priority.
                        # 17:30 → 0; 16:00 → ±18×age_w; later than 17:30 → also penalized.
                        soft += _age_weight(dn) * (abs(m - FINAL_TARGET) // 5)
                    elif t == '3rd' and d == finals_day:
                        # Symmetric distance from 16:00, weighted by age priority.
                        # 16:00 → 0; 17:30 → 18×age_w (frees 17:30 for Finals);
                        # 14:30 → 18×age_w. Solver picks the later side first
                        # because of the existing 3rd-before-Final preference.
                        soft += _age_weight(dn) * (abs(m - THIRD_TARGET) // 5)
                        # Tie-breaker 2 (Boys over Girls at equal age):
                        # When two same-age 3rd Place games compete for the
                        # 16:00 target, Boys pays a tiny extra to be away
                        # from target → solver keeps Boys at the target slot
                        # and Girls overflows earlier.
                        if _is_boys_division(dn) and m != THIRD_TARGET:
                            soft += 1
                    elif t == 'SF' and d == finals_day:
                        # SF-position bias on finals day: earlier slots are
                        # strongly preferred so SFs don't cascade-block their
                        # own 3rd Place / Final placements (Rule 4 forces
                        # 3rd at least REST_SAME_VENUE after its SF — a late SF pins 3rd to 17:30,
                        # stealing a Final-target slot).
                        soft += _age_weight(dn) * max(0, m - 540) // 15
                    # Reserve the Final-target slot on finals_day for Finals
                    # only. Any non-Final game placed at FINAL_TARGET pays a
                    # large penalty, forcing the solver to find SF / 3rd-Place
                    # / consolation placements that leave 17:30 exclusively for
                    # the showcase. Calibrated well below UNPLACED_WEIGHT so
                    # placement is never sacrificed, but well above any single
                    # distance penalty so it decisively flips the trade-off
                    # where a 3rd Place would otherwise camp on 17:30 (forced
                    # there by an SF placed at 14:30).
                    if t != 'Final' and d == finals_day and m == FINAL_TARGET:
                        soft += 5000
                    if soft:
                        obj_terms.append(soft * y[p, d, s, c])

    # Venue Exclusivity — High Priority tier (soft).
    # For PO games whose toggle is ON with mode='high-priority':
    #   main venue cells: 0 cost (preferred)
    #   secondary venue cells: SECONDARY_PENALTY (acceptable)
    #   elsewhere: ELSEWHERE_PENALTY (last resort)
    SECONDARY_PENALTY = 100
    ELSEWHERE_PENALTY = 500
    secondary_courts_set = set(ctx['secondary_courts'])
    blanes_courts_set = set(blanes_courts)
    for p, pg in enumerate(po_games):
        t = pg.get('type')
        toggle_on, mode = venue_exclusivity_modes.get(t, (False, 'mandatory'))
        if not (toggle_on and mode == 'high-priority'):
            continue
        for d in range(n_days):
            for s in range(len(day_slots[d])):
                for c in range(num_courts):
                    if c in blanes_courts_set:
                        continue  # main venue → no penalty
                    pen = SECONDARY_PENALTY if c in secondary_courts_set else ELSEWHERE_PENALTY
                    obj_terms.append(pen * y[p, d, s, c])

    # Show courts (#107): a ticked division's Final pays a small penalty on
    # any other court. Small on purpose: it chooses the court, never the time
    # (see SHOW_COURT_WEIGHT), and placing a game always wins.
    for p in show_court_finals:
        pen = SHOW_COURT_WEIGHT * _age_weight(po_games[p]['divName'])
        for d in range(n_days):
            for s in range(len(day_slots[d])):
                for c in range(num_courts):
                    if c not in show_court_set:
                        obj_terms.append(pen * y[p, d, s, c])

    # Soft: 3rd Place before Final (convention — Final is the tournament
    # climax). Uses global-slot int vars channeled to y; penalty fires only
    # when both games end up placed AND third's slot >= final's slot.
    slot_global = {}
    _gi = 0
    for d in range(n_days):
        for s in range(len(day_slots[d])):
            slot_global[(d, s)] = _gi
            _gi += 1
    max_global = _gi
    div_bracket_ft = {}
    for p, pg in enumerate(po_games):
        t = pg.get('type')
        if t in ('Final', '3rd'):
            key = (pg['divName'], pg.get('bracket', ''))
            div_bracket_ft.setdefault(key, {})[t] = p
    PENALTY_3RD_AFTER_FINAL = 100
    for key, pair in div_bracket_ft.items():
        pf = pair.get('Final')
        pt = pair.get('3rd')
        if pf is None or pt is None:
            continue
        final_g = po_model.new_int_var(0, max_global - 1, f'final_g_{pf}')
        third_g = po_model.new_int_var(0, max_global - 1, f'third_g_{pt}')
        for d in range(n_days):
            for s in range(len(day_slots[d])):
                gi_val = slot_global[(d, s)]
                for c in range(num_courts):
                    po_model.add(final_g == gi_val).only_enforce_if(y[pf, d, s, c])
                    po_model.add(third_g == gi_val).only_enforce_if(y[pt, d, s, c])
        bad_order = po_model.new_bool_var(f'bad_order_{pf}_{pt}')
        po_model.add(third_g >= final_g).only_enforce_if(bad_order)
        po_model.add(third_g < final_g).only_enforce_if(bad_order.Not())
        obj_terms.append(PENALTY_3RD_AFTER_FINAL * bad_order)

    # Append No-Blank-Day slack penalty terms to the objective (they were
    # collected earlier alongside the cross-phase constraint).
    if nbd_phase2_slack_terms:
        obj_terms.extend(nbd_phase2_slack_terms)

    # Soft rest-fairness — Phase 2 cross-phase term.
    #
    # For each (placeholder PO game, day, slot) candidate placement, sum a
    # squared-deficit penalty over every candidate team's already-placed RR
    # game on that day. The squared shape means tight gaps (< target) get
    # progressively worse penalty, so the solver avoids placing PO games at
    # slots that create short RR→PO transitions for any candidate team.
    #
    # Same TARGET as Phase 1 (PREFERRED_REST). Aggregation across candidates is a
    # soft signal — only one candidate ends up at the placeholder, but
    # avoiding tight gaps for any of them is a strict improvement.
    REST_TARGET_GAP_P2 = PREFERRED_REST
    for p, pg in enumerate(po_games):
        div_name = pg['divName']
        candidate_teams = []
        for grp_letter in pg.get('groups', []):
            candidate_teams.extend(groups.get((div_name, grp_letter), []))
        if not candidate_teams:
            continue
        for d in range(n_days):
            for po_s in range(len(day_slots[d])):
                po_m = day_slots[d][po_s]
                penalty = 0
                for team in candidate_teams:
                    for rr_s, rr_m, rr_c, rr_v in rr_by_team_day.get((div_name, team, d), []):
                        if po_s == rr_s:
                            continue  # already a hard 0 from earlier rest constraints
                        gap = abs(po_m - rr_m)
                        if gap >= REST_TARGET_GAP_P2:
                            continue
                        deficit = REST_TARGET_GAP_P2 - gap
                        penalty += deficit * deficit
                if penalty == 0:
                    continue
                for po_c in range(num_courts):
                    obj_terms.append(penalty * y[p, d, po_s, po_c])

    # Soft: early-slot preference for PO (mirrors Phase 1). Subtle pressure
    # to fill earlier slots so the end of the day stays empty when possible.
    SLOT_TAIL_WEIGHT_P2 = 1
    for p in range(num_po):
        for d in range(n_days):
            for s in range(len(day_slots[d])):
                if s == 0:
                    continue
                for c in range(num_courts):
                    obj_terms.append(SLOT_TAIL_WEIGHT_P2 * s * y[p, d, s, c])

    # Soft: shuttle-zone balance for PO (mirrors Phase 1, joint with already-
    # placed RR contributions at the same venue/slot — RR is fixed at this
    # point, so its share is a constant we fold into the diff expression).
    # PO games carry placeholder seeds (real teams unknown at solve time), so
    # they contribute 0 here and this term is effectively inert — kept for the
    # rare resolved-seed case. Count-based; PAX balance lives in Phase 1 (RR).
    SHUTTLE_WEIGHT_P2 = 8
    team_zone_p2 = ctx['team_zone']
    shuttle_exempt_p2 = ctx['shuttle_exempt_venues']
    courts_by_venue_p2 = defaultdict(list)
    for ci, c in enumerate(courts):
        courts_by_venue_p2[c['venue']].append(ci)
    # Fixed RR contributions at each (venue, d, s) — from rr_result. Each
    # RR game's actual teams are known; look each up individually.
    rr_counts_at = defaultdict(lambda: [0, 0])  # (venue, d, s) -> [white, black]
    for rg in rr_result:
        za = team_zone_p2.get((rg['divName'], rg['t1']))
        zb = team_zone_p2.get((rg['divName'], rg['t2']))
        key = (rg['loc'], rg['day'], rg['slotIdx'])
        if za == 'white': rr_counts_at[key][0] += 1
        elif za == 'black': rr_counts_at[key][1] += 1
        if zb == 'white': rr_counts_at[key][0] += 1
        elif zb == 'black': rr_counts_at[key][1] += 1
    # Per-PO-game zone constants. At Phase 2 solve time the PO games' real
    # teams are unknown (t1/t2 are placeholder seeds like "1st Group A"),
    # so per-team lookup misses → both counts stay 0 and PO games don't
    # contribute to the balance. That's acceptable: PO is mostly the last
    # day at Blanes, low shuttle pressure, and the actual teams aren't
    # known until standings are in.
    w_of_p = [0] * num_po
    b_of_p = [0] * num_po
    for p, pg in enumerate(po_games):
        za = team_zone_p2.get((pg.get('divName'), pg.get('t1')))
        zb = team_zone_p2.get((pg.get('divName'), pg.get('t2')))
        w_of_p[p] = (1 if za == 'white' else 0) + (1 if zb == 'white' else 0)
        b_of_p[p] = (1 if za == 'black' else 0) + (1 if zb == 'black' else 0)
    for venue, venue_courts in courts_by_venue_p2.items():
        if venue in shuttle_exempt_p2:
            continue
        for d in range(n_days):
            for s in range(len(day_slots[d])):
                rr_w, rr_b = rr_counts_at.get((venue, d, s), [0, 0])
                po_white_terms, po_black_terms = [], []
                for p in range(num_po):
                    if w_of_p[p] == 0 and b_of_p[p] == 0:
                        continue
                    placed_here = sum(y[p, d, s, c] for c in venue_courts)
                    if w_of_p[p]:
                        po_white_terms.append(w_of_p[p] * placed_here)
                    if b_of_p[p]:
                        po_black_terms.append(b_of_p[p] * placed_here)
                # Skip if nothing here contributes (no PO can land here AND
                # no RR is here): trivially balanced, no work needed.
                if not po_white_terms and not po_black_terms and rr_w == rr_b:
                    continue
                max_teams = 2 * len(venue_courts)
                rng = max_teams + rr_w + rr_b
                diff_var = po_model.new_int_var(-rng, rng,
                                                 f'shuttle_diff_p2_{venue}_{d}_{s}')
                po_model.add(diff_var == (
                    rr_w - rr_b + sum(po_white_terms) - sum(po_black_terms)))
                abs_diff = po_model.new_int_var(0, rng,
                                                 f'shuttle_abs_p2_{venue}_{d}_{s}')
                po_model.add_abs_equality(abs_diff, diff_var)
                sq = po_model.new_int_var(0, rng * rng,
                                            f'shuttle_sq_p2_{venue}_{d}_{s}')
                po_model.add_multiplication_equality(sq, [abs_diff, abs_diff])
                obj_terms.append(SHUTTLE_WEIGHT_P2 * sq)

    if obj_terms:
        po_model.minimize(sum(obj_terms))

    po_solver = cp_model.CpSolver()
    _configure_solver(po_solver, ctx, time_limit)
    po_status = _run_solver(po_solver, po_model, control, 'playoffs', iteration, placed_vars)
    _progress(f"Phase 2 status: {ctx['status_names'].get(po_status, po_status)}")

    if po_status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        # Model infeasible outright (should be rare with at_most_one).
        return [], list(po_games), po_status, {}

    po_result = []
    blocked = []
    po_placements = {}
    for p, pg in enumerate(po_games):
        placed = False
        for d in range(n_days):
            if placed:
                break
            for s in range(len(day_slots[d])):
                if placed:
                    break
                for c in range(num_courts):
                    if po_solver.value(y[p, d, s, c]):
                        m = day_slots[d][s]
                        po_result.append({
                            'day': d, 'slotIdx': s, 'courtIdx': c,
                            'time': _min_to_time(m), 'minutes': m,
                            'court': courts[c]['name'], 'loc': courts[c]['venue'],
                            'divName': pg['divName'],
                            'color': _div_color(pg['divName'], divisions),
                            'lbl': pg['lbl'], 'bracket': pg.get('bracket', ''),
                            't1': pg.get('t1', ''), 't2': pg.get('t2', ''),
                        })
                        po_placements[p] = (d, s, c)
                        placed = True
                        break
        if not placed:
            blocked.append(pg)
    return po_result, blocked, po_status, po_placements


# ══════════════════════════════════════════════════════════════════════════════
# CONFLICT EXTRACTION — derive RR cells to forbid from blocked PO games
# ══════════════════════════════════════════════════════════════════════════════

def _po_priority_rank(pg):
    """Higher number = higher priority. Final/3rd > SF > Medal."""
    t = pg.get('type')
    if t in ('Final', '3rd'):
        return 3
    if t == 'SF':
        return 2
    return 1  # Medal / consolation


def _extract_conflict_cells(blocked, rr_occupied, po_placements, ctx):
    """
    Derive two feedback sets from the blocked PO games:

    1. `new_forbidden` — (day, slot, court) cells Phase 1 should free up in
       the next iteration (RR currently sits there, blocking PO legal cells).

    2. `new_po_exclusions` — (p_idx, day, slot, court) tuples of OTHER PO
       games that are currently placed in cells a blocked PO would legally
       use. Only flagged when the occupying PO is same-or-lower priority
       than the blocked one, so we never displace a Final for a Medal.

    Priority ordering of the blocked list: Final / 3rd → SF → Medal so the
    highest-stakes games get their feedback applied first.
    """
    divisions = ctx['divisions']
    num_courts = ctx['num_courts']
    blanes_courts_set = set(ctx['blanes_courts'])
    day_slots = ctx['day_slots']
    n_days = ctx['n_days']
    div_allowed_courts = ctx['div_allowed_courts']
    po_days_per_div = ctx['po_days_per_div']
    rr_slot_mask = ctx['rr_slot_mask']
    po_games = ctx['po_games']

    # Reverse-index placements: cell → p_idx (so we can ask "who's in this cell?").
    cell_to_po = {cell: p_idx for p_idx, cell in po_placements.items()}

    # Sort blocked by priority DESC (highest first).
    blocked_sorted = sorted(blocked, key=lambda g: -_po_priority_rank(g))

    new_forbidden = set()
    new_po_exclusions = set()

    for pg in blocked_sorted:
        div = pg['divName']
        allowed_courts = div_allowed_courts.get(div, set(range(num_courts)))
        allowed_days = po_days_per_div.get(div, set())
        # With no main venue (#141) a Final or 3rd place may use any court.
        is_final_or_3rd = pg.get('type') in ('Final', '3rd') and ctx.get('has_main_venue', True)
        blocked_prio = _po_priority_rank(pg)

        for d in allowed_days:
            rr_only = rr_slot_mask.get(d, set())
            for s in range(len(day_slots[d])):
                if s in rr_only:
                    continue  # PO can't use RR-masked slots anyway
                for c in range(num_courts):
                    if c not in allowed_courts:
                        continue
                    if is_final_or_3rd and c not in blanes_courts_set:
                        continue
                    if _is_blacked_out(ctx, c, d, day_slots[d][s]):
                        continue
                    cell = (d, s, c)
                    if cell in rr_occupied:
                        new_forbidden.add(cell)
                    elif cell in cell_to_po:
                        occupying_p = cell_to_po[cell]
                        occupying_pg = po_games[occupying_p]
                        # Only evict same-or-lower priority. Never displace a
                        # Final to accommodate a Medal — that risks losing the
                        # higher-value game if it has no other legal cell.
                        if _po_priority_rank(occupying_pg) <= blocked_prio:
                            new_po_exclusions.add((occupying_p, d, s, c))
    return new_forbidden, new_po_exclusions


def _blocked_to_unsched(pg):
    """Convert a blocked PO game dict to the frontend 'unscheduledGames' shape.

    Emits BOTH `divName` and `div` keys so that frontend renderers using
    either naming convention work without breakage. Falls back to the
    bracket label if divName is somehow empty (defensive — shouldn't
    normally happen but prevents the UI showing 'undefined').
    """
    div_name = pg.get('divName') or pg.get('bracket') or '(unknown division)'
    return {
        'divName': div_name,
        'div': div_name,           # alias for the JS-greedy convention
        'lbl': pg.get('lbl', ''),
        'bracket': pg.get('bracket', ''),
        't1': pg.get('t1', ''),
        't2': pg.get('t2', ''),
        'reason': 'No legal (day, slot, court) cell after iterative feedback',
    }


# ══════════════════════════════════════════════════════════════════════════════
# HELPERS
# ══════════════════════════════════════════════════════════════════════════════

def _time_to_min(t):
    if not t:
        return 0
    parts = str(t).split(':')
    return int(parts[0]) * 60 + int(parts[1] if len(parts) > 1 else 0)


def _min_to_time(m):
    return f"{m // 60:02d}:{m % 60:02d}"


def _div_color(div_name, divisions):
    for d in divisions:
        if d['name'] == div_name:
            return d.get('color', '#666')
    return '#666'


def _build_po_structure(divisions, groups):
    """Build PO game list from division structure."""
    po_games = []
    for div in divisions:
        div_name = div['name']
        mg = div.get('manualGroups', [])
        n_groups = len(mg)
        if n_groups == 0:
            continue
        max_grp_size = max(len(g) for g in mg) if mg else 0
        group_letters = [chr(65 + i) for i in range(n_groups)]

        if n_groups <= 1:
            po_games.append({'divName': div_name, 'lbl': 'FINAL', 'type': 'Final',
                             'bracket': 'Championship', 'groups': group_letters,
                             't1': '1st Group A', 't2': '2nd Group A'})
        elif n_groups == 2 and max_grp_size == 5:
            po_games.append({'divName': div_name, 'lbl': 'FINAL', 'type': 'Final',
                             'bracket': 'Championship', 'groups': group_letters,
                             't1': '1st Group A', 't2': '1st Group B'})
            po_games.append({'divName': div_name, 'lbl': 'Semi Final', 'type': 'Final',
                             'bracket': 'Championship', 'groups': group_letters,
                             't1': '2nd Group A', 't2': '2nd Group B'})
        elif n_groups == 2 and max_grp_size <= 4:
            # Cross-over semi-finals for every division (story 3.8, #51): the two
            # group winners meet only in the Final. Before, only U18 GIRLS had this
            # and every other division paired 1st A v 1st B twice.
            po_games.append({'divName': div_name, 'lbl': 'SF 1', 'type': 'SF',
                             'bracket': 'Championship', 'groups': ['A', 'B'],
                             't1': '1st Group A', 't2': '2nd Group B'})
            po_games.append({'divName': div_name, 'lbl': 'SF 2', 'type': 'SF',
                             'bracket': 'Championship', 'groups': ['A', 'B'],
                             't1': '1st Group B', 't2': '2nd Group A'})
            po_games.append({'divName': div_name, 'lbl': '3rd Place', 'type': '3rd',
                             'bracket': 'Championship', 'groups': group_letters,
                             't1': '', 't2': ''})
            po_games.append({'divName': div_name, 'lbl': 'FINAL', 'type': 'Final',
                             'bracket': 'Championship', 'groups': group_letters,
                             't1': '', 't2': ''})
            po_games.append({'divName': div_name, 'lbl': '5th Place', 'type': 'Medal',
                             'bracket': '5th Place', 'groups': group_letters,
                             't1': '3rd Group A', 't2': '3rd Group B'})
            po_games.append({'divName': div_name, 'lbl': '7th Place', 'type': 'Medal',
                             'bracket': '7th Place', 'groups': group_letters,
                             't1': '4th Group A', 't2': '4th Group B'})
        elif n_groups == 4:
            # Asymmetric layouts share the symmetric 12-team tiered structure
            # (top 3 of every group earn a tier slot). Only a true 16-team
            # division (all four groups of 4) uses paired Silver/Bronze +
            # 13–16 placement. This mirrors the frontend getBracketGames so
            # the two bracket builders stay in lockstep.
            #   [3,3,3,3] 12-team  → tiered, no 13–16
            #   [4,3,3,3] 13-team  → tiered, A4 gets a training game (no
            #                         bracket entry)
            #   [4,4,3,3] 14-team  → tiered + one 13th-place compensation game
            #   [4,4,4,4] 16-team  → paired Silver/Bronze + 13–16
            n4 = sum(1 for g in mg if len(g) == 4)
            n3 = sum(1 for g in mg if len(g) == 3)
            size4_letters = [chr(65 + i) for i, g in enumerate(mg) if len(g) == 4]
            use_tiered = (max_grp_size <= 3) or (n4 == 1 and n3 == 3) or (n4 == 2 and n3 == 2)

            # Championship — full 4-game bracket (always for 4-group divisions).
            po_games.append({'divName': div_name, 'lbl': 'SF 1', 'type': 'SF',
                             'bracket': 'Championship (1st–4th)', 'groups': ['A', 'B'],
                             't1': '1st Group A', 't2': '1st Group B'})
            po_games.append({'divName': div_name, 'lbl': 'SF 2', 'type': 'SF',
                             'bracket': 'Championship (1st–4th)', 'groups': ['C', 'D'],
                             't1': '1st Group C', 't2': '1st Group D'})
            po_games.append({'divName': div_name, 'lbl': '3rd Place', 'type': '3rd',
                             'bracket': 'Championship (1st–4th)', 'groups': group_letters,
                             't1': '', 't2': ''})
            po_games.append({'divName': div_name, 'lbl': 'FINAL', 'type': 'Final',
                             'bracket': 'Championship (1st–4th)', 'groups': group_letters,
                             't1': '', 't2': ''})

            if use_tiered:
                if max_grp_size >= 3:
                    # 12-team-style tiered Silver + Bronze (full 4-game brackets,
                    # earned placements via cross-group SFs). Used for symmetric
                    # 12-team AND asymmetric [4,3,3,3] / [4,4,3,3] divisions.
                    po_games.append({'divName': div_name, 'lbl': 'SF 1', 'type': 'SF',
                                     'bracket': 'Silver (5th–8th)', 'groups': ['A', 'B'],
                                     't1': '2nd Group A', 't2': '2nd Group B'})
                    po_games.append({'divName': div_name, 'lbl': 'SF 2', 'type': 'SF',
                                     'bracket': 'Silver (5th–8th)', 'groups': ['C', 'D'],
                                     't1': '2nd Group C', 't2': '2nd Group D'})
                    po_games.append({'divName': div_name, 'lbl': '5th/6th', 'type': 'Medal',
                                     'bracket': 'Silver (5th–8th)', 'groups': group_letters,
                                     't1': '', 't2': ''})
                    po_games.append({'divName': div_name, 'lbl': '7th/8th', 'type': 'Medal',
                                     'bracket': 'Silver (5th–8th)', 'groups': group_letters,
                                     't1': '', 't2': ''})
                    po_games.append({'divName': div_name, 'lbl': 'SF 1', 'type': 'SF',
                                     'bracket': 'Bronze (9th–12th)', 'groups': ['A', 'B'],
                                     't1': '3rd Group A', 't2': '3rd Group B'})
                    po_games.append({'divName': div_name, 'lbl': 'SF 2', 'type': 'SF',
                                     'bracket': 'Bronze (9th–12th)', 'groups': ['C', 'D'],
                                     't1': '3rd Group C', 't2': '3rd Group D'})
                    po_games.append({'divName': div_name, 'lbl': '9th/10th', 'type': 'Medal',
                                     'bracket': 'Bronze (9th–12th)', 'groups': group_letters,
                                     't1': '', 't2': ''})
                    po_games.append({'divName': div_name, 'lbl': '11th/12th', 'type': 'Medal',
                                     'bracket': 'Bronze (9th–12th)', 'groups': group_letters,
                                     't1': '', 't2': ''})
                # [4,4,3,3] only: one compensation game between the two 4th-place
                # teams of the oversized groups so both still reach 4 games.
                # ([4,3,3,3]'s single A4 has no bracket entry — it gets the
                # requiredTrainingGames training game instead.)
                if n4 == 2 and len(size4_letters) == 2:
                    po_games.append({'divName': div_name, 'lbl': '13th Place', 'type': 'Medal',
                                     'bracket': '13th Place', 'groups': size4_letters,
                                     't1': '4th Group ' + size4_letters[0],
                                     't2': '4th Group ' + size4_letters[1]})
            else:
                # 16-team divisions: Silver and Bronze are both 2 paired games.
                # Position numbers are nominal labels (the four runners-up never
                # all face each other) — see Scheduling Logic & Rules modal for
                # the earned-vs-nominal explanation. Pairing is by group letter
                # (AB / CD), matching the 13–16 placement convention below.
                po_games.append({'divName': div_name, 'lbl': '5th/6th', 'type': 'Medal',
                                 'bracket': 'Silver (5th–8th)', 'groups': group_letters,
                                 't1': '2nd Group A', 't2': '2nd Group B'})
                po_games.append({'divName': div_name, 'lbl': '7th/8th', 'type': 'Medal',
                                 'bracket': 'Silver (5th–8th)', 'groups': group_letters,
                                 't1': '2nd Group C', 't2': '2nd Group D'})
                po_games.append({'divName': div_name, 'lbl': '9th/10th', 'type': 'Medal',
                                 'bracket': 'Bronze (9th–12th)', 'groups': group_letters,
                                 't1': '3rd Group A', 't2': '3rd Group B'})
                po_games.append({'divName': div_name, 'lbl': '11th/12th', 'type': 'Medal',
                                 'bracket': 'Bronze (9th–12th)', 'groups': group_letters,
                                 't1': '3rd Group C', 't2': '3rd Group D'})
                # 13–16 placement (16-team only): 2 paired games, AB / CD pairing.
                po_games.append({'divName': div_name, 'lbl': '13th/14th', 'type': 'Medal',
                                 'bracket': '13th–16th Place', 'groups': group_letters,
                                 't1': '4th Group A', 't2': '4th Group B'})
                po_games.append({'divName': div_name, 'lbl': '15th/16th', 'type': 'Medal',
                                 'bracket': '13th–16th Place', 'groups': group_letters,
                                 't1': '4th Group C', 't2': '4th Group D'})
    return _drop_ghost_placement_games(po_games, divisions)


def _group_place_exists(sizes, side):
    """False when a side such as '4th Group B' names a place its group does not have."""
    m = _GROUP_POS_RE.match(side or '')
    if not m:
        return True
    idx = ord(m.group(2)) - ord('A')
    return 0 <= idx < len(sizes) and int(m.group(1)) <= sizes[idx]


def _drop_ghost_placement_games(po_games, divisions):
    """Leave out placement games against a team that does not exist (story 3.8, #51).

    Groups of different sizes make some placement games name a place one group
    lacks, e.g. '7th Place: 4th Group A v 4th Group B' when Group B has 3 teams.
    Such a game is not scheduled; the team left without it reaches the minimum
    number of games through a training game (see _bracket_shortfall).
    Semi-finals are kept: a semi-final with a missing side means the group
    layout has no working bracket at all, and the referee reports it.
    """
    sizes = {d['name']: [len(g) for g in d.get('manualGroups') or []] for d in divisions}
    return [g for g in po_games
            if g.get('type') == 'SF'
            or all(_group_place_exists(sizes.get(g['divName'], []), g.get(s)) for s in ('t1', 't2'))]


def _games_per_place(div, po_games):
    """{(group letter, place): games} that a team finishing in that place plays:
    its group games plus the playoff games that place leads to. A semi-final
    leads to exactly one more game (the Final or 3rd place, or the next
    placement game) when its bracket has games fed by the semi-finals."""
    mg = div.get('manualGroups') or []
    games = {(chr(65 + i), p): len(g) - 1 for i, g in enumerate(mg) for p in range(1, len(g) + 1)}
    mine = [g for g in po_games if g['divName'] == div['name']]
    fed_brackets = {g.get('bracket') for g in mine if not g.get('t1') and not g.get('t2')}
    for g in mine:
        for side in ('t1', 't2'):
            m = _GROUP_POS_RE.match(g.get(side) or '')
            if not m:
                continue
            key = (m.group(2), int(m.group(1)))
            if key not in games:
                continue
            games[key] += 1
            if g.get('type') == 'SF' and g.get('bracket') in fed_brackets:
                games[key] += 1
    return games


def _bracket_shortfall(divisions, po_games, min_games):
    """Training games the bracket needs so every team plays at least `min_games`
    (owner rule, 4 December 2026: every team plays 4 to 5 games; training games
    fill the gap, only where needed).

    Returns [{'divName', 't1': '3rd Group A', 't2': 'TBD', 'day': 'last'}], one
    per missing game. Only for divisions that have a playoff bracket, and only
    for places that do not play a semi-final: a layout where a semi-final team
    falls short has no working bracket, and the referee reports it instead.
    """
    out = []
    for div in divisions:
        mine = [g for g in po_games if g['divName'] == div['name']]
        if not mine:
            continue
        in_semis = set()
        for g in mine:
            if g.get('type') == 'SF':
                for side in ('t1', 't2'):
                    m = _GROUP_POS_RE.match(g.get(side) or '')
                    if m:
                        in_semis.add((m.group(2), int(m.group(1))))
        for (letter, place), n in sorted(_games_per_place(div, po_games).items()):
            if (letter, place) in in_semis:
                continue
            for _ in range(max(0, min_games - n)):
                out.append({'divName': div['name'], 't1': '%s Group %s' % (_ordinal(place), letter),
                            't2': 'TBD', 'preferredVenue': '', 'day': 'last'})
    return out


def _assemble_sched(rr_result, po_result, unscheduled, ctx, config):
    """Assemble the schedule in the format the frontend expects.

    No-Blank-Day warnings are added downstream by _apply_no_blank_day_check
    in solve_schedule (post-hoc detection), so this function intentionally
    leaves `sched.noBlankDayWarnings` unset.
    """
    divisions = ctx['divisions']
    courts = ctx['courts']
    day_slots = ctx['day_slots']
    n_days = ctx['n_days']

    game_days = []
    for d in range(n_days):
        is_last = d == n_days - 1
        rr_today = [g for g in rr_result if g['day'] == d]
        po_today = [g for g in po_result if g['day'] == d]

        if not rr_today and not po_today:
            if is_last:
                game_days.append({'label': f'Day {d+1} — Playoffs', 'divs': [], 'dayIndex': d})
            continue

        has_rr = len(rr_today) > 0
        has_po = len(po_today) > 0
        if is_last:
            label = f'Day {d+1} — {"Round Robin & " if has_rr else ""}Playoffs'
        else:
            label = f'Day {d+1} — Round Robin{"" if not has_po else " & Playoffs"}'

        by_div = {}
        for g in rr_today:
            dn = g['divName']
            if dn not in by_div:
                by_div[dn] = {'name': dn, 'color': g['color'], 'groups': {}}
            grp_key = g['group']
            if grp_key not in by_div[dn]['groups']:
                by_div[dn]['groups'][grp_key] = {'group': grp_key, 'games': []}
            by_div[dn]['groups'][grp_key]['games'].append({
                'time': g['time'], 't1': g['t1'], 't2': g['t2'],
                'court': g['court'], 'loc': g['loc'],
                'score1': None, 'score2': None, 'locked': False,
                'quotaViolation': False,
            })

        po_gk = lambda dn: f"{dn} — Playoffs"
        for g in po_today:
            dn = g['divName']
            if dn not in by_div:
                by_div[dn] = {'name': dn, 'color': g['color'], 'groups': {}}
            gk = po_gk(dn)
            if gk not in by_div[dn]['groups']:
                by_div[dn]['groups'][gk] = {'group': gk, 'games': []}
            by_div[dn]['groups'][gk]['games'].append({
                'time': g['time'], 't1': g['t1'], 't2': g['t2'],
                'lbl': g['lbl'], 'bracket': g.get('bracket', ''),
                'court': g['court'], 'loc': g['loc'],
                'score1': None, 'score2': None, 'locked': False,
                'dayLabel': f'Day {d+1}',
            })

        divs = list(by_div.values())
        game_days.append({'label': label, 'divs': divs, 'dayIndex': d})

    bracket_div_map = {}
    po_gk = lambda dn: f"{dn} — Playoffs"
    for de in game_days:
        for d in de['divs']:
            gk = po_gk(d['name'])
            if gk in d.get('groups', {}):
                po_game_refs = d['groups'][gk]['games']
                if d['name'] not in bracket_div_map:
                    div_def = next((dv for dv in divisions if dv['name'] == d['name']), None)
                    bracket_div_map[d['name']] = {
                        'name': d['name'], 'color': d['color'],
                        'teams': div_def.get('teams', []) if div_def else [],
                        'games': po_game_refs
                    }
                else:
                    bracket_div_map[d['name']]['games'] = bracket_div_map[d['name']]['games'] + po_game_refs

    bracket_days = []
    if bracket_div_map:
        last_label = game_days[-1]['label'] if game_days else 'Playoffs'
        bracket_days = [{'label': last_label, 'divs': list(bracket_div_map.values())}]

    courts_list = [{'court': c['name'], 'loc': c['venue']} for c in courts]
    day_slot_times = [[_min_to_time(m) for m in slots] for slots in day_slots]

    return {
        'sched': {
            'gameDays': game_days,
            'bracketDays': bracket_days,
            'totalCourts': len(courts),
            'courts': courts_list,
            'venueRestMandatory': config.get('setupFields', {}).get('venueRestMandatory', True),
            'daySlots': day_slot_times,
        },
        'divisions': divisions,
        'venueRules': config.get('venueRules', []),
        'venueBlackouts': config.get('venueBlackouts', []),
        'unscheduledGames': unscheduled,
        'sites': config.get('sites', []),
        'setupFields': config.get('setupFields', {}),
        'status': 'optimal' if not unscheduled else 'partial',
        'stats': {
            'rr_games': len(rr_result),
            'po_games': len(po_result),
            'total': len(rr_result) + len(po_result),
            'unscheduled': len(unscheduled),
        },
    }


if __name__ == '__main__':
    import sys
    if len(sys.argv) < 2:
        print("Usage: python scheduler.py config.json [out.json]")
        sys.exit(1)
    with open(sys.argv[1]) as f:
        config = json.load(f)
    result = solve_schedule(config)
    if 'error' in result:
        print(f"ERROR: {result['error']}")
        sys.exit(1)
    out_file = sys.argv[2] if len(sys.argv) > 2 else 'schedule_output.json'
    with open(out_file, 'w') as f:
        json.dump(result, f, indent=2)
    print(f"Schedule saved to {out_file}")
