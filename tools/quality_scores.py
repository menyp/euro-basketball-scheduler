"""Quality scores for the test setups, compared with a stored baseline.

For each setup in QUICK (every pull request) or NIGHTLY (the nightly run),
the solver runs repeatably (fixed seed, one worker, a fixed work budget), the
referee checks the result, and these scores are taken:

    placed            games placed (higher is better)
    unplaced          games the solver could not place
    breaks            hard-rule breaks found by the referee, also per rule
    blank_team_days   days on which a team has no game at all
    short_rest        same-day pairs of a team's games less than 4 hours apart
    venue_changes     same-day moves of a team between venues
    no_main_venue     teams without a group game at the main venue (0 when the
                      event has no main venue or that rule is off)

Every score except `placed` is better when lower. A pull request may not make
any score worse; when it makes one better, update the baseline.

The scores repeat only on the same kind of machine: the Windows and Linux builds
of OR-Tools find different schedules from the same seed and budget (measured
2026-12-03). The baseline is made on GitHub's Linux machines, where the
pull-request check and the nightly run happen, and says so in `_made_on`. On any
other kind of machine the scores are shown but not compared.

To refresh the baseline: open the Nightly run of the pull request (or the
latest one) on GitHub (Actions -> Nightly), download its `quality-scores` file,
copy the quality-baseline.json inside it over tests/fixtures/quality-baseline.json,
and say in the pull request which scores moved and why.

Usage (from the repo root):
    python tools/quality_scores.py              # quick setups, compare with the baseline
    python tools/quality_scores.py --nightly    # the big setups too
    python tools/quality_scores.py --save FILE  # also write the scores as a baseline file
    python tools/quality_scores.py --update     # rewrite the baseline (same kind of machine only)
"""
import json
import pathlib
import platform
import sys
import time
from collections import defaultdict

ROOT = pathlib.Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'tests' / 'fixtures'
BASELINE = FIXTURES / 'quality-baseline.json'
SETTINGS = {'randomSeed': 7, 'numWorkers': 1}
QUICK = {'awkward-a': 5, 'awkward-b': 5, 'march-2027-planned': 5,        # setup -> work budget
         'no-main-venue': 5, 'venue-rest-off': 5}
NIGHTLY = {'awkward-c': 20, 'sample-default': 60}
# june-2026 is not scored here: with one worker (needed for repeatable results) the
# solver finds no schedule for it even with a budget of 240 (measured 2026-12-03).
# The nightly 'real' job covers it instead: many workers, three seeds, referee-checked.
LOWER_IS_BETTER = ('unplaced', 'breaks', 'blank_team_days', 'short_rest', 'venue_changes', 'no_main_venue')
MACHINE = platform.system()            # 'Linux', 'Windows' or 'Darwin'
MADE_ON = '_made_on'                   # the baseline's key naming the kind of machine

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from rule_numbers import PREFERRED_REST as REST_TARGET  # noqa: E402  (needs ROOT on the path first)


def load(name):
    with open(FIXTURES / (name + '.config.json'), encoding='utf-8') as f:
        cfg = json.load(f)
    cfg.pop('_about', None)
    return cfg


def scores(config, result):
    """The scores for one solved setup. Uses the referee for rule breaks."""
    import referee
    sched = result.get('sched') or {}
    unplaced = result.get('unscheduledGames') or []
    report = referee.check(config, sched, unplaced)
    setup = referee.Setup(config)
    games, _ = referee._games(sched)
    tokens = referee._resolve_sides(games, setup, [])
    entries = referee._team_entries(games, tokens, setup)

    blank = 0
    for (div, letter), members in setup.groups.items():
        for team in members:
            days = {g['day'] for g, _t in entries.get((div, team), [])}
            blank += sum(1 for d in range(setup.n_days) if d not in days)

    short_rest = venue_changes = 0
    for key, ents in entries.items():
        by_day = defaultdict(list)
        for g, tok in ents:
            if tok[0] == 'team' and g['start'] is not None:
                by_day[g['day']].append(g)
        for gs in by_day.values():
            gs.sort(key=lambda g: g['start'])
            for a, b in zip(gs, gs[1:]):
                if b['start'] - a['start'] < REST_TARGET:
                    short_rest += 1
                if (a['venue'] or '').lower() != (b['venue'] or '').lower():
                    venue_changes += 1

    at_main = set()
    for g in games:
        if g['kind'] == 'group' and setup.is_main(g['venue']):
            at_main |= {(g['div'], g['t1']), (g['div'], g['t2'])}
    # Counted only when the event asks for it (#141): no main venue, or the
    # rule switched off, means nothing is missed.
    no_main = sum(1 for (div, _l), members in setup.groups.items() for t in members
                  if (div, t) not in at_main) if setup.main_group_game != 'off' else 0

    return {
        'status': result.get('status'),       # shown, not compared
        'placed': sum(1 for g in games if g['kind'] != 'training'),
        'unplaced': len(unplaced),
        'breaks': len(report['breaks']),
        'breaks_by_rule': {r: n for r, n in report['counts'].items() if n},
        'blank_team_days': blank,
        'short_rest': short_rest,
        'venue_changes': venue_changes,
        'no_main_venue': no_main,
    }


