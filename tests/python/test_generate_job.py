"""A Generate is never lost (#151): the page's Generate runs as a job.

On 30 Dec 2026 the release check lost a Generate: the page reloaded (most
likely Chrome, on a tab left in the background) while the one long request
waited for the schedule, and the schedule had nowhere to go. Now the page
starts a job, the answer comes at once, and the server keeps the schedule for
the page to pick up.

The fast tests use a fake solver that waits until the test lets it end, and a
clock the test moves. One fast test replays a recorded solve through the job
path; one slow test runs the real solver through it.
"""
import importlib.util
import json
import pathlib
import re
import threading
import time
import types

import pytest

import app as app_module
import scheduler
from helpers import make_config, make_division
from solve_control import SolveControl

ROOT = pathlib.Path(__file__).resolve().parents[2]
DAY = 24 * 3600


class Clock:
    """The server's clock (seconds since 1970), moved by the test."""

    def __init__(self):
        self.t = 1767000000.0

    def __call__(self):
        return self.t


class _Stoppable:
    """What the fake solve hands the control: a stop ends its wait."""

    def __init__(self, gate):
        self.gate = gate
        self.stops = 0

    def stop_search(self):
        self.stops += 1
        self.gate.set()


class FakeSolve:
    """Stands in for solve_schedule. A config with 'hold' waits until the test
    (or a stop from the organiser) lets it end; with 'linger' it then waits
    again, as a real solve takes a moment to wind down; 'fake' picks the
    answer: 'ok' (a schedule), 'none' (no schedule) or 'crash'."""

    def __init__(self):
        self.lock = threading.Lock()
        self.events = []          # ('start' | 'end', run id), in order
        self.active = 0
        self.most_at_once = 0
        self._gates = {}

    def gate(self, run, name='hold'):
        with self.lock:
            return self._gates.setdefault((run, name), threading.Event())

    def let_end(self, run):
        self.gate(run).set()

    def let_linger_end(self, run):
        self.gate(run, 'linger').set()

    def release_all(self):
        with self.lock:
            gates = list(self._gates.values())
        for g in gates:
            g.set()

    def started(self, run):
        with self.lock:
            return ('start', run) in self.events

    def ended(self, run):
        with self.lock:
            return ('end', run) in self.events

    def __call__(self, config, time_limit, control=None):
        run = control.run_id if control is not None else ''
        with self.lock:
            self.active += 1
            self.most_at_once = max(self.most_at_once, self.active)
            self.events.append(('start', run))
        try:
            solver = _Stoppable(self.gate(run))
            if control is not None:
                control.begin_step('group', solver)
                control.better()          # a schedule so far, for "Use the best so far"
            if config.get('hold'):
                assert self.gate(run).wait(10), 'the test never let the solve end'
            if config.get('linger'):
                assert self.gate(run, 'linger').wait(10), 'the test never let the solve wind down'
            if control is not None:
                control.end_step()
                if control.cancelled:
                    return scheduler._cancelled_result()
            kind = config.get('fake', 'ok')
            if kind == 'crash':
                raise RuntimeError('the fake solver broke')
            if kind == 'none':
                return {'error': 'RR phase INFEASIBLE. 12 RR games, 10 court-slots open to them.',
                        'status': 'INFEASIBLE', 'groupGames': 12, 'groupSlots': 10, 'unmatchedRules': []}
            return {'sched': {'gameDays': [{'label': 'Day 1', 'divs': []}]}, 'unscheduledGames': [],
                    'unmatchedRules': [], 'usedBest': solver.stops > 0}
        finally:
            with self.lock:
                self.active -= 1
                self.events.append(('end', run))


CHECK = {'ok': True, 'rules': [], 'breaks': [], 'moreBreaks': 0, 'notes': []}


class Server:
    def __init__(self, client, fake, clock):
        self.client = client
        self.fake = fake
        self.clock = clock

    def start(self, run, config=None, replace=False):
        url = '/api/generate?job=1&run=' + run + ('&replace=1' if replace else '')
        return self.client.post(url, json=config if config is not None else {'divisions': []})

    def progress(self, run):
        return self.client.get('/api/progress?run=' + run).get_json()

    def job(self, run):
        return self.progress(run)['job']

    def control(self, run, action, question=None):
        body = {'run': run, 'action': action}
        if question is not None:
            body['question'] = question
        return self.client.post('/api/solve-control', json=body)

    def result(self, run):
        r = self.client.get('/api/generate/result?run=' + run)
        return r.status_code, r.get_json()

    def wait(self, what, timeout=10):
        end = time.time() + timeout
        while time.time() < end:
            if what():
                return True
            time.sleep(0.01)
        return False

    def wait_done(self, run):
        assert self.wait(lambda: self.job(run)['state'] == 'done'), self.job(run)


