"""Story 3.4 (#47): the organiser decides when a long solve stops.

The fast tests drive SolveControl with a fake clock and a fake solver, and the
server's endpoints with the test client. The slow tests run the real solver:
a control nobody answers changes nothing, and Stop, "Use it" and Cancel really
end the solve.
"""
import json
import pathlib
import threading
import time

import pytest

import app as app_module
import scheduler
from helpers import make_config, make_division
from solve_control import ASK_AFTER_SECONDS, SolveControl
from rule_numbers import ASK_AFTER_QUIET_MINUTES, SOLVER_STEP_MINUTES

ROOT = pathlib.Path(__file__).resolve().parents[2]
W = 900  # the wait before a question, in these tests' seconds


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeSolver:
    def __init__(self):
        self.stops = 0

    def stop_search(self):
        self.stops += 1


def _control(ask_after=W):
    clock = Clock()
    return SolveControl('r1', ask_after=ask_after, clock=clock), clock


def _start(step='group', total=None):
    control, clock = _control()
    solver = FakeSolver()
    control.begin_step(step, solver, total=total)
    return control, clock, solver


# ── The numbers ────────────────────────────────────────────────────────────

def test_the_owners_numbers():
    # Owner decision of 7 December 2026: ask after 15 quiet minutes; if nobody
    # answers, each step still ends after 50 minutes, as before.
    assert ASK_AFTER_QUIET_MINUTES == 15
    assert SOLVER_STEP_MINUTES == 50
    assert ASK_AFTER_SECONDS == 15 * 60
    assert app_module.SOLVER_STEP_SECONDS == 50 * 60


# ── When a question is raised ──────────────────────────────────────────────

def test_no_question_before_the_wait():
    control, clock, _ = _start()
    clock.t += W - 1
    assert control.snapshot()['question'] is None


def test_no_schedule_yet_after_the_wait():
    control, clock, _ = _start()
    clock.t += W
    snap = control.snapshot()
    assert snap['question'] == {'id': 1, 'kind': 'quiet'}
    assert snap['found'] is False
    assert snap['step'] == 'group'


def test_a_better_schedule_restarts_the_wait():
    control, clock, _ = _start()
    clock.t += 600
    control.better()
    clock.t += W - 1
    assert control.snapshot()['question'] is None
    clock.t += 1
    snap = control.snapshot()
    assert snap['question']['kind'] == 'quiet'
    assert snap['found'] is True
    assert snap['lastBetterAt'] == 600
    assert snap['elapsed'] == 600 + W


def test_the_same_question_is_not_raised_twice():
    control, clock, _ = _start()
    clock.t += W
    first = control.snapshot()['question']
    clock.t += W
    assert control.snapshot()['question'] == first


def test_a_better_schedule_withdraws_the_open_question():
    control, clock, _ = _start()
    clock.t += W
    assert control.snapshot()['question'] is not None
    clock.t += 30
    control.better()
    snap = control.snapshot()
    assert snap['question'] is None
    assert snap['withdrawn'] == 1
    clock.t += W
    assert control.snapshot()['question']['id'] == 2
    assert control.answer(1, keep=False) is False     # an answer to the old question
    assert control.snapshot()['stopping'] is False


def test_no_question_between_steps():
    control, clock, _ = _start()
    control.end_step()
    clock.t += 5 * W
    snap = control.snapshot()
    assert snap['question'] is None
    assert snap['step'] is None


def test_each_step_starts_its_own_wait():
    control, clock, solver = _start()
    clock.t += W
    control.snapshot()
    control.end_step()
    control.begin_step('playoffs', solver, total=10)
    clock.t += W - 1
    snap = control.snapshot()
    assert snap['question'] is None
    assert snap['step'] == 'playoffs'
    assert snap['total'] == 10
    assert snap['kept'] is False


# ── Keep improving ─────────────────────────────────────────────────────────

