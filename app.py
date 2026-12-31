"""
EYBC Tournament Scheduler — Flask Server

Serves the scheduler UI (index.html) and provides an API endpoint
for CP-SAT optimal schedule generation.

Usage:
  pip install -r requirements.txt
  python app.py
  Open http://localhost:5000

The server answers only the page and the /api calls; any other address is
"not found" (#32). Started with `python app.py`, it accepts this computer only;
set HOST=0.0.0.0 to open it to other devices on the same network. The hosted
copy (Dockerfile, gunicorn) sets its own address.

The page starts each Generate as a job (#151): it runs in a thread of its own,
the answer comes at once, and the page picks the schedule up later, even after
a reload or a lost connection. Jobs live in this one process, so the hosted
copy runs one worker (Dockerfile: --workers 1).
"""

from flask import Flask, send_from_directory, request, jsonify
from scheduler import solve_schedule
from validator import validate_schedule, report_health
from rule_numbers import SOLVER_STEP_MINUTES
from solve_control import SolveControl
import referee
import scheduler as _scheduler_module
import os
import threading
import time

# No static folder: the page is the only file the server gives out (#32).
app = Flask(__name__, static_folder=None)

_HERE = os.path.dirname(os.path.abspath(__file__))

# The longest one solver step (group games, or playoffs) may run when nobody
# answers the page's question (#47). The server sets it, not the page.
SOLVER_STEP_SECONDS = SOLVER_STEP_MINUTES * 60

# Which engine Generate uses (#60). Today's two-step engine, unless the server
# setting SCHEDULER_ENGINE is "combined": the new engine (combined_engine.py,
# V2), which plans group games and playoffs in one model. Off by default;
# story V2.3b (#147) decides the switch. Read at each Generate, so changing the
# setting needs no new release, only a restart of the server.
ENGINE_SETTING = 'SCHEDULER_ENGINE'


def engine_name():
    return 'combined' if os.environ.get(ENGINE_SETTING, '').strip().lower() == 'combined' else 'today'


def _engine():
    if engine_name() == 'combined':
        import combined_engine          # only when switched on: off, nothing changes
        return combined_engine.solve_schedule
    return solve_schedule


# Generates now running, by the page's run id, so the page can read their
# state and answer their questions while /api/generate waits (#47).
_runs = {}
_runs_lock = threading.Lock()

# A Generate is never lost (#151). The page starts each Generate as a job: it
# runs in a thread of its own and keeps its answer here, so the page can pick
# it up when it is ready, whatever happened to the page in between. An answer
# is kept for a day after its job ended, and only the newest few.
JOB_KEEP_SECONDS = 24 * 3600
JOB_KEEP_MAX = 5
_clock = time.time    # the server's clock, in seconds (tests set their own)
_jobs = {}            # run id -> _Generate, for every job running or kept
_solving = []         # every Generate now running, jobs or not, oldest first
# All three are read and changed under _runs_lock.


def _now_ms():
    return int(_clock() * 1000)


class _Generate:
    """One Generate the server is running, or a job whose answer it keeps."""

    def __init__(self, run_id, control):
        self.run = run_id
        self.control = control        # None for a tool's Generate with no run id
        self.started_at = _now_ms()   # milliseconds since 1970, the server's clock
        self.ended_at = None
        self.answer = None            # a job's (body, status code), once it ended
        self.waits_for = []           # Generates a job waits for before it solves
        self.ended = threading.Event()

    def stopping(self):
        """Cancelled and winding down: it no longer counts as running."""
        return self.control is not None and self.control.cancelled

    def describe(self):
        # canStop: a tool's Generate with no run id can't be told to stop.
        return {'run': self.run, 'startedAt': self.started_at, 'canStop': self.control is not None}


@app.route('/')
@app.route('/index.html')
def index():
    return send_from_directory(_HERE, 'index.html')


