"""Fingerprints of what the solver is sent.

For a setup, the fingerprint is the SHA-256 of the exact CP-SAT model the
solver builds: phase 1 (group games) and, for small setups, phase 2
(playoffs). If a change to the code leaves the fingerprint identical, it
provably did not change what the solver is asked to do.

Usage (from the repo root):
    python tools/solver_fingerprint.py            # compare with the baseline
    python tools/solver_fingerprint.py --update   # write a new baseline

The baseline is tests/fixtures/fingerprints.json. Update it only in a pull
request that is meant to change the engine, and say why in that pull request.

Phase 2 is built from the phase 1 result, so it needs a repeatable phase 1
(the solverSettings of story 2.1). It is taken for the setups in PHASE2 only,
because it means solving phase 1 first.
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
PHASE2 = ('awkward-a', 'awkward-b')
REPEATABLE = {'randomSeed': 7, 'numWorkers': 1, 'deterministicTime': 5}


class _Stop(Exception):
    pass


def _load(name):
    with open(FIXTURES / (name + '.config.json'), encoding='utf-8') as f:
        cfg = json.load(f)
    cfg.pop('_about', None)
    return cfg


def fixture_names():
    return sorted(p.name[: -len('.config.json')] for p in FIXTURES.glob('*.config.json'))


def fingerprint(config, phases=1):
    """SHA-256 of the solver model for the first `phases` solve calls."""
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    import scheduler
    from ortools.sat.python import cp_model

    hashes = []
    real_solve = cp_model.CpSolver.solve

    def spy(self, model, *args, **kwargs):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'model.pb')
            model.export_to_file(path)
            with open(path, 'rb') as f:
                hashes.append(hashlib.sha256(f.read()).hexdigest())
        if len(hashes) >= phases:
            raise _Stop()
        return real_solve(self, model, *args, **kwargs)

    cfg = dict(config)
    if phases > 1:
        cfg['solverSettings'] = REPEATABLE
    cp_model.CpSolver.solve = spy
    try:
        scheduler.solve_schedule(cfg, time_limit=600)
    except _Stop:
        pass
    finally:
        cp_model.CpSolver.solve = real_solve
    return hashes


def ortools_version():
    import ortools
    return ortools.__version__


def compute_all():
    out = {}
    for name in fixture_names():
        phases = 2 if name in PHASE2 else 1
        hashes = fingerprint(_load(name), phases)
        out[name] = {'phase1': hashes[0] if hashes else None}
        if phases == 2:
            out[name]['phase2'] = hashes[1] if len(hashes) > 1 else None
    return out


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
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
