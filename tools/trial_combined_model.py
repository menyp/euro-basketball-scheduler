"""Trial engine for issue #44: group games and playoffs planned in ONE CP-SAT model.

A measurement tool, not part of the app. The app keeps using
scheduler.solve_schedule (two phases with a fixed wall between them). Nothing
here changes scheduler.py; it only calls its helpers.

Starting point: the combined-model prototype from the December 2026 engine
review (scratch/_code-audit-2026-12/engine.md, Appendix C). It reads the setup
with scheduler._build_context, exactly as today's engine does, and it ends with
the same scheduler._assemble_sched and scheduler._finish (which runs
scheduler._apply_no_blank_day_check), so training games are still added after
the solve and the result has the shape solve_schedule returns (`sched`,
`unscheduledGames`, `status`, ...). The extra key `trial` holds the
measurements. refinish() runs the steps after the solve again on a saved
result, without solving again.

How it differs from today's engine
  * No fixed reserve rows. Group games may use any slot before the last day,
    playoffs any slot on the division's playoff days. "Every group game of a
    division starts before its first playoff game" is an explicit rule.
  * Rest rules are grouped at-most-one constraints; semi-final -> final order
    uses time variables.
  * Days without a game are minimised inside the model, by the strict rule: a
    team counts as playing on a day only if it plays there whatever place it
    finishes in its group (its first playoff game, or both follow-up games of
    that bracket, are on that day).
  * Place what fits: if the setup cannot hold every group game (the strict
    model is proven infeasible), it is solved again with group games optional,
    and whatever is left is reported as unplaced. Today's engine returns an
    error and no schedule in that case.

Hard rules: the same as today's engine. Games per team per day (a playoff
path counts), rest 180 min at one venue and 270 min across venues, at least
one group game per team at the main venue, division and team venue rules, late
arrivals, blackouts, mandatory main venue for finals, premium courts for the
U18 finals, semi-final before the games it feeds (with rest), no group games on
the last day.

Soft rules kept: placement reward (finals > semi-finals > other playoffs),
days without a game, main or preferred venue, early slots, rest fairness
between group games.
Soft rules NOT ported yet: finals target time, 3rd place before the final,
keeping the finals slot for finals, bracket tie-breakers, semi-final position
bias, back-to-back older divisions, shuttle balance, High Priority finals
venue tiers, High Priority team "avoid" venues, rest fairness between group
and playoff games, court symmetry breaking (speed only).

Usage (from the repo root):
    python tools/trial_combined_model.py tests/fixtures/awkward-a.config.json --workers 8 --time 60
"""
import argparse
import copy
import json
import pathlib
import re
import sys
import time
from collections import defaultdict
from types import SimpleNamespace

from ortools.sat.python import cp_model

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import scheduler as S  # noqa: E402  (needs ROOT on the path first)

# Minutes, start to start, from the shared list (#46). Rest fairness: gaps
# below REST_TARGET cost (REST_TARGET - gap)^2.
from rule_numbers import REST_SAME_VENUE, REST_VENUE_CHANGE, PREFERRED_REST as REST_TARGET  # noqa: E402
PREMIUM_DIVS = {'U18 BOYS', 'U18 GIRLS'}
POSITIONS = ['1st', '2nd', '3rd', '4th', '5th', '6th', '7th', '8th']
BLANK_DAY_WEIGHT = 100_000     # same scale as today's engine
BLANK_DAY_AGE_PREF = 5_000
GROUP_GAME_WEIGHT = S.UNPLACED_WEIGHT * 1000   # place-what-fits mode only
MAIN_VENUE_MISS_WEIGHT = S.UNPLACED_WEIGHT     # place-what-fits mode only


def _candidate_groups(pg):
    """Group letters whose teams could play this playoff game."""
    letters = [m.group(1) for m in (re.search(r'Group ([A-Z])$', pg.get(k) or '') for k in ('t1', 't2')) if m]
    if len(letters) == 2:
        return list(dict.fromkeys(letters))
    return list(pg.get('groups') or [])


