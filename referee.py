"""referee.py — an independent check of a finished schedule against every hard rule.

It reads the setup (the config the page sends to /api/generate) and a finished
schedule (`sched`, from the solver, the page's fallback, Edit Mode or an edited
Excel file) and re-derives every rule on its own. It imports nothing from
scheduler.py on purpose: a mistake in the solver must not be copied into the
check that is supposed to catch it. The rule numbers themselves (rest minutes,
games per team) come from the owner's shared list, rule_numbers.json (#46).

    report = check(config, sched, unscheduled=None)
    report['ok']      -> True when no hard rule is broken
    report['breaks']  -> one dict per break: rule, title, message, day, time,
                         court, venue, div, teams
    report['counts']  -> {rule id: number of breaks}
    report['notes']   -> observations that are not hard rules (soft rules,
                         things the referee could not check)

Playoff games often name a group position ("1st Group A") or nobody at all
(a Final is played by the semi-final winners). The referee follows every path
a team could take: a playoff game is checked for each team that could end up
in it, and two playoff games are only compared for a team that could really
play both (a team cannot be 1st and 2nd of its group, or win and lose the
same semi-final).

Each unplaced game is tried in every free slot (a court that is free at one of
the day's start times). Its break says either that no free slot keeps every
rule, or the first one that does: then the solver missed it. The break carries
`freeSlot` ({day, time, court, venue} or None) and `freeSlotsTried`.
"""
import re
from collections import Counter, defaultdict

# Every game fills one slot; rest is counted start to start; games per team
# are the defaults of Setup's "At least" and "At most" (story 3.8c, #108).
from rule_numbers import (SLOT_MINUTES, REST_SAME_VENUE, REST_VENUE_CHANGE,
                          MIN_GAMES_PER_TEAM, MAX_GAMES_PER_TEAM)

MAX_UNPLACED_TRIED = 40     # unplaced games tried in the free slots; beyond that, listed only

RULES = [
    ('all_group_games', 'Every group game is placed exactly once'),
    ('not_placed', 'Nothing is left unplaced'),
    ('bracket_shape', 'The playoff bracket is consistent'),
    ('known_court', 'Every game is on a court that exists'),
    ('valid_start', "Every game starts on one of the day's slots"),
    ('lunch', 'No game during the lunch break'),
    ('court_double_booked', 'No court has two games at once'),
    ('team_double_booked', 'No team is in two games at once'),
    ('self_play', 'No team plays itself'),
    ('max_per_day', 'At most the allowed games per team per day'),
    ('rest_same_venue', 'Rest between games at the same venue (%d min start to start)' % REST_SAME_VENUE),
    ('rest_venue_change', 'Rest after a venue change (%d min start to start)' % REST_VENUE_CHANGE),
    ('division_venue', 'Division venue rules (Mandatory)'),
    ('team_venue_block', 'Team and zone venue blocks (Mandatory)'),
    ('main_venue_group_game', 'Every team plays a group game at the main venue'),
    ('late_arrival', 'Late-arrival rules'),
    ('blackout', 'Venue blackout windows'),
    ('groups_before_playoffs', 'All group games before the playoffs (per division)'),
    ('playoff_order', 'Final and placement games after the semi-finals that decide them'),
    ('semis_same_day', "A bracket's semi-finals are on the same day"),
    ('games_per_team', 'Every team plays the games per team set in Setup, training games included '
                       '(At least / At most, 4 to 5 unless changed: minGamesPerTeam, maxGamesPerTeam)'),
    ('finals_venue', 'Final, 3rd place and semi-finals at the main venue (Mandatory)'),
]
RULE_TITLES = dict(RULES)

POS_RE = re.compile(r'^(\d+)(st|nd|rd|th) Group ([A-Z])$', re.I)
PLACE_RE = re.compile(r'^(\d+)(st|nd|rd|th)\b')


# ── small helpers ──────────────────────────────────────────────────────────────

def _norm(s):
    return (s or '').strip() if isinstance(s, str) else ''