@pytest.fixture
def fresh(monkeypatch):
    """The server's job tables empty, and the clock the test's."""
    monkeypatch.setattr(app_module, '_jobs', {})
    monkeypatch.setattr(app_module, '_solving', [])
    monkeypatch.setattr(app_module, '_runs', {})
    clock = Clock()
    monkeypatch.setattr(app_module, '_clock', clock)
    app_module.app.config['TESTING'] = True
    yield clock
    # No job thread outlives its test.
    for g in list(app_module._jobs.values()) + list(app_module._solving):
        g.ended.wait(10)


@pytest.fixture
def server(fresh, monkeypatch):
    fake = FakeSolve()
    monkeypatch.setattr(app_module, 'solve_schedule', fake)
    monkeypatch.setattr(app_module, 'check_result', lambda config, result: dict(CHECK))
    s = Server(app_module.app.test_client(), fake, fresh)
    yield s
    fake.release_all()


# ── Start, follow, take the answer ─────────────────────────────────────────

def test_a_job_answers_at_once_and_keeps_the_answer_the_waiting_request_gives(server):
    waited = server.client.post('/api/generate', json={'divisions': []})
    assert waited.status_code == 200

    r = server.start('j1', {'divisions': [], 'hold': True})
    assert r.status_code == 202
    started = server.clock.t * 1000
    assert r.get_json() == {'run': 'j1', 'startedAt': int(started), 'canStop': True}
    assert server.wait(lambda: server.fake.started('j1'))
    p = server.progress('j1')
    assert p['job'] == {'state': 'running', 'startedAt': int(started), 'endedAt': None, 'waiting': False, 'ok': None}
    assert p['control']['run'] == 'j1' and p['control']['step'] == 'group'
    assert server.result('j1') == (202, {'run': 'j1', 'state': 'running'})

    server.clock.t += 75
    server.fake.let_end('j1')
    server.wait_done('j1')
    p = server.progress('j1')
    assert p['job']['endedAt'] == int(started) + 75000
    assert p['job']['ok'] is True        # it has a schedule: the page says "has finished"
    assert 'control' not in p            # it no longer runs
    assert server.result('j1') == (200, waited.get_json())
    assert server.result('j1') == (200, waited.get_json())   # kept: a second tab gets it too


@pytest.mark.parametrize('kind,status', [('none', 422), ('crash', 500)])
def test_no_schedule_and_errors_are_kept_as_the_waiting_request_gives_them(server, kind, status):
    waited = server.client.post('/api/generate', json={'divisions': [], 'fake': kind})
    assert waited.status_code == status
    assert server.start('j1', {'divisions': [], 'fake': kind}).status_code == 202
    server.wait_done('j1')
    assert server.result('j1') == (status, waited.get_json())
    assert server.job('j1')['ok'] is False   # no schedule: the page says "has ended"
    if kind == 'crash':
        assert waited.get_json() == {'error': 'the fake solver broke'}


def test_a_bad_config_is_refused_before_anything_starts(server):
    r = server.client.post('/api/generate?job=1&run=j1', json={})
    assert r.status_code == 400 and r.get_json() == {'error': 'No config provided'}
    r = server.client.post('/api/generate?job=1&run=j1', data='not json', content_type='text/plain')
    assert r.status_code == 500 and 'error' in r.get_json()
    r = server.client.post('/api/generate?job=1', json={'divisions': []})
    assert r.status_code == 400 and 'run id' in r.get_json()['error']
    assert server.job('j1') == {'state': 'unknown'}
    assert server.fake.events == []


def test_the_same_start_sent_twice_is_one_generate(server):
    first = server.start('j1', {'divisions': [], 'hold': True}).get_json()
    server.clock.t += 5
    again = server.start('j1', {'divisions': [], 'hold': True})
    assert again.status_code == 202 and again.get_json() == first
    server.fake.let_end('j1')
    server.wait_done('j1')
    assert [e for e in server.fake.events if e[0] == 'start'] == [('start', 'j1')]


# ── The organiser's buttons work on a job ──────────────────────────────────

def test_cancel_a_job(server):
    server.start('j1', {'divisions': [], 'hold': True})
    assert server.wait(lambda: server.fake.started('j1'))
    r = server.control('j1', 'cancel')
    assert r.status_code == 200 and r.get_json()['ok'] is True
    server.wait_done('j1')
    status, body = server.result('j1')
    assert status == 422 and body['cancelled'] is True
    assert server.control('j1', 'cancel').status_code == 404    # no longer running