class _Progress(cp_model.CpSolverSolutionCallback):
    """Records every improving solution: when, how many games placed, blank-day slacks."""

    def __init__(self, rr_placed, po_placed, slacks, n_rr):
        super().__init__()
        self.t0 = time.time()
        self.rows = []
        self.rr_placed, self.po_placed, self.slacks, self.n_rr = rr_placed, po_placed, slacks, n_rr

    def on_solution_callback(self):
        rr = sum(self.value(v) for v in self.rr_placed) if self.rr_placed else self.n_rr
        self.rows.append({
            't': round(time.time() - self.t0, 2),
            'rr': rr,
            'po': sum(self.value(v) for v in self.po_placed),
            'blank_slacks': sum(self.value(v) for v in self.slacks),
            'objective': self.objective_value,
        })


def _build(ctx, partial):
    """The combined model. partial=True makes group games optional (place what fits)."""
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
        for d in range(finals_day):                       # no group games on the last day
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
            m.add(sum(lits) == placed)
            rr_placed.append(placed)
            obj.append(-GROUP_GAME_WEIGHT * placed)
        else:
            m.add_exactly_one(lits)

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
    premium = set(ctx['blanes_courts'][-2:]) if len(main_courts) >= 2 else None
    y, po_cells, po_placed, cands = {}, defaultdict(list), [], []
    for p, pg in enumerate(po):
        div = pg['divName']
        letters = _candidate_groups(pg)
        cands.append([t for L in letters for t in groups.get((div, L), [])])
        allowed = set(ctx['div_allowed_courts'].get(div, all_courts))
        for L in letters:
            allowed -= group_blocked.get((div, L), set())
        on, mode = finals_venue.get(pg.get('type'), (False, ''))
        if on and mode == 'mandatory':
            allowed &= main_courts
        if premium and pg.get('type') == 'Final' and div in PREMIUM_DIVS:
            allowed &= premium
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
        m.add(sum(y[p, d, s, c] for (d, s, c) in po_cells[p]) == placed)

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
        """Slots s1 that clash with s2 on day d: 'all' venues, only a 'diff'erent venue, or the 'same' venue."""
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

    for t in list(team_games):
        for d in range(n_days):
            ns = len(day_slots[d])
            for s in range(ns):
                if len(at[t, d, s]) > 1:
                    m.add_at_most_one(at[t, d, s])
            for s2 in range(ns):
                for s1, kind in conflicts(d, s2):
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
            day_lits = [lit for s in range(ns) for lit in at[t, d, s]]
            if day_lits:
                m.add(sum(day_lits) <= max_gpd)
        if main_courts:
            at_main = [x[g, d, s, c] for g in team_games[t] for (d, s, c) in rr_cells[g] if c in main_courts]
            if partial:
                miss = m.new_bool_var('')
                m.add(sum(at_main) + miss >= 1)
                obj.append(MAIN_VENUE_MISS_WEIGHT * miss)
            else:
                m.add(sum(at_main) >= 1)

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
        for t in cands[p]:
            key = (div, t)
            for d in sorted({d for (d, _s, _c) in po_cells[p]}):
                if d >= finals_day:
                    continue            # no group games on the last day
                for s2 in range(len(day_slots[d])):
                    if not po_at[p, d, s2]:
                        continue
                    if at[key, d, s2]:
                        m.add_at_most_one(po_at[p, d, s2] + at[key, d, s2])
                    for s1, kind in conflicts(d, s2):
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
        m.add(v == sum(start(d, s) * y[p, d, s, c] for (d, s, c) in po_cells[p])).only_enforce_if(po_placed[p])
    brackets = defaultdict(lambda: {'SF': [], 'next': []})
    for p, pg in enumerate(po):
        brackets[pg['divName'], pg.get('bracket')]['SF' if pg.get('type') == 'SF' else 'next'].append(p)
    po_venue = {(p, v): sum(y[p, d, s, c] for (d, s, c) in po_cells[p] if venue_of[c] == v)
                for p in range(len(po)) for v in venues}
    for (div, _br), parts in brackets.items():
        for a in parts['SF']:
            for b in parts['next']:
                both = [po_placed[a], po_placed[b]]
                m.add(po_time[b] - po_time[a] >= REST_SAME_VENUE).only_enforce_if(both)
                for v in venues:        # +90 when the two games are at different venues
                    m.add(po_time[b] - po_time[a] >= REST_SAME_VENUE
                          + (REST_VENUE_CHANGE - REST_SAME_VENUE) * (po_venue[a, v] - po_venue[b, v])
                          ).only_enforce_if(both)
            # Games per day: group games + this semi-final + one game it feeds.
            for t in cands[a]:
                for d in range(finals_day):
                    rr_day = [lit for s in range(len(day_slots[d])) for lit in at[(div, t), d, s]]
                    if not rr_day or (a, d) not in onday:
                        continue
                    next_day = [onday[b, d] for b in parts['next'] if (b, d) in onday]
                    for nd in next_day:
                        m.add(sum(rr_day) + onday[a, d] + nd <= max_gpd)
                    if not next_day:
                        m.add(sum(rr_day) + onday[a, d] <= max_gpd)
        if not parts['SF']:
            for b in parts['next']:
                for t in cands[b]:
                    for d in range(finals_day):
                        rr_day = [lit for s in range(len(day_slots[d])) for lit in at[(div, t), d, s]]
                        if rr_day and (b, d) in onday:
                            m.add(sum(rr_day) + onday[b, d] <= max_gpd)
    div_po = defaultdict(list)
    for p, pg in enumerate(po):
        div_po[pg['divName']].append(p)
    for dv in ctx['divisions']:
        dn = dv['name']
        if not div_po[dn]:
            continue
        boundary = m.new_int_var(0, horizon + 1, '')
        for g, (div, _grp, _a, _b) in enumerate(rr):
            if div == dn:
                m.add(sum(start(d, s) * x[g, d, s, c] for (d, s, c) in rr_cells[g]) + 1 <= boundary)
        for p in div_po[dn]:
            m.add(boundary <= po_time[p]).only_enforce_if(po_placed[p])

    # ── objective ─────────────────────────────────────────────────────────────
    for p, pg in enumerate(po):
        kind = pg.get('type')
        w = S.UNPLACED_WEIGHT * (100 if kind in ('Final', '3rd') else 10 if kind == 'SF' else 1)
        obj.append(-w * po_placed[p])

    # Days without a game, strict rule: a group position is covered on day d if
    # its first playoff game is on d, or ALL follow-up games of that bracket are.
    slacks = []
    if ctx.get('rule_no_blank_day'):
        by_position = defaultdict(list)
        for p, pg in enumerate(po):
            for k in ('t1', 't2'):
                if pg.get(k) and ' Group ' in pg[k]:
                    by_position[pg['divName'], pg[k]].append(p)
        all_next = {}
        for (dn, br), parts in brackets.items():
            tbd = [b for b in parts['next'] if not po[b].get('t1') and not po[b].get('t2')]
            if not tbd:
                continue
            for d in range(n_days):
                if all((b, d) in onday for b in tbd):
                    v = m.new_bool_var('')
                    for b in tbd:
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
                    rr_day = [lit for s in range(len(day_slots[d])) for lit in at[(dn, t), d, s]]
                    slack = m.new_bool_var('')
                    slacks.append(slack)
                    m.add(sum(rr_day) + sum(cover) + slack >= 1)
                    obj.append((BLANK_DAY_WEIGHT + BLANK_DAY_AGE_PREF * S._age_weight(dn)) * slack)

    # Main (or High Priority) venue, weighted by division rank; early slots.
    def venue_and_slot_cost(div, s, c):
        w = ctx['div_priority'].get(div, 1)
        pref = ctx['div_preferred_courts'].get(div)
        off = (c not in pref) if pref is not None else (c not in main_courts)
        return (w if off else 0) + s
    for (g, d, s, c), v in x.items():
        cost = venue_and_slot_cost(rr[g][0], s, c)
        if cost:
            obj.append(cost * v)
    for (p, d, s, c), v in y.items():
        cost = venue_and_slot_cost(po[p]['divName'], s, c)
        if cost:
            obj.append(cost * v)

    # Rest fairness between a team's group games (as in today's phase 1).
    for t in list(team_games):
        for d in range(n_days):
            for s1 in range(len(day_slots[d])):
                for s2 in range(s1 + 1, len(day_slots[d])):
                    gap = day_slots[d][s2] - day_slots[d][s1]
                    if gap >= REST_TARGET or not at[t, d, s1] or not at[t, d, s2]:
                        continue
                    pair = m.new_bool_var('')
                    m.add(sum(at[t, d, s1]) + sum(at[t, d, s2]) - 1 <= pair)
                    obj.append((REST_TARGET - gap) ** 2 * pair)

    m.minimize(sum(obj))
    return SimpleNamespace(model=m, x=x, y=y, rr_cells=rr_cells, po_cells=po_cells,
                           rr_placed=rr_placed, po_placed=po_placed, slacks=slacks)


