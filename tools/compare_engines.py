"""Today's engine against the new engine (V2.3a, #60) on every test setup.

For each setup, engine (`today` = scheduler.solve_schedule, `combined` =
combined_engine.solve_schedule), worker count and seed, one solve runs in its
own process, one at a time (solves compete for the processor). The referee and
tools/quality_scores.py judge both engines the same way.

Both engines are stopped the way the organiser stops them in the app (#47): a
"patient organiser" presses "Use the best so far" when a solver step has found
no better schedule for --patience seconds. Each solver step also ends after
--limit seconds (today's engine has up to two steps per round, the new engine
counts its first plan and its full model as one). The app's own numbers are
15 minutes of patience and 50 minutes per step; shorter ones keep the machine
time reasonable.

Saved in the output folder (keep it outside the repo):
    runs/<setup>__<engine>__w<workers>__s<seed>.json   one solve: the result, timings
    summary.json, summary.md                          the scores of every run, and the
                                                      averages per setup, engine and cores

Scores per run: those of tools/quality_scores.py (placed, unplaced, referee
breaks, blank team-days, short rest, venue changes, teams without a main-venue
group game), plus
    unexpected      referee breaks besides honest unplaced games and the known
                    bracket problems of group layouts with no working bracket
                    (tools/nightly.py judge: the same rule the nightly run uses)
    wall_s          seconds for the whole solve
    all_placed_at_s when the organiser could first use a schedule with every
                    game placed: the progress bar's step had one ("Use the
                    best so far"). The new engine shows its step from the full
                    model's first plan, so this is later than
    engine_all_placed_at_s
                    when the engine itself first had every game placed (its
                    first plan; for today's engine the same as above)
    strict_blank    days a team might not play (tools/trial_compare.py)
    training_games  training games added after the solve
    finals_at_target FINAL games on the last day at the target time
    crashes         times the solve process ended without an answer (it is then
                    tried again, --retries)

Usage (from the repo root):
    python tools/compare_engines.py --out <folder>                  # solve what is missing, then score
    python tools/compare_engines.py --out <folder> --rescore-only   # score the saved runs only
Options: --setups a,b  --engines today,combined  --workers 2,8  --seeds 7,11  --retries 1
         --limit 300 (seconds per solver step)  --patience 60 (seconds without a better schedule)
"""
import argparse
import json
import os
import pathlib
import statistics
import subprocess
import sys
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'tools'
for p in (str(ROOT), str(TOOLS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import quality_scores as Q  # noqa: E402
import nightly  # noqa: E402
import trial_compare as T  # noqa: E402
from solve_control import SolveControl  # noqa: E402

SETUPS = ['awkward-a', 'awkward-b', 'awkward-c', 'sample-default', 'june-2026', 'march-2027-planned',
          'no-main-venue', 'venue-rest-off']    # the last two: settings of #141 the new engine has not yet (#147)
ENGINES = ['today', 'combined']


class PatientOrganiser(SolveControl):
    """Presses "Use the best so far" after `patience` seconds without a better
    schedule in the running step, and notes when every game was first placed."""

    def __init__(self, patience, t0):
        super().__init__('compare')
        self.patience, self.t0 = patience, t0
        self.all_placed_at = None
        self.uses = 0
        self._last_seen = None
        self._done = threading.Event()
        threading.Thread(target=self._watch, daemon=True).start()

    def begin_step(self, step, solver, iteration=1, total=None):
        super().begin_step(step, solver, iteration=iteration, total=total)
        self._last_seen = time.time()

    def better(self, placed=None):
        self._last_seen = time.time()
        if (self.all_placed_at is None and self._step == 'playoffs' and self._total is not None
                and placed == self._total):
            self.all_placed_at = round(time.time() - self.t0, 2)
        return super().better(placed)

    def _watch(self):
        while not self._done.wait(0.5):
            if (self._solver is not None and self._found and not self._stop_requested
                    and time.time() - self._last_seen >= self.patience):
                if self.use_best():
                    self.uses += 1

    def close(self):
        self._done.set()


def run_path(out, setup, engine, workers, seed):
    return out / 'runs' / ('%s__%s__w%d__s%d.json' % (setup, engine, workers, seed))


def run_one(setup, engine, workers, seed, limit, patience, out):
    """One solve in this process; writes the run file."""
    import ortools
    cfg = Q.load(setup)
    t0 = time.time()
    organiser = PatientOrganiser(patience, t0)
    solve_cfg = dict(cfg, solverSettings={'randomSeed': seed, 'numWorkers': workers})
    try:
        if engine == 'today':
            import scheduler
            res = scheduler.solve_schedule(solve_cfg, time_limit=limit, control=organiser)
        else:
            import combined_engine
            res = combined_engine.solve_schedule(solve_cfg, time_limit=limit, control=organiser,
                                                 keep_model_only=True)
    finally:
        organiser.close()
    run = {
        'setup': setup, 'engine': engine, 'workers': workers, 'seed': seed, 'limit': limit,
        'patience': patience, 'wall_s': round(time.time() - t0, 2), 'all_placed_at_s': organiser.all_placed_at,
        'organiser_used_best': organiser.uses, 'result': res,
        'host': {'cpu_count': os.cpu_count(), 'ortools': ortools.__version__, 'python': sys.version.split()[0]},
    }
    path = run_path(out, setup, engine, workers, seed)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(run, indent=1), encoding='utf-8')


def score(cfg, run):
    res = run['result']
    sched = res.get('sched') or {}
    s = Q.scores(cfg, res)
    verdict = nightly.judge(cfg, res)
    hit, n_finals = T.finals_at_target(cfg, sched)
    s.update({
        'setup': run['setup'], 'engine': run['engine'], 'workers': run['workers'], 'seed': run['seed'],
        'error': res.get('error'), 'killed': run.get('killed', False), 'crashes': len(run.get('crashes') or []),
        'wall_s': run['wall_s'], 'all_placed_at_s': run.get('all_placed_at_s'),
        'engine_all_placed_at_s': ((res.get('solveInfo') or {}).get('all_placed_at_s')
                                   if run['engine'] == 'combined' else run.get('all_placed_at_s')),
        'unexpected': len(verdict['unexpected']), 'unexpected_messages': verdict['unexpected'][:20],
        'strict_blank': T.strict_blank_team_days(cfg, sched) if sched else None,
        'training_games': len(sched.get('trainingGames') or []),
        'blank_warnings': len(sched.get('noBlankDayWarnings') or []),
        'finals_at_target': hit, 'finals_placed': n_finals,
        'mode': (res.get('solveInfo') or {}).get('mode'),
    })
    if res.get('error'):
        s['status'] = 'no schedule (%s)' % res.get('status')
    return s


COLUMNS = [('setup', 'Setup'), ('engine', 'Engine'), ('workers', 'Cores'), ('seed', 'Seed'),
           ('status', 'Result'), ('wall_s', 'Time s'), ('engine_all_placed_at_s', 'Engine placed all at s'),
           ('all_placed_at_s', 'Ready to use at s'),
           ('placed', 'Placed'), ('unplaced', 'Not placed'), ('unexpected', 'Rule breaks'),
           ('blank_team_days', 'Blank team-days'), ('strict_blank', 'Strict blank'),
           ('short_rest', 'Short rest'), ('venue_changes', 'Venue changes'),
           ('no_main_venue', 'No main venue'), ('training_games', 'Training games'),
           ('finals_at_target', 'Finals at target')]


def _cell(row, key):
    v = row.get(key)
    if key == 'finals_at_target':
        return '%s of %s' % (v, row.get('finals_placed'))
    if key == 'status' and row.get('mode') == 'place-what-fits':
        return '%s (place what fits)' % v
    if isinstance(v, float):
        return '%.0f' % v
    return '-' if v is None else str(v)


def table(rows, columns=COLUMNS):
    out = ['| ' + ' | '.join(t for _k, t in columns) + ' |', '|' + ' --- |' * len(columns)]
    for r in rows:
        out.append('| ' + ' | '.join(_cell(r, k) for k, _t in columns) + ' |')
    return '\n'.join(out)


AVERAGED = ['crashes', 'wall_s', 'engine_all_placed_at_s', 'all_placed_at_s', 'placed', 'unplaced', 'unexpected',
            'blank_team_days', 'strict_blank', 'short_rest', 'venue_changes', 'no_main_venue', 'training_games',
            'finals_at_target']


def averages(rows):
    """One row per setup, engine and cores: the mean over the seeds (a run
    with no value, such as "never all placed", is left out of that mean and
    counted in `runs_all_placed`)."""
    groups = {}
    for r in rows:
        groups.setdefault((r['setup'], r['engine'], r['workers']), []).append(r)
    out = []
    for (setup, engine, workers), rs in groups.items():
        row = {'setup': setup, 'engine': engine, 'workers': workers, 'seed': '%d seeds' % len(rs),
               'status': ', '.join(sorted({str(r['status']) for r in rs})), 'mode': rs[0].get('mode'),
               'finals_placed': round(statistics.mean(r['finals_placed'] for r in rs), 1),
               'runs_all_placed': sum(1 for r in rs if r.get('all_placed_at_s') is not None)}
        for k in AVERAGED:
            vals = [r[k] for r in rs if r.get(k) is not None]
            row[k] = round(statistics.mean(vals), 1) if vals else None
        out.append(row)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--out', required=True, help='output folder (outside the repo)')
    ap.add_argument('--setups', default=','.join(SETUPS))
    ap.add_argument('--engines', default=','.join(ENGINES))
    ap.add_argument('--workers', default='2,8')
    ap.add_argument('--seeds', default='7,11')
    ap.add_argument('--limit', type=float, default=300, help='seconds per solver step')
    ap.add_argument('--patience', type=float, default=60, help='seconds without a better schedule')
    ap.add_argument('--rescore-only', action='store_true')
    ap.add_argument('--force', action='store_true', help='solve again even if a run file exists')
    ap.add_argument('--retries', type=int, default=1, help='tries again after a crash (recorded in the run)')
    ap.add_argument('--one', nargs=4, metavar=('SETUP', 'ENGINE', 'WORKERS', 'SEED'), help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    out = pathlib.Path(args.out)

    if args.one:
        setup, engine, workers, seed = args.one
        run_one(setup, engine, int(workers), int(seed), args.limit, args.patience, out)
        return 0

    plan = [(s, e, int(w), int(sd)) for s in args.setups.split(',') for w in args.workers.split(',')
            for sd in args.seeds.split(',') for e in args.engines.split(',')]
    rows = []
    for setup, engine, workers, seed in plan:
        path = run_path(out, setup, engine, workers, seed)
        if not args.rescore_only and (args.force or not path.exists()):
            # Today's engine may call the solver up to 2 x MAX_ITERATIONS times.
            cap = (8 if engine == 'today' else 1) * args.limit + 900
            print('[%s] solving %s / %s / %d cores / seed %d' % (time.strftime('%H:%M:%S'), setup, engine,
                                                                workers, seed), flush=True)
            cmd = [sys.executable, '-B', str(pathlib.Path(__file__).resolve()), '--one', setup, engine,
                   str(workers), str(seed), '--limit', str(args.limit), '--patience', str(args.patience),
                   '--out', str(out)]
            crashes = []
            for attempt in range(1 + args.retries):
                log_path = out / 'logs' / ('%s__try%d.log' % (path.stem, attempt + 1))
                log_path.parent.mkdir(parents=True, exist_ok=True)
                t0 = time.time()
                with open(log_path, 'w', encoding='utf-8') as log:
                    try:
                        code = subprocess.run(cmd, cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT,
                                              timeout=cap).returncode
                    except subprocess.TimeoutExpired:
                        path.write_text(json.dumps({
                            'setup': setup, 'engine': engine, 'workers': workers, 'seed': seed, 'limit': args.limit,
                            'wall_s': round(time.time() - t0, 2), 'killed': True,
                            'result': {'error': 'killed after %.0f s' % cap, 'status': 'KILLED'}}), encoding='utf-8')
                        code = None
                print('    done in %.0f s (exit %s)' % (time.time() - t0, code), flush=True)
                if path.exists():
                    break
                # The solve process ended without writing its answer (a crash):
                # recorded, then tried again.
                crashes.append({'exit': code, 'after_s': round(time.time() - t0, 2), 'log': log_path.name})
            if crashes:
                if path.exists():
                    run = json.loads(path.read_text(encoding='utf-8'))
                    run['crashes'] = crashes
                else:
                    run = {'setup': setup, 'engine': engine, 'workers': workers, 'seed': seed, 'limit': args.limit,
                           'wall_s': crashes[-1]['after_s'], 'crashes': crashes,
                           'result': {'error': 'the solve process ended without an answer', 'status': 'CRASHED'}}
                path.write_text(json.dumps(run, indent=1), encoding='utf-8')
        if not path.exists():
            print('    no run file for %s (see the log)' % path.stem, flush=True)
            continue
        rows.append(score(Q.load(setup), json.loads(path.read_text(encoding='utf-8'))))
    out.mkdir(parents=True, exist_ok=True)
    avg = averages(rows)
    (out / 'summary.json').write_text(json.dumps({'runs': rows, 'averages': avg}, indent=1), encoding='utf-8')
    md = '## Averages over the seeds\n\n' + table(avg) + '\n\n## Every run\n\n' + table(rows) + '\n'
    (out / 'summary.md').write_text(md, encoding='utf-8')
    print(md)
    return 0


if __name__ == '__main__':
    sys.exit(main())