def test_use_the_best_so_far_on_a_job(server):
    server.start('j1', {'divisions': [], 'hold': True})
    assert server.wait(lambda: server.fake.started('j1'))
    r = server.control('j1', 'use')
    assert r.get_json()['ok'] is True
    server.wait_done('j1')
    status, body = server.result('j1')
    assert status == 200 and body['usedBest'] is True and body['check'] == CHECK


def test_keep_improving_on_a_job(server, monkeypatch):
    # A question at once, instead of after 15 quiet minutes.
    monkeypatch.setattr(app_module, 'SolveControl', lambda run_id: SolveControl(run_id, ask_after=0))
    server.start('j1', {'divisions': [], 'hold': True})
    assert server.wait(lambda: server.fake.started('j1'))
    q = server.progress('j1')['control']['question']
    assert q == {'id': 1, 'kind': 'quiet'}
    r = server.control('j1', 'keep', question=q['id'])
    assert r.get_json()['ok'] is True and r.get_json()['control']['kept'] is True
    assert server.job('j1')['state'] == 'running'
    server.fake.let_end('j1')
    server.wait_done('j1')
    assert server.result('j1')[0] == 200


# ── One Generate at a time ─────────────────────────────────────────────────

def test_a_second_job_is_refused_while_one_runs(server):
    first = server.start('a', {'divisions': [], 'hold': True}).get_json()
    server.clock.t += 60
    r = server.start('b', {'divisions': []})
    assert r.status_code == 409
    assert r.get_json() == {'busy': first}
    assert server.job('b') == {'state': 'unknown'}
    assert server.job('a')['state'] == 'running'
    assert not server.progress('a')['control']['cancelled']
    server.fake.let_end('a')
    server.wait_done('a')
    assert server.start('b', {'divisions': []}).status_code == 202
    server.wait_done('b')
    assert server.fake.most_at_once == 1


def test_replace_stops_the_running_one_and_starts_once_it_has_ended(server):
    server.start('a', {'divisions': [], 'hold': True, 'linger': True})
    assert server.wait(lambda: server.fake.started('a'))
    r = server.start('b', {'divisions': []}, replace=True)
    # The answer comes at once, while the old solve still winds down.
    assert r.status_code == 202 and r.get_json()['run'] == 'b'
    assert server.progress('a')['control']['cancelled'] is True
    assert not server.fake.ended('a')
    assert server.job('b') == dict(server.job('b'), state='running', waiting=True)
    time.sleep(0.1)
    assert not server.fake.started('b')       # two solves never share the processor
    server.fake.let_linger_end('a')
    server.wait_done('b')
    assert server.result('b')[0] == 200
    status, body = server.result('a')
    assert status == 422 and body['cancelled'] is True
    events = server.fake.events
    assert events.index(('end', 'a')) < events.index(('start', 'b'))
    assert server.fake.most_at_once == 1


def test_a_generate_that_is_stopping_does_not_block_a_new_one(server):
    server.start('a', {'divisions': [], 'hold': True, 'linger': True})
    assert server.wait(lambda: server.fake.started('a'))
    server.control('a', 'cancel')
    r = server.start('b', {'divisions': []})          # no replace needed
    assert r.status_code == 202
    assert server.job('b')['waiting'] is True
    server.fake.let_linger_end('a')
    server.wait_done('b')
    assert server.result('b')[0] == 200 and server.fake.most_at_once == 1


def test_a_job_stopped_while_it_waits_never_solves(server):
    server.start('a', {'divisions': [], 'hold': True, 'linger': True})
    assert server.wait(lambda: server.fake.started('a'))
    server.start('b', {'divisions': []}, replace=True)
    assert server.control('b', 'cancel').get_json()['ok'] is True
    r = server.start('c', {'divisions': []})          # a and b both stopping: c may start
    assert r.status_code == 202
    server.fake.let_linger_end('a')
    server.wait_done('c')
    server.wait_done('b')
    status, body = server.result('b')
    assert status == 422 and body['cancelled'] is True
    assert not server.fake.started('b')
    assert server.result('c')[0] == 200 and server.fake.most_at_once == 1


