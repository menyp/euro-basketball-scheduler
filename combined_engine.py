"""combined_engine.py: the new engine (V2, story V2.3a, #60). Group games and
playoffs are planned together in ONE CP-SAT model.

The owner decided "go" on 30 December 2026 (#44): V2 is built on this model.
It is behind a switch that is OFF: the server uses it only when the server
setting SCHEDULER_ENGINE is "combined" (app.py). Until story V2.3b (#147)
switches it, the live app keeps today's two-step engine,
scheduler.solve_schedule, which this file does not change.

    result = solve_schedule(config, time_limit=120, control=None)

It takes and returns exactly what scheduler.solve_schedule does (the page
imports the answer with _importSolverResult), plus two keys: `engine`
("combined") and `solveInfo` (how the solve went, for the comparison tool).

How it works
  1. The setup is read by scheduler._build_context, as today.
  2. A quick first plan: the same rules, but the only aim is to place every
     game. It is small and is usually found in seconds.
  3. From it, a plan with no team left without a game on a day (the aim of
     today's engine that weighs most after placing games).
     Each stage keeps, as hard bounds, what the plan before it already has on
     the earlier aims (keep_the_plan_in_hand): never fewer games placed, never
     more days without a game. So every plan a stage finds is at least as good
     on those aims as the plan in hand.
  4. From that, the full model improves every preference until the time runs
     out or the organiser says "use it" (solve_control, #47). It never stops
     early by itself: the owner decided on 7 December 2026 that the organiser
     decides. Only the two starting plans stop by themselves (see STAGES).
     The organiser's step (the progress bar's "Use the best so far" and the
     question after 15 quiet minutes) is shown from the full model's first
     plan on, so "use it" always means a plan with every preference worked
     on. If the full model has no plan of its own after OFFER_AFTER_SECONDS,
     the step is shown with the plan in hand, and a warning names that plan if
     it is the one used.
  5. If the setup cannot hold every group game (the first plan is proven
     impossible), "place what fits": group games become optional and may use
     every day, the last one too; a division's playoffs are held back unless
     all its group games are placed; every team with a game placed keeps a
     group game at the main venue. What is left is listed as not placed, with
     a warning.
  6. When a game is left out (in either mode), a last check keeps every placed
     game where it is and places anything that still fits, and proves that
     the rest does not (_fill). So each reason given for a game left out is
     true.
  7. The same steps after the solve as today: scheduler._assemble_sched, then
     scheduler._finish (training games, the blank-day rotation, the notes on
     rules that match nothing). In place-what-fits mode they run only for the
     divisions whose group games are all placed (_post_solve_context).

Hard rules: those of today's engine, read from the same context. Differences,
on purpose and matching what the referee checks:
  * No fixed wall of reserved slots between group games and playoffs. Group
    games may use any slot before the last day (in place-what-fits mode, the
    last day too); playoffs any slot on the division's playoff days; "every
    group game of a division starts before its first playoff game" is a rule
    of its own.
  * Games per team per day follow each team's real possible path (its group
    games, a semi-final, one game after it) instead of "one fewer group game
    on any playoff day".
  * A division whose Mandatory venue rule leaves out the main venue is not
    asked for a group game at the main venue (today's engine finds no schedule
    then; the referee does not ask for it either). The owner decided that this
    combination will stop Generate before it starts (V2 "Ready to generate?",
    #53).
  * Rest between a group game and a playoff game a team could play follows
    the rest switches (ruleRest, ruleVenueRest), as between two group games.
    Today's engine always keeps 180 / 270 minutes there. Rest from a
    semi-final to the game it feeds is kept whatever the switches say (as in
    today's engine), so the two kinds of playoff rest do not follow the same
    switches yet. Story #147 settles both with #141's rest rules.

Preferences: every preference of today's two steps, with the same weights:
playoff games placed (Finals and 3rd place first), days without a game
(older divisions protected first), the main or High Priority venue (older
divisions first), team and zone venues to avoid, early slots, rest fairness
(also between a group game and a playoff game), long games in a row on one
court (U16/U18), shuttle-zone balance, Finals at the target time and 3rd
place one slot earlier (older divisions first), no other playoff game in the
Final's slot, semi-finals early on the last day, 3rd place before the Final,
the Championship at the main venue first, High Priority finals venues, and
show courts. Two are widened because the combined model has no wall: the
Final and 3rd place target times count on every day, not only the last
(today's wall made other days impossible for them), so a Final is never
moved to an earlier day to save its target-time cost.

The settings of story V2.2a (#141) are not all here yet: story V2.3b (#147)
adds them. No lunch break and the exact main venue name need nothing here
(they change the time slots and the main venue's courts, which this engine
reads from the same context). For "no main venue", the group game at the main
venue set to High Priority or Off, and venue-change rest off (which keeps one
free slot between games at two venues), Generate stops with a plain message
(settings_not_here_yet) instead of making a schedule that ignores them.
"""
import copy
import gc
import threading
import time
import re
from collections import defaultdict
from types import SimpleNamespace

from ortools.sat.python import cp_model

import scheduler as S
from rule_numbers import REST_SAME_VENUE, REST_VENUE_CHANGE, PREFERRED_REST, SLOT_MINUTES

ENGINE_NAME = 'combined'

# ── The stages, and how long each may take ───────────────────────────────────
# Each stage starts from the schedule of the one before (CP-SAT hints) and
# keeps every hard rule; only the aim grows. The first two are only starting
# points, so they may stop by themselves: when they cannot do better (every
# game placed; no day without a game), when they have found nothing better
# for STAGE_QUIET_SECONDS, or after STAGE_SHARE of the time left. The last
# stage then runs until the organiser says "use it" or the time ends.
# Measured on the sample setup with 2 cores (30 December 2026): with the full
# model straight after the first plan, 32 team-days had no game after 5
# minutes; with the middle stage, none after 39 seconds.
STAGES = [('place', 'a quick first plan (every game placed)'),
          ('days', 'a plan with no day without a game'),
          ('all', 'improving every preference')]
STAGE_SHARE = 0.25
STAGE_QUIET_SECONDS = 30
# The full model starts from the whole plan in hand, but its own first plan
# still takes a few seconds: 2 to 8 seconds after its start with 2 workers on
# this PC (sample setup 7, June 2026 8, awkward-a 2), 30 December 2026. With
# the plan's games alone as the start it took up to 30 seconds on this PC and
# up to 57 seconds in a 2-core Linux container. If it has none after this long,
# the organiser's step is shown with the plan in hand.
OFFER_AFTER_SECONDS = 120
# A later stage is handed the plan in hand in full, helpers included
# (start_from_the_plan_in_hand): the plan's games are fixed and the solver
# works out the rest. On the test setups that takes about a second; this is
# the most it may take, out of the stage's own time.
HINT_FILL_SECONDS = 10
# The last check when games are left out (_fill): every placed game is fixed,
# so it is small; it needs well under a second on the test setups.
FILL_SECONDS = 30

# What a plan from the first two stages leaves out, for the warning when such a
# plan is the one returned.
EARLIER_PLANS = {
    'place': 'first plan, which only places the games: days without a game, venues, Final times, '
             'rest and shuttle zones were not improved',
    'days': 'second plan, with as few days without a game as it could make: venues, Final times, '
            'rest and shuttle zones were not improved',
}

