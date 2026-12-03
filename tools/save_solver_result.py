"""Save a solver result for a test setup, exactly as /api/generate returns it.

The page tests (tests/flow-tests.js) and the server tests load these saved
results, so they test real solver output without solving.

Usage (from the repo root):
    python tools/save_solver_result.py awkward-a

Writes tests/fixtures/results/<setup>.result.json. The solve is repeatable
(fixed seed, one worker, a fixed work budget), so rerunning it on the same
machine gives the same file. Redo it only when the shape of the result
changes, and say why in the pull request.
"""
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


def save(name):
    import scheduler
    result = scheduler.solve_schedule(dict(load(name), solverSettings=SETTINGS), time_limit=600)
    if 'error' in result:
        raise SystemExit('%s: the solver returned an error: %s' % (name, result['error']))
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / (name + '.result.json')
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        json.dump(result, f, indent=1, sort_keys=True)
        f.write('\n')
    return path


def main(argv=None):
    names = (sys.argv[1:] if argv is None else argv) or list(SAVED)
    for name in names:
        print('Wrote %s' % save(name))
    return 0


if __name__ == '__main__':
    sys.exit(main())