def hint_from_sched(ctx, sched):
    """Turn a saved schedule (e.g. today's engine's result) into model hints."""
    court_idx = {c['name']: i for i, c in enumerate(ctx['courts'])}
    hints = {'rr': [], 'po': []}
    for di, day in enumerate(sched.get('gameDays') or []):
        d = day.get('dayIndex', di)
        for dv in day.get('divs') or []:
            for gv in (dv.get('groups') or {}).values():
                for g in gv.get('games') or []:
                    mins = S._time_to_min(g.get('time'))
                    if mins not in ctx['day_slots'][d] or g.get('court') not in court_idx:
                        continue
                    h = {'divName': dv['name'], 't1': g.get('t1'), 't2': g.get('t2'), 'day': d,
                         'slotIdx': ctx['day_slots'][d].index(mins), 'courtIdx': court_idx[g['court']]}
                    if g.get('lbl'):
                        h.update(lbl=g['lbl'], bracket=g.get('bracket', ''))
                        hints['po'].append(h)
                    else:
                        hints['rr'].append(h)
    return hints


def _add_hints(ctx, built, hints):
    rr_idx = {}
    for g, (div, _grp, a, b) in enumerate(ctx['rr_matchups']):
        rr_idx[div, a, b] = rr_idx[div, b, a] = g
    po_idx = {(pg['divName'], pg['lbl'], pg.get('bracket', '')): p for p, pg in enumerate(ctx['po_games'])}
    n = 0
    for h in hints.get('rr', []):
        k = (rr_idx.get((h['divName'], h['t1'], h['t2'])), h['day'], h['slotIdx'], h['courtIdx'])
        if k in built.x:
            built.model.add_hint(built.x[k], 1)
            n += 1
    for h in hints.get('po', []):
        k = (po_idx.get((h['divName'], h['lbl'], h.get('bracket', ''))), h['day'], h['slotIdx'], h['courtIdx'])
        if k in built.y:
            built.model.add_hint(built.y[k], 1)
            n += 1
    return n


