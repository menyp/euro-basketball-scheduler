"""Nightly run: long solves on real setups with several seeds, and random setups.

Usage (from the repo root):
    python tools/nightly.py real june-2026 --seed 1 --minutes-per-phase 10
    python tools/nightly.py random --seed 20261202 --count 10 --minutes-per-phase 1
    python tools/nightly.py random --seed 20261202 --only 4    # rerun one random setup
    python tools/nightly.py random --seed 20261230 --count 10 --engine combined   # the new engine (#60)

Every schedule the solver returns is checked by the referee. The night fails when
    - a schedule breaks a hard rule,
    - the solver crashes, or
    - a setup in MUST_SOLVE gets no schedule in its time.
Known bracket problems (story 3.8, #51) are excused only for the playoff games
of a division whose bracket the referee already reports as broken; everything
else in that division must still be clean. "Every team plays 4 to 5 games" is
excused only for a division whose group layout has no working bracket yet
(not in tests/fixtures/brackets.json). Games the solver honestly lists as
unplaced (no free slot keeps every rule) are reported, not failed; an unplaced
game that would fit in a free slot fails the night. For the big real setups,
"no schedule in time" is reported too: it shows whether they fit in the time
the organiser has.

Failing setups are written to nightly-out/ so they can be rerun by hand.
"""
import argparse
import copy
import json
import math
import os
import pathlib
import random
import sys
import time
import traceback

ROOT = pathlib.Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'tests' / 'fixtures'
OUT = ROOT / 'nightly-out'
MUST_SOLVE = {'awkward-a', 'awkward-b', 'awkward-c', 'no-main-venue', 'venue-rest-off'}
EXCUSED = {'bracket_shape', 'not_placed'}          # reported, not failed
DIV_NAMES = ['U12 MIXED', 'U14 BOYS', 'U14 GIRLS', 'U16 BOYS', 'U16 GIRLS', 'U18 BOYS', 'U18 GIRLS']
COLORS = ['#FF6B00', '#3B82F6', '#EC4899', '#10B981', '#A855F7', '#EF4444', '#F59E0B']
OTHER_VENUES = ['Santa Susanna', 'Palafolls', 'Pineda', 'Tordera']

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def load(name):
    with open(FIXTURES / (name + '.config.json'), encoding='utf-8') as f:
        cfg = json.load(f)
    cfg.pop('_about', None)
    return cfg


def _workers():
    return max(1, min(8, os.cpu_count() or 4))


def solver_seed(seed):
    """CP-SAT takes a 32-bit seed; any run seed is folded into that range."""
    return int(seed) % 2147483647


# ── The pass/fail rule ───────────────────────────────────────────────────────

def _without_playoffs(sched, divs):
    """A copy of sched without the playoff games of the given divisions."""
    s = copy.deepcopy(sched)
    for day in s.get('gameDays') or []:
        for d in day.get('divs') or []:
            if d.get('name') not in divs:
                continue
            for grp in (d.get('groups') or {}).values():
                grp['games'] = [g for g in grp.get('games') or [] if not g.get('lbl')]
            if d.get('games'):
                d['games'] = [g for g in d['games'] if not g.get('lbl')]
    for day in s.get('bracketDays') or []:
        day['divs'] = [d for d in day.get('divs') or [] if d.get('name') not in divs]
    return s


def judge(config, result):
    """What the referee says about one result: {schedule, unexpected, known, unplaced, placed}."""
    import referee
    if 'error' in result:
        return {'schedule': False, 'status': result.get('status') or 'ERROR', 'error': result['error'],
                'unexpected': [], 'known': 0, 'unplaced': 0, 'placed': 0}
    sched, unplaced = result.get('sched') or {}, result.get('unscheduledGames') or []
    report = full = referee.check(config, sched, unplaced)
    broken = sorted({b['div'] for b in report['breaks'] if b['rule'] == 'bracket_shape' and b.get('div')})
    if broken:
        report = referee.check(config, _without_playoffs(sched, set(broken)),
                               [u for u in unplaced if u.get('divName') not in broken])
    known = set(broken) | unsupported_divisions(config)
    unexpected = [b for b in report['breaks'] if not _excused(b, known)]
    return {'schedule': True, 'status': result.get('status'), 'error': '',
            'unexpected': ['[%s] %s' % (b['rule'], b['message']) for b in unexpected],
            'known': len(known), 'unplaced': len(unplaced),
            'placed': full['stats']['games']}


