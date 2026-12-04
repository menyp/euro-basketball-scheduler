"""Engine trial for issue #44: today's engine against the combined model on every test setup.

For each setup, engine (`today` = scheduler.solve_schedule, `combined` =
tools/trial_combined_model.py) and worker count, one solve runs in its own
process, one at a time (solves compete for CPU), with a fixed seed. Each run's
raw result is saved as JSON, so it can be scored again later without solving.
The referee and tools/quality_scores.py then judge both engines the same way.

Saved in the output folder (keep it outside the repo):
    runs/<setup>__<engine>__w<workers>.json   one solve: the result (sched,
                                              unscheduledGames, status, ...),
                                              the timed log, the settings
    summary.json, summary.md                  the scores of every run

Scores per run: those of tools/quality_scores.py (placed, unplaced, referee
breaks by rule, blank team-days, short rest, venue changes, teams with no
group game at the main venue), plus
    other_breaks            referee breaks besides the known bracket problems
                            (story 3.8), see other_breaks()
    wall_s                  wall-clock seconds for the whole solve
    full_at_s               when every game was first placed (see below)
    strict_blank_team_days  days a team might not play: it has no game by
                            name and some place it could finish in its group
                            has no game that day (quality_scores counts a day
                            as covered if ANY playoff game it could reach is on
                            that day)
    training_games          training games added after the solve
    finals_at_target        FINAL games on the last day at the target time
    without_training        venue changes, short rest and blank team-days
                            with the post-solve training games left out
    best_at_s               combined model only: when its final answer was found
                            (it then runs on to the limit unless it proves
                            that answer optimal)
For the combined model the scores are also taken on the model's own schedule
before the post-solve step (rotation and training games): `model_only`.

full_at_s: for the combined model, the first solution with every game placed
(from the solver's solution callback). Today's engine has no such hook and
no early stop: it is the time it returned, if every game was placed.

Usage (from the repo root):
    python tools/trial_compare.py --out <folder>                 # run what is missing, then score
    python tools/trial_compare.py --out <folder> --rescore-only  # score the saved runs only
    python tools/trial_compare.py --out <new> --refinish <old>   # combined runs: keep the old
                                                                 # solve, re-run only the steps
                                                                 # after it (scheduler.py changed
                                                                 # there, not in the solve)
Options: --setups a,b  --engines today,combined  --workers 2,8  --seed 7
         --combined-time 300 (wall seconds, whole solve)
         --today-time 300 (scheduler's own time_limit, per solver call)
"""
import argparse
import json
import os
import pathlib
import subprocess
import sys
import time
from collections import defaultdict

ROOT = pathlib.Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'tools'
for p in (str(ROOT), str(TOOLS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import quality_scores as Q  # noqa: E402

SETUPS = ['awkward-a', 'awkward-b', 'awkward-c', 'sample-default', 'june-2026', 'march-2027-planned']
ENGINES = ['today', 'combined']
WORKERS = [2, 8]
TODAY_KEY_LINES = ('Phase 1 status', 'Phase 2 status', 'Iteration', 'Done', 'Exhausted', 'bailing',
                   'became infeasible', 'Infeasible')


class _Tee:
    """Copies stdout and keeps each line with its time since the start."""

    def __init__(self, real, t0):
        self.real, self.t0, self.lines = real, t0, []

    def write(self, txt):
        self.real.write(txt)
        for line in txt.splitlines():
            if line.strip():
                self.lines.append([round(time.time() - self.t0, 2), line])

    def flush(self):
        self.real.flush()


def run_path(out, setup, engine, workers):
    return out / 'runs' / ('%s__%s__w%d.json' % (setup, engine, workers))


def run_one(setup, engine, workers, seed, limit, out):
    """One solve in this process; writes the run file."""
    import ortools
    cfg = Q.load(setup)
    t0 = time.time()
    tee = _Tee(sys.stdout, t0)
    sys.stdout = tee
    try:
        if engine == 'today':
            import scheduler
            res = scheduler.solve_schedule(dict(cfg, solverSettings={'randomSeed': seed, 'numWorkers': workers}),
                                           time_limit=limit)
        else:
            import trial_combined_model
            res = trial_combined_model.solve_combined(cfg, time_limit=limit, workers=workers, seed=seed)
    finally:
        sys.stdout = tee.real
    run = {
        'setup': setup, 'engine': engine, 'workers': workers, 'seed': seed, 'time_limit': limit,
        'wall_s': round(time.time() - t0, 2), 'log': tee.lines, 'result': res,
        'host': {'cpu_count': os.cpu_count(), 'ortools': ortools.__version__, 'python': sys.version.split()[0]},
    }
    path = run_path(out, setup, engine, workers)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(run, indent=1), encoding='utf-8')


def refinish_one(setup, src, path):
    """Saves a combined run from an older folder again, with the steps after
    the solve re-run by this scheduler.py on the model's own schedule. The
    solve is not repeated: times and model scores stay those of the old run."""
    import trial_combined_model
    run = json.loads(src.read_text(encoding='utf-8'))
    res = run['result']
    if (res.get('trial') or {}).get('model_only'):
        t0 = time.time()
        run['result'] = trial_combined_model.refinish(Q.load(setup), res)
        run['refinished'] = {'from': str(src), 'seconds': round(time.time() - t0, 2)}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(run, indent=1), encoding='utf-8')