def test_keep_improving_asks_again_after_the_wait_and_counts_better_schedules():
    control, clock, solver = _start()
    control.better()
    clock.t += W
    q = control.snapshot()['question']
    assert control.answer(q['id'], keep=True) is True
    clock.t += 100
    control.better()
    control.better()          # better schedules after "keep" do not push the question back
    clock.t += W - 100
    snap = control.snapshot()
    assert snap['question'] == {'id': 2, 'kind': 'again'}
    assert snap['betterSinceKept'] == 2
    assert snap['keptAt'] == W
    assert solver.stops == 0


def test_keep_improving_with_nothing_better():
    control, clock, _ = _start()
    control.better()
    clock.t += W
    control.answer(control.snapshot()['question']['id'], keep=True)
    clock.t += W
    snap = control.snapshot()
    assert snap['question']['kind'] == 'again'
    assert snap['betterSinceKept'] == 0


def test_an_answer_to_a_withdrawn_question_does_nothing():
    control, clock, solver = _start()
    clock.t += W
    q = control.snapshot()['question']
    control.better()
    assert control.answer(q['id'], keep=False) is False
    assert solver.stops == 0
    assert control.snapshot()['stopping'] is False


# ── Use it, Stop, Cancel ───────────────────────────────────────────────────

def test_use_it_stops_the_solver():
    control, clock, solver = _start()
    control.better()
    clock.t += W
    assert control.answer(control.snapshot()['question']['id'], keep=False) is True
    assert solver.stops == 1
    snap = control.snapshot()
    assert snap['stopping'] is True
    assert snap['question'] is None
    assert control.better() is True        # the callback stops the search too
    control.end_step()
    assert control.last_step_stopped is True


def test_a_stop_is_repeated_until_the_solver_ends():
    # A stop asked for just before CP-SAT starts is not seen by it.
    control, clock, solver = _start()
    clock.t += W
    control.answer(control.snapshot()['question']['id'], keep=False)
    control.snapshot()
    control.snapshot()
    assert solver.stops == 3
    control.end_step()
    control.snapshot()
    assert solver.stops == 3


def test_a_step_nobody_stopped():
    control, clock, solver = _start()
    control.better()
    control.end_step()
    assert control.last_step_stopped is False
    control.begin_step('playoffs', solver)
    assert control.snapshot()['stopping'] is False


def test_the_stop_ends_with_its_step():
    control, clock, solver = _start()
    control.better()
    control.use_best()
    control.end_step()
    control.begin_step('playoffs', solver)
    assert control.last_step_stopped is False
    assert control.snapshot()['stopping'] is False


def test_use_the_best_so_far_needs_a_schedule():
    control, clock, solver = _start()
    assert control.use_best() is False
    assert solver.stops == 0
    control.better()
    assert control.use_best() is True
    assert solver.stops == 1


def test_cancel_stops_this_step_and_the_next():
    control, clock, solver = _start()
    assert control.cancel() is True
    assert solver.stops == 1
    assert control.cancelled is True
    control.end_step()
    control.begin_step('playoffs', solver)
    assert control.snapshot()['stopping'] is True
    assert solver.stops == 2


def test_the_playoff_count_is_reported():
    control, clock, _ = _start('playoffs', total=74)
    control.better(placed=70)
    snap = control.snapshot()
    assert (snap['placed'], snap['total']) == (70, 74)


# ── The scheduler's loop (the two solver steps faked) ──────────────────────