def _excused(brk, known_divs):
    if brk['rule'] == 'games_per_team':
        return brk.get('div') in known_divs
    if brk['rule'] == 'not_placed':
        return not brk.get('freeSlot')
    return brk['rule'] in EXCUSED


def unsupported_divisions(config):
    """Divisions whose group layout has no working bracket yet (3 groups, 5
    groups, a group of 2...). Their teams cannot all reach 4 games, so the
    games-per-team rule is excused for them; Generate will stop for them
    (#51, part 2). The supported layouts are the ones in brackets.json."""
    with open(FIXTURES / 'brackets.json', encoding='utf-8') as f:
        supported = [lay['groups'] for lay in json.load(f)['layouts']]
    return {d['name'] for d in config.get('divisions') or []
            if [len(g) for g in d.get('manualGroups') or []] not in supported}


# ── Random setups ────────────────────────────────────────────────────────────

def _groups(teams):
    """Groups of at most 4, sizes as even as possible, bigger groups last (as the page does)."""
    k = math.ceil(len(teams) / 4)
    base, extra = divmod(len(teams), k)
    sizes = [base] * (k - extra) + [base + 1] * extra
    out, i = [], 0
    for n in sizes:
        out.append(teams[i:i + n])
        i += n
    return out


def random_setup(seed, index):
    """A random but fair tournament. Same (seed, index), same setup."""
    rng = random.Random('%s/%s' % (seed, index))
    divisions, required, games = [], [], 0
    for di, name in enumerate(sorted(rng.sample(DIV_NAMES, rng.randint(1, 4)))):
        teams = ['%s T%02d' % (name, i) for i in range(1, rng.randint(3, 16) + 1)]
        groups = _groups(teams)
        divisions.append({'name': name, 'color': COLORS[di % len(COLORS)], 'teams': teams, 'manualGroups': groups})
        games += sum(len(g) * (len(g) - 1) // 2 for g in groups) + len(teams)
        if sorted(len(g) for g in groups) == [3, 3, 3, 4]:      # the page asks for a training game here
            letter = chr(65 + [len(g) for g in groups].index(4))
            required.append({'divName': name, 't1': '4th Group ' + letter, 't2': 'TBD',
                             'preferredVenue': 'Blanes', 'day': 'last'})
    n_days = rng.choice([3, 3, 3, 4])
    courts = max(2, math.ceil(2 * games / (6 * n_days)))          # about half the court time used
    main = min(courts, rng.randint(3, 6))
    sites = [{'name': 'Blanes', 'numCourts': main}]
    left = courts - main
    for venue in OTHER_VENUES:
        if left <= 0:
            break
        n = min(left, rng.randint(1, 2))
        sites.append({'name': venue, 'numCourts': n})
        left -= n
    day_hours = [{'start': '09:00', 'end': '19:00'} for _ in range(n_days - 1)] + [{'start': '09:00', 'end': '17:30'}]
    return {
        'divisions': divisions, 'sites': sites,
        'setupFields': {
            'nDays': str(n_days), 'maxGPD': '2', 'lS': '13:30', 'lE': '14:30', 'mainVenue': 'Blanes',
            'secondaryVenue': '', 'ruleRest': rng.random() < 0.8, 'ruleVenueRest': rng.random() < 0.7,
            'venueRestMandatory': True, 'ruleNoBlankDay': rng.random() < 0.8,
            'mainVenueFinal': True, 'mainVenue3rd': True, 'mainVenueSF': False,
            'mainVenueFinalMode': 'mandatory', 'mainVenue3rdMode': 'mandatory', 'mainVenueSFMode': 'mandatory',
            'dayHours': day_hours, 'finalTimes': '17:30'},
        'venueRules': [], 'teamVenueRules': [], 'zoneVenueRules': [], 'venueBlackouts': [],
        'teamAvailability': [], 'teamZones': [], 'teamPax': [], 'requiredTrainingGames': required,
    }


def shape(config):
    return '; '.join('%s %s' % (d['name'], '+'.join(str(len(g)) for g in d['manualGroups'])) for d in config['divisions']) \
        + ' | ' + ', '.join('%s %d' % (s['name'], s['numCourts']) for s in config['sites']) \
        + ' | %s days' % config['setupFields']['nDays']


# ── Running ──────────────────────────────────────────────────────────────────

def _engine(name):
    """today: scheduler.solve_schedule (the live engine); combined: the new
    engine behind the switch (combined_engine.py, #60)."""
    if name == 'combined':
        import combined_engine
        return combined_engine.solve_schedule
    import scheduler
    return scheduler.solve_schedule


def solve_and_judge(label, config, seed, minutes, must_solve, engine='today'):
    t0 = time.time()
    try:
        result = _engine(engine)(dict(config, solverSettings={'randomSeed': solver_seed(seed), 'numWorkers': _workers()}),
                                 time_limit=int(minutes * 60))
        row = judge(config, result)
    except Exception:
        row = {'schedule': False, 'status': 'CRASH', 'error': traceback.format_exc(limit=5),
               'unexpected': [], 'known': 0, 'unplaced': 0, 'placed': 0}
    row.update(label=label, seed=seed, seconds=round(time.time() - t0))
    row['failed'] = bool(row['unexpected']) or row['status'] == 'CRASH' or (must_solve and not row['schedule'])
    if row['failed']:
        OUT.mkdir(exist_ok=True)
        stem = '%s-seed%s' % (label.replace(' ', '_').replace('#', ''), seed)
        (OUT / (stem + '.config.json')).write_text(json.dumps(config, indent=1), encoding='utf-8')
        (OUT / (stem + '.why.json')).write_text(json.dumps(row, indent=1), encoding='utf-8')
    return row


def table(rows):
    out = ['| Run | Seed | Result | Schedule | Placed | Unplaced | Known bracket problems | Time |',
           '| --- | --- | --- | --- | --- | --- | --- | --- |']
    for r in rows:
        verdict = 'FAIL' if r['failed'] else 'ok'
        what = r['status'] if r['schedule'] else 'none (%s)' % r['status']
        out.append('| %s | %s | %s | %s | %d | %d | %d | %ds |' % (
            r['label'], r['seed'], verdict, what, r['placed'], r['unplaced'], r['known'], r['seconds']))
    for r in rows:
        if r['failed']:
            out.append('\n**%s, seed %s**' % (r['label'], r['seed']))
            out += ['- ' + m for m in r['unexpected'][:10]]
            if r['error'] and (r['status'] == 'CRASH' or not r['schedule']):
                out.append('```\n%s\n```' % r['error'][-1500:])
    return '\n'.join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('kind', choices=['real', 'random'])
    ap.add_argument('setups', nargs='*', help='real: the setups to solve (default: all of them)')
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--count', type=int, default=10, help='random: how many setups')
    ap.add_argument('--only', type=int, help='random: just this one setup')
    ap.add_argument('--minutes-per-phase', type=float, default=10)
    ap.add_argument('--engine', choices=['today', 'combined'], default='today',
                    help='combined: the new engine behind the switch (#60)')
    args = ap.parse_args(argv)
    rows = []
    if args.kind == 'real':
        names = args.setups or sorted(p.name[:-len('.config.json')] for p in FIXTURES.glob('*.config.json'))
        for name in names:
            rows.append(solve_and_judge(name, load(name), args.seed, args.minutes_per_phase, name in MUST_SOLVE,
                                        args.engine))
            print(table(rows[-1:]).split('\n')[-1], flush=True)
    else:
        todo = [args.only] if args.only is not None else range(args.count)
        for i in todo:
            cfg = random_setup(args.seed, i)
            print('random #%d: %s' % (i, shape(cfg)), flush=True)
            rows.append(solve_and_judge('random #%d' % i, cfg, args.seed, args.minutes_per_phase, False, args.engine))
    report = table(rows)
    print('\n' + report)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        title = 'Nightly %s: %s' % (args.kind, ', '.join(args.setups) if args.setups else 'seed %s' % args.seed)
        with open(summary, 'a', encoding='utf-8') as f:
            f.write('\n### %s\n\n%s\n' % (title, report))
    return 1 if any(r['failed'] for r in rows) else 0


if __name__ == '__main__':
    sys.exit(main())
