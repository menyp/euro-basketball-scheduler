"""Save a solver result for a test setup, exactly as /api/generate returns it.

The page tests (tests/flow-tests.js) and the server tests load these saved
results, so they test real solver output without solving.

Usage (from the repo root):
    python tools/save_solver_result.py awkward-a

Writes, in tests/fixtures/results/:
    <setup>.result.json   what /api/generate returned
    <setup>.phases.json   what the two solver phases returned, in order. The
                          server tests replay these instead of solving, so
                          everything around the solver (building the setup,
                          assembling the schedule, training games, blank-day
                          rotation, the API route) runs for real and fast.

The solve is repeatable (fixed seed, one worker, a fixed work budget), so
rerunning it on the same machine gives the same files. Redo it only when the
shape of the result changes, and say why in the pull request.
"""
import contextlib
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'tests' / 'fixtures'
RESULTS = FIXTURES / 'results'
SETTINGS = {'randomSeed': 7, 'numWorkers': 1, 'deterministicTime': 5}
SAVED = ('awkward-a',)

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def load(name):
    with open(FIXTURES / (name + '.config.json'), encoding='utf-8') as f:
        cfg = json.load(f)
    cfg.pop('_about', None)
    return cfg


def load_result(name):
    with open(RESULTS / (name + '.result.json'), encoding='utf-8') as f:
        return json.load(f)


def load_phases(name):
    with open(RESULTS / (name + '.phases.json'), encoding='utf-8') as f:
        return json.load(f)


def phase_outputs(name):
    """What each recorded solver phase returned, in order, as fresh objects."""
    return [_decode(rec) for rec in load_phases(name)]


def _encode(phase, out):
    """One phase's return value as plain JSON (sets and tuples become lists)."""
    if phase == 1:
        rr_result, rr_occupied, status, nbd = out
        rec = {'phase': 1, 'rr_result': rr_result, 'rr_occupied': sorted(list(x) for x in rr_occupied),
               'status': int(status), 'nbd_violations': nbd}
    else:
        po_result, blocked, status, placements = out
        rec = {'phase': 2, 'po_result': po_result, 'blocked': blocked, 'status': int(status),
               'po_placements': [[k, list(v)] for k, v in sorted(placements.items())]}
    return json.loads(json.dumps(rec))   # a copy, taken before the scheduler changes anything


def _decode(rec):
    rec = json.loads(json.dumps(rec))    # each replay gets fresh objects
    if rec['phase'] == 1:
        return (rec['rr_result'], {tuple(x) for x in rec['rr_occupied']}, rec['status'], rec['nbd_violations'])
    return (rec['po_result'], rec['blocked'], rec['status'], {k: tuple(v) for k, v in rec['po_placements']})


@contextlib.contextmanager
def replay(scheduler, records):
    """Make the scheduler's two solver phases return a recorded run, in order.

    Yields the list of records still unused. CP-SAT itself is switched off
    while replaying, so a test fails loudly if anything tries to solve.
    """
    from ortools.sat.python import cp_model
    queue = list(records)
    real = scheduler._solve_phase1, scheduler._solve_phase2, cp_model.CpSolver.solve

    def take(phase):
        assert queue, 'the solver was called more often than in the recorded run'
        rec = queue.pop(0)
        assert rec['phase'] == phase, 'recorded run had phase %s here, not %s' % (rec['phase'], phase)
        return _decode(rec)

    def no_solving(*args, **kwargs):
        raise AssertionError('CP-SAT was called while replaying a recorded run')

    scheduler._solve_phase1 = lambda *a, **k: take(1)
    scheduler._solve_phase2 = lambda *a, **k: take(2)
    cp_model.CpSolver.solve = no_solving
    try:
        yield queue
    finally:
        scheduler._solve_phase1, scheduler._solve_phase2, cp_model.CpSolver.solve = real


def save(name):
    import scheduler
    records = []
    real1, real2 = scheduler._solve_phase1, scheduler._solve_phase2

    def rec1(*a, **k):
        out = real1(*a, **k)
        records.append(_encode(1, out))
        return out

    def rec2(*a, **k):
        out = real2(*a, **k)
        records.append(_encode(2, out))
        return out

    scheduler._solve_phase1, scheduler._solve_phase2 = rec1, rec2
    try:
        result = scheduler.solve_schedule(dict(load(name), solverSettings=SETTINGS), time_limit=600)
    finally:
        scheduler._solve_phase1, scheduler._solve_phase2 = real1, real2
    if 'error' in result:
        raise SystemExit('%s: the solver returned an error: %s' % (name, result['error']))
    RESULTS.mkdir(exist_ok=True)
    paths = []
    for suffix, body in (('.result.json', result), ('.phases.json', records)):
        path = RESULTS / (name + suffix)
        with open(path, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(body, f, indent=1, sort_keys=True)
            f.write('\n')
        paths.append(path)
    return paths


def main(argv=None):
    names = (sys.argv[1:] if argv is None else argv) or list(SAVED)
    for name in names:
        for path in save(name):
            print('Wrote %s' % path)
    return 0


if __name__ == '__main__':
    sys.exit(main())