# ── extra scores ──────────────────────────────────────────────────────────────

def strict_blank_team_days(cfg, sched):
    """Team-days where the team might not play (strict rule, see the module notes)."""
    import referee
    setup = referee.Setup(cfg)
    games, _ = referee._games(sched or {})
    tokens = referee._resolve_sides(games, setup, [])
    named = defaultdict(set)
    chains = defaultdict(lambda: defaultdict(list))     # (div, letter, rank) -> day -> [chain]
    for g in games:
        if not isinstance(g['day'], int):
            continue
        for tok in tokens.get(g['id'], []):
            if tok[0] == 'team':
                named[g['div'], tok[1]].add(g['day'])
            else:
                chains[g['div'], tok[1], tok[2]][g['day']].append(tok[3])

    def surely_plays(div, letter, rank, day):
        cs = chains.get((div, letter, rank), {}).get(day, [])
        if any(len(c) == 0 for c in cs):
            return True                                   # its first playoff game is that day
        outcomes = defaultdict(set)
        for c in cs:
            if len(c) == 1:
                outcomes[c[0][1]].add(c[0][0])
        return any(o >= {'W', 'L'} for o in outcomes.values())   # win or lose, it plays again that day

    blank = 0
    for (div, letter), members in setup.groups.items():
        for team in members:
            for d in range(setup.n_days):
                if d in named[div, team]:
                    continue
                if all(surely_plays(div, letter, r, d) for r in range(1, len(members) + 1)):
                    continue
                blank += 1
    return blank


def finals_at_target(cfg, sched):
    """(FINAL games on the last day at the target time, FINAL games placed)."""
    import referee
    sf = cfg.get('setupFields') or {}
    parts = [p.strip() for p in (sf.get('finalTimes') or '17:30').split(',') if p.strip()]
    target = max(referee.to_min(p) for p in parts) if parts else 1050
    last = referee.Setup(cfg).n_days - 1
    games, _ = referee._games(sched or {})
    finals = [g for g in games if g['kind'] == 'playoff' and g['lbl'].upper() == 'FINAL']
    return sum(1 for g in finals if g['day'] == last and g['start'] == target), len(finals)


def other_breaks(cfg, sched, unplaced):
    """Referee breaks besides the known bracket problems (story 3.8), by rule.

    Known bracket problems: every `bracket_shape` break, and what the duplicate
    semi-final of two-group divisions causes (SF 1 and SF 2 both name the two
    group winners, so one team is in both). The second game of each such pair
    is dropped before the referee checks again.
    """
    import copy
    import referee
    sched = copy.deepcopy(sched or {})
    seen = set()
    for day in sched.get('gameDays') or []:
        for dv in day.get('divs') or []:
            for gv in (dv.get('groups') or {}).values():
                keep = []
                for g in gv.get('games') or []:
                    lbl = (g.get('lbl') or '').upper()
                    if lbl.startswith('SF') and ' Group ' in (g.get('t1') or ''):
                        key = (dv.get('name'), g.get('bracket'), frozenset((g.get('t1'), g.get('t2'))))
                        if key in seen:
                            continue
                        seen.add(key)
                    keep.append(g)
                gv['games'] = keep
    report = referee.check(cfg, sched, unplaced)
    counts = defaultdict(int)
    for b in report['breaks']:
        if b['rule'] != 'bracket_shape':
            counts[b['rule']] += 1
    return dict(counts), [b['message'] for b in report['breaks'] if b['rule'] != 'bracket_shape']