def test_a_job_does_not_start_beside_a_generate_that_waits_for_its_answer(server):
    answers = []

    def waiting_request():
        c = app_module.app.test_client()
        r = c.post('/api/generate?run=s', json={'divisions': [], 'hold': True})
        answers.append((r.status_code, r.get_json()))

    t = threading.Thread(target=waiting_request)
    t.start()
    assert server.wait(lambda: server.fake.started('s'))
    r = server.start('b', {'divisions': []})
    assert r.status_code == 409 and r.get_json()['busy']['run'] == 's'
    server.fake.let_end('s')
    t.join(10)
    assert answers and answers[0][0] == 200
    assert server.start('b', {'divisions': []}).status_code == 202
    server.wait_done('b')


def test_replace_is_refused_while_a_generate_that_cannot_be_stopped_runs(server):
    # A tool's Generate has no run id, so nothing can tell it to stop: a job
    # replacing it would wait for its end, up to the whole solve. Refused
    # instead, and the busy answer says it can't be stopped.
    answers = []

    def tool():
        c = app_module.app.test_client()
        r = c.post('/api/generate', json={'divisions': [], 'hold': True, 'name': 'tool'})
        answers.append(r.status_code)

    t = threading.Thread(target=tool)
    t.start()
    assert server.wait(lambda: server.fake.started(''))
    for replace in (False, True):
        r = server.start('b', {'divisions': []}, replace=replace)
        assert r.status_code == 409, replace
        busy = r.get_json()['busy']
        assert busy['canStop'] is False and busy['run'] == ''
    assert server.job('b') == {'state': 'unknown'}
    server.fake.let_end('')
    t.join(10)
    assert answers == [200]
    assert server.start('b', {'divisions': []}).status_code == 202
    server.wait_done('b')
    assert server.fake.most_at_once == 1


def test_a_page_generate_that_waits_can_be_replaced(server):
    # A page loaded before #151 sends a run id: that Generate can be stopped.
    answers = []

    def old_page():
        c = app_module.app.test_client()
        r = c.post('/api/generate?run=s', json={'divisions': [], 'hold': True, 'linger': True})
        answers.append(r.status_code)

    t = threading.Thread(target=old_page)
    t.start()
    assert server.wait(lambda: server.fake.started('s'))
    busy = server.start('b', {'divisions': []}).get_json()['busy']
    assert busy['run'] == 's' and busy['canStop'] is True
    assert server.start('b', {'divisions': []}, replace=True).status_code == 202
    server.fake.let_linger_end('s')
    t.join(10)
    server.wait_done('b')
    assert answers == [422] and server.result('b')[0] == 200
    assert server.fake.most_at_once == 1


def test_the_waiting_request_is_never_refused(server):
    # Only the page's jobs take turns; tools and old pages work as before.
    server.start('a', {'divisions': [], 'hold': True})
    assert server.wait(lambda: server.fake.started('a'))
    r = server.client.post('/api/generate?run=s', json={'divisions': []})
    assert r.status_code == 200 and r.get_json()['check'] == CHECK
    assert server.fake.most_at_once == 2
    server.fake.let_end('a')
    server.wait_done('a')


def test_no_thread_means_no_job(server, monkeypatch):
    class NoThread:
        def __init__(self, *a, **k):
            pass

        def start(self):
            raise RuntimeError("can't start new thread")

    real = app_module.threading
    monkeypatch.setattr(app_module, 'threading', types.SimpleNamespace(
        Thread=NoThread, Event=real.Event, Lock=real.Lock))
    r = server.start('a', {'divisions': []})
    assert r.status_code == 500 and 'thread' in r.get_json()['error']
    assert server.job('a') == {'state': 'unknown'}
    monkeypatch.setattr(app_module, 'threading', real)
    assert server.start('b', {'divisions': []}).status_code == 202   # nothing left blocking
    server.wait_done('b')


# ── What the server does not know, and how long it keeps an answer ─────────

def test_an_unknown_run(server):
    assert server.job('nope') == {'state': 'unknown'}
    status, body = server.result('nope')
    assert status == 404 and body['unknown'] is True
    assert server.control('nope', 'cancel').status_code == 404
    assert 'job' not in server.client.get('/api/progress').get_json()


def test_a_kept_answer_is_forgotten_a_day_after_its_job_ended(server):
    server.start('a', {'divisions': []})
    server.wait_done('a')
    server.clock.t += DAY - 1
    assert server.result('a')[0] == 200
    server.clock.t += 1
    assert server.job('a') == {'state': 'unknown'}
    assert server.result('a')[0] == 404


