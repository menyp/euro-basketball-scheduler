"""Every rule number, written once (story 3.3, #46).

The numbers live in rule_numbers.json, next to this file, and come from the
owner. scheduler.py, referee.py and validator.py take them from here, so the
solver and the two checks can't drift apart again (before this, the page's
Audit counted the rest after a venue change differently from the solver).
index.html has no build step, so it keeps a copy (RULE_NUMBERS), and a page
test fails when the copy and the file differ.

Minutes are counted start to start: from the start of one game to the start
of the next. A game fills one slot.
"""
import json
import os

_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'rule_numbers.json')
with open(_PATH, encoding='utf-8') as _f:
    NUMBERS = json.load(_f)

# One game fills one slot; slots are this far apart.
SLOT_MINUTES = NUMBERS['slotMinutes']
# Rest between a team's two games on the same day: one free slot between them
# at the same venue, and more after a venue change (time to pack, travel, eat
# and warm up). Rules 6 and 7 on the Setup screen; also the gap between a
# semi-final and the later games of its bracket.
REST_SAME_VENUE = NUMBERS['restSameVenueMinutes']
REST_VENUE_CHANGE = NUMBERS['restVenueChangeMinutes']
# A preference, not a rule: the solver prefers same-day gaps up to this long.
PREFERRED_REST = NUMBERS['preferredRestMinutes']
# Games per team over the whole tournament, training games included (owner
# rule of 4 December 2026). The defaults of Setup's "At least" and "At most".
MIN_GAMES_PER_TEAM = NUMBERS['minGamesPerTeam']
MAX_GAMES_PER_TEAM = NUMBERS['maxGamesPerTeam']
# The most teams in one group.
MAX_GROUP_SIZE = NUMBERS['maxGroupSize']
# Show courts (#107): the main venue's last few courts, and the divisions
# ticked by default.
SHOW_COURT_COUNT = NUMBERS['showCourtCount']
SHOW_COURT_DIVISIONS = tuple(NUMBERS['showCourtDivisions'])
# How long Generate runs (story 3.4, #47; owner decision of 7 December 2026).
# When a solver step has found no better schedule for this long, the page asks
# the organiser whether to use it or keep improving. The scheduler never stops
# early by itself: a better schedule could still come.
ASK_AFTER_QUIET_MINUTES = NUMBERS['askAfterQuietMinutes']
# If nobody answers, each solver step (group games, playoffs) still ends after
# this long, as before.
SOLVER_STEP_MINUTES = NUMBERS['solverStepMinutes']