def full_at(run, cfg):
    res = run['result']
    if res.get('error') or res.get('unscheduledGames'):
        return None
    if run['engine'] == 'today':
        done = [t for t, line in run['log'] if 'Done:' in line]
        return done[0] if done else None
    import scheduler
    ctx = scheduler._build_context(cfg)
    n_rr, n_po = len(ctx['rr_matchups']), len(ctx['po_games'])
    first = (res.get('trial') or {}).get('attempts', [{}])[0]
    for row in first.get('progress', []):
        if row['rr'] == n_rr and row['po'] == n_po:
            return round(first.get('solve_start_s', 0) + row['t'], 2)
    return None


def score(cfg, run):
    res = run['result']
    sched = res.get('sched') or {}
    s = Q.scores(cfg, res)
    hit, n_finals = finals_at_target(cfg, sched)
    s.update({
        'setup': run['setup'], 'engine': run['engine'], 'workers': run['workers'],
        'error': res.get('error'), 'killed': run.get('killed', False),
        'wall_s': run['wall_s'], 'full_at_s': full_at(run, cfg),
        'strict_blank_team_days': strict_blank_team_days(cfg, sched),
        'training_games': len(sched.get('trainingGames') or []),
        'blank_warnings': len(sched.get('noBlankDayWarnings') or []),
        'finals_at_target': hit, 'finals_placed': n_finals,
    })
    s['other_breaks_by_rule'], s['other_break_messages'] = other_breaks(cfg, sched, res.get('unscheduledGames'))
    bare = Q.scores(cfg, dict(res, sched=dict(sched, trainingGames=[])))
    s['without_training'] = {k: bare[k] for k in ('venue_changes', 'short_rest', 'blank_team_days')}
    s['other_breaks'] = sum(s['other_breaks_by_rule'].values())
    trial = res.get('trial')
    if trial:
        last = trial.get('attempts', [{}])[-1]
        if last.get('progress'):
            s['best_at_s'] = round(last.get('solve_start_s', 0) + last['progress'][-1]['t'], 2)
        s['cp_status'] = trial.get('cp_status')
        s['mode'] = trial.get('mode')
        s['attempts'] = [{k: a.get(k) for k in ('mode', 'cp_status', 'build_s', 'solve_s', 'n_vars',
                                                 'n_constraints', 'blank_slacks', 'objective', 'bound')}
                         for a in trial.get('attempts', [])]
        if trial.get('model_only'):
            mo = Q.scores(cfg, trial['model_only'])
            mo['strict_blank_team_days'] = strict_blank_team_days(cfg, trial['model_only'].get('sched'))
            mo['other_breaks_by_rule'], mo['other_break_messages'] = other_breaks(
                cfg, trial['model_only'].get('sched'), trial['model_only'].get('unscheduledGames'))
            mo['other_breaks'] = sum(mo['other_breaks_by_rule'].values())
            s['model_only'] = mo
    else:
        s['timeline'] = [[t, line] for t, line in run['log'] if any(k in line for k in TODAY_KEY_LINES)]
        s['iterations'] = sum(1 for _t, line in run['log'] if 'Iteration' in line and 'done in' in line)
    return s


# ── table ─────────────────────────────────────────────────────────────────────

COLUMNS = [('setup', 'Setup'), ('engine', 'Engine'), ('workers', 'Workers'), ('status', 'Status'),
           ('wall_s', 'Wall s'), ('full_at_s', 'All placed at s'), ('placed', 'Placed'),
           ('unplaced', 'Unplaced'), ('breaks', 'Breaks'), ('other_breaks', 'Other breaks'),
           ('blank_team_days', 'Blank team-days'),
           ('strict_blank_team_days', 'Strict blank'), ('short_rest', 'Short rest'),
           ('venue_changes', 'Venue changes'), ('no_main_venue', 'No main venue'),
           ('training_games', 'Training games'), ('finals_at_target', 'Finals at target')]


def _cell(row, key):
    v = row.get(key)
    if key == 'status':
        v = row.get('cp_status') or v
        if row.get('mode') == 'place-what-fits':
            v = '%s (place what fits)' % v
    if key == 'finals_at_target':
        return '%s of %s' % (v, row.get('finals_placed'))
    if key == 'breaks' and row.get('breaks_by_rule'):
        return '%s (%s)' % (v, ', '.join('%s %d' % kv for kv in sorted(row['breaks_by_rule'].items())))
    if key == 'other_breaks' and row.get('other_breaks_by_rule'):
        return '%s (%s)' % (v, ', '.join('%s %d' % kv for kv in sorted(row['other_breaks_by_rule'].items())))
    if isinstance(v, float):
        return '%.0f' % v
    return '-' if v is None else str(v)