class FakeSteps:
    """Stands in for the two solver steps: each reports to the control the
    way _run_solver does, and does what the organiser does at that moment."""

    def __init__(self, monkeypatch, group=None, playoffs=None, group_status=None):
        from ortools.sat.python import cp_model
        self.calls = []
        self.group, self.playoffs = group, playoffs
        self.group_status = cp_model.FEASIBLE if group_status is None else group_status
        monkeypatch.setattr(scheduler, '_solve_phase1', self.phase1)
        monkeypatch.setattr(scheduler, '_solve_phase2', self.phase2)
        monkeypatch.setattr(scheduler, '_extract_conflict_cells', lambda *a: ({(0, 0, 0)}, set()))
        monkeypatch.setattr(scheduler, '_assemble_sched', lambda rr, po, unsched, ctx, config: {'unscheduled': unsched})
        monkeypatch.setattr(scheduler, '_finish', lambda assembled, ctx, config: {'sched': assembled})

    def _step(self, name, control, iteration, act):
        self.calls.append((name, iteration))
        control.begin_step(name, FakeSolver(), iteration=iteration)
        if act != 'none-found':
            control.better()
        if act == 'use':
            control.use_best()
        elif act == 'stop':
            control._question = {'id': 99, 'kind': 'quiet'}
            control.answer(99, keep=False)
        elif act == 'cancel':
            control.cancel()
        control.end_step()

    def phase1(self, ctx, forbidden, time_limit, hints=None, control=None, iteration=1):
        self._step('group', control, iteration, self.group)
        return [{'day': 0, 'slotIdx': 0, 'courtIdx': 0}], {(0, 0, 0)}, self.group_status, []

    def phase2(self, ctx, rr_result, rr_occupied, time_limit, po_excluded=None, hints=None,
               control=None, iteration=1):
        self._step('playoffs', control, iteration, self.playoffs)
        blocked = [{'divName': 'U14 BOYS', 'lbl': 'FINAL', 'type': 'Final'}]
        return [], blocked, 0, {}


@pytest.fixture
def mp():
    m = pytest.MonkeyPatch()
    yield m
    m.undo()


def test_with_a_blocked_playoff_game_nobody_answering_tries_another_round(mp):
    steps = FakeSteps(mp)
    scheduler.solve_schedule(_small_config(), control=SolveControl('r'))
    assert steps.calls[:3] == [('group', 1), ('playoffs', 1), ('group', 2)]


def test_use_this_schedule_in_the_playoffs_ends_the_rounds(mp):
    steps = FakeSteps(mp, playoffs='use')
    result = scheduler.solve_schedule(_small_config(), control=SolveControl('r'))
    assert steps.calls == [('group', 1), ('playoffs', 1)]
    assert len(result['sched']['unscheduled']) == 1   # the game it could not place is listed


def test_use_it_for_the_group_games_goes_on_to_the_playoffs(mp):
    steps = FakeSteps(mp, group='use', playoffs='use')
    result = scheduler.solve_schedule(_small_config(), control=SolveControl('r'))
    assert steps.calls == [('group', 1), ('playoffs', 1)]
    assert 'sched' in result


def test_cancel_during_the_group_games(mp):
    steps = FakeSteps(mp, group='cancel')
    result = scheduler.solve_schedule(_small_config(), control=SolveControl('r'))
    assert steps.calls == [('group', 1)]
    assert result.get('cancelled') is True and 'sched' not in result


def test_cancel_during_the_playoffs(mp):
    steps = FakeSteps(mp, playoffs='cancel')
    result = scheduler.solve_schedule(_small_config(), control=SolveControl('r'))
    assert steps.calls == [('group', 1), ('playoffs', 1)]
    assert result.get('cancelled') is True


def test_stop_before_any_group_schedule_says_so(mp):
    from ortools.sat.python import cp_model
    FakeSteps(mp, group='none-found', group_status=cp_model.UNKNOWN)
    mp.setattr(scheduler, '_solve_phase1', _stopped_phase1)
    result = scheduler.solve_schedule(_small_config(), control=SolveControl('r'))
    assert result['stoppedByUser'] is True
    assert result['status'] == 'UNKNOWN'


def _stopped_phase1(ctx, forbidden, time_limit, hints=None, control=None, iteration=1):
    from ortools.sat.python import cp_model
    control.begin_step('group', FakeSolver(), iteration=iteration)
    control._question = {'id': 1, 'kind': 'quiet'}
    control.answer(1, keep=False)
    control.end_step()
    return [], set(), cp_model.UNKNOWN, []