def _solve_once(ctx, partial, time_limit, workers, seed, hints, t0):
    t_build = time.time()
    built = _build(ctx, partial)
    n_hints = _add_hints(ctx, built, hints) if hints else 0
    build_s = time.time() - t_build
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = max(1.0, time_limit)
    solver.parameters.num_workers = workers
    if seed is not None:
        solver.parameters.random_seed = seed
    progress = _Progress(built.rr_placed, built.po_placed, built.slacks, len(ctx['rr_matchups']))
    solve_start_s = time.time() - t0
    status = solver.solve(built.model, progress)
    info = {
        'mode': 'place-what-fits' if partial else 'strict',
        'cp_status': solver.status_name(status),
        'build_s': round(build_s, 2),
        'solve_s': round(solver.wall_time, 2),
        'solve_start_s': round(solve_start_s, 2),     # seconds from the start of solve_combined
        'n_vars': len(built.model.proto.variables),
        'n_constraints': len(built.model.proto.constraints),
        'n_hints': n_hints,
        'progress': progress.rows,
    }
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        info['objective'] = solver.objective_value
        info['bound'] = solver.best_objective_bound
        info['blank_slacks'] = sum(solver.value(v) for v in built.slacks)
    return built, solver, status, info


def _extract(ctx, built, solver):
    courts, day_slots, divisions = ctx['courts'], ctx['day_slots'], ctx['divisions']
    rr_res, po_res, unscheduled = [], [], []
    for g, (div, grp, a, b) in enumerate(ctx['rr_matchups']):
        hit = [(d, s, c) for (d, s, c) in built.rr_cells[g] if solver.value(built.x[g, d, s, c])]
        if not hit:
            unscheduled.append({'divName': div, 'div': div, 'lbl': '', 'group': f'{div} Group {grp}',
                                't1': a, 't2': b, 'reason': 'Group game: no room left (place what fits)'})
            continue
        d, s, c = hit[0]
        mins = day_slots[d][s]
        rr_res.append({'day': d, 'slotIdx': s, 'courtIdx': c, 'time': S._min_to_time(mins), 'minutes': mins,
                       'court': courts[c]['name'], 'loc': courts[c]['venue'], 'divName': div,
                       'group': f'{div} Group {grp}', 'color': S._div_color(div, divisions), 't1': a, 't2': b})
    for p, pg in enumerate(ctx['po_games']):
        hit = [(d, s, c) for (d, s, c) in built.po_cells[p] if solver.value(built.y[p, d, s, c])]
        if not hit:
            unscheduled.append(S._blocked_to_unsched(pg))
            continue
        d, s, c = hit[0]
        mins = day_slots[d][s]
        po_res.append({'day': d, 'slotIdx': s, 'courtIdx': c, 'time': S._min_to_time(mins), 'minutes': mins,
                       'court': courts[c]['name'], 'loc': courts[c]['venue'], 'divName': pg['divName'],
                       'color': S._div_color(pg['divName'], divisions), 'lbl': pg['lbl'],
                       'bracket': pg.get('bracket', ''), 't1': pg.get('t1', ''), 't2': pg.get('t2', '')})
    return rr_res, po_res, unscheduled