# ── Weights. The same values as today's engine (scheduler.py), so the two
# engines want the same things. tests/python/test_combined_engine.py checks
# that each one still matches scheduler.py's. ───────────────────────────────────
UNPLACED_WEIGHT = S.UNPLACED_WEIGHT           # one playoff game placed (x100 Final/3rd, x10 SF)
SHOW_COURT_WEIGHT = S.SHOW_COURT_WEIGHT       # a ticked Final off the show courts, x age weight
BLANK_DAY_WEIGHT = S.NBD_PH1_WEIGHT           # a team-day without a game (also NBD_PH2_WEIGHT)
BLANK_DAY_AGE_PREF = S.NBD_AGE_PREF           # ... per age step (also NBD_PH2_AGE_PREF)
TEAM_AVOID_WEIGHT = 1                         # High Priority team/zone venue to avoid, x division priority
BTB_WEIGHT = 4                                # two U16/U18 group games in a row on one court
OLDER_DIVS = {'U16 BOYS', 'U16 GIRLS', 'U18 BOYS', 'U18 GIRLS'}
SHUTTLE_WEIGHT = 8                            # (white - black teams)^2 at a venue and time
SEAT_OVERFLOW_WEIGHT = 10                     # passengers over one bus, per zone, at an away venue
FINAL_SLOT_TAKEN_WEIGHT = 5000                # another playoff game in the Final's slot on the last day
SECONDARY_PENALTY = 100                       # High Priority finals venue: at the second venue
ELSEWHERE_PENALTY = 500                       # High Priority finals venue: anywhere else
THIRD_AFTER_FINAL_WEIGHT = 100                # PENALTY_3RD_AFTER_FINAL
SF_EARLY_FROM = 540                           # semi-finals early on the last day: counted from 09:00,
                                              # as today's _solve_phase2 (max(0, m - 540)), whatever
                                              # time the last day starts
# Place what fits only (the setup cannot hold every group game): one group game
# counts far more than any playoff game.
GROUP_GAME_WEIGHT = UNPLACED_WEIGHT * 1000

POSITIONS = ['1st', '2nd', '3rd', '4th', '5th', '6th', '7th', '8th']
PROGRESS_ROWS_KEPT = 200


# ── Small helpers ─────────────────────────────────────────────────────────────

def group_game_days(ctx, partial=False):
    """Days group games may use: every day before the last (one-day events:
    that day, before the playoffs). In place-what-fits mode every day: the
    last day too, before the division's playoffs like any other day (the
    referee has no rule against it either, so a game left out while the last
    day had room would be a game the engine missed)."""
    if ctx['n_days'] <= 1 or partial:
        return list(range(ctx['n_days']))
    return list(range(ctx['finals_day']))


def candidate_groups(pg):
    """Group letters whose teams could play this playoff game: the two named
    sides ("1st Group A" v "2nd Group B"), else every group of the game."""
    letters = [m.group(1) for m in (re.search(r'Group ([A-Z])$', pg.get(k) or '') for k in ('t1', 't2')) if m]
    if len(letters) == 2:
        return list(dict.fromkeys(letters))
    return list(pg.get('groups') or [])


def _names_a_side(pg):
    return bool(pg.get('t1') or pg.get('t2'))


def placement_weight(pg):
    """How much placing one playoff game counts, times UNPLACED_WEIGHT: a
    Final or 3rd place 100, a semi-final 10, any other playoff game 1."""
    kind = pg.get('type')
    return 100 if kind in ('Final', '3rd') else 10 if kind == 'SF' else 1


def bracket_blanes_bonus(bracket):
    """Championship pays most to be away from the main venue (a tie-breaker;
    the same as today's _solve_phase2)."""
    b = (bracket or '').lower()
    if 'champ' in b:
        return 3
    if 'silver' in b or '5th' in b or '7th' in b:
        return 2
    if 'bronze' in b or '9th' in b or '11th' in b:
        return 1
    return 0


def is_boys_division(divname):
    n = (divname or '').upper()
    return not ('GIRL' in n or 'WOMEN' in n or 'MIX' in n)


# ── The model ─────────────────────────────────────────────────────────────────

AIMS = ('place', 'days', 'all')