def test_time_running_out_is_not_a_stop(mp):
    from ortools.sat.python import cp_model

    def timed_out(ctx, forbidden, time_limit, hints=None, control=None, iteration=1):
        control.begin_step('group', FakeSolver(), iteration=iteration)
        control.end_step()
        return [], set(), cp_model.UNKNOWN, []

    mp.setattr(scheduler, '_solve_phase1', timed_out)
    result = scheduler.solve_schedule(_small_config(), control=SolveControl('r'))
    assert result['stoppedByUser'] is False


# ── The server ─────────────────────────────────────────────────────────────

@pytest.fixture
def client():
    app_module.app.config['TESTING'] = True
    return app_module.app.test_client()


@pytest.fixture
def running(monkeypatch):
    """A Generate the server knows about, with a fake clock and solver."""
    control, clock = _control()
    solver = FakeSolver()
    control.begin_step('group', solver)
    monkeypatch.setitem(app_module._runs, 'r1', control)
    return control, clock, solver


def test_progress_carries_the_run(client, running):
    control, clock, _ = running
    clock.t += W
    body = client.get('/api/progress?run=r1').get_json()
    assert body['control']['question'] == {'id': 1, 'kind': 'quiet'}
    assert 'control' not in client.get('/api/progress?run=other').get_json()
    assert 'control' not in client.get('/api/progress').get_json()


def test_answer_keep_and_use(client, running):
    control, clock, solver = running
    control.better()
    clock.t += W
    client.get('/api/progress?run=r1')
    r = client.post('/api/solve-control', json={'run': 'r1', 'action': 'keep', 'question': 1})
    assert r.status_code == 200 and r.get_json()['ok'] is True
    assert r.get_json()['control']['kept'] is True
    clock.t += W
    client.get('/api/progress?run=r1')
    r = client.post('/api/solve-control', json={'run': 'r1', 'action': 'use', 'question': 2})
    assert r.get_json()['ok'] is True
    assert solver.stops >= 1


def test_a_stale_answer_says_so(client, running):
    r = client.post('/api/solve-control', json={'run': 'r1', 'action': 'use', 'question': 5})
    assert r.status_code == 200 and r.get_json()['ok'] is False


def test_the_progress_bar_button(client, running):
    control, clock, solver = running
    control.better()
    r = client.post('/api/solve-control', json={'run': 'r1', 'action': 'use'})
    assert r.get_json()['ok'] is True
    assert solver.stops >= 1     # the answer's own state read repeats the stop


def test_cancel_through_the_server(client, running):
    control, _, solver = running
    r = client.post('/api/solve-control', json={'run': 'r1', 'action': 'cancel'})
    assert r.get_json()['ok'] is True
    assert control.cancelled is True and solver.stops >= 1


def test_unknown_run_or_action(client, running):
    r = client.post('/api/solve-control', json={'run': 'nope', 'action': 'use'})
    assert r.status_code == 404
    r = client.post('/api/solve-control', json={'run': 'r1', 'action': 'explode'})
    assert r.status_code == 400
    r = client.post('/api/solve-control', data='not json', content_type='text/plain')
    assert r.status_code == 404


def test_the_server_sets_the_time(client, monkeypatch):
    seen = []

    def fake_solve(config, time_limit, control=None):
        seen.append((time_limit, control, dict(app_module._runs)))
        return {'sched': {}}

    monkeypatch.setattr(app_module, 'solve_schedule', fake_solve)
    monkeypatch.setattr(app_module, 'check_result', lambda config, result: {'ok': True})
    client.post('/api/generate', json={'divisions': []})
    client.post('/api/generate', json={'divisions': [], 'solverTimeLimit': 99999})
    client.post('/api/generate', json={'divisions': [], 'solverTimeLimit': 15})
    client.post('/api/generate?run=abc', json={'divisions': []})
    assert [s[0] for s in seen] == [3000, 3000, 15, 3000]
    assert seen[0][1] is None
    control = seen[3][1]
    assert isinstance(control, SolveControl) and control.run_id == 'abc'
    assert seen[3][2].get('abc') is control      # known while it runs
    assert 'abc' not in app_module._runs          # forgotten when it ends


# ── The real solver ────────────────────────────────────────────────────────