def to_min(t):
    """'09:30' -> 570. Returns None for anything that is not a time."""
    m = re.fullmatch(r'\s*(\d{1,2}):(\d{2})\s*', t or '') if isinstance(t, str) else None
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def to_time(m):
    return '%02d:%02d' % (m // 60, m % 60) if isinstance(m, int) else '?'


def _int_or(value, default):
    """A whole-number setting; missing or empty means the default."""
    return default if value is None or value == '' else int(value)


def _truthy(v, default):
    """A yes/no setting: missing, null or empty ('' or spaces) means the
    default, like a key that is not there (#141); false, 0, 'false', '0',
    'no' and 'off' mean no; anything else means yes. The solver reads its
    switches the same way (scheduler._setting_on)."""
    if v is None:
        return default
    if isinstance(v, str):
        s = v.strip().lower()
        if not s:
            return default
        return s not in ('0', 'false', 'no', 'off')
    return bool(v)


# ── the setup, read independently ──────────────────────────────────────────────

class Setup:
    """The parts of the config the hard rules depend on."""

    def __init__(self, config):
        sf = config.get('setupFields') or {}
        self.n_days = int(sf.get('nDays') or 3)
        self.max_gpd = int(sf.get('maxGPD') or 2)
        # Owner rule (4 December 2026): every team plays 4 to 5 games in the
        # tournament, training games included.
        self.min_games = _int_or(sf.get('minGamesPerTeam'), MIN_GAMES_PER_TEAM)
        self.max_games = _int_or(sf.get('maxGamesPerTeam'), MAX_GAMES_PER_TEAM)
        # Event settings (#141); a missing key (or a null or empty value) means
        # the rule as it always was.
        #   lunchBreak no: no lunch break (lS / lE unused).
        #   noMainVenue yes: all venues are equal; no main-venue rule of any kind.
        #   mainVenueGroupGame: 'mandatory' (default) / 'high-priority' (a miss
        #     is a note) / 'off'. Anything else counts as 'mandatory'.
        #   ruleVenueRest no: a venue change still needs the same-venue rest.
        self.lunch_break = _truthy(sf.get('lunchBreak'), True)
        self.lunch = ((to_min(sf.get('lS') or '13:30'), to_min(sf.get('lE') or '14:30'))
                      if self.lunch_break else None)
        self.has_main_venue = not _truthy(sf.get('noMainVenue'), False)
        self.main_venue = _norm(sf.get('mainVenue')) or 'Blanes'
        mode = str(sf.get('mainVenueGroupGame') or 'mandatory').strip().lower().replace('_', '-').replace(' ', '-')
        self.main_group_game = (mode if mode in ('mandatory', 'high-priority', 'off') else 'mandatory') \
            if self.has_main_venue else 'off'
        self.rule_rest = _truthy(sf.get('ruleRest'), True)
        self.rule_venue_rest = _truthy(sf.get('ruleVenueRest'), True)
        self.venue_rest_mandatory = _truthy(sf.get('venueRestMandatory'), True)
        self.finals_rules = {
            'final': (_truthy(sf.get('mainVenueFinal'), False), (sf.get('mainVenueFinalMode') or 'mandatory')),
            '3rd': (_truthy(sf.get('mainVenue3rd'), False), (sf.get('mainVenue3rdMode') or 'mandatory')),
            'sf': (_truthy(sf.get('mainVenueSF'), False), (sf.get('mainVenueSFMode') or 'mandatory')),
        }
        if not self.has_main_venue:
            self.finals_rules = {k: (False, m) for k, (_on, m) in self.finals_rules.items()}
        self.day_slots = self._slots(sf)

        self.venues = {}                      # venue lower -> (name, numCourts)
        for s in config.get('sites') or []:
            name = _norm(s.get('name'))
            if name:
                self.venues[name.lower()] = (name, int(s.get('numCourts') or 1))

        # Groups: (div, letter) -> [teams]; team -> (div, letter)
        self.groups = {}
        self.team_group = {}
        self.div_teams = defaultdict(set)
        for d in config.get('divisions') or []:
            dn = _norm(d.get('name'))
            mg = d.get('manualGroups') or []
            if not mg:
                teams = d.get('teams') or []
                mg = [teams[i:i + 4] for i in range(0, len(teams), 4)]
            for gi, grp in enumerate(mg):
                letter = chr(65 + gi)
                members = [_norm(t) for t in grp if _norm(t)]
                self.groups[(dn, letter)] = members
                for t in members:
                    self.team_group[(dn, t)] = letter
                    self.div_teams[dn].add(t)

        self.div_venues = self._division_venues(config.get('venueRules') or [])
        self.team_blocks = self._team_blocks(config)
        self.arrival = self._arrivals(config.get('teamAvailability') or [])
        self.blackouts = defaultdict(list)    # (venue lower, day) -> [(after, before)]
        for b in config.get('venueBlackouts') or []:
            key = (_norm(b.get('venue')).lower(), b.get('day', 0))
            self.blackouts[key].append((to_min(b.get('afterTime') or ''), to_min(b.get('beforeTime') or '')))

    def _slots(self, sf):
        hours = sf.get('dayHours') or []
        lunch_start, lunch_end = self.lunch or (-1, -1)
        out = []
        for d in range(self.n_days):
            if d < len(hours):
                start, end = to_min(hours[d].get('start') or '09:00'), to_min(hours[d].get('end') or '19:00')
            else:
                start, end = 540, (1050 if d == self.n_days - 1 and not hours else 1140)
            slots, t = [], start
            while t is not None and end is not None and t <= end:
                if t < lunch_end and t + SLOT_MINUTES > lunch_start:
                    t = lunch_end
                    continue
                slots.append(t)
                t += SLOT_MINUTES
            out.append(slots)
        return out

    def _division_venues(self, rules):
        """Mandatory division venue rules: div -> set of venue names (lower)."""
        out = {}
        for r in rules:
            dn = _norm(r.get('divName'))
            if 'venues' in r and 'mode' in r:
                venues, mode = r.get('venues') or [], r.get('mode')
            else:  # older saved files
                prio = r.get('prio', 'any')
                if prio == 'blanes-only':
                    venues, mode = [self.main_venue], 'mandatory'
                elif isinstance(prio, str) and ',' in prio:
                    venues, mode = [v.strip() for v in prio.split(',')], 'mandatory'
                else:
                    continue
            venues = {_norm(v).lower() for v in venues if _norm(v)}
            if dn and venues and mode == 'mandatory' and venues & set(self.venues):
                out[dn] = venues
        return out

    def _team_blocks(self, config):
        """Mandatory team and zone venue blocks: (div, team) -> set of venues (lower).

        The main venue is never blocked while every team must play a group game
        there (Mandatory). With that rule High Priority or off, or no main
        venue, a block applies as written (#141).
        """
        main = self.main_venue.lower() if self.main_group_game == 'mandatory' else None
        out = defaultdict(set)
        for r in config.get('teamVenueRules') or []:
            if (r.get('mode') or 'high-priority') != 'mandatory':
                continue
            venues = {_norm(v).lower() for v in r.get('venues') or [] if _norm(v)} - {main}
            for e in r.get('teams') or []:
                if isinstance(e, dict) and _norm(e.get('div')) and _norm(e.get('team')):
                    out[(_norm(e['div']), _norm(e['team']))] |= venues
        zone_of = {}
        for z in config.get('teamZones') or []:
            zn = _norm(z.get('zone')).lower()
            if zn in ('white', 'black') and _norm(z.get('div')) and _norm(z.get('team')):
                zone_of[(_norm(z['div']), _norm(z['team']))] = zn
        for r in config.get('zoneVenueRules') or []:
            if (r.get('mode') or 'high-priority') != 'mandatory':
                continue
            venues = {_norm(v).lower() for v in r.get('venues') or [] if _norm(v)} - {main}
            for key, zn in zone_of.items():
                if zn == _norm(r.get('zone')).lower():
                    out[key] |= venues
        return {k: v for k, v in out.items() if v}

    def _arrivals(self, rules):
        """(div, team, day) -> earliest allowed start (minutes); the latest rule wins."""
        out = {}
        for r in rules:
            nb = to_min(r.get('notBefore') or '')
            day = r.get('day', 0)
            if nb is None or not isinstance(day, int):
                continue
            for e in r.get('teams') or []:
                if isinstance(e, dict) and _norm(e.get('div')) and _norm(e.get('team')):
                    key = (_norm(e['div']), _norm(e['team']), day)
                    out[key] = max(out.get(key, 0), nb)
        return out

    def is_main(self, venue):
        """The main venue is the venue with exactly that name (#141), upper/lower
        case and outer spaces aside; "Blanes Annex" is not "Blanes". None at all
        with noMainVenue."""
        return self.has_main_venue and (venue or '').strip().lower() == self.main_venue.lower()

    def blacked_out(self, venue, day, start):
        for after, before in self.blackouts.get(((venue or '').lower(), day), []):
            if after is not None and start >= after:
                return True
            if before is not None and start < before:
                return True
        return False


# ── the schedule, flattened ────────────────────────────────────────────────────

def _games(sched):
    """Every placed entry as a flat dict. Group games, playoff games (both
    shapes: d.groups[...] with a label, or d.games) and training games."""
    court_venue = {}
    for c in sched.get('courts') or []:
        if isinstance(c, dict) and _norm(c.get('court')):
            court_venue[_norm(c['court'])] = _norm(c.get('loc'))
    out = []
    for di, day in enumerate(sched.get('gameDays') or []):
        day_idx = day.get('dayIndex', di) if isinstance(day.get('dayIndex'), int) else di
        for d in day.get('divs') or []:
            dn = _norm(d.get('name'))
            sources = [(gk, gv.get('games') or []) for gk, gv in (d.get('groups') or {}).items()]
            sources.append(('', d.get('games') or []))
            for gk, games in sources:
                for g in games:
                    lbl = _norm(g.get('lbl'))
                    out.append({
                        'kind': 'playoff' if lbl else 'group',
                        'day': day_idx, 'time': _norm(g.get('time')), 'start': to_min(g.get('time')),
                        'court': _norm(g.get('court')),
                        'venue': court_venue.get(_norm(g.get('court'))) or _norm(g.get('loc')),
                        'div': dn, 'group': _norm(gk), 'lbl': lbl,
                        't1': _norm(g.get('t1')), 't2': _norm(g.get('t2')),
                    })
    for tg in sched.get('trainingGames') or []:
        out.append({
            'kind': 'training', 'day': tg.get('day'), 'time': _norm(tg.get('time')),
            'start': to_min(tg.get('time')), 'court': _norm(tg.get('court')),
            'venue': court_venue.get(_norm(tg.get('court'))) or _norm(tg.get('loc')),
            'div': _norm(tg.get('divName')), 'group': '', 'lbl': 'TRAINING',
            't1': _norm(tg.get('t1')), 't2': _norm(tg.get('t2')),
        })
    for i, g in enumerate(out):
        g['id'] = i
        g['desc'] = '%s%s vs %s [%s]' % ((g['lbl'] + ': ') if g['lbl'] else '',
                                          g['t1'] or '?', g['t2'] or '?', g['div'])
    return out, court_venue


# ── who could play a game ──────────────────────────────────────────────────────
# A side of a game resolves to "tokens":
#   ('team', name)                       a known team
#   ('pos', group letter, rank, chain)   the team that finishes <rank> in the group,
#                                        reaching this game by the win/loss chain
# Two tokens for the same team can both happen only if they are the same group
# position and one chain extends the other.

def _place_of(lbl):
    """The first place a playoff game decides: FINAL -> 1, '3rd Place' -> 3, '7th/8th' -> 7."""
    if lbl.upper() == 'FINAL':
        return 1
    m = PLACE_RE.match(lbl)
    return int(m.group(1)) if m else None


def _resolve_sides(games, setup, breaks):
    tokens = {}                                  # game id -> [tokens]
    by_div = defaultdict(list)
    for g in games:
        if g['kind'] == 'playoff':
            by_div[g['div']].append(g)

    def side_tokens(g, name):
        if not name or name.upper() == 'TBD':
            return []
        m = POS_RE.match(name)
        if m:
            rank, letter = int(m.group(1)), m.group(3).upper()
            members = setup.groups.get((g['div'], letter))
            if members is None:
                _break(breaks, 'bracket_shape', g, '%s: "%s" names a group that does not exist' % (g['desc'], name))
                return []
            if rank > len(members):
                _break(breaks, 'bracket_shape', g,
                       '%s: "%s" but Group %s has only %d teams' % (g['desc'], name, letter, len(members)))
                return []
            return [('pos', letter, rank, ())]
        if name in setup.div_teams.get(g['div'], ()):
            return [('team', name)]
        return []                                # a guest team from outside the tournament

    for g in games:
        if g['kind'] in ('group', 'training'):
            tokens[g['id']] = side_tokens(g, g['t1']) + side_tokens(g, g['t2'])

    for div, pgs in by_div.items():
        direct = {}
        for g in pgs:
            if g['t1'] or g['t2']:
                tokens[g['id']] = side_tokens(g, g['t1']) + side_tokens(g, g['t2'])
                direct[g['id']] = True
        # Each group position may feed only one playoff game directly.
        fed = defaultdict(list)
        for g in pgs:
            for t in tokens.get(g['id'], []):
                if t[0] == 'pos':
                    fed[(t[1], t[2])].append(g)
        for (letter, rank), gs in sorted(fed.items()):
            if len(gs) > 1:
                _break(breaks, 'bracket_shape', gs[1], '%s: %s place of Group %s feeds %d playoff games (%s)'
                       % (div, _ordinal(rank), letter, len(gs), ', '.join(x['lbl'] for x in gs)))
        # Games with no named teams are fed by the semi-finals of the same tier.
        # Semi-finals are ranked into tiers by the best group place they draw
        # from: the semis with group winners (or winners against runners-up)
        # decide places 1-4 and feed FINAL and 3rd Place; the next semis decide
        # places 5-8 and feed 5th/6th and 7th/8th; and so on.
        semis = [f for f in pgs if f['lbl'].upper().startswith('SF') and f['id'] in direct
                 and tokens.get(f['id']) and all(t[0] == 'pos' for t in tokens[f['id']])]
        best = sorted({min(t[2] for t in tokens[f['id']]) for f in semis})
        sf_tiers = defaultdict(list)
        for f in semis:
            sf_tiers[best.index(min(t[2] for t in tokens[f['id']])) + 1].append(f)
        for g in pgs:
            if g['id'] in direct:
                continue
            place = _place_of(g['lbl'])
            if place is None:
                _break(breaks, 'bracket_shape', g, '%s: no teams and no recognisable place' % g['desc'])
                tokens[g['id']] = []
                continue
            tier = (place - 1) // 4 + 1
            outcome = 'W' if ((place - 1) // 2) % 2 == 0 else 'L'
            feeders = sf_tiers.get(tier, [])
            if len(feeders) != 2:
                _break(breaks, 'bracket_shape', g, '%s: expected 2 semi-finals of tier %d (places %d-%d) to feed it, '
                       'found %d' % (g['desc'], tier, 4 * tier - 3, 4 * tier, len(feeders)))
            tokens[g['id']] = [('pos', t[1], t[2], t[3] + ((outcome, f['id']),))
                               for f in feeders for t in tokens[f['id']]]
    return tokens


def _ordinal(n):
    return '%d%s' % (n, 'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th'))


def _team_entries(games, tokens, setup):
    """team key (div, team) -> [(game, token)] for every game the team could play."""
    entries = defaultdict(list)
    for g in games:
        for tok in tokens.get(g['id'], []):
            if tok[0] == 'team':
                entries[(g['div'], tok[1])].append((g, tok))
            else:
                for team in setup.groups.get((g['div'], tok[1]), []):
                    entries[(g['div'], team)].append((g, tok))
    return entries


def _both_possible(tok_a, tok_b):
    """Can one team really be in both games?"""
    if tok_a[0] == 'team' or tok_b[0] == 'team':
        return True
    if tok_a[1:3] != tok_b[1:3]:
        return False                              # one team, one finishing place
    a, b = tok_a[3], tok_b[3]
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    return long_[:len(short)] == short            # same path: win-then-final, not win-and-lose


# ── the check ──────────────────────────────────────────────────────────────────

def _break(breaks, rule, g, message, teams=None):
    breaks.append({
        'rule': rule, 'title': RULE_TITLES[rule], 'message': message,
        'day': g.get('day') if g else None, 'time': g.get('time') if g else None,
        'court': g.get('court') if g else None, 'venue': g.get('venue') if g else None,
        'div': g.get('div') if g else None, 'teams': teams or ([g['t1'], g['t2']] if g else []),
    })


def check(config, sched, unscheduled=None):
    setup = Setup(config)
    games, court_venue = _games(sched or {})
    breaks, notes = _hard_rules(setup, games, court_venue)

    # An unplaced game is tried in every free slot (court and time). If one
    # keeps every rule, the solver missed it, and the break says where.
    unplaced = list(unscheduled or [])
    missed = 0
    for i, u in enumerate(unplaced):
        if i >= MAX_UNPLACED_TRIED:
            _break(breaks, 'not_placed', None, 'Not placed: %s.' % _describe_unplaced(u))
            breaks[-1].update({'div': _unplaced_div(u) or None, 'freeSlot': None, 'freeSlotsTried': None})
            continue
        found, tried, why = _free_slot(setup, games, court_venue, breaks, u)
        name = _describe_unplaced(u)
        if why:
            msg = 'Not placed: %s. %s' % (name, why)
        elif found:
            missed += 1
            msg = ('Not placed: %s, but it fits on day %d at %s on %s (%s) without breaking a rule.'
                   % (name, found['day'] + 1, found['time'], found['court'], found['venue']))
        elif tried:
            msg = 'Not placed: %s. None of the %d free slots keeps every rule.' % (name, tried)
        else:
            msg = 'Not placed: %s. There is no free slot (court and time) at all.' % name
        _break(breaks, 'not_placed', None, msg)
        breaks[-1].update({'div': _unplaced_div(u) or None, 'freeSlotsTried': None if why else tried,
                           'freeSlot': {k: found[k] for k in ('day', 'time', 'court', 'venue')} if found else None})
    if len(unplaced) > MAX_UNPLACED_TRIED:
        notes.append('Only the first %d of %d unplaced games were tried in the free slots.'
                     % (MAX_UNPLACED_TRIED, len(unplaced)))
    if missed:
        notes.append('%d unplaced game%s would fit in a free slot without breaking a rule.'
                     % (missed, '' if missed == 1 else 's'))

    counts = defaultdict(int)
    for b in breaks:
        counts[b['rule']] += 1
    if sched and sched.get('daySlots'):
        declared = [[to_min(t) for t in day] for day in sched['daySlots']]
        if declared[:setup.n_days] != setup.day_slots[:len(declared)]:
            notes.append("The schedule's own time slots differ from the setup's hours and lunch: "
                         'it was made with different settings, or the setup changed afterwards.')
    return {
        'ok': not breaks,
        'breaks': breaks,
        'counts': {rid: counts.get(rid, 0) for rid, _ in RULES},
        'notes': notes,
        'stats': {'games': sum(1 for g in games if g['kind'] != 'training'),
                  'training_games': sum(1 for g in games if g['kind'] == 'training'),
                  'rules_checked': len(RULES)},
    }


def games_per_team(config, sched):
    """Each team's games over the whole tournament, training games included:
    the fewest and the most it can play, whatever place it finishes in its
    group. The same count as the games_per_team rule. The page's Edit Mode
    opponent picker greys out a team that already plays "At most" (#113).
    A group with a game missing is counted too: a hand-edited schedule may
    be on its way to complete."""
    setup = Setup(config)
    games, _court_venue = _games(sched or {})
    tokens = _resolve_sides(games, setup, [])
    teams = {}
    for div, _letter, _place, team, lo, hi in _team_game_ranges(setup, games, tokens, complete_only=False):
        was = teams.get((div, team))
        teams[(div, team)] = (min(was[0], lo), max(was[1], hi)) if was else (lo, hi)
    return {
        'min': setup.min_games,
        'max': setup.max_games,
        'teams': [{'div': div, 'team': team, 'fewest': lo, 'most': hi}
                  for (div, team), (lo, hi) in sorted(teams.items())],
    }


def _hard_rules(setup, games, court_venue):
    """Every hard rule except "nothing unplaced": (breaks, notes)."""
    breaks, notes = [], []
    tokens = _resolve_sides(games, setup, breaks)
    entries = _team_entries(games, tokens, setup)

    # Today every division ends with playoffs (at least a Final). A division
    # with teams but no playoff game at all means its bracket was never built.
    with_playoffs = {g['div'] for g in games if g['kind'] == 'playoff'}
    n_groups = defaultdict(int)
    for (div, _letter) in setup.groups:
        n_groups[div] += 1
    for div in sorted(setup.div_teams):
        if div not in with_playoffs:
            _break(breaks, 'bracket_shape', None, '%s (%d group%s) has no playoff games at all'
                   % (div, n_groups[div], '' if n_groups[div] == 1 else 's'), teams=[])
            breaks[-1]['div'] = div

    _check_group_games(setup, games, breaks)
    _check_places(setup, games, court_venue, breaks)
    _check_courts(games, breaks)
    _check_teams(setup, games, tokens, entries, breaks, notes)
    _check_venue_rules(setup, games, tokens, breaks)
    _check_main_venue(setup, games, breaks, notes)
    _check_order(games, breaks, setup)
    _check_playoff_order(games, tokens, breaks)
    _check_semis_same_day(games, tokens, breaks)
    _check_games_per_team(setup, games, tokens, breaks)
    return breaks, notes


def _unplaced_div(u):
    # The solver writes divName; the page's own scheduler writes div.
    return _norm(u.get('divName') or u.get('div')) if isinstance(u, dict) else ''


def _describe_unplaced(u):
    """Like the other games: 'FINAL [U14 BOYS]', '5th Place: 3rd Group A vs 3rd Group B [U14 BOYS]'."""
    if not isinstance(u, dict):
        return str(u)
    lbl, t1, t2, div = _norm(u.get('lbl')), _norm(u.get('t1')), _norm(u.get('t2')), _unplaced_div(u)
    teams = '%s vs %s' % (t1 or '?', t2 or '?') if (t1 or t2) else ''
    text = ': '.join(p for p in (lbl, teams) if p)
    return ('%s [%s]' % (text, div) if div else text) or str(u)


def _free_slot(setup, games, court_venue, base, u):
    """Try an unplaced game in every free slot (court and time) of the schedule.

    A slot is legal when the whole referee, run again with the game there,
    finds no break that was not already there. Returns (the first legal slot
    or None, number of free slots tried, a reason it could not be tried or '').
    """
    div = _unplaced_div(u)
    if not div:
        return None, 0, 'It names no division, so no slot was tried.'
    if div not in setup.div_teams:
        return None, 0, 'Its division "%s" is not in the setup, so no slot was tried.' % div
    lbl = _norm(u.get('lbl'))
    t1, t2 = _norm(u.get('t1')), _norm(u.get('t2'))
    game = {'kind': 'playoff' if lbl else 'group', 'div': div, 'group': _norm(u.get('group')),
            'lbl': lbl, 't1': t1, 't2': t2, 'id': len(games),
            'desc': '%s%s vs %s [%s]' % ((lbl + ': ') if lbl else '', t1 or '?', t2 or '?', div)}

    courts = []                                   # (court, venue), in the schedule's order
    for court, venue in list(court_venue.items()) or sorted({(g['court'], g['venue']) for g in games}):
        if court and (court, venue) not in courts:
            courts.append((court, venue))
    busy = defaultdict(list)                      # (day, court) -> starts
    for g in games:
        if g['start'] is not None:
            busy[(g['day'], g['court'])].append(g['start'])

    before = Counter(b.get('key') or (b['rule'], b['message']) for b in base)
    tried = 0
    for day in range(setup.n_days):
        for start in setup.day_slots[day]:
            for court, venue in courts:
                if any(abs(start - s) < SLOT_MINUTES for s in busy[(day, court)]):
                    continue                      # not free
                g = dict(game, day=day, start=start, time=to_time(start), court=court, venue=venue)
                tried += 1
                # Rules about the game alone first: cheap, and the same check.
                alone = []
                _check_places(setup, [g], court_venue, alone)
                _check_venue_rules(setup, [g], {}, alone)
                if alone:
                    continue
                after, _notes = _hard_rules(setup, games + [g], court_venue)
                if not Counter(b.get('key') or (b['rule'], b['message']) for b in after) - before:
                    return g, tried, ''
    return None, tried, ''


def _check_group_games(setup, games, breaks):
    expected = {}
    for (div, letter), members in setup.groups.items():
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                expected[(div, frozenset((members[i], members[j])))] = letter
    seen = defaultdict(list)
    for g in games:
        if g['kind'] != 'group':
            continue
        key = (g['div'], frozenset((g['t1'], g['t2'])))
        seen[key].append(g)
        if key not in expected and g['t1'] != g['t2']:
            _break(breaks, 'all_group_games', g, '%s is not a game of any group in the setup' % g['desc'])
    for key, letter in expected.items():
        placed = seen.get(key, [])
        if not placed:
            a, b = sorted(key[1])
            _break(breaks, 'all_group_games', None,
                   'Missing: %s vs %s [%s Group %s]' % (a, b, key[0], letter), teams=[a, b])
        elif len(placed) > 1:
            _break(breaks, 'all_group_games', placed[1],
                   '%s is placed %d times' % (placed[1]['desc'], len(placed)))


def _check_places(setup, games, court_venue, breaks):
    courts_by_venue = defaultdict(set)
    for g in games:
        if not isinstance(g['day'], int) or not 0 <= g['day'] < setup.n_days:
            _break(breaks, 'valid_start', g, '%s is on day %s, outside the tournament' % (g['desc'], g['day']))
            continue
        venue_key = (g['venue'] or '').lower()
        if (court_venue and g['court'] not in court_venue) or venue_key not in setup.venues:
            _break(breaks, 'known_court', g, '%s is on "%s" (%s), which is not in the setup'
                   % (g['desc'], g['court'], g['venue'] or 'no venue'))
        else:
            courts_by_venue[venue_key].add(g['court'])
        if g['start'] is None:
            _break(breaks, 'valid_start', g, '%s has no readable start time ("%s")' % (g['desc'], g['time']))
            continue
        ls, le = setup.lunch or (None, None)
        if setup.lunch and g['start'] < le and g['start'] + SLOT_MINUTES > ls:
            _break(breaks, 'lunch', g, '%s at %s overlaps the lunch break %s-%s'
                   % (g['desc'], g['time'], to_time(ls), to_time(le)))
        elif g['start'] not in setup.day_slots[g['day']]:
            _break(breaks, 'valid_start', g, '%s at %s on day %d is not one of the day\'s slots'
                   % (g['desc'], g['time'], g['day'] + 1))
        if setup.blacked_out(g['venue'], g['day'], g['start']):
            _break(breaks, 'blackout', g, '%s at %s, day %d: %s is closed then'
                   % (g['desc'], g['time'], g['day'] + 1, g['venue']))
    for venue_key, courts in courts_by_venue.items():
        name, n = setup.venues[venue_key]
        if len(courts) > n:
            _break(breaks, 'known_court', None, '%s has %d courts in the setup but games use %d: %s'
                   % (name, n, len(courts), ', '.join(sorted(courts))), teams=[])


def _check_courts(games, breaks):
    by_court = defaultdict(list)
    for g in games:
        if g['start'] is not None and g['court']:
            by_court[(g['day'], g['court'])].append(g)
    for (_day, _court), gs in by_court.items():
        gs.sort(key=lambda x: x['start'])
        for a, b in zip(gs, gs[1:]):
            if b['start'] - a['start'] < SLOT_MINUTES:
                _break(breaks, 'court_double_booked', b, '%s and %s are both on %s at %s, day %d'
                       % (a['desc'], b['desc'], b['court'], b['time'], b['day'] + 1))


def _check_teams(setup, games, tokens, entries, breaks, notes):
    for g in games:
        t = tokens.get(g['id'], [])
        if g['t1'] and g['t1'].lower() == g['t2'].lower():
            _break(breaks, 'self_play', g, '%s: a team plays itself' % g['desc'])
        elif len(t) == 2 and t[0][0] == 'pos' and t[0][1:3] == t[1][1:3]:
            _break(breaks, 'self_play', g, '%s: both sides are the same group position' % g['desc'])

    # Team checks are collected first and reported once per game pair (or per
    # division and day), listing every team affected: a playoff slot such as
    # "1st Group A" concerns every team of Group A.
    pair_issues = defaultdict(list)     # (rule, game a, game b, gap) -> [(team, named)]
    day_issues = defaultdict(list)      # (div, day, n) -> [team]
    soft_venue_rest = 0
    for (div, team), ents in entries.items():
        by_day = defaultdict(list)
        for g, tok in ents:
            if g['start'] is not None and isinstance(g['day'], int):
                by_day[g['day']].append((g, tok))
        for day, items in by_day.items():
            items.sort(key=lambda x: x[0]['start'])
            n = _max_consistent(items)
            if n > setup.max_gpd:
                day_issues[(div, day, n)].append(team)
            for i in range(len(items)):
                for j in range(i + 1, len(items)):
                    (a, ta), (b, tb) = items[i], items[j]
                    if a['id'] == b['id'] or not _both_possible(ta, tb):
                        continue
                    gap = b['start'] - a['start']
                    same_venue = (a['venue'] or '').lower() == (b['venue'] or '').lower()
                    named = ta[0] == 'team' and tb[0] == 'team'
                    if gap < SLOT_MINUTES:
                        rule = 'team_double_booked'
                    elif same_venue and setup.rule_rest and gap < REST_SAME_VENUE:
                        rule = 'rest_same_venue'
                    elif not same_venue and setup.rule_venue_rest and gap < REST_VENUE_CHANGE:
                        if not setup.venue_rest_mandatory:
                            soft_venue_rest += 1
                            continue
                        rule = 'rest_venue_change'
                    elif not same_venue and not setup.rule_venue_rest and setup.rule_rest and gap < REST_SAME_VENUE:
                        # Venue-change rest off (#141): a venue change still
                        # needs the same-venue rest, as at one venue.
                        rule = 'rest_venue_change'
                    else:
                        continue
                    pair_issues[(rule, a['id'], b['id'], gap)].append((team, named))
            for g, tok in items:
                cutoff = setup.arrival.get((div, team, day))
                if cutoff is not None and g['start'] < cutoff:
                    _break(breaks, 'late_arrival', g, '%s [%s] arrives at %s on day %d but %s starts %s'
                           % (team, div, to_time(cutoff), day + 1, g['desc'], g['time']), teams=[team])

    by_id = {g['id']: g for g in games}
    for (rule, aid, bid, gap), teams in sorted(pair_issues.items(), key=lambda kv: kv[0][1:3]):
        a, b = by_id[aid], by_id[bid]
        names = sorted({t for t, _n in teams})
        who = names[0] if len(names) == 1 else '%d teams (%s)' % (len(names), ', '.join(names))
        if not all(n for _t, n in teams):
            who += ', for whoever reaches both games'
        if rule == 'team_double_booked':
            msg = '%s in two games at once on day %d: %s and %s at %s' % (who, b['day'] + 1, a['desc'], b['desc'], b['time'])
        elif rule == 'rest_same_venue':
            msg = '%s: only %d min between %s at %s and %s at %s, day %d, same venue' % (
                who, gap, a['desc'], a['time'], b['desc'], b['time'], b['day'] + 1)
        else:
            msg = '%s: only %d min between %s at %s (%s) and %s at %s (%s), day %d' % (
                who, gap, a['desc'], a['time'], a['venue'], b['desc'], b['time'], b['venue'], b['day'] + 1)
            if not setup.rule_venue_rest:
                msg += (' (venue-change rest is off, so the same-venue rest of %d min still applies)'
                        % REST_SAME_VENUE)
        _break(breaks, rule, b, msg, teams=names)
    for (div, day, n), teams in sorted(day_issues.items()):
        _break(breaks, 'max_per_day', None, '%s, day %d: %s could play %d games (max %d)'
               % (div, day + 1, ', '.join(sorted(teams)), n, setup.max_gpd), teams=sorted(teams))
        breaks[-1]['day'], breaks[-1]['div'] = day, div
    if soft_venue_rest:
        notes.append('%d venue changes with less than %d min rest (the rule is set to High Priority, '
                     'so these are not breaks).' % (soft_venue_rest, REST_VENUE_CHANGE))


def _max_consistent(items):
    """The most games one team could really play: every game with the team by
    name, plus the longest single path through the playoffs."""
    named = sum(1 for _g, t in items if t[0] == 'team')
    by_pos = defaultdict(list)
    for g, t in items:
        if t[0] == 'pos':
            by_pos[t[1:3]].append(t[3])
    best = 0
    for chains in by_pos.values():
        for c in chains:
            best = max(best, sum(1 for o in chains if o == c[:len(o)]))
    return named + best


def _check_venue_rules(setup, games, tokens, breaks):
    for g in games:
        venue = (g['venue'] or '').lower()
        allowed = setup.div_venues.get(g['div'])
        if allowed and venue and venue not in allowed:
            _break(breaks, 'division_venue', g, '%s at %s: %s may only play at %s'
                   % (g['desc'], g['venue'], g['div'], ', '.join(sorted(allowed))))
        teams = set()
        for tok in tokens.get(g['id'], []):
            teams |= {tok[1]} if tok[0] == 'team' else set(setup.groups.get((g['div'], tok[1]), []))
        blocked = sorted(t for t in teams if venue in setup.team_blocks.get((g['div'], t), ()))
        if blocked:
            _break(breaks, 'team_venue_block', g, '%s at %s: blocked there for %s'
                   % (g['desc'], g['venue'], ', '.join(blocked)), teams=blocked)
        if g['kind'] == 'playoff':
            lbl = g['lbl'].upper()
            kind = 'final' if lbl == 'FINAL' else '3rd' if lbl == '3RD PLACE' else 'sf' if lbl.startswith('SF') else None
            if kind:
                on, mode = setup.finals_rules[kind]
                if on and mode == 'mandatory' and not setup.is_main(g['venue']):
                    _break(breaks, 'finals_venue', g, '%s at %s, not at the main venue %s'
                           % (g['desc'], g['venue'], setup.main_venue))


def _check_main_venue(setup, games, breaks, notes=None):
    """Every team with group games plays at least one of them at the main venue.
    Skipped when the main venue is not one of the venues, and for a division whose
    Mandatory venue rule leaves the main venue out (that rule is checked above).
    The setting (#141): Mandatory, a break; High Priority, one note for all
    the teams that miss it; off or no main venue, not checked."""
    if setup.main_group_game == 'off':
        return
    if not any(setup.is_main(name) for name, _n in setup.venues.values()):
        return
    missed = []
    played, at_main = defaultdict(int), defaultdict(int)
    for g in games:
        if g['kind'] != 'group':
            continue
        for team in {g['t1'], g['t2']}:
            if (g['div'], team) in setup.team_group:
                played[(g['div'], team)] += 1
                at_main[(g['div'], team)] += 1 if setup.is_main(g['venue']) else 0
    for (div, team) in sorted(played):
        allowed = setup.div_venues.get(div)
        if allowed and not any(setup.is_main(v) for v in allowed):
            continue
        if not at_main[(div, team)] and setup.main_group_game == 'high-priority':
            missed.append('%s [%s]' % (team, div))
        elif not at_main[(div, team)]:
            _break(breaks, 'main_venue_group_game', None, '%s [%s] plays no group game at the main venue %s'
                   % (team, div, setup.main_venue), teams=[team])
            breaks[-1]['div'] = div
    if missed and notes is not None:
        notes.append('%d team%s play%s no group game at the main venue %s (the rule is set to High Priority, '
                     'so this is not a break): %s' % (len(missed), '' if len(missed) == 1 else 's',
                                                      's' if len(missed) == 1 else '', setup.main_venue,
                                                      ', '.join(missed)))


def _check_order(games, breaks, setup=None):
    first_po = {}
    for g in games:
        if g['kind'] == 'playoff' and g['start'] is not None and isinstance(g['day'], int):
            key = (g['day'], g['start'])
            if g['div'] not in first_po or key < first_po[g['div']]:
                first_po[g['div']] = key
    for g in games:
        if g['kind'] == 'group' and g['start'] is not None and g['div'] in first_po:
            if (g['day'], g['start']) >= first_po[g['div']]:
                d, s = first_po[g['div']]
                _break(breaks, 'groups_before_playoffs', g, '%s (day %d %s) is not before the first playoff game '
                       '(day %d %s)' % (g['desc'], g['day'] + 1, g['time'], d + 1, to_time(s)))
    if setup is None:
        return
    # A training game for a group place ('3rd Group A') is played by whoever
    # finishes there, so it starts only after the group's last game has ended.
    for g in games:
        if g['kind'] != 'training' or g['start'] is None or not isinstance(g['day'], int):
            continue
        for side in (g['t1'], g['t2']):
            m = POS_RE.match(side or '')
            if not m:
                continue
            letter = m.group(3).upper()
            members = set(setup.groups.get((g['div'], letter), []))
            ends = [(x['day'], x['start'] + SLOT_MINUTES) for x in games
                    if x['kind'] == 'group' and x['div'] == g['div'] and x['start'] is not None
                    and isinstance(x['day'], int) and (x['t1'] in members or x['t2'] in members)]
            if ends and max(ends) > (g['day'], g['start']):
                d, e = max(ends)
                _break(breaks, 'groups_before_playoffs', g, '%s (day %d %s) starts before Group %s has finished '
                       '(its last game ends day %d %s), so nobody knows yet who plays it'
                       % (g['desc'], g['day'] + 1, g['time'], letter, d + 1, to_time(e)))


def _check_semis_same_day(games, tokens, breaks):
    """The semi-finals that feed the same games (one tier of one bracket) are
    on the same day, so both finalists get the same rest (story 3.8)."""
    tiers = defaultdict(list)
    for g in games:
        if g['kind'] != 'playoff' or not g['lbl'].upper().startswith('SF') or not isinstance(g['day'], int):
            continue
        toks = tokens.get(g['id'], [])
        if toks and all(t[0] == 'pos' and not t[3] for t in toks):
            tiers[(g['div'], min(t[2] for t in toks))].append(g)
    for (div, _best), gs in sorted(tiers.items()):
        if len({x['day'] for x in gs}) > 1:
            gs = sorted(gs, key=lambda x: (x['day'], x['start'] or 0))
            _break(breaks, 'semis_same_day', gs[-1], '%s: %s is on day %d but %s is on day %d'
                   % (div, gs[0]['desc'], gs[0]['day'] + 1, gs[-1]['desc'], gs[-1]['day'] + 1))


def _team_game_ranges(setup, games, tokens, complete_only=True):
    """(div, letter, place, team, fewest, most) for every team and every place
    it may finish in its group: how many games it plays in the tournament,
    training games included.

    A team plays the games that name it (its group games, a named training
    game) plus the games of the place it finishes in. A semi-final leads to
    one more game either way (win: Final, lose: 3rd place), so the count is
    taken along every possible win/loss path. With complete_only, a group with
    a game missing is left out (all_group_games reports that).
    """
    named = Counter()
    chains = defaultdict(list)                   # (div, letter, place) -> [path]
    pairs = defaultdict(set)
    for g in games:
        if g['kind'] == 'group':
            pairs[g['div']].add(frozenset((g['t1'], g['t2'])))
        seen = set()
        for tok in tokens.get(g['id'], []):
            if tok[0] == 'team':
                if tok[1] not in seen:
                    named[(g['div'], tok[1])] += 1
                    seen.add(tok[1])
            else:
                chains[(g['div'], tok[1], tok[2])].append(tok[3])
    for (div, letter), members in sorted(setup.groups.items()):
        if complete_only and not all(frozenset((a, b)) in pairs[div]
                                     for i, a in enumerate(members) for b in members[i + 1:]):
            continue
        for place in range(1, len(members) + 1):
            paths = chains.get((div, letter, place), [])
            leaves = [p for p in paths if not any(len(q) > len(p) and q[:len(p)] == p for q in paths)] or [()]
            per_path = [sum(1 for q in paths if p[:len(q)] == q) for p in leaves]
            for team in members:
                yield div, letter, place, team, named[(div, team)] + min(per_path), named[(div, team)] + max(per_path)


def _check_games_per_team(setup, games, tokens, breaks):
    """Every team plays between setup.min_games and setup.max_games games,
    training games included, whatever place it finishes in its group
    (counted by _team_game_ranges)."""
    issues = defaultdict(list)                   # (div, letter, place, under/over, games) -> [team]
    for div, letter, place, team, lo, hi in _team_game_ranges(setup, games, tokens):
        if lo < setup.min_games:
            issues[(div, letter, place, 'under', lo)].append(team)
        if hi > setup.max_games:
            issues[(div, letter, place, 'over', hi)].append(team)
    for (div, letter, place, kind, n), teams in sorted(issues.items()):
        limit = ('fewer than %d' % setup.min_games) if kind == 'under' else ('more than %d' % setup.max_games)
        who = teams[0] if len(teams) == 1 else '%d teams (%s)' % (len(teams), ', '.join(teams))
        _break(breaks, 'games_per_team', None, '%s, Group %s: %s would play %d games finishing %s, %s'
               % (div, letter, who, n, _ordinal(place), limit), teams=teams)
        # Compared by place, not by the number: one more game placed changes
        # the number without making anything worse (see _free_slot). A plain
        # string, so the report stays the same after a trip through JSON.
        breaks[-1].update({'div': div, 'key': 'games_per_team|%s|%s|%d|%s|%s'
                                              % (div, letter, place, kind, ','.join(teams))})
        # The same facts as fields, for the page's note on the Schedule tab
        # (story 3.8c, #108): which place, too few or too many, how many games.
        breaks[-1].update({'group': letter, 'place': place, 'kind': kind, 'games': n,
                           'limit': setup.min_games if kind == 'under' else setup.max_games})


def _check_playoff_order(games, tokens, breaks):
    """A game with no named teams (a Final, 3rd Place, 5th/6th...) is played by
    the winners or losers of its semi-finals, so it starts only after both of
    them have finished. Rest between the two is checked with the team rules."""
    by_id = {g['id']: g for g in games}
    for g in games:
        if g['kind'] != 'playoff' or g['start'] is None or not isinstance(g['day'], int):
            continue
        feeders = sorted({t[3][-1][1] for t in tokens.get(g['id'], []) if t[0] == 'pos' and t[3]})
        for fid in feeders:
            f = by_id[fid]
            if f['start'] is None or not isinstance(f['day'], int):
                continue
            if (f['day'], f['start'] + SLOT_MINUTES) > (g['day'], g['start']):
                _break(breaks, 'playoff_order', g, '%s (day %d, %s) starts before %s (day %d, %s) has finished, '
                       'but that semi-final decides who plays it'
                       % (g['desc'], g['day'] + 1, g['time'], f['desc'], f['day'] + 1, f['time']))


def summary(report):
    """A short plain-text summary, one line per rule."""
    lines = []
    for rid, title in RULES:
        n = report['counts'].get(rid, 0)
        lines.append('%s  %s%s' % ('PASS' if n == 0 else 'FAIL', title, '' if n == 0 else '  (%d)' % n))
    return '\n'.join(lines + ['NOTE  ' + n for n in report['notes']])


def main(argv=None):
    """python referee.py <setup.json> <result.json>

    <setup.json> is a solver config; <result.json> is a solver result or a page
    snapshot (Save JSON), anything with a "sched". Exits 1 if a rule is broken.
    """
    import json
    import sys
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 2:
        print(main.__doc__)
        return 2
    with open(args[0], encoding='utf-8') as f:
        cfg = json.load(f)
    with open(args[1], encoding='utf-8') as f:
        res = json.load(f)
    report = check(cfg, res.get('sched') or res, res.get('unscheduledGames'))
    print(summary(report))
    for b in report['breaks']:
        print('  - [%s] %s' % (b['rule'], b['message']))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
