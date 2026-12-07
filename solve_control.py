"""The organiser decides when a long solve stops (story 3.4, #47).

CP-SAT keeps looking for a better schedule until it can prove it has the best
one or its time runs out. For the group games it can rarely prove it, so a
Generate used to run the full time (50 minutes per step), even when the
schedule had stopped getting better long before. On the sample setup the last
improvement came after 16 minutes with 12 cores and 22 minutes with 2; the
rest of the time changed nothing.

The owner decided on 7 December 2026 that the scheduler must never stop early
by itself, because a better schedule could still come. So the organiser
decides:

- When a step (group games, or playoffs) has found no better schedule for
  ASK_AFTER_QUIET_MINUTES, a question is raised: use the schedule, or keep
  improving. With no schedule at all yet: stop, or keep trying.
- After "keep improving", the next question comes ASK_AFTER_QUIET_MINUTES
  later and says whether a better schedule was found since.
- If a better schedule turns up while a question waits, the question is no
  longer true: it is withdrawn, and the wait starts again.
- If nobody answers, nothing changes: the step runs to its time limit, as
  before.

The page reads the state through /api/progress and answers through
/api/solve-control (app.py). A question is raised when the state is read, so
there is no timer thread, and tests can pass their own clock. The scheduler
calls begin_step / better / end_step around each solver call.
"""
import threading
import time

from rule_numbers import ASK_AFTER_QUIET_MINUTES

ASK_AFTER_SECONDS = ASK_AFTER_QUIET_MINUTES * 60


class SolveControl:
    """One Generate's link between the solver and the organiser."""

    def __init__(self, run_id='', ask_after=ASK_AFTER_SECONDS, clock=time.monotonic):
        self.run_id = run_id
        self.ask_after = ask_after
        self._clock = clock
        self._lock = threading.Lock()
        self._started = clock()
        self._solver = None
        self._step = None
        self._iteration = 1
        self._step_started = None
        self._total = None
        self._placed = None
        self._found = False
        self._last_better = None
        self._better_count = 0
        self._kept = False          # the organiser chose "keep improving" in this step
        self._kept_at = None
        self._better_since_kept = 0
        self._next_ask = None
        self._question = None
        self._question_seq = 0
        self._withdrawn = 0         # questions withdrawn because a better schedule came
        self._stop_requested = False
        self.last_step_stopped = False   # the organiser stopped the step that just ended
        self.cancelled = False           # the organiser cancelled the whole Generate

    # ── Called by the scheduler ────────────────────────────────────────────

    def begin_step(self, step, solver, iteration=1, total=None):
        """A solver call starts. step is 'group' or 'playoffs'; total is the
        number of games the step places (shown with the playoffs)."""
        with self._lock:
            now = self._clock()
            self._solver = solver
            self._step = step
            self._iteration = iteration
            self._step_started = now
            self._total = total
            self._placed = None
            self._found = False
            self._last_better = None
            self._better_count = 0
            self._kept = False
            self._kept_at = None
            self._better_since_kept = 0
            self._next_ask = now + self.ask_after
            self._question = None
            self._stop_requested = self.cancelled
            self.last_step_stopped = False

    def better(self, placed=None):
        """CP-SAT found a better schedule. Returns True when the organiser has
        asked to stop, so the solution callback can stop the search too."""
        with self._lock:
            now = self._clock()
            self._found = True
            self._placed = placed
            self._last_better = now
            self._better_count += 1
            self._better_since_kept += 1
            if self._question is not None:
                # "No better schedule for 15 minutes" is no longer true.
                self._question = None
                self._withdrawn += 1
                self._next_ask = now + self.ask_after
            elif not self._kept:
                self._next_ask = now + self.ask_after
            return self._stop_requested

    def end_step(self):
        """The solver call returned (best proven, time limit, or stopped)."""
        with self._lock:
            self.last_step_stopped = self._stop_requested
            self._solver = None
            self._step = None
            self._question = None
            self._next_ask = None
            self._stop_requested = False

    # ── Called for the organiser (app.py) ─────────────────────────────────

    def answer(self, question_id, keep):
        """The organiser answered a question. Returns False when that question
        is no longer open (withdrawn, or the step ended)."""
        solver = None
        with self._lock:
            q = self._question
            if q is None or q['id'] != question_id:
                return False
            self._question = None
            if keep:
                now = self._clock()
                self._kept = True
                self._kept_at = now
                self._better_since_kept = 0
                self._next_ask = now + self.ask_after
            else:
                self._stop_requested = True
                solver = self._solver
        if solver is not None:
            solver.stop_search()
        return True

    def use_best(self):
        """The progress bar's button: the same as answering "Use it" now."""
        with self._lock:
            if self._solver is None or not self._found:
                return False
            self._question = None
            self._stop_requested = True
            solver = self._solver
        solver.stop_search()
        return True

    def cancel(self):
        """The organiser cancelled Generate: stop the solver, keep nothing."""
        with self._lock:
            self.cancelled = True
            self._question = None
            solver = self._solver
            if solver is not None:
                self._stop_requested = True
        if solver is not None:
            solver.stop_search()
        return True

    def snapshot(self):
        """The state for the page. Raises a question when one is due."""
        with self._lock:
            now = self._clock()
            if (self._step is not None and self._question is None and not self._stop_requested
                    and self._next_ask is not None and now >= self._next_ask):
                self._question_seq += 1
                self._question = {'id': self._question_seq,
                                  'kind': 'again' if self._kept else 'quiet'}
            # A stop asked for just before the solver started is not seen by
            # it, so the stop is repeated while the step runs.
            retry = self._solver if self._stop_requested else None
            snap = {
                'run': self.run_id,
                'step': self._step,
                'iteration': self._iteration,
                'elapsed': self._since_start(now),
                'stepElapsed': None if self._step_started is None or self._step is None
                else round(now - self._step_started),
                'found': self._found,
                'lastBetterAt': self._since_start(self._last_better),
                'betterCount': self._better_count,
                'placed': self._placed,
                'total': self._total,
                'askAfter': self.ask_after,
                'kept': self._kept,
                'keptAt': self._since_start(self._kept_at),
                'betterSinceKept': self._better_since_kept,
                'question': dict(self._question) if self._question else None,
                'withdrawn': self._withdrawn,
                'stopping': self._stop_requested,
                'cancelled': self.cancelled,
            }
        if retry is not None:
            retry.stop_search()
        return snap

    def _since_start(self, t):
        return None if t is None else round(t - self._started)