SETTINGS = {"randomSeed": 7, "numWorkers": 1, "deterministicTime": 2}


def _small_config():
    return make_config(
        [make_division("U14 BOYS", [4, 4]), make_division("U12 MIXED", [3, 3])],
        setup={"nDays": 3},
    )


def _fixture(name):
    return json.loads((ROOT / 'tests' / 'fixtures' / (name + '.config.json')).read_text(encoding='utf-8'))


def _organiser(control, decide, done):
    """Plays the page: reads the state like the poll does and answers."""
    while not done.is_set():
        snap = control.snapshot()
        q = snap['question']
        if q:
            action = decide(snap)
            if action == 'cancel':
                control.cancel()
            elif action:
                control.answer(q['id'], keep=(action == 'keep'))
        time.sleep(0.05)


def _solve_with(config, control, decide, time_limit):
    done = threading.Event()
    t = threading.Thread(target=_organiser, args=(control, decide, done), daemon=True)
    t.start()
    try:
        start = time.time()
        result = scheduler.solve_schedule(config, time_limit=time_limit, control=control)
        return result, time.time() - start
    finally:
        done.set()
        t.join(5)


@pytest.mark.slow
def test_a_control_nobody_answers_changes_nothing():
    from test_repeatable_solve import canonical
    cfg = dict(_small_config(), solverSettings=SETTINGS)
    plain = canonical(scheduler.solve_schedule(json.loads(json.dumps(cfg)), time_limit=300))
    control = SolveControl('r', ask_after=3600)
    watched = canonical(scheduler.solve_schedule(json.loads(json.dumps(cfg)), time_limit=300,
                                                 control=control))
    assert plain == watched
    assert control.snapshot()['betterCount'] >= 1


@pytest.mark.slow
@pytest.mark.timeout(600)
def test_use_it_ends_each_step_early():
    # The sample setup's group games run the full limit when nobody answers.
    # "Use it" at the first chance in each step: each step ends within seconds.
    # (Building each step's model takes a minute or more, which no answer can
    # shorten, so the test times the steps, not the whole Generate.)
    # That early, the playoffs' best so far leaves games out: they come back
    # listed as not placed, one for each game the page's count said was missing
    # (the page warns before "Use it"). The real question comes only after 15
    # quiet minutes, when they are placed.
    control = SolveControl('r', ask_after=0)
    used, ended = [], []
    end_step = control.end_step

    def timed_end_step():
        ended.append(time.monotonic())
        end_step()
    control.end_step = timed_end_step

    def decide(snap):
        if not snap['found']:
            return 'keep'
        used.append(time.monotonic())
        return 'use'
    result, _ = _solve_with(_fixture('sample-default'), control, decide, time_limit=300)
    assert 'sched' in result, result.get('error')
    assert len(used) == 2 and len(ended) == 2
    waits = [e - u for u, e in zip(used, ended)]
    assert max(waits) < 30, waits
    snap = control.snapshot()
    left_out = result.get('unscheduledGames') or []
    assert snap['total'] == 74
    assert len(left_out) == snap['total'] - snap['placed']
    assert control.snapshot()['betterCount'] >= 1


@pytest.mark.slow
@pytest.mark.timeout(400)
def test_stop_before_any_schedule():
    # June 2026 finds no schedule with today's engine (engine trial, #44).
    control = SolveControl('r', ask_after=1)
    result, took = _solve_with(_fixture('june-2026'), control,
                               lambda snap: 'use', time_limit=300)
    assert result.get('stoppedByUser') is True
    assert result.get('status') == 'UNKNOWN'
    assert 'sched' not in result
    assert took < 120


@pytest.mark.slow
@pytest.mark.timeout(400)
def test_cancel_ends_the_generate():
    control = SolveControl('r', ask_after=0)
    result, took = _solve_with(_fixture('sample-default'), control,
                               lambda snap: 'cancel' if snap['found'] else 'keep', time_limit=300)
    assert result.get('cancelled') is True
    assert 'sched' not in result
    assert took < 240
