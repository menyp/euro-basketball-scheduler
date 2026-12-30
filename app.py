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


@app.route('/')
@app.route('/index.html')
def index():
    return send_from_directory(_HERE, 'index.html')


@app.route('/api/generate', methods=['POST'])
def generate():
    """
    Accepts tournament config JSON, runs CP-SAT solver, returns schedule.
    The frontend POSTs the same config it would use for local generation.
    """
    try:
        config = request.get_json()
        if not config:
            return jsonify({'error': 'No config provided'}), 400

        # The server owns the time (#47). solverTimeLimit may only shorten it
        # (tests and tools use that); the page no longer sends it.
        time_limit = min(float(config.get('solverTimeLimit', SOLVER_STEP_SECONDS)),
                         SOLVER_STEP_SECONDS)
        run_id = (request.args.get('run') or '')[:64]
        control = SolveControl(run_id) if run_id else None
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
            return jsonify(result), 422

        result['check'] = check_result(config, result)
        return jsonify(result)

    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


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
    ?run=<id> that Generate's state and any question for the organiser (#47)."""
    # Copy to avoid any concurrent mutation mid-serialize.
    state = dict(_scheduler_module._progress_state)
    control = _find_run(request.args.get('run'))
    if control is not None:
        state['control'] = control.snapshot()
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