def build_model(ctx, partial=False, quick=False, aims=None):
    """The combined model.

    partial: place what fits (group games optional, playoffs held back for a
    division whose group games are not all placed).
    aims: what the model tries for, always with every hard rule:
      'place'  place every game (the quick first plan; quick=True says the same)
      'days'   that, and no team without a game on a day
      'all'    every preference of today's engine (the default)
    """
    aims = aims or ('place' if quick else 'all')
    assert aims in AIMS, aims
    quick = aims == 'place'
    courts = ctx['courts']
    day_slots = ctx['day_slots']
    n_days = ctx['n_days']
    finals_day = ctx['finals_day']
    max_gpd = ctx['max_gpd']
    venue_of = [c['venue'] for c in courts]
    venues = list(dict.fromkeys(venue_of))
    main_courts = set(ctx['blanes_courts'])
    rule_rest, rule_vrest = bool(ctx['rule_rest']), bool(ctx['rule_venue_rest'])
    rr = ctx['rr_matchups']
    po = ctx['po_games']
    groups = ctx['groups']
    arrival = ctx['team_arrival_min']
    all_courts = set(range(ctx['num_courts']))
    rr_days = group_game_days(ctx, partial)
    rr_day_set = set(rr_days)
    m = cp_model.CpModel()
    obj = []

    def open_cell(d, s, c):
        return not S._is_blacked_out(ctx, c, d, day_slots[d][s])

    # ── group games: one variable per legal (day, slot, court) ────────────────
    x, rr_cells, rr_placed = {}, defaultdict(list), []
    for g, (div, _grp, a, b) in enumerate(rr):
        allowed = set(ctx['div_allowed_courts'].get(div, all_courts))
        for t in (a, b):
            allowed -= ctx['team_blocked_courts'].get((div, t), set())
        for d in rr_days:
            cut = max(arrival.get((div, a, d), 0), arrival.get((div, b, d), 0))
            for s, mins in enumerate(day_slots[d]):
                if mins < cut:
                    continue
                for c in sorted(allowed):
                    if open_cell(d, s, c):
                        x[g, d, s, c] = m.new_bool_var('')
                        rr_cells[g].append((d, s, c))
        lits = [x[g, d, s, c] for (d, s, c) in rr_cells[g]]
        if partial:
            placed = m.new_bool_var('')
            if lits:
                m.add(sum(lits) == placed)
            else:
                m.add(placed == 0)
            rr_placed.append(placed)
            obj.append(-GROUP_GAME_WEIGHT * placed)
        else:
            m.add_exactly_one(lits)          # no legal cell: impossible, so place what fits runs

    # ── playoff games: optional, on the division's playoff days ───────────────
    team_group = ctx['team_div']
    group_blocked = defaultdict(set)
    for (div, t), blocked in ctx['team_blocked_courts'].items():
        group_blocked[div, team_group.get((div, t))] |= blocked
    group_cutoff = defaultdict(int)
    for (div, t, d), mins in arrival.items():
        k = (div, team_group.get((div, t)), d)
        group_cutoff[k] = max(group_cutoff[k], mins)
    finals_venue = {'Final': (ctx['main_venue_final'], ctx['main_venue_final_mode']),
                    '3rd': (ctx['main_venue_3rd'], ctx['main_venue_3rd_mode']),
                    'SF': (ctx['main_venue_sf'], ctx['main_venue_sf_mode'])}
    y, po_cells, po_placed, cands = {}, defaultdict(list), [], []
    for p, pg in enumerate(po):
        div = pg['divName']
        letters = candidate_groups(pg)
        cands.append([t for L in letters for t in groups.get((div, L), [])])
        allowed = set(ctx['div_allowed_courts'].get(div, all_courts))
        for L in letters:
            allowed -= group_blocked.get((div, L), set())
        on, mode = finals_venue.get(pg.get('type'), (False, ''))
        if on and mode == 'mandatory':
            allowed &= main_courts
        for d in sorted(ctx['po_days_per_div'].get(div, set())):
            cut = max([group_cutoff.get((div, L, d), 0) for L in letters] or [0])
            for s, mins in enumerate(day_slots[d]):
                if mins < cut:
                    continue
                for c in sorted(allowed):
                    if open_cell(d, s, c):
                        y[p, d, s, c] = m.new_bool_var('')
                        po_cells[p].append((d, s, c))
        placed = m.new_bool_var('')
        po_placed.append(placed)
        if po_cells[p]:
            m.add(sum(y[p, d, s, c] for (d, s, c) in po_cells[p]) == placed)
        else:
            m.add(placed == 0)

    # Place what fits: a division's playoffs only when all its group games are placed.
    div_rr = defaultdict(list)
    for g, (div, _grp, _a, _b) in enumerate(rr):
        div_rr[div].append(g)
    div_po = defaultdict(list)
    for p, pg in enumerate(po):
        div_po[pg['divName']].append(p)
    if partial:
        for dn, ps in div_po.items():
            complete = m.new_bool_var('')
            for g in div_rr.get(dn, []):
                m.add(complete <= rr_placed[g])
            for p in ps:
                m.add(po_placed[p] <= complete)

    # ── one game per court and slot ───────────────────────────────────────────
    cell = defaultdict(list)
    for (_g, d, s, c), v in x.items():
        cell[d, s, c].append(v)
    for (_p, d, s, c), v in y.items():
        cell[d, s, c].append(v)
    for lits in cell.values():
        if len(lits) > 1:
            m.add_at_most_one(lits)

    # ── a team's group games: one per slot, rest, games per day, main venue ───
    team_games = defaultdict(list)
    for g, (div, _grp, a, b) in enumerate(rr):
        team_games[div, a].append(g)
        team_games[div, b].append(g)
    at = defaultdict(list)          # (team, day, slot) -> group-game literals
    at_venue = defaultdict(list)    # (team, day, slot, venue) -> literals at that venue
    for (g, d, s, c), v in x.items():
        div, _grp, a, b = rr[g]
        for t in (a, b):
            at[(div, t), d, s].append(v)
            at_venue[(div, t), d, s, venue_of[c]].append(v)

    def conflicts(d, s2):
        """Slots s1 that clash with s2 on day d: at 'all' venues, only at a
        'diff'erent venue (venue-change rest), or only at the 'same' venue."""
        out = []
        for s1 in range(len(day_slots[d])):
            if s1 == s2:
                continue
            gap = abs(day_slots[d][s1] - day_slots[d][s2])
            same_clash = rule_rest and gap < REST_SAME_VENUE
            diff_clash = rule_vrest and gap < REST_VENUE_CHANGE
            if same_clash and diff_clash:
                out.append((s1, 'all'))
            elif diff_clash:
                out.append((s1, 'diff'))
            elif same_clash:
                out.append((s1, 'same'))
        return out
    clash = {(d, s): conflicts(d, s) for d in range(n_days) for s in range(len(day_slots[d]))}

    def rr_day(t, d):
        return [lit for s in range(len(day_slots[d])) for lit in at[t, d, s]]

    div_allowed = ctx['div_allowed_courts']
    for t in list(team_games):
        div = t[0]
        for d in rr_days:
            ns = len(day_slots[d])
            for s in range(ns):
                if len(at[t, d, s]) > 1:
                    m.add_at_most_one(at[t, d, s])
            for s2 in range(ns):
                for s1, kind in clash[d, s2]:
                    if s1 > s2:
                        continue
                    if kind == 'all':
                        lits = at[t, d, s1] + at[t, d, s2]
                        if len(lits) > 1:
                            m.add_at_most_one(lits)
                        continue
                    for v in venues:
                        if kind == 'diff':
                            lits = at_venue[t, d, s1, v] + [lit for v2 in venues if v2 != v
                                                            for lit in at_venue[t, d, s2, v2]]
                        else:
                            lits = at_venue[t, d, s1, v] + at_venue[t, d, s2, v]
                        if len(lits) > 1:
                            m.add_at_most_one(lits)
            day_lits = rr_day(t, d)
            if len(day_lits) > max_gpd:
                m.add(sum(day_lits) <= max_gpd)
        # Every team plays a group game at the main venue (unless its
        # division's Mandatory venue rule leaves the main venue out).
        if not main_courts or (div in div_allowed and not (div_allowed[div] & main_courts)):
            continue
        at_main = [x[g, d, s, c] for g in team_games[t] for (d, s, c) in rr_cells[g] if c in main_courts]
        if partial:
            # Place what fits: every team with a game placed keeps one at the main venue.
            for g in team_games[t]:
                if at_main:
                    m.add(sum(at_main) >= rr_placed[g])
                else:
                    m.add(rr_placed[g] == 0)
        elif at_main:
            m.add(sum(at_main) >= 1)
        else:
            m.add_bool_or([])                # cannot be kept: impossible, so place what fits runs

    # ── playoff games against the group games of every team that could play them
    onday = {}                      # (playoff, day) -> placed on that day
    for p in range(len(po)):
        by_day = defaultdict(list)
        for (d, s, c) in po_cells[p]:
            by_day[d].append(y[p, d, s, c])
        for d, lits in by_day.items():
            flag = m.new_bool_var('')
            m.add(sum(lits) == flag)
            onday[p, d] = flag
    po_at = defaultdict(list)
    po_at_venue = defaultdict(list)
    for (p, d, s, c), v in y.items():
        po_at[p, d, s].append(v)
        po_at_venue[p, d, s, venue_of[c]].append(v)
    for p, pg in enumerate(po):
        div = pg['divName']
        p_days = sorted({d for (d, _s, _c) in po_cells[p]} & rr_day_set)
        for t in cands[p]:
            key = (div, t)
            for d in p_days:
                for s2 in range(len(day_slots[d])):
                    if not po_at[p, d, s2]:
                        continue
                    if at[key, d, s2]:
                        m.add_at_most_one(po_at[p, d, s2] + at[key, d, s2])
                    for s1, kind in clash[d, s2]:
                        if kind == 'all':
                            if at[key, d, s1]:
                                m.add_at_most_one(po_at[p, d, s2] + at[key, d, s1])
                            continue
                        for v in venues:
                            rr_lits = at_venue[key, d, s1, v]
                            if kind == 'diff':
                                po_lits = [lit for v2 in venues if v2 != v for lit in po_at_venue[p, d, s2, v2]]
                            else:
                                po_lits = po_at_venue[p, d, s2, v]
                            if rr_lits and po_lits:
                                m.add_at_most_one(rr_lits + po_lits)

    # ── order: semi-final before what it feeds; group games before playoffs ──
    def start(d, s):
        return d * 1440 + day_slots[d][s]
    horizon = n_days * 1440
    po_time = {}
    for p in range(len(po)):
        v = m.new_int_var(0, horizon, '')
        po_time[p] = v
        if po_cells[p]:
            m.add(v == sum(start(d, s) * y[p, d, s, c] for (d, s, c) in po_cells[p])).only_enforce_if(po_placed[p])
    brackets = defaultdict(lambda: {'SF': [], 'next': []})
    for p, pg in enumerate(po):
        brackets[pg['divName'], pg.get('bracket')]['SF' if pg.get('type') == 'SF' else 'next'].append(p)
    po_venue = {(p, v): sum(y[p, d, s, c] for (d, s, c) in po_cells[p] if venue_of[c] == v)
                for p in range(len(po)) for v in venues}
    for (div, _br), parts in brackets.items():
        # A game the semi-finals feed (a Final, a 3rd place) is placed only
        # with both of them: its teams are their winners or losers. The
        # referee reports such a game alone ("expected 2 semi-finals to feed
        # it"); today's engine has no such rule.
        for b in parts['next']:
            if not _names_a_side(po[b]):
                for a in parts['SF']:
                    m.add(po_placed[b] <= po_placed[a])
        for a in parts['SF']:
            for b in parts['next']:
                both = [po_placed[a], po_placed[b]]
                m.add(po_time[b] - po_time[a] >= REST_SAME_VENUE).only_enforce_if(both)
                for v in venues:        # 270, not 180, when the two games are at different venues
                    m.add(po_time[b] - po_time[a] >= REST_SAME_VENUE
                          + (REST_VENUE_CHANGE - REST_SAME_VENUE) * (po_venue[a, v] - po_venue[b, v])
                          ).only_enforce_if(both)
        # The semi-finals of one bracket are on the same day (story 3.8, #51).
        for i, a in enumerate(parts['SF']):
            for b in parts['SF'][i + 1:]:
                for d in sorted({dd for (pp, dd) in onday if pp in (a, b)}):
                    on_a = onday.get((a, d), 0)
                    on_b = onday.get((b, d), 0)
                    m.add(on_a <= on_b + 1 - po_placed[b])
                    m.add(on_b <= on_a + 1 - po_placed[a])
        # Games per day along every path a team can take: its group games, the
        # game its place leads to (a semi-final or a placement game), and one
        # game after a semi-final.
        if parts['SF']:
            for a in parts['SF']:
                for d in sorted({dd for (pp, dd) in onday if pp == a}):
                    nxt = [onday[b, d] for b in parts['next'] if (b, d) in onday]
                    for t in cands[a]:
                        day_lits = rr_day((div, t), d) if d in rr_day_set else []
                        for nd in nxt:
                            if len(day_lits) + 2 > max_gpd:
                                m.add(sum(day_lits) + onday[a, d] + nd <= max_gpd)
                        if not nxt and len(day_lits) + 1 > max_gpd:
                            m.add(sum(day_lits) + onday[a, d] <= max_gpd)
        else:
            for b in parts['next']:
                for d in sorted({dd for (pp, dd) in onday if pp == b}):
                    for t in cands[b]:
                        day_lits = rr_day((div, t), d) if d in rr_day_set else []
                        if len(day_lits) + 1 > max_gpd:
                            m.add(sum(day_lits) + onday[b, d] <= max_gpd)
    for dv in ctx['divisions']:
        dn = dv['name']
        if not div_po[dn]:
            continue
        boundary = m.new_int_var(0, horizon + 1, '')
        for g in div_rr.get(dn, []):
            if rr_cells[g]:
                m.add(sum(start(d, s) * x[g, d, s, c] for (d, s, c) in rr_cells[g]) + 1 <= boundary)
        for p in div_po[dn]:
            m.add(boundary <= po_time[p]).only_enforce_if(po_placed[p])

    # ── objective: placing games comes first ──────────────────────────────────
    for p, pg in enumerate(po):
        obj.append(-UNPLACED_WEIGHT * placement_weight(pg) * po_placed[p])

    built = SimpleNamespace(model=m, x=x, y=y, rr_cells=rr_cells, po_cells=po_cells,
                            rr_placed=rr_placed, po_placed=po_placed, slacks=[], quick=quick,
                            partial=partial, aims=aims)
    h = SimpleNamespace(at=at, team_games=team_games, cands=cands, onday=onday, po_time=po_time,
                        brackets=brackets, rr_days=rr_days, rr_day_set=rr_day_set, venue_of=venue_of,
                        main_courts=main_courts, po_at=po_at)
    if aims in ('days', 'all'):
        _add_blank_days(ctx, built, obj, h)
    if aims == 'all':
        _add_preferences(ctx, built, obj, h)
    m.minimize(sum(obj))
    return built