def table(rows):
    out = ['| ' + ' | '.join(t for _k, t in COLUMNS) + ' |', '|' + ' --- |' * len(COLUMNS)]
    for r in rows:
        out.append('| ' + ' | '.join(_cell(r, k) for k, _t in COLUMNS) + ' |')
    return '\n'.join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--out', required=True, help='output folder (outside the repo)')
    ap.add_argument('--setups', default=','.join(SETUPS))
    ap.add_argument('--engines', default=','.join(ENGINES))
    ap.add_argument('--workers', default=','.join(map(str, WORKERS)))
    ap.add_argument('--seed', type=int, default=7)
    ap.add_argument('--combined-time', type=float, default=300)
    ap.add_argument('--today-time', type=float, default=300)
    ap.add_argument('--rescore-only', action='store_true')
    ap.add_argument('--force', action='store_true', help='solve again even if a run file exists')
    ap.add_argument('--refinish', metavar='FOLDER',
                    help='combined runs: take the saved solve from this older output folder and only '
                         're-run the steps after the solve (see refinish_one)')
    ap.add_argument('--one', nargs=3, metavar=('SETUP', 'ENGINE', 'WORKERS'), help=argparse.SUPPRESS)
    ap.add_argument('--limit', type=float, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    out = pathlib.Path(args.out)

    if args.one:
        setup, engine, workers = args.one
        run_one(setup, engine, int(workers), args.seed, args.limit, out)
        return 0

    plan = [(s, e, int(w)) for s in args.setups.split(',') for e in args.engines.split(',')
            for w in args.workers.split(',')]
    rows = []
    for setup, engine, workers in plan:
        path = run_path(out, setup, engine, workers)
        limit = args.combined_time if engine == 'combined' else args.today_time
        src = run_path(pathlib.Path(args.refinish), setup, engine, workers) if args.refinish else None
        if (engine == 'combined' and src is not None and src.exists() and not args.rescore_only
                and (args.force or not path.exists())):
            print('[%s] re-running the steps after the solve on %s' % (time.strftime('%H:%M:%S'), src), flush=True)
            refinish_one(setup, src, path)
        elif not args.rescore_only and (args.force or not path.exists()):
            # Today's engine may call the solver up to 2 x MAX_ITERATIONS times.
            cap = limit + 900 if engine == 'combined' else 8 * limit + 900
            print('[%s] solving %s / %s / %d workers (limit %.0f s)' % (
                time.strftime('%H:%M:%S'), setup, engine, workers, limit), flush=True)
            cmd = [sys.executable, '-B', str(pathlib.Path(__file__).resolve()), '--one', setup, engine,
                   str(workers), '--seed', str(args.seed), '--limit', str(limit), '--out', str(out)]
            log_path = out / 'logs' / ('%s__%s__w%d.log' % (setup, engine, workers))
            log_path.parent.mkdir(parents=True, exist_ok=True)
            t0 = time.time()
            with open(log_path, 'w', encoding='utf-8') as log:
                try:
                    subprocess.run(cmd, cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT, timeout=cap)
                except subprocess.TimeoutExpired:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(json.dumps({
                        'setup': setup, 'engine': engine, 'workers': workers, 'seed': args.seed,
                        'time_limit': limit, 'wall_s': round(time.time() - t0, 2), 'killed': True, 'log': [],
                        'result': {'error': 'killed after %.0f s' % cap, 'status': 'KILLED'}}), encoding='utf-8')
            print('    done in %.0f s' % (time.time() - t0), flush=True)
        if not path.exists():
            print('    no run file for %s / %s / %d (see the log)' % (setup, engine, workers), flush=True)
            continue
        run = json.loads(path.read_text(encoding='utf-8'))
        rows.append(score(Q.load(setup), run))
    out.mkdir(parents=True, exist_ok=True)
    (out / 'summary.json').write_text(json.dumps(rows, indent=1), encoding='utf-8')
    md = table(rows)
    (out / 'summary.md').write_text(md + '\n', encoding='utf-8')
    print(md)
    return 0


if __name__ == '__main__':
    sys.exit(main())