@app.route('/api/generate', methods=['POST'])
def generate():
    """
    Accepts tournament config JSON, runs CP-SAT solver, returns schedule.
    The frontend POSTs the same config it would use for local generation.

    With ?job=1 (the page, #151) the solve runs in the background and the
    answer comes at once: 202 {run, startedAt}. The schedule is then read from
    /api/generate/result. Without it (tools, tests, a page loaded before the
    release) the request waits for the schedule, as it always has.
    """
    try:
        config = request.get_json()
        if not config:
            return jsonify({'error': 'No config provided'}), 400
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500
    run_id = (request.args.get('run') or '')[:64]
    if request.args.get('job') == '1':
        return _start_job(config, run_id, replace=request.args.get('replace') == '1')

    control = SolveControl(run_id) if run_id else None
    # The page's jobs wait for this Generate, and do not start beside it.
    gen = _Generate(run_id, control)
    with _runs_lock:
        _solving.append(gen)
    try:
        answer, status = _answer(config, run_id, control)
    finally:
        with _runs_lock:
            _solving.remove(gen)
        gen.ended.set()
    return jsonify(answer), status


def _answer(config, run_id, control):
    """One Generate: the solve, and the answer /api/generate gives for it, as
    (body, status code): 200 with the schedule, 422 when there is none, 500
    when something broke. The waiting request and the job thread both come
    here, so the solve is called in this one place."""
    try:
        # The server owns the time (#47). solverTimeLimit may only shorten it
        # (tests and tools use that); the page no longer sends it.
        time_limit = min(float(config.get('solverTimeLimit', SOLVER_STEP_SECONDS)),
                         SOLVER_STEP_SECONDS)
        if control is not None:
            with _runs_lock:
                _runs[run_id] = control
        try:
            result = _engine()(config, time_limit=time_limit, control=control)
        finally:
            if control is not None:
                with _runs_lock:
                    if _runs.get(run_id) is control:
                        del _runs[run_id]

        if 'error' in result:
            return _sendable(result, 422)

        result['check'] = check_result(config, result)
        return _sendable(result, 200)

    except Exception as e:
        import traceback
        traceback.print_exc()
        return {'error': str(e)}, 500


def _sendable(body, status):
    """An answer that cannot be sent is an error, as it always was: found
    here, so a job never keeps an answer it cannot give."""
    app.json.dumps(body)
    return body, status


def _start_job(config, run_id, replace):
    """Starts a Generate in a thread of its own and answers at once (#151).

    One Generate at a time: while one runs (a job, or a Generate that waits
    for its answer), a new job gets 409 {busy: {run, startedAt, canStop}},
    because two solves share the server's processor and both get worse
    schedules. With replace, the running one is told to stop and the new job
    starts; its thread waits until the old one has ended before it solves. A
    Generate already stopping does not count: the new job just waits for it.
    Replace is refused (409, canStop false) while a Generate that can't be
    told to stop runs (a tool's, with no run id): the new job would wait for
    it to end, up to the whole solve, with nothing on the page saying why.
    """
    if not run_id:
        return jsonify({'error': 'A Generate in the background needs a run id.'}), 400
    with _runs_lock:
        _forget_old_jobs()
        known = _jobs.get(run_id)
        if known is not None:
            # The same start sent twice is one Generate.
            return jsonify(known.describe()), 202
        running = [g for g in _solving if not g.stopping()]
        unstoppable = [g for g in running if g.control is None]
        if unstoppable or (running and not replace):
            return jsonify({'busy': (unstoppable or running)[-1].describe()}), 409
        control = SolveControl(run_id)
        job = _Generate(run_id, control)
        job.waits_for = list(_solving)
        _jobs[run_id] = job
        _runs[run_id] = control
        _solving.append(job)
    # Only with replace is anything still running here (without it: 409 above).
    for g in running:
        if g.control is not None:
            g.control.cancel()
    try:
        threading.Thread(target=_run_job, args=(job, config), daemon=True,
                         name='generate-' + run_id).start()
    except Exception as e:   # no thread: nothing runs, so nothing is kept
        with _runs_lock:
            _jobs.pop(run_id, None)
            if _runs.get(run_id) is control:
                del _runs[run_id]
            _solving.remove(job)
        job.ended.set()
        return jsonify({'error': str(e)}), 500
    return jsonify(job.describe()), 202