def _add_blank_days(ctx, built, obj, h):
    """Days without a game, by the strict rule: a group place is covered on a
    day if its first playoff game is that day, or ALL the follow-up games of
    that bracket are (win or lose, it plays again that day). Older divisions
    are protected first."""
    m = built.model
    po, groups = ctx['po_games'], ctx['groups']
    day_slots, n_days = ctx['day_slots'], ctx['n_days']
    at, onday = h.at, h.onday
    if ctx.get('rule_no_blank_day'):
        by_position = defaultdict(list)
        for p, pg in enumerate(po):
            for k in ('t1', 't2'):
                if pg.get(k) and ' Group ' in pg[k]:
                    by_position[pg['divName'], pg[k]].append(p)
        all_next = {}
        for (dn, br), parts in h.brackets.items():
            fed = [b for b in parts['next'] if not _names_a_side(po[b])]
            if not fed:
                continue
            for d in range(n_days):
                if all((b, d) in onday for b in fed):
                    v = m.new_bool_var('')
                    for b in fed:
                        m.add(v <= onday[b, d])
                    all_next[dn, br, d] = v
        for (dn, L), teams in groups.items():
            for d in range(n_days):
                cover = []
                group_covered = m.new_bool_var('')
                every_position = True
                for pos in POSITIONS[:len(teams)]:
                    terms = []
                    for p in by_position.get((dn, f'{pos} Group {L}'), []):
                        if (p, d) in onday:
                            terms.append(onday[p, d])
                        k = (dn, po[p].get('bracket'), d)
                        if k in all_next:
                            terms.append(all_next[k])
                    if not terms:
                        every_position = False
                        break
                    m.add(group_covered <= sum(terms))
                if every_position:
                    cover.append(group_covered)
                for t in teams:
                    day_lits = [lit for s in range(len(day_slots[d])) for lit in at[(dn, t), d, s]]
                    slack = m.new_bool_var('')
                    built.slacks.append(slack)
                    m.add(sum(day_lits) + sum(cover) + slack >= 1)
                    obj.append((BLANK_DAY_WEIGHT + BLANK_DAY_AGE_PREF * S._age_weight(dn)) * slack)


