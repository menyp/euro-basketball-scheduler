"""Story 2.1: repeatable test solves.

With `solverSettings` (fixed seed, one worker, a work budget in CP-SAT's
deterministic time) the same setup must give the same schedule every time,
in the same process and in fresh processes with different Python hash seeds.
Without `solverSettings`, real solves keep exactly the settings they had.
"""
import json
import os
import pathlib
import subprocess
import sys

import pytest

import scheduler
from helpers import make_config, make_division

ROOT = pathlib.Path(__file__).resolve().parents[2]
SETTINGS = {"randomSeed": 7, "numWorkers": 1, "deterministicTime": 2}


def _config(**extra):
    # Two divisions with two groups each, so the run covers group games,
    # semi-finals with placeholders and placing games.
    return make_config(
        [make_division("U14 BOYS", [4, 4]), make_division("U12 MIXED", [3, 3])],
        setup={"nDays": 3},
        **extra,
    )


def canonical(result):
    """Every placed game and training game as sorted tuples, plus anything unplaced."""
    sched = result.get("sched") or {}
    rows = []
    for di, day in enumerate(sched.get("gameDays", [])):
        for d in day.get("divs", []):
            for gk, grp in (d.get("groups") or {}).items():
                for g in grp.get("games", []):
                    rows.append((di, g.get("time"), g.get("court"), d.get("name"), gk,
                                 g.get("t1"), g.get("t2")))
            for g in d.get("games") or []:
                rows.append((di, g.get("time"), g.get("court"), d.get("name"), g.get("lbl", ""),
                             g.get("t1"), g.get("t2")))
    for tg in sched.get("trainingGames") or []:
        rows.append((tg.get("day"), tg.get("time"), tg.get("court"), tg.get("divName"), "TRAINING",
                     tg.get("t1"), tg.get("t2")))
    unplaced = sorted(json.dumps(u, sort_keys=True) for u in result.get("unscheduledGames") or [])
    return {"games": sorted(rows, key=lambda r: tuple(str(x) for x in r)), "unplaced": unplaced}


def _solve_in_fresh_process(config, hash_seed, tmp_path):
    cfg_file = tmp_path / ("config_%s.json" % hash_seed)
    cfg_file.write_text(json.dumps(config), encoding="utf-8")
    code = (
        "import json, sys\n"
        "sys.path.insert(0, %r)\n"
        "sys.path.insert(0, %r)\n"
        "from scheduler import solve_schedule\n"
        "from test_repeatable_solve import canonical\n"
        "cfg = json.load(open(%r, encoding='utf-8'))\n"
        "print(json.dumps(canonical(solve_schedule(cfg, time_limit=300))))\n"
    ) % (str(ROOT), str(ROOT / "tests" / "python"), str(cfg_file))
    env = dict(os.environ, PYTHONHASHSEED=str(hash_seed))
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         env=env, timeout=600, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.mark.slow
def test_same_setup_same_schedule_in_one_process():
    cfg = _config(solverSettings=SETTINGS)
    first = canonical(scheduler.solve_schedule(cfg, time_limit=300))
    second = canonical(scheduler.solve_schedule(cfg, time_limit=300))
    assert first["games"], "the solve placed no games"
    assert first == second


@pytest.mark.slow
def test_same_schedule_across_processes_and_hash_seeds(tmp_path):
    cfg = _config(solverSettings=SETTINGS)
    here = json.loads(json.dumps(canonical(scheduler.solve_schedule(cfg, time_limit=300))))
    a = _solve_in_fresh_process(cfg, 1, tmp_path)
    b = _solve_in_fresh_process(cfg, 2, tmp_path)
    assert a == b
    assert a == here


class _StopSolve(Exception):
    pass


def _capture_params(monkeypatch, cfg):
    """Run solve_schedule up to the first CP-SAT call and return its parameters."""
    seen = []

    def fake_solve(self, model, *args, **kwargs):
        seen.append(self.parameters)
        raise _StopSolve()

    monkeypatch.setattr(scheduler.cp_model.CpSolver, "solve", fake_solve)
    try:
        scheduler.solve_schedule(cfg, time_limit=42)
    except _StopSolve:
        pass
    assert seen, "the solver was never called"
    return seen[0]


def test_real_solves_keep_their_settings(monkeypatch):
    p = _capture_params(monkeypatch, _config())
    assert p.max_time_in_seconds == 42
    assert p.num_workers == min(16, os.cpu_count() or 8)
    assert p.random_seed == scheduler.cp_model.CpSolver().parameters.random_seed
    assert p.max_deterministic_time == scheduler.cp_model.CpSolver().parameters.max_deterministic_time


def test_solver_settings_are_applied(monkeypatch):
    p = _capture_params(monkeypatch, _config(solverSettings=SETTINGS))
    assert p.max_time_in_seconds == 42
    assert p.num_workers == 1
    assert p.random_seed == 7
    assert p.max_deterministic_time == 2
