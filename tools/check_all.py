"""Run every check CI runs, in one command.

Usage (from the repo root):
    python tools/check_all.py

Needs the dev dependencies once:
    pip install -r requirements-dev.txt
    cd tests && npm ci && cd ..

Runs, in order: the whole Python suite with coverage and its floor, the page
tests, the page lint and the Python lint. Prints a summary and exits with 1
if anything failed, so it can also be used before a commit.
"""
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TESTS = os.path.join(ROOT, 'tests')
COVERAGE_FLOOR = '57'  # keep in step with .github/workflows/ci.yml
PY_LINT_PATHS = ['app.py', 'scheduler.py', 'combined_engine.py', 'validator.py', 'rule_numbers.py', 'solve_control.py', 'tests/python']


def run(label, cmd, cwd):
    print('\n=== ' + label + ' ===', flush=True)
    try:
        code = subprocess.call(cmd, cwd=cwd)
    except FileNotFoundError as e:
        print('  could not start: ' + str(e))
        code = 127
    return label, code


def main():
    results = []
    npm = shutil.which('npm')
    has_ruff = subprocess.call([sys.executable, '-m', 'ruff', '--version'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0

    results.append(run('Python tests + coverage',
                       [sys.executable, '-m', 'pytest', '-m', 'slow or not slow', '--cov',
                        '--cov-report=term', '--cov-fail-under=' + COVERAGE_FLOOR], ROOT))
    if npm and os.path.isdir(os.path.join(TESTS, 'node_modules')):
        results.append(run('Page tests', [npm, 'test'], TESTS))
        results.append(run('Page lint', [npm, 'run', 'lint'], TESTS))
    else:
        print('\nPage tests and page lint skipped: run `npm ci` inside tests/ first.')
        results.append(('Page tests + page lint (not run)', 1))
    if has_ruff:
        results.append(run('Python lint', [sys.executable, '-m', 'ruff', 'check'] + PY_LINT_PATHS, ROOT))
    else:
        print('\nPython lint skipped: run `pip install -r requirements-dev.txt` first.')
        results.append(('Python lint (not run)', 1))

    print('\n=== Summary ===')
    for label, code in results:
        print('  ' + ('PASS' if code == 0 else 'FAIL') + '  ' + label)
    failed = [label for label, code in results if code != 0]
    print('\nAll checks passed.' if not failed else '\n' + str(len(failed)) + ' check(s) failed.')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
