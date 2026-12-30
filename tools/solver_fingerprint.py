"""Fingerprints of what the solver is sent.

For a setup, the fingerprint is the SHA-256 of the exact CP-SAT model the
solver builds: phase 1 (group games) and, for small setups, phase 2
(playoffs). If a change to the code leaves the fingerprint identical, it
provably did not change what the solver is asked to do.

Usage (from the repo root):
    python tools/solver_fingerprint.py            # compare with the baseline
    python tools/solver_fingerprint.py --update   # write a new baseline
    python tools/solver_fingerprint.py --save-phase1 --update   # also re-save phase 1 results

The baseline is tests/fixtures/fingerprints.json. Update it only in a pull
request that is meant to change the engine, and say why in that pull request.

Phase 2 is built from a phase 1 result. The solver's search is not
bit-identical across operating systems, so phase 2 is fingerprinted from a
saved phase 1 result (tests/fixtures/phase1-results/<setup>.json) for the
setups in PHASE2. `--save-phase1` writes those files; redo it only when the
shape of the phase 1 result changes.
"""
import hashlib
import json
import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
FIXTURES = ROOT / 'tests' / 'fixtures'
BASELINE = FIXTURES / 'fingerprints.json'
PHASE1_RESULTS = FIXTURES / 'phase1-results'
PHASE2 = ('awkward-a', 'awkward-b', 'no-main-venue', 'venue-rest-off')
REPEATABLE = {'randomSeed': 7, 'numWorkers': 1, 'deterministicTime': 5}   # only for --save-phase1


class _Stop(Exception):
    pass


def _load(name):
    with open(FIXTURES / (name + '.config.json'), encoding='utf-8') as f:
        cfg = json.load(f)
    cfg.pop('_about', None)
    return cfg


def fixture_names():
    return sorted(p.name[: -len('.config.json')] for p in FIXTURES.glob('*.config.json'))


def _spy_solve(hashes, stop_after):
    """Replace CpSolver.solve with a version that records the model's hash."""
    from ortools.sat.python import cp_model
    real_solve = cp_model.CpSolver.solve

    def spy(self, model, *args, **kwargs):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'model.pb')
            model.export_to_file(path)
            with open(path, 'rb') as f:
                hashes.append(hashlib.sha256(f.read()).hexdigest())
        if len(hashes) >= stop_after:
            raise _Stop()
        return real_solve(self, model, *args, **kwargs)

    cp_model.CpSolver.solve = spy
    return lambda: setattr(cp_model.CpSolver, 'solve', real_solve)


def _scheduler():
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import scheduler
    return scheduler


def fingerprint(config):
    """SHA-256 of the phase 1 (group games) model. Nothing is solved."""
    scheduler = _scheduler()
    hashes = []
    restore = _spy_solve(hashes, 1)
    try:
        scheduler.solve_schedule(config, time_limit=600)
    except _Stop:
        pass
    finally:
        restore()
    return hashes[0] if hashes else None


def fingerprint_phase2(config, phase1):
    """SHA-256 of the phase 2 (playoffs) model built from a saved phase 1 result."""
    scheduler = _scheduler()
    ctx = scheduler._build_context(config)
    occupied = {tuple(x) for x in phase1['rr_occupied']}
    hashes = []
    restore = _spy_solve(hashes, 1)
    try:
        scheduler._solve_phase2(ctx, phase1['rr_result'], occupied, 600, set(), hints=None)
    except _Stop:
        pass
    finally:
        restore()
    return hashes[0] if hashes else None


def save_phase1(name):
    """Solve phase 1 repeatably once and save its result for phase 2 fingerprints."""
    scheduler = _scheduler()
    captured = {}

    def capture(ctx, rr_result, rr_occupied, *args, **kwargs):
        captured['rr_result'] = rr_result
        captured['rr_occupied'] = sorted(list(x) for x in rr_occupied)
        raise _Stop()

    real = scheduler._solve_phase2
    scheduler._solve_phase2 = capture
    try:
        scheduler.solve_schedule(dict(_load(name), solverSettings=REPEATABLE), time_limit=600)
    except _Stop:
        pass
    finally:
        scheduler._solve_phase2 = real
    PHASE1_RESULTS.mkdir(exist_ok=True)
    with open(PHASE1_RESULTS / (name + '.json'), 'w', encoding='utf-8') as f:
        json.dump(captured, f, indent=0, sort_keys=True)
        f.write(chr(10))


def load_phase1(name):
    with open(PHASE1_RESULTS / (name + '.json'), encoding='utf-8') as f:
        return json.load(f)


def ortools_version():
    import ortools
    return ortools.__version__


def compute_all():
    out = {}
    for name in fixture_names():
        cfg = _load(name)
        out[name] = {'phase1': fingerprint(cfg)}
        if name in PHASE2:
            out[name]['phase2'] = fingerprint_phase2(cfg, load_phase1(name))
    return out


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if '--save-phase1' in args:
        for name in PHASE2:
            save_phase1(name)
            print('Saved phase 1 result for %s' % name)
    current = {'ortools': ortools_version(), 'fixtures': compute_all()}
    if '--update' in args:
        with open(BASELINE, 'w', encoding='utf-8', newline='\n') as f:
            json.dump(current, f, indent=1, sort_keys=True)
            f.write('\n')
        print('Wrote %s' % BASELINE)
        return 0
    with open(BASELINE, encoding='utf-8') as f:
        base = json.load(f)
    changed = [n for n in sorted(set(base['fixtures']) | set(current['fixtures']))
               if base['fixtures'].get(n) != current['fixtures'].get(n)]
    print('OR-Tools %s (baseline %s)' % (current['ortools'], base.get('ortools')))
    for n in sorted(current['fixtures']):
        print('  %-20s %s' % (n, 'CHANGED' if n in changed else 'same'))
    return 1 if changed else 0


if __name__ == '__main__':
    sys.exit(main())