def _run_job(job, config):
    """A job's thread: wait for the Generates it replaces to end, solve,
    keep the answer."""
    answer = {'error': 'The Generate stopped unexpectedly.'}, 500
    try:
        for other in job.waits_for:
            other.ended.wait()
        with _runs_lock:
            job.waits_for = []
        if job.control.cancelled:
            # Stopped before it could start: no solve, the answer a cancel gets.
            answer = _scheduler_module._cancelled_result(), 422
        else:
            answer = _answer(config, job.run, job.control)
    finally:
        with _runs_lock:
            job.answer = answer
            job.ended_at = _now_ms()
            if _runs.get(job.run) is job.control:
                del _runs[job.run]
            if job in _solving:
                _solving.remove(job)
            _forget_old_jobs()
        job.ended.set()


def _forget_old_jobs():
    """Drops a kept answer a day after its job ended, and all but the newest
    JOB_KEEP_MAX. Called with _runs_lock held."""
    now = _now_ms()
    ended = sorted((j for j in _jobs.values() if j.ended_at is not None),
                   key=lambda j: (j.ended_at, j.started_at), reverse=True)
    for i, j in enumerate(ended):
        if i >= JOB_KEEP_MAX or now - j.ended_at >= JOB_KEEP_SECONDS * 1000:
            del _jobs[j.run]


def _job_state(run_id):
    """What /api/progress says about a job: running (waiting while an older
    Generate stops), done, or unknown (never started here, forgotten a day
    after it ended or behind 5 newer ones, or the server restarted since).
    ok, once it is done: its answer has a schedule (200), so the page can say
    "has finished" or "has ended" without fetching it."""
    with _runs_lock:
        _forget_old_jobs()
        job = _jobs.get(run_id)
        if job is None:
            return {'state': 'unknown'}
        return {'state': 'running' if job.answer is None else 'done',
                'startedAt': job.started_at, 'endedAt': job.ended_at,
                'waiting': bool(job.waits_for),
                'ok': None if job.answer is None else job.answer[1] == 200}


@app.route('/api/generate/result')
def generate_result():
    """A job's answer (#151): the same body and status code /api/generate
    gives (200 with the schedule, 422, 500). 202 while the job still runs;
    404 when the server has no job of that name."""
    run_id = request.args.get('run') or ''
    with _runs_lock:
        _forget_old_jobs()
        job = _jobs.get(run_id)
        answer = None if job is None else job.answer
    if job is None:
        return jsonify({'error': 'The scheduler has no Generate of that name.', 'unknown': True}), 404
    if answer is None:
        return jsonify({'run': run_id, 'state': 'running'}), 202
    body, status = answer
    return jsonify(body), status


MAX_BREAKS_SENT = 200


def check_result(config, result):
    """The referee's verdict on a finished schedule, sent with it so the page can
    show it. A failure here never loses the schedule: it comes back as an error."""
    try:
        report = referee.check(config, result.get('sched') or {}, result.get('unscheduledGames') or [])
    except Exception as e:  # the check must never cost the organiser the schedule
        return {'error': 'The rule check could not run: %s' % e}
    return {
        'ok': report['ok'],
        'rules': [{'id': rid, 'title': title, 'breaks': report['counts'][rid]} for rid, title in referee.RULES],
        'breaks': report['breaks'][:MAX_BREAKS_SENT],
        'moreBreaks': max(0, len(report['breaks']) - MAX_BREAKS_SENT),
        'notes': report['notes'],
    }


@app.route('/api/validate', methods=['POST'])
def validate():
    """
    Check a manually-edited schedule against the original setup.

    Body: {config, games, originalGames} — `config` is the same shape
    /api/generate receives (the rulebook, loaded from the original JSON);
    `games` is the flat schedule rebuilt from the edited Excel; `originalGames`
    (optional) is the original solver schedule, used for the health comparison.
    Does not re-solve; see validator.py.
    """
    try:
        body = request.get_json()
        if not body or 'config' not in body or 'games' not in body:
            return jsonify({'error': 'Expected JSON body with {config, games}'}), 400

        result = validate_schedule(body['config'], body['games'],
                                   original_games=body.get('originalGames'))
        return jsonify(result)

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