def run(name, budget):
    import scheduler
    cfg = load(name)
    t0 = time.time()
    result = scheduler.solve_schedule(dict(cfg, solverSettings=dict(SETTINGS, deterministicTime=budget)),
                                      time_limit=3600)
    s = scores(cfg, result)
    return s, time.time() - t0


def compare(base, now):
    """Scores that got worse: [(score, before, after)]."""
    worse = []
    if now['placed'] < base['placed']:
        worse.append(('placed', base['placed'], now['placed']))
    for k in LOWER_IS_BETTER:
        if now[k] > base[k]:
            worse.append((k, base[k], now[k]))
    for rule, n in now['breaks_by_rule'].items():
        if n > base['breaks_by_rule'].get(rule, 0):
            worse.append(('breaks: ' + rule, base['breaks_by_rule'].get(rule, 0), n))
    return worse


def table(rows):
    keys = ['placed'] + list(LOWER_IS_BETTER)
    out = ['| Setup | ' + ' | '.join(keys) + ' |', '|' + ' --- |' * (len(keys) + 1)]
    for name, base, now in rows:
        cells = []
        for k in keys:
            b = base.get(k) if base else None
            cells.append(str(now[k]) if b is None or b == now[k] else '%s -> %s' % (b, now[k]))
        out.append('| %s | %s |' % (name, ' | '.join(cells)))
    return '\n'.join(out)


def write(path, scores_by_setup):
    data = dict(scores_by_setup, **{MADE_ON: MACHINE})
    pathlib.Path(path).write_text(json.dumps(data, indent=1, sort_keys=True) + '\n', encoding='utf-8')
    print('Wrote %s' % path)


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    todo = dict(QUICK, **(NIGHTLY if '--nightly' in args else {}))
    save = args[args.index('--save') + 1] if '--save' in args else None
    base_all = json.loads(BASELINE.read_text(encoding='utf-8')) if BASELINE.exists() else {}
    made_on = base_all.get(MADE_ON)
    same_machine = made_on in (None, MACHINE)
    if '--update' in args and not same_machine:
        print('Not updated: the baseline was made on %s and this machine runs %s, and the scores '
              'differ between the two. Take the new baseline from the Nightly run on GitHub '
              '(its quality-scores file) instead.' % (made_on, MACHINE))
        return 2
    rows, worse_all, fresh = [], [], {}
    for name, budget in todo.items():
        now, secs = run(name, budget)
        base = base_all.get(name)
        rows.append((name, base, now))
        fresh[name] = now
        if base:
            worse_all += [(name,) + w for w in compare(base, now)]
        print('%s: %.0fs' % (name, secs), flush=True)
    print(table(rows))
    if save:
        write(save, fresh)
    if '--update' in args:
        old = {k: v for k, v in base_all.items() if k != MADE_ON}
        write(BASELINE, dict(old, **fresh))
        return 0
    if not same_machine:
        print('NOTE  The baseline was made on %s and this machine runs %s. The scores differ '
              'between the two, so they are shown but not compared. The check that counts runs '
              'on GitHub.' % (made_on, MACHINE))
        return 0
    for w in worse_all:
        print('WORSE  %s  %s: %s -> %s' % w)
    return 1 if worse_all else 0


if __name__ == '__main__':
    sys.exit(main())