def _add_preferences(ctx, built, obj, h):
    """Every other preference of today's two steps (see the module notes)."""
    m, x, y = built.model, built.x, built.y
    rr, po = ctx['rr_matchups'], ctx['po_games']
    day_slots, n_days = ctx['day_slots'], ctx['n_days']
    finals_day = ctx['finals_day']
    at, cands, onday = h.at, h.cands, h.onday
    main_courts = h.main_courts
    div_priority = ctx['div_priority']
    div_pref = ctx['div_preferred_courts']

    # Group games: the main (or High Priority) venue, weighted by division
    # rank; team and zone venues to avoid; early slots.
    team_avoided = ctx['team_avoided_courts']
    for (g, d, s, c), v in x.items():
        div, _grp, a, b = rr[g]
        w = div_priority.get(div, 1)
        pref = div_pref.get(div)
        off = (c not in pref) if pref is not None else (c not in main_courts)
        cost = (w if off else 0) + s
        for t in (a, b):
            if c in team_avoided.get((div, t), ()):
                cost += TEAM_AVOID_WEIGHT * w
        if cost:
            obj.append(cost * v)

    # Rest fairness between a team's group games: gaps shorter than the
    # preferred rest cost (preferred - gap)^2.
    for t in list(h.team_games):
        for d in h.rr_days:
            for s1 in range(len(day_slots[d])):
                for s2 in range(s1 + 1, len(day_slots[d])):
                    gap = day_slots[d][s2] - day_slots[d][s1]
                    if gap >= PREFERRED_REST or not at[t, d, s1] or not at[t, d, s2]:
                        continue
                    pair = m.new_bool_var('')
                    m.add(sum(at[t, d, s1]) + sum(at[t, d, s2]) - 1 <= pair)
                    obj.append((PREFERRED_REST - gap) ** 2 * pair)

    # Rest fairness between a group game and a playoff game a team could play
    # that day, summed over the teams that could play it (today's phase 2).
    team_slot = {}

    def plays_at(key, d, s):
        if (key, d, s) not in team_slot:
            v = m.new_bool_var('')
            m.add(sum(at[key, d, s]) == v)
            team_slot[key, d, s] = v
        return team_slot[key, d, s]
    for p, pg in enumerate(po):
        div = pg['divName']
        for d in sorted({dd for (pp, dd) in onday if pp == p} & h.rr_day_set):
            for po_s in range(len(day_slots[d])):
                if not h.po_at[p, d, po_s]:
                    continue
                here = sum(h.po_at[p, d, po_s])
                for rr_s in range(len(day_slots[d])):
                    gap = abs(day_slots[d][po_s] - day_slots[d][rr_s])
                    if rr_s == po_s or gap >= PREFERRED_REST:
                        continue
                    who = [(div, t) for t in cands[p] if at[(div, t), d, rr_s]]
                    if not who:
                        continue
                    # One yes/no per team ("plays then, and the playoff game
                    # is here"), not one small whole number for all of them:
                    # with that, OR-Tools 9.15 crashed now and then inside its
                    # own presolve (std::out_of_range, absl::btree_map::at, in
                    # SolutionCrush, seen on Windows and Linux, 30 Dec 2026).
                    for k in who:
                        both = m.new_bool_var('')
                        m.add(both >= plays_at(k, d, rr_s) + here - 1)
                        obj.append((PREFERRED_REST - gap) ** 2 * both)

    # Long games in a row: two U16/U18 group games back to back on one court
    # (not across the lunch break).
    older = {g for g, (div, _grp, _a, _b) in enumerate(rr) if div in OLDER_DIVS}
    if older:
        older_at = defaultdict(list)
        for (g, d, s, c), v in x.items():
            if g in older:
                older_at[d, s, c].append(v)
        for d in range(n_days):
            for c in range(ctx['num_courts']):
                for s in range(len(day_slots[d]) - 1):
                    if day_slots[d][s + 1] - day_slots[d][s] > SLOT_MINUTES:
                        continue
                    a_lits, b_lits = older_at.get((d, s, c)), older_at.get((d, s + 1, c))
                    if not a_lits or not b_lits:
                        continue
                    btb = m.new_bool_var('')
                    m.add(sum(a_lits) + sum(b_lits) - 1 <= btb)
                    obj.append(BTB_WEIGHT * btb)

    _add_shuttle_balance(ctx, built, obj)

    # Playoff games: venue, Final and 3rd place times, the Final's slot kept
    # for Finals, semi-finals early on the last day, High Priority finals
    # venues, show courts, early slots.
    final_target = finals_day * 1440 + ctx['final_target']
    third_target = finals_day * 1440 + ctx['third_target']
    exclusivity = {'Final': (ctx['main_venue_final'], ctx['main_venue_final_mode']),
                   '3rd': (ctx['main_venue_3rd'], ctx['main_venue_3rd_mode']),
                   'SF': (ctx['main_venue_sf'], ctx['main_venue_sf_mode'])}
    secondary = set(ctx['secondary_courts'])
    show_courts = set(ctx.get('show_courts') or [])
    show_divs = ctx.get('show_court_divs') or set()
    for (p, d, s, c), v in y.items():
        pg = po[p]
        t, dn = pg.get('type'), pg['divName']
        mins = day_slots[d][s]
        when = d * 1440 + mins
        age = S._age_weight(dn)
        soft = 0
        pref = div_pref.get(dn)
        if pref is not None:
            if c not in pref:
                soft += div_priority.get(dn, 1)
        elif c not in main_courts:
            soft += div_priority.get(dn, 1)
        if c not in main_courts:
            soft += bracket_blanes_bonus(pg.get('bracket', ''))
        if t == 'Final':
            soft += age * (abs(when - final_target) // 5)
        elif t == '3rd':
            soft += age * (abs(when - third_target) // 5)
            if is_boys_division(dn) and when != third_target:
                soft += 1
        elif t == 'SF' and d == finals_day:
            soft += age * max(0, mins - SF_EARLY_FROM) // 15
        if t != 'Final' and d == finals_day and mins == ctx['final_target']:
            soft += FINAL_SLOT_TAKEN_WEIGHT
        on, mode = exclusivity.get(t, (False, 'mandatory'))
        if on and mode == 'high-priority' and c not in main_courts:
            soft += SECONDARY_PENALTY if c in secondary else ELSEWHERE_PENALTY
        if show_courts and pg.get('lbl') == 'FINAL' and dn in show_divs and c not in show_courts:
            soft += SHOW_COURT_WEIGHT * age
        soft += s
        if soft:
            obj.append(soft * v)

    # 3rd place before the Final.
    pairs = {}
    for p, pg in enumerate(po):
        if pg.get('type') in ('Final', '3rd'):
            pairs.setdefault((pg['divName'], pg.get('bracket', '')), {})[pg['type']] = p
    for pair in pairs.values():
        pf, pt = pair.get('Final'), pair.get('3rd')
        if pf is None or pt is None:
            continue
        bad = m.new_bool_var('')
        m.add(h.po_time[pt] + 1 <= h.po_time[pf]).only_enforce_if(bad.Not())
        obj.append(THIRD_AFTER_FINAL_WEIGHT * bad)


def _add_shuttle_balance(ctx, built, obj):
    """Shuttle zones (today's phase 1): with people counts, passengers over one
    bus per zone at each away venue and time; without, (white - black)^2 at each
    venue and time. Venues where only one zone can play are left out."""
    team_zone = ctx['team_zone']
    if not team_zone:
        return
    m, x = built.model, built.x
    rr, courts, day_slots = ctx['rr_matchups'], ctx['courts'], ctx['day_slots']
    team_pax = ctx.get('team_pax', {})
    bus_seats = ctx.get('bus_seats', 55)
    use_pax = bool(team_pax)
    main_lc = ctx['main_venue'].lower()
    w_of, b_of, wpax, bpax = {}, {}, {}, {}
    for g, (div, _grp, a, b) in enumerate(rr):
        za, zb = team_zone.get((div, a)), team_zone.get((div, b))
        w_of[g] = (za == 'white') + (zb == 'white')
        b_of[g] = (za == 'black') + (zb == 'black')
        wpax[g] = (team_pax.get((div, a), 0) if za == 'white' else 0) + (team_pax.get((div, b), 0) if zb == 'white' else 0)
        bpax[g] = (team_pax.get((div, a), 0) if za == 'black' else 0) + (team_pax.get((div, b), 0) if zb == 'black' else 0)
    here = defaultdict(list)             # (venue, day, slot, game) -> literals
    for (g, d, s, c), v in x.items():
        here[courts[c]['venue'], d, s, g].append(v)
    by_cell = defaultdict(list)
    for (venue, d, s, g) in here:
        by_cell[venue, d, s].append(g)
    max_pax = max(team_pax.values(), default=0)
    n_at = defaultdict(int)
    for c in courts:
        n_at[c['venue']] += 1
    for (venue, d, s), gs in by_cell.items():
        if venue in ctx['shuttle_exempt_venues']:
            continue
        if use_pax:
            if venue.lower().find(main_lc) != -1:
                continue             # the main venue has several buses
            cap = max(1, 2 * n_at[venue] * max_pax)
            for weights in (wpax, bpax):
                terms = [weights[g] * sum(here[venue, d, s, g]) for g in gs if weights[g]]
                if not terms:
                    continue
                over = m.new_int_var(0, cap, '')
                m.add(over >= sum(terms) - bus_seats)
                obj.append(SEAT_OVERFLOW_WEIGHT * over)
        else:
            white = [w_of[g] * sum(here[venue, d, s, g]) for g in gs if w_of[g]]
            black = [b_of[g] * sum(here[venue, d, s, g]) for g in gs if b_of[g]]
            if not white and not black:
                continue
            top = 2 * n_at[venue]
            diff = m.new_int_var(-top, top, '')
            m.add(diff == sum(white) - sum(black))
            gap = m.new_int_var(0, top, '')
            m.add_abs_equality(gap, diff)
            sq = m.new_int_var(0, top * top, '')
            m.add_multiplication_equality(sq, [gap, gap])
            obj.append(SHUTTLE_WEIGHT * sq)


def keep_the_plan_in_hand(ctx, built, values, blanks=None):
    """A later stage keeps, as hard bounds, what the plan in hand (values)
    already has on the aims of the stages before it: at least as many games
    placed (playoff games weighted as in the objective; in place-what-fits
    mode, group games too) and, when both count days without a game, no more
    of them (blanks: the plan in hand's count). The plan in hand keeps both,
    so the stage always has a plan; the hard rules are not changed.

    Without these bounds the solver's first plan of a stage was often one with
    no playoff game placed and many days without a game (seen in every run of
    the comparison, 2 workers, 30 December 2026), far worse than the plan in
    hand: "Use the best so far" could have returned it, and the progress bar
    showed "0 of 74 placed" for a few seconds."""
    m = built.model
    po = ctx['po_games']
    if po:
        had = {p for (p, _d, _s, _c), v in values['y'].items() if v}
        m.add(sum(placement_weight(po[p]) * built.po_placed[p] for p in range(len(po)))
              >= sum(placement_weight(po[p]) for p in had))
    if built.partial and built.rr_placed:
        had_rr = {g for (g, _d, _s, _c), v in values['x'].items() if v}
        m.add(sum(built.rr_placed) >= len(had_rr))
    if built.slacks and blanks is not None:
        m.add(sum(built.slacks) <= blanks)


def start_from_the_plan_in_hand(ctx, built, hints, seconds):
    """Hint the stage's model with the plan in hand (hints: its games), every
    helper variable included, so that CP-SAT takes the plan as its first one
    at once. With the games only, the full model's first plan came 6 to 30
    seconds after its start (2 workers, 30 December 2026): CP-SAT had to work
    out the rest first. The plan's games are fixed and a short solve fills in
    the rest. Returns how many seconds that took. If it does not finish in
    the time given, the games alone stay hinted: a hint only says where the
    solver starts, never what it may do."""
    m = built.model
    for k, v in built.x.items():
        m.add_hint(v, hints['x'].get(k, 0))
    for k, v in built.y.items():
        m.add_hint(v, hints['y'].get(k, 0))
    started = time.time()
    solver = cp_model.CpSolver()
    S._configure_solver(solver, ctx, max(0.1, seconds))
    solver.parameters.num_workers = 1
    solver.parameters.fix_variables_to_their_hinted_value = True
    solver.parameters.keep_all_feasible_solutions_in_presolve = True
    status = solver.solve(m)
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        values = list(solver.response_proto.solution)
        m.clear_hints()
        for i, value in enumerate(values):
            m.add_hint(m.get_int_var_from_proto_index(i), value)
    return time.time() - started


# ── Solving ───────────────────────────────────────────────────────────────────

class _Watch(cp_model.CpSolverSolutionCallback):
    """Sees every better schedule: keeps a short log, can stop the first plan
    once every game is placed, and in the full model's stage (report=True)
    tells the organiser's SolveControl (#47).

    The organiser's step is shown (SolveControl.begin_step) with its first
    plan, not before: "Use the best so far" and the question after 15 quiet
    minutes then always have a plan of this stage to use, and the page never
    says "no schedule yet" while the engine has one. offer() shows the step
    with the plan in hand instead, when this stage has none of its own for a
    long time (OFFER_AFTER_SECONDS)."""

    def __init__(self, built, n_rr, solver, control=None, report=False, stop_when_all_placed=False, t0=None):
        super().__init__()
        self.t0 = t0 if t0 is not None else time.time()
        self.built, self.n_rr, self.solver = built, n_rr, solver
        self.control = control if report else None
        self.stop_when_all_placed = stop_when_all_placed
        self.rows = []
        self.last = None
        self.all_placed_at = None
        self.n_solutions = 0
        self.begun = False            # the organiser's step is shown
        self.offered = False          # ... first with the plan in hand (offer)
        self._lock = threading.Lock()

    def _tell(self, placed, offered=False):
        """Tells the organiser's SolveControl about a plan; the first time it
        also shows the step. Returns True when the organiser asked to stop."""
        with self._lock:
            if not self.begun:
                self.begun, self.offered = True, offered
                self.control.begin_step('playoffs', self.solver, iteration=1, total=len(self.built.po_placed))
            elif offered:
                return False                      # the step already has a plan of this stage
            return self.control.better(placed)

    def offer(self, placed):
        """This stage has no plan of its own yet: show the organiser's step
        with the plan in hand (placed: its playoff games placed)."""
        return self.control is not None and self._tell(placed, offered=True)

    def on_solution_callback(self):
        now = time.time()
        b = self.built
        rr = sum(self.value(v) for v in b.rr_placed) if b.rr_placed else self.n_rr
        po = sum(self.value(v) for v in b.po_placed)
        self.n_solutions += 1
        self.last = now
        row = {'t': round(now - self.t0, 2), 'rr': rr, 'po': po, 'objective': self.objective_value}
        if b.slacks:
            row['blank'] = sum(self.value(v) for v in b.slacks)
        self.rows.append(row)
        if len(self.rows) > PROGRESS_ROWS_KEPT:
            del self.rows[1:2]                 # keep the first and the latest
        all_placed = rr == self.n_rr and po == len(b.po_placed)
        if all_placed and self.all_placed_at is None:
            self.all_placed_at = round(now - self.t0, 2)
        stop = False
        if self.control is not None and self._tell(po):
            stop = True
        if self.stop_when_all_placed and all_placed:
            stop = True
        if stop:
            self.stop_search()


def _watchdog(solver, watch, done, control, quiet_seconds=None, offer=None):
    """Runs beside one stage's solve, twice a second: stops it when the
    organiser cancelled (the first stages are not shown to SolveControl, so
    its cancel cannot reach their solver) or, for the first stages, after
    quiet_seconds without a better plan; in the full model's stage, shows the
    organiser's step with the plan in hand (offer: its playoff games placed)
    when the stage has no plan of its own after OFFER_AFTER_SECONDS."""
    started = time.time()
    while not done.wait(0.5):
        if control is not None and control.cancelled:
            solver.stop_search()
            return
        now = time.time()
        if quiet_seconds and watch.last is not None and now - watch.last >= quiet_seconds:
            solver.stop_search()
            return
        if offer is not None and watch.n_solutions == 0 and now - started >= OFFER_AFTER_SECONDS:
            if watch.offer(offer):
                solver.stop_search()            # the organiser had already asked to stop
            offer = None


def _solve(ctx, built, time_limit, control, t0, stage='all', report=False, stop_when_all_placed=False,
           quiet_seconds=None, hints=None, budget_share=1.0, offer=None):
    """One stage's CP-SAT solve. report: shown to the organiser's
    SolveControl (only the full model's stage, see _Watch); offer: the playoff
    games placed by the plan in hand, for _watchdog."""
    solver = cp_model.CpSolver()
    S._configure_solver(solver, ctx, max(1.0, time_limit))
    # OR-Tools 9.15 crashed now and then on this model, inside its own presolve
    # (std::out_of_range, absl::btree_map::at, in SolutionCrush, called from
    # ProcessVariableOnlyUsedInEncoding during an LNS step): the server
    # process ends with no answer. Seen on Windows and on Linux (python:3.11,
    # 2 cores) on 30 December 2026, in about 4 of 10 runs of the sample setup
    # with 2 workers. Keeping every feasible solution in presolve turns that
    # reduction off; with it, no crash in the runs since (see
    # docs/trials/combined-engine-2026-12-30.md).
    solver.parameters.keep_all_feasible_solutions_in_presolve = True
    settings = ctx.get('solver_settings') or {}
    if settings.get('deterministic_time') is not None:
        solver.parameters.max_deterministic_time = max(0.1, settings['deterministic_time'] * budget_share)
    if hints:
        used = start_from_the_plan_in_hand(ctx, built, hints, min(HINT_FILL_SECONDS, time_limit / 4))
        solver.parameters.max_time_in_seconds = max(1.0, time_limit - used)
    report = report and control is not None
    watch = _Watch(built, len(ctx['rr_matchups']), solver, control, report=report,
                   stop_when_all_placed=stop_when_all_placed, t0=t0)
    done = threading.Event()
    guard = None
    if control is not None or quiet_seconds:
        guard = threading.Thread(target=_watchdog, daemon=True,
                                 args=(solver, watch, done, control, quiet_seconds, offer if report else None))
        guard.start()
    # The earlier stages' models are freed here, in this thread, and not by
    # a garbage collection that could otherwise run inside a solution
    # callback, in one of the solver's own threads, during this solve.
    gc.collect()
    started = time.time()
    try:
        status = solver.solve(built.model, watch)
    finally:
        done.set()
        if guard is not None:
            guard.join()                       # nothing of this stage is left running
        if watch.begun:
            control.end_step()
    info = {
        'stage': stage,
        'mode': 'place-what-fits' if built.partial else 'strict',
        'cp_status': solver.status_name(status),
        'started_s': round(started - t0, 2),
        'solve_s': round(time.time() - started, 2),
        'n_vars': len(built.model.proto.variables),
        'n_constraints': len(built.model.proto.constraints),
        'solutions': watch.n_solutions,
        'all_placed_at_s': watch.all_placed_at,
        'progress': watch.rows,
        'hinted': bool(hints),
    }
    if report:
        info['shown_to_organiser'] = watch.begun
        info['shown_with_plan_in_hand'] = watch.offered
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        info['objective'] = solver.objective_value
        info['bound'] = solver.best_objective_bound
        if built.slacks:
            info['blank_slacks'] = sum(solver.value(v) for v in built.slacks)
    return solver, status, info


def _values(built, solver):
    return {'x': {k: solver.value(v) for k, v in built.x.items()},
            'y': {k: solver.value(v) for k, v in built.y.items()}}


# Why a game is left out. Each one must be true: "no free slot" only with the
# proof of _fill, otherwise said as it is.
REASON_GROUP_NO_ROOM = ('Group game: no free slot keeps every rule, with the other games where they are '
                        '(the setup does not fit)')
REASON_GROUP_NO_TIME = 'Group game: not placed in the time the solver had (the setup does not fit)'
REASON_HELD_BACK = 'Held back: not every group game of this division fits, so its playoffs are not planned'
REASON_PLAYOFF_NO_ROOM = 'No free slot on the playoff days keeps every rule, with the other games where they are'
REASON_PLAYOFF_NO_TIME = 'Not placed in the time the solver had'
# A day without a game for a team of a division whose group games do not all
# fit (place what fits): the steps after the solve leave such divisions alone.
BLANK_GROUP_GAMES_MISSING = 'groupGamesMissing'


def extract(ctx, built, values):
    """The placed games, as scheduler._assemble_sched takes them, and the rest
    as unscheduled games (the page's shape), each with its reason."""
    courts, day_slots, divisions = ctx['courts'], ctx['day_slots'], ctx['divisions']
    proven = getattr(built, 'no_room_proven', False)
    rr_res, po_res, unscheduled = [], [], []
    complete = defaultdict(lambda: True)
    for g, (div, grp, a, b) in enumerate(ctx['rr_matchups']):
        hit = [(d, s, c) for (d, s, c) in built.rr_cells[g] if values['x'].get((g, d, s, c))]
        if not hit:
            complete[div] = False
            unscheduled.append({'divName': div, 'div': div, 'lbl': '', 'group': f'{div} Group {grp}',
                                't1': a, 't2': b,
                                'reason': REASON_GROUP_NO_ROOM if proven else REASON_GROUP_NO_TIME})
            continue
        d, s, c = hit[0]
        mins = day_slots[d][s]
        rr_res.append({'day': d, 'slotIdx': s, 'courtIdx': c, 'time': S._min_to_time(mins), 'minutes': mins,
                       'court': courts[c]['name'], 'loc': courts[c]['venue'], 'divName': div,
                       'group': f'{div} Group {grp}', 'color': S._div_color(div, divisions), 't1': a, 't2': b})
    for p, pg in enumerate(ctx['po_games']):
        hit = [(d, s, c) for (d, s, c) in built.po_cells[p] if values['y'].get((p, d, s, c))]
        if not hit:
            u = S._blocked_to_unsched(pg)
            if built.partial and not complete[pg['divName']]:
                u['reason'] = REASON_HELD_BACK
            else:
                u['reason'] = REASON_PLAYOFF_NO_ROOM if proven else REASON_PLAYOFF_NO_TIME
            unscheduled.append(u)
            continue
        d, s, c = hit[0]
        mins = day_slots[d][s]
        po_res.append({'day': d, 'slotIdx': s, 'courtIdx': c, 'time': S._min_to_time(mins), 'minutes': mins,
                       'court': courts[c]['name'], 'loc': courts[c]['venue'], 'divName': pg['divName'],
                       'color': S._div_color(pg['divName'], divisions), 'lbl': pg['lbl'],
                       'bracket': pg.get('bracket', ''), 't1': pg.get('t1', ''), 't2': pg.get('t2', '')})
    return rr_res, po_res, unscheduled


def left_out(ctx, built, values):
    """How many games the plan leaves out."""
    rr = sum(1 for g in range(len(ctx['rr_matchups']))
             if not any(values['x'].get((g, d, s, c)) for (d, s, c) in built.rr_cells[g]))
    po = sum(1 for p in range(len(ctx['po_games']))
             if not any(values['y'].get((p, d, s, c)) for (d, s, c) in built.po_cells[p]))
    return rr + po


def _fill(ctx, plan, control, t0):
    """Games are left out: keep every placed game where it is, place any game
    that still fits, and prove that the others do not (CP-SAT OPTIMAL), so the
    reason given for each game left out is true (built.no_room_proven). Same
    rules and mode as the plan (build_model); the only aim is placing games.
    Returns (the plan, as good or better, and how the check went)."""
    built0, values = plan
    built = build_model(ctx, partial=built0.partial, aims='place')
    m = built.model
    for k, v in built.x.items():
        if values['x'].get(k):
            m.add(v == 1)
    for k, v in built.y.items():
        if values['y'].get(k):
            m.add(v == 1)
    solver, status, st = _solve(ctx, built, FILL_SECONDS, control, t0, stage='fill', hints=values,
                                budget_share=STAGE_SHARE)
    st['left_out_before'] = left_out(ctx, built0, values)
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE) and not (control is not None and control.cancelled):
        built.no_room_proven = status == cp_model.OPTIMAL
        new = _values(built, solver)
        st['left_out_after'] = left_out(ctx, built, new)
        return (built, new), st
    return plan, st                          # no answer in time: the plan as it was, nothing proven


def _post_solve_context(ctx, rr_res, placed_po):
    """The context for scheduler._finish in place-what-fits mode, and the
    divisions it leaves out. rr_res: the group games placed; placed_po: the
    playoff games placed (entries of ctx['po_games']).

    * The steps after the solve (training games, the blank-day rotation) run
      only for the divisions whose group games are all placed. For a division
      with group games missing they would count games that are not in the
      schedule, and keep days without a game with the reason
      'maxGamesPerTeam' for teams that play one or two games. Its teams keep
      those days (_held_back_blanks lists them), and the training games its
      bracket needs are not planned, like the bracket itself.
    * "At most" is counted with the playoff games that are placed
      (place_games): scheduler._tournament_games counts the whole bracket, so
      a team whose playoff games did not fit would be taken as already playing
      the most games allowed.
    * The rotation (scheduler._rotate_structural_blanks) moves a game of a
      group of three to another day. That frees a slot, which a game left out
      could then use: its reason ("no free slot keeps every rule") would no
      longer be true. The rotation only moves a game into a slot of
      rr_slot_mask, so here that is empty, and it moves nothing."""
    placed = defaultdict(int)
    for g in rr_res:
        placed[g['divName']] += 1
    total = defaultdict(int)
    for (div, _grp, _a, _b) in ctx['rr_matchups']:
        total[div] += 1
    missing = {dn for dn in total if placed[dn] < total[dn]}
    post = dict(ctx)
    post['divisions'] = [d for d in ctx['divisions'] if d['name'] not in missing]
    post['required_training_games'] = [r for r in ctx.get('required_training_games') or []
                                       if r.get('divName') not in missing]
    post['place_games'] = {(d['name'], letter, place): n for d in ctx['divisions']
                           for (letter, place), n in S._games_per_place(d, placed_po).items()}
    post['rr_slot_mask'] = {d: set() for d in range(ctx['n_days'])}
    return post, [d for d in ctx['divisions'] if d['name'] in missing]


def _held_back_blanks(result, divisions, ctx):
    """Days without a game for the teams of the divisions _post_solve_context
    left out, listed like the other days without a game (when the setup asks
    for none), with the reason BLANK_GROUP_GAMES_MISSING."""
    if not divisions or not ctx.get('rule_no_blank_day') or 'sched' not in result:
        return
    blanks = S._detect_blank_days(result, divisions, ctx['n_days'])
    for b in blanks:
        b['reason'] = BLANK_GROUP_GAMES_MISSING
    sched = result['sched']
    sched['noBlankDayWarnings'] = list(sched.get('noBlankDayWarnings') or []) + blanks


def plan_note(stage, stopped, status_name):
    """The warning when the schedule returned is an earlier stage's plan,
    not the full model's (None when it is the full model's)."""
    if stage not in EARLIER_PLANS:
        return None
    if stopped:
        why = 'you chose "Use the best so far" before the full model had a plan of its own'
    elif status_name == 'UNKNOWN':
        why = 'the full model found no plan of its own in the time it had'
    else:
        why = 'the full model ended without a plan of its own (the solver said %s)' % status_name
    return ("This schedule is the new engine's %s, because %s. Its games keep every rule."
            % (EARLIER_PLANS[stage], why))


def settings_not_here_yet(ctx):
    """The Setup choices of story V2.2a (#141) this engine does not follow
    yet, in plain words; story #147 adds them. A choice left as it was before
    #141 (the default) is not listed."""
    out = []
    if not ctx.get('has_main_venue', True):
        out.append('no main venue')
    elif ctx.get('main_group_game', 'mandatory') != 'mandatory':
        out.append('the group game at the main venue set to %s'
                   % {'high-priority': 'High Priority', 'off': 'Off'}.get(ctx['main_group_game'],
                                                                         ctx['main_group_game']))
    if ctx.get('rule_rest') and not ctx.get('rule_venue_rest'):
        out.append('venue-change rest off (one free slot is still kept between games at two venues)')
    return out


def _group_slots(ctx):
    return sum(len(ctx['day_slots'][d]) * ctx['num_courts'] for d in group_game_days(ctx))


def _no_schedule(ctx, config, status, control, info):
    S._progress_done('Infeasible' if status == 'INFEASIBLE' else 'No schedule')
    return {'error': 'New engine: %s, no schedule.' % status, 'status': status,
            'groupGames': ctx['num_rr'], 'groupSlots': _group_slots(ctx),
            'stoppedByUser': bool(control is not None and control.last_step_stopped),
            'unmatchedRules': S._unmatched_rules(config, ctx),
            'engine': ENGINE_NAME, 'solveInfo': info}


def _fits_note(unscheduled, ctx):
    """The warning of place what fits: what does not fit, in a few words."""
    missing_rr = sum(1 for u in unscheduled if not u.get('lbl'))
    held = sorted({u['divName'] for u in unscheduled if u.get('lbl') and u['reason'] == REASON_HELD_BACK})
    other_po = sum(1 for u in unscheduled if u.get('lbl') and u['reason'] != REASON_HELD_BACK)
    if not unscheduled:
        return ('Every game is placed, but only with some group games on the last day, before the playoffs '
                '(the last day is otherwise kept for the playoffs).')
    if missing_rr:
        msg = ('These settings do not fit: %d of %d group games could not be placed, so the schedule holds '
               'only what fits.' % (missing_rr, ctx['num_rr']))
    else:
        msg = ('These settings do not fit: the group games fit only with some of them on the last day, so '
               'the schedule holds only what fits.')
    if held:
        msg += ' The playoffs of %s are held back, because not all their group games fit.' % ', '.join(held)
    if other_po:
        msg += ' %d %splayoff game%s could not be placed.' % (other_po, 'other ' if held else '',
                                                             '' if other_po == 1 else 's')
    return msg


def solve_schedule(config, time_limit=120, control=None, keep_model_only=False):
    """Solve with the combined model. Same arguments and answer as
    scheduler.solve_schedule.

    time_limit: the most seconds the whole solve may take (first plan and full
    model together; building the model is not counted, as in today's engine).
    control: a solve_control.SolveControl, optional (#47): the organiser can
    use the best schedule so far, or cancel.
    keep_model_only: also return the model's own schedule, before the steps
    after the solve (solveInfo.model_only), for the comparison tool.
    """
    t0 = time.time()
    S._progress_reset()
    ctx = S._build_context(config)
    info = {'engine': ENGINE_NAME, 'time_limit': time_limit, 'stages': []}
    not_here = settings_not_here_yet(ctx)
    if not_here:
        S._progress_done('No schedule')
        return {'error': ("The new engine does not have these Setup choices yet: %s. Story #147 adds them; "
                          "until then, Generate with today's engine." % '; '.join(not_here)),
                'status': 'NOT_IN_NEW_ENGINE', 'notInNewEngine': not_here,
                'groupGames': ctx['num_rr'], 'groupSlots': _group_slots(ctx), 'stoppedByUser': False,
                'unmatchedRules': S._unmatched_rules(config, ctx), 'engine': ENGINE_NAME, 'solveInfo': info}

    def remaining():
        return max(1.0, time_limit - sum(st['solve_s'] for st in info['stages']))

    def finish_info():
        info['wall_s'] = round(time.time() - t0, 2)
        full = [st['all_placed_at_s'] for st in info['stages'] if st.get('all_placed_at_s') is not None]
        info['all_placed_at_s'] = min(full) if full else None
        found = [st for st in info['stages'] if st.get('progress')]
        info['best_at_s'] = found[-1]['progress'][-1]['t'] if found else None
        last = info['stages'][-1] if info['stages'] else {}
        info['mode'] = last.get('mode')
        info['cp_status'] = last.get('cp_status')
        return info

    def attempt(partial):
        """The stages, each started from the one before. Returns (the best
        plan (built, values) or None, the stage that made it, the CP-SAT
        status of the last stage run). A stage that ends with no plan of its
        own (no time, stopped before it had one, or even impossible) keeps the
        plan in hand: a plan is never thrown away. With no plan in hand yet,
        the next stage still runs (it has more time), unless the stage proved
        that no plan keeps every rule: the stages all have the same rules."""
        best, best_stage, best_blanks, status = None, None, None, None
        stages = [(aims, label) for aims, label in STAGES
                  if aims != 'days' or ctx.get('rule_no_blank_day')]
        for i, (aims, label) in enumerate(stages):
            last = i == len(stages) - 1
            S._progress('New engine: %s%s...' % (label, ' (placing what fits)' if partial else ''))
            built = build_model(ctx, partial=partial, aims=aims)
            if best is not None:
                keep_the_plan_in_hand(ctx, built, best[1], best_blanks)
            share = 1.0 if last else STAGE_SHARE
            offer = sum(best[1]['y'].values()) if last and best else None
            solver, status, st = _solve(
                ctx, built, remaining() * share, control, t0, stage=aims, report=last,
                stop_when_all_placed=(aims == 'place'), quiet_seconds=None if last else STAGE_QUIET_SECONDS,
                hints=best[1] if best else None, budget_share=share, offer=offer)
            info['stages'].append(st)
            if control is not None and control.cancelled:
                return None, None, status
            if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                best, best_stage, best_blanks = (built, _values(built, solver)), aims, st.get('blank_slacks')
            elif best is None and status == cp_model.INFEASIBLE:
                return None, None, status        # impossible: no later stage can do better
            if control is not None and control.last_step_stopped:
                break                            # the organiser chose this schedule
        return best, best_stage, status

    partial = False
    best, best_stage, status = attempt(False)
    stopped = control is not None and (control.cancelled or control.last_step_stopped)
    if best is None and status == cp_model.INFEASIBLE and not stopped:
        # The setup cannot hold every group game: place what fits.
        partial = True
        best, best_stage, status = attempt(True)
    if control is not None and control.cancelled:
        S._progress_done('Cancelled')
        return S._cancelled_result()
    if best is None:
        return _no_schedule(ctx, config, info['stages'][-1]['cp_status'], control, finish_info())
    note = plan_note(best_stage, control is not None and control.last_step_stopped,
                     info['stages'][-1]['cp_status'])
    if left_out(ctx, *best):
        S._progress('New engine: checking what else fits...')
        best, info['fill'] = _fill(ctx, best, control, t0)
        if control is not None and control.cancelled:
            S._progress_done('Cancelled')
            return S._cancelled_result()
    built, values = best
    rr_res, po_res, unscheduled = extract(ctx, built, values)
    if partial and not rr_res:
        return _no_schedule(ctx, config, 'INFEASIBLE', control, finish_info())
    S._progress('Done: %d group + %d playoff games placed, %d not placed, %.1fs'
                % (len(rr_res), len(po_res), len(unscheduled), time.time() - t0))
    S._progress_done()
    assembled = S._assemble_sched(rr_res, po_res, unscheduled, ctx, config)
    model_only = copy.deepcopy({k: assembled[k] for k in ('sched', 'unscheduledGames', 'status')}) \
        if keep_model_only else None
    if partial:
        placed_po = [pg for p, pg in enumerate(ctx['po_games'])
                     if any(values['y'].get((p, d, sl, c)) for (d, sl, c) in built.po_cells[p])]
        post, missing = _post_solve_context(ctx, rr_res, placed_po)
        result = S._finish(assembled, post, config)
        _held_back_blanks(result, missing, ctx)
        try:
            result['unmatchedRules'] = S._unmatched_rules(config, ctx)   # the whole setup's notes
        except Exception:
            pass                                 # _finish has put its own note there
        result.setdefault('warnings', []).append(_fits_note(unscheduled, ctx))
    else:
        result = S._finish(assembled, ctx, config)
    if note:
        result.setdefault('warnings', []).append(note)
    result['engine'] = ENGINE_NAME
    info = finish_info()
    if model_only is not None:
        info['model_only'] = model_only
    result['solveInfo'] = info
    return result