@app.route('/api/games-per-team', methods=['POST'])
def games_per_team():
    """Each team's games over the tournament, for the Edit Mode opponent
    picker (#113): a team that already plays "At most" can't be picked.

    Body: {config, sched}: the setup as /api/generate receives it and the
    schedule on the page. The count is the rule checker's (referee.py), so
    the rule is counted in one place only.
    """
    body = request.get_json(silent=True) or {}
    if not isinstance(body.get('config'), dict) or not isinstance(body.get('sched'), dict):
        return jsonify({'error': 'Expected JSON body with {config, sched}'}), 400
    try:
        return jsonify(referee.games_per_team(body['config'], body['sched']))
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


@app.route('/api/setup-check', methods=['POST'])
def setup_check():
    """Entries in the setup that match nothing today, for the panel above
    Generate (#34): a zone, people count or rule for a team, division, venue
    or day the setup does not have. Generate does not use them.

    Body: {config}: the setup as /api/generate receives it. The notes are the
    same ones the rule check box shows after Generate (_unmatched_items).
    """
    body = request.get_json(silent=True) or {}
    config = body.get('config')
    if not isinstance(config, dict):
        return jsonify({'error': 'Expected JSON body with {config}'}), 400
    try:
        ctx = _scheduler_module._build_context(config)
        return jsonify({'leftovers': _scheduler_module._unmatched_items(config, ctx)})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


@app.route('/api/health-report', methods=['POST'])
def health_report():
    """
    Per-division soft-rule health breakdown for a finished schedule.

    Body: {config, games}. Reuses validator.report_health which calls
    scheduler._build_context, so the rule definitions can't drift from what
    the solver enforces. Powers the Health section appended to the Audit
    Schedule modal after generation.
    """
    try:
        body = request.get_json()
        if not body or 'config' not in body or 'games' not in body:
            return jsonify({'error': 'Expected JSON body with {config, games}'}), 400

        result = report_health(body['config'], body['games'])
        return jsonify(result)

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


@app.route('/api/health')
def health():
    """Health check — frontend uses this to detect if the server is running."""
    return jsonify({'status': 'ok', 'solver': 'cp-sat', 'engine': engine_name()})


@app.route('/api/progress')
def progress():
    """Live solver progress. Polled by the UI banner while /api/generate is
    in flight. Returns the shared dict scheduler._progress_state, and with
    ?run=<id> that Generate's state and any question for the organiser (#47),
    and its job (#151): {state: running | done | unknown, startedAt, endedAt,
    waiting, ok}. When it says done, the page reads /api/generate/result."""
    # Copy to avoid any concurrent mutation mid-serialize.
    state = dict(_scheduler_module._progress_state)
    run_id = request.args.get('run')
    control = _find_run(run_id)
    if control is not None:
        state['control'] = control.snapshot()
    if run_id:
        state['job'] = _job_state(run_id)
    return jsonify(state)


def _find_run(run_id):
    if not run_id:
        return None
    with _runs_lock:
        return _runs.get(run_id)


@app.route('/api/solve-control', methods=['POST'])
def solve_control():
    """The organiser's answer while a Generate runs (#47).

    Body: {run, action, question?}. action is 'keep' (keep improving),
    'use' (use the best schedule so far: with a question id it answers that
    question, without one it is the progress bar's button) or 'cancel'.
    """
    body = request.get_json(silent=True) or {}
    control = _find_run(body.get('run'))
    if control is None:
        return jsonify({'ok': False, 'error': 'That Generate is no longer running.'}), 404
    action = body.get('action')
    question = body.get('question')
    if action == 'cancel':
        ok = control.cancel()
    elif action in ('keep', 'use') and question is not None:
        ok = control.answer(question, keep=(action == 'keep'))
    elif action == 'use':
        ok = control.use_best()
    else:
        return jsonify({'ok': False, 'error': 'Unknown action.'}), 400
    return jsonify({'ok': ok, 'control': control.snapshot()})


if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5000))
    # This computer only, unless HOST says otherwise (#32).
    host = os.environ.get('HOST', '127.0.0.1')
    print(f"\n  EYBC Tournament Scheduler")
    print(f"  CP-SAT Optimal Solver")
    print(f"  Open http://localhost:{port}\n")
    if host != '127.0.0.1':
        print(f"  Also open to other devices on this network (HOST={host}).\n")
    # threaded=True so /api/progress can be served while /api/generate is
    # running (otherwise the progress poll blocks behind the solver).
    app.run(host=host, port=port, debug=False, threaded=True)