def test_a_long_job_keeps_its_answer_a_day_from_its_end_not_its_start(server):
    server.start('a', {'divisions': [], 'hold': True})
    server.clock.t += DAY + 60          # runs longer than a day (it cannot, but the rule is clear)
    assert server.job('a')['state'] == 'running'
    server.fake.let_end('a')
    server.wait_done('a')
    server.clock.t += DAY - 1
    assert server.result('a')[0] == 200


def test_only_the_five_newest_answers_are_kept(server):
    for i in range(7):
        assert server.start('j%d' % i, {'divisions': []}).status_code == 202
        server.wait_done('j%d' % i)
        server.clock.t += 1
    assert [server.job('j%d' % i)['state'] for i in range(7)] == ['unknown'] * 2 + ['done'] * 5
    assert app_module.JOB_KEEP_MAX == 5 and app_module.JOB_KEEP_SECONDS == DAY


# ── The hosted copy ────────────────────────────────────────────────────────

def test_the_hosted_copy_runs_one_worker():
    # Jobs live in one process: a second worker would not know them, and a
    # page could follow a Generate the worker it asks has never heard of.
    text = (ROOT / 'Dockerfile').read_text(encoding='utf-8')
    cmd = [ln for ln in text.splitlines() if ln.startswith('CMD')]
    assert len(cmd) == 1 and 'gunicorn app:app' in cmd[0], cmd
    assert re.search(r'--workers 1(\s|$)', cmd[0]), cmd[0]
    assert re.search(r'--threads [2-9]', cmd[0]), cmd[0]   # polls are answered while a job runs


# ── The engine switch (#60) ────────────────────────────────────────────────

def test_a_job_uses_the_engine_the_switch_names(fresh, monkeypatch):
    # The job and the waiting request share the one solve call, through
    # app._engine(), so the switch to the new engine covers the job too.
    import combined_engine
    calls = []

    def fake(name):
        def solve(config, time_limit=0, control=None):
            calls.append((name, control.run_id))
            return {'error': 'stop here', 'status': 'INFEASIBLE'}
        return solve
    monkeypatch.setattr(app_module, 'solve_schedule', fake('today'))
    monkeypatch.setattr(combined_engine, 'solve_schedule', fake('combined'))
    s = Server(app_module.app.test_client(), None, fresh)
    monkeypatch.delenv(app_module.ENGINE_SETTING, raising=False)
    assert s.start('e1').status_code == 202
    s.wait_done('e1')
    monkeypatch.setenv(app_module.ENGINE_SETTING, 'combined')
    assert s.start('e2').status_code == 202
    s.wait_done('e2')
    assert calls == [('today', 'e1'), ('combined', 'e2')]
    assert s.result('e2')[0] == 422 and s.result('e2')[1]['error'] == 'stop here'


# ── The real scheduler through the job path ────────────────────────────────

_spec = importlib.util.spec_from_file_location('save_solver_result', ROOT / 'tools' / 'save_solver_result.py')
ssr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ssr)


def test_a_job_rebuilds_the_saved_result_without_solving(fresh):
    # The recorded solve of awkward-a, replayed: everything after the solver
    # runs for real, check included, as in test_server_saved.py.
    client = app_module.app.test_client()
    config = dict(ssr.load('awkward-a'), solverSettings=ssr.SETTINGS)
    with ssr.replay(scheduler, ssr.load_phases('awkward-a')) as unused:
        assert client.post('/api/generate?job=1&run=saved', json=config).status_code == 202
        s = Server(client, None, fresh)
        s.wait_done('saved')
    assert not unused, 'the job did not use the whole recorded run'
    r = client.get('/api/generate/result?run=saved')
    assert r.status_code == 200
    assert r.get_json() == ssr.load_result('awkward-a')


@pytest.mark.slow
@pytest.mark.timeout(300)
def test_a_job_with_the_real_solver_gives_the_waiting_requests_schedule(fresh):
    cfg = make_config([make_division("U14 BOYS", [4, 4]), make_division("U12 MIXED", [3, 3])],
                      setup={"nDays": 3})
    cfg['solverSettings'] = {"randomSeed": 7, "numWorkers": 1, "deterministicTime": 2}
    client = app_module.app.test_client()
    waited = client.post('/api/generate', json=json.loads(json.dumps(cfg)))
    assert waited.status_code == 200
    assert client.post('/api/generate?job=1&run=real', json=cfg).status_code == 202
    s = Server(client, None, fresh)
    assert s.wait(lambda: s.job('real')['state'] == 'done', timeout=240)
    r = client.get('/api/generate/result?run=real')
    assert r.status_code == 200
    assert r.get_json() == waited.get_json()
    assert r.get_json()['sched']['gameDays'] and 'check' in r.get_json()