def solve_combined(config, time_limit=300, workers=8, seed=7, hints=None, place_what_fits=True):
    """Solve with the combined model. Returns a dict shaped like scheduler.solve_schedule's.

    time_limit: wall-clock seconds for the whole solve (both attempts together
    when place-what-fits runs; model building is not counted, as in today's
    engine). workers / seed: CP-SAT num_workers / random_seed.
    hints: optional output of hint_from_sched() to warm-start the solver.
    """
    t0 = time.time()
    ctx = S._build_context(config)
    attempts = []
    built, solver, status, info = _solve_once(ctx, False, time_limit, workers, seed, hints, t0)
    attempts.append(info)
    if status == cp_model.INFEASIBLE and place_what_fits:
        remaining = time_limit - info['solve_s']
        built, solver, status, info = _solve_once(ctx, True, remaining, workers, seed, None, t0)
        attempts.append(info)
    trial = {'engine': 'combined', 'workers': workers, 'seed': seed, 'time_limit': time_limit,
             'attempts': attempts, 'cp_status': info['cp_status'], 'mode': info['mode']}
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        trial['wall_s'] = round(time.time() - t0, 2)
        return {'error': 'Combined model: %s (%s mode), no schedule.' % (info['cp_status'], info['mode']),
                'status': info['cp_status'], 'trial': trial}
    rr_res, po_res, unscheduled = _extract(ctx, built, solver)
    assembled = S._assemble_sched(rr_res, po_res, unscheduled, ctx, config)
    trial['model_only'] = copy.deepcopy({k: assembled[k] for k in ('sched', 'unscheduledGames', 'status')})
    result = S._finish(assembled, ctx, config)
    trial['wall_s'] = round(time.time() - t0, 2)
    result['trial'] = trial
    return result


def refinish(config, saved):
    """Runs the steps after the solve again on a saved result of solve_combined.

    The model's own schedule (trial['model_only']) is put back into the rest of
    the saved result and finished with this scheduler.py, as solve_combined
    does. The solve is not repeated. Used when scheduler.py's steps after the
    solve change but its solve does not.
    """
    trial = copy.deepcopy(saved['trial'])
    assembled = {k: copy.deepcopy(v) for k, v in saved.items()
                 if k not in ('trial', 'unmatchedRules', 'warnings')}
    for k in ('sched', 'unscheduledGames', 'status'):
        assembled[k] = copy.deepcopy(trial['model_only'][k])
    result = S._finish(assembled, S._build_context(config), config)
    result['trial'] = trial
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('config', help='setup JSON (the config the page sends to /api/generate)')
    ap.add_argument('--workers', type=int, default=8)
    ap.add_argument('--time', type=float, default=300, help='wall-clock limit in seconds')
    ap.add_argument('--seed', type=int, default=7)
    ap.add_argument('--out', help='write the result JSON here')
    args = ap.parse_args(argv)
    with open(args.config, encoding='utf-8') as f:
        cfg = json.load(f)
    cfg.pop('_about', None)
    res = solve_combined(cfg, time_limit=args.time, workers=args.workers, seed=args.seed)
    tr = res.get('trial', {})
    last = tr.get('attempts', [{}])[-1]
    print('status %s, mode %s, cp %s, wall %.1fs, placed %s, unplaced %d' % (
        res.get('status'), tr.get('mode'), tr.get('cp_status'), tr.get('wall_s', 0),
        (res.get('stats') or {}).get('total'), len(res.get('unscheduledGames') or [])))
    for row in last.get('progress', [])[-5:]:
        print('  ', row)
    if args.out:
        pathlib.Path(args.out).write_text(json.dumps(res, indent=1), encoding='utf-8')
    return 0


if __name__ == '__main__':
    sys.exit(main())
