"""Bug drill: plant known bugs one at a time and check that the tests catch each one.

A test suite that stays green when the code is broken gives false comfort.
This drill copies the repo to a scratch folder, plants one bug from the
catalogue below, runs the suites named for it, and expects at least one of
them to fail. The repo itself is never changed.

Usage (from the repo root, after `npm ci` in tests/):
    python tools/bug_drill.py               # every bug
    python tools/bug_drill.py M5 P3         # only these
    python tools/bug_drill.py --shard 2/4   # every 4th bug, from the 2nd: part 2 of 4
    python tools/bug_drill.py --list

The night run plays the drill in 7 parts at the same time (--shard 1/7 to 7/7):
in one piece it takes longer than a job may run.

Each result is one of:
    CAUGHT   a suite failed, as it should
    MISSED   every suite passed with the bug in place: a gap in the tests
    STALE    the code the bug changes is gone or appears twice: update the catalogue

Any MISSED or STALE makes the drill fail. Bugs M1-M9 and P1-P5 are the
14 breakages from the December 2026 review that the tests then missed.
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
PY = sys.executable
PYTEST = [PY, '-m', 'pytest', '-q', '-x', '-p', 'no:cacheprovider']

SUITES = {
    'python': PYTEST + ['tests/python', '-m', 'not slow'],
    'fingerprint': PYTEST + ['-m', 'slow', 'tests/python/test_solver_fingerprint.py::test_fingerprint_unchanged[awkward-a]'],
    'page-flow': ['node', 'tests/flow-tests.js'],
    'page-unit': ['node', 'tests/unit-tests.js'],
    'page-smoke': ['node', 'tests/smoke-test.js'],
    'page-setup': ['node', 'tests/setup-layout-tests.js'],
    'show-courts': PYTEST + ['-m', 'slow or not slow', 'tests/python/test_show_courts.py'],
    # The new engine (combined_engine.py, #60): its fast tests, and two small
    # groups of its slow ones.
    'combined': PYTEST + ['tests/python/test_combined_engine.py', '-m', 'not slow'],
    'combined-fits': PYTEST + ['-m', 'slow', 'tests/python/test_combined_engine.py', '-k', 'truly_has_no_room'],
    'combined-plans': PYTEST + ['-m', 'slow', 'tests/python/test_combined_engine.py',
                                '-k', 'offered_with_the_full_models_first_plan or keeps_the_plan_in_hand'
                                ' or next_stage_go_on'],
    'event-settings': PYTEST + ['-m', 'slow or not slow', 'tests/python/test_event_settings.py'],
    'fingerprint-settings': PYTEST + ['-m', 'slow',
                                      'tests/python/test_solver_fingerprint.py::test_fingerprint_unchanged[no-main-venue]',
                                      'tests/python/test_solver_fingerprint.py::test_fingerprint_unchanged[venue-rest-off]'],
    'page-settings': ['node', 'tests/event-settings-tests.js'],
    'event-settings-page': PYTEST + ['tests/python/test_event_settings_page.py', '-m', 'not slow'],
}

FAIL_JS = " throw new Error('planted bug');"
FAIL_PY = "\n    raise RuntimeError('planted bug')"

# id, what breaks, file, [(find, replace)], suites expected to catch it
BUGS = [
    # ── The review's 14 (Appendix D of the December 2026 review) ──
    ('M1', 'Solver import reads a field that does not exist', 'index.html',
     [('    sched = data.sched;\n    window.sched = sched;', '    sched = data.schedule;\n    window.sched = sched;')], ['page-flow']),
    ('M2', 'Edit Mode move calls a function that does not exist', 'index.html',
     [('function commitMoveGame(isOverride) {', 'function commitMoveGame(isOverride) { _plantedMissing();')], ['page-flow']),
    ('M3', 'Load JSON fails on entry', 'index.html',
     [('function loadSnapshot(data) {', 'function loadSnapshot(data) {' + FAIL_JS)], ['page-flow']),
    ('M4', 'Excel export fails on entry', 'index.html',
     [('function exportScheduleToXLSX() {', 'function exportScheduleToXLSX() {' + FAIL_JS)], ['page-flow']),
    ('M5', 'Group standings credit the win to the loser', 'index.html',
     [('if      (g.score1 > g.score2) { ts[g.t1].W++; ts[g.t2].L++; }',
       'if      (g.score1 > g.score2) { ts[g.t2].W++; ts[g.t1].L++; }')], ['page-flow']),
    ('M6', 'Validate Edited Excel fails on entry', 'index.html',
     [('function validateEditedExcel(file) {', 'function validateEditedExcel(file) {' + FAIL_JS)], ['page-flow']),
    ('M7', 'Audit Schedule fails on entry', 'index.html',
     [('function runScheduleAudit() {', 'function runScheduleAudit() {' + FAIL_JS)], ['page-flow']),
    ('M8', 'In-page scheduler: same-venue rest rule off', 'index.html',
     [('return !!(teamSlotBusy[pfx + (si - 1)] || teamSlotBusy[pfx + si] || teamSlotBusy[pfx + (si + 1)]);',
       'return !!teamSlotBusy[pfx + si];')], ['page-smoke', 'page-unit']),
    ('M9', 'Page time helper toM is one minute off', 'index.html',
     [("function toM(t) { var p = (t || '00:00').split(':'); return parseInt(p[0]) * 60 + parseInt(p[1]); }",
       "function toM(t) { var p = (t || '00:00').split(':'); return parseInt(p[0]) * 60 + parseInt(p[1]) + 1; }")],
     ['page-flow', 'page-unit']),
    ('P1', 'Health report fails on entry', 'validator.py',
     [('def report_health(config, games):', 'def report_health(config, games):' + FAIL_PY)], ['python']),
    ('P2', 'Health comparison fails on entry', 'validator.py',
     [('def compare_health(ctx, orig_recs, edit_recs):', 'def compare_health(ctx, orig_recs, edit_recs):' + FAIL_PY)], ['python']),
    ('P3', 'Requested training game fails whenever one is requested', 'scheduler.py',
     [("    required = ctx.get('required_training_games') or []\n    if not required:\n        return []\n",
       "    required = ctx.get('required_training_games') or []\n    if not required:\n        return []\n"
       "    raise RuntimeError('planted bug')\n")], ['python']),
    ('P4', 'Blank-day rotation skips its rest and venue-change checks', 'scheduler.py',
     [('                if not _keeps_rest(t1_load + t2_load, s_min, slot_venue, ctx):\n                    continue\n',
       '')], ['python']),
    ('P5', 'Server time helper is one minute off', 'scheduler.py',
     [('    return int(parts[0]) * 60 + int(parts[1] if len(parts) > 1 else 0)',
       '    return int(parts[0]) * 60 + int(parts[1] if len(parts) > 1 else 0) + 1')], ['python']),

    # ── The page flow (story 2.7) ──
    ('F1', 'Standings sort by points difference the wrong way', 'index.html',
     [('if (dB !== dA) return dB - dA;', 'if (dB !== dA) return dA - dB;')], ['page-flow']),
    ('F2', 'Seeding always takes the group winner', 'index.html',
     [('if (grp && grp.complete && grp.order[posIdx]) game[field] = grp.order[posIdx];',
       'if (grp && grp.complete && grp.order[posIdx]) game[field] = grp.order[0];')], ['page-flow']),
    ('F3', 'A typed score is stored one point too high', 'index.html',
     [('if (isFirst) game.score1 = isNaN(val) ? null : val;', 'if (isFirst) game.score1 = isNaN(val) ? null : val + 1;')],
     ['page-flow']),
    ('F4', 'The validate request loses the group of every game', 'index.html',
     [("divName: d.name, group: gk || (g.group || ''),", "divName: d.name, group: '',")], ['page-flow']),
    ('F5', 'Load JSON keeps the old divisions', 'index.html',
     [('divisions        = data.divisions        || divisions;', 'divisions        = divisions;')], ['page-flow']),
    ('F6', 'Edit Mode move keeps the old court', 'index.html',
     [('_mgGameRef.court = tgt.court;', '_mgGameRef.court = _mgGameRef.court;')], ['page-flow']),

    # ── After the solver (story 2.8) ──
    ('S1', 'Blank-day training games may use a court that is taken', 'scheduler.py',
     [("                    c = courts[c_idx]\n                    if (day, t_str, c['name']) in occupied:\n"
       "                        continue\n                    if _is_blacked_out(ctx, c_idx, day, s_min):",
       "                    c = courts[c_idx]\n                    if False:\n"
       "                        continue\n                    if _is_blacked_out(ctx, c_idx, day, s_min):")], ['python']),
    ('S2', 'Blank-day rotation never moves a blank', 'scheduler.py',
     [('MIN_IMPROVEMENT = 3', 'MIN_IMPROVEMENT = 3000')], ['python']),
    ('S3', 'Requested training game ignores the preferred venue', 'scheduler.py',
     [("tier = 0 if c['venue'].lower() == pref_venue else 1", 'tier = 0')], ['python']),
    ('S4', 'Requested training game ignores venue blackouts', 'scheduler.py',
     [('                    if _is_blacked_out(ctx, c_idx, day, s_min): continue\n                    free += 1',
       '                    free += 1'),
      ('                    if _is_blacked_out(ctx, c_idx, day, s_min): continue\n                    return (c_idx, c, t_str)',
       '                    return (c_idx, c, t_str)')], ['python']),
    ('S5', 'Validator stops checking court double-booking', 'validator.py',
     [("        if k in seen:\n            v.append('%s and %s both on", "        if k in seen and False:\n            v.append('%s and %s both on")],
     ['python']),
    ('S6', 'Health report counts every game twice', 'validator.py',
     [("by_div[r['div']]['total'] += 1", "by_div[r['div']]['total'] += 2")], ['python']),
    ('S7', 'Generate route hides solver errors', 'app.py',
     [('            return jsonify(result), 422', '            return jsonify(result), 200')], ['python']),
    ('S8', 'No-blank-day warnings are dropped', 'scheduler.py',
     [("    sched['noBlankDayWarnings'] = unplaced + remaining", "    sched['noBlankDayWarnings'] = None")], ['python']),

    # ── The steps after the solve obey the rules (story 3.7) ──
    ('T1', 'Training game with an open opponent ignores venue rules', 'scheduler.py',
     [("        team_courts = (all_courts if allowed is None else set(allowed)) - team_blocked_courts.get((div, team), set())",
       "        team_courts = all_courts")], ['python']),
    ('T2', 'Training game with an open opponent ignores the late arrival', 'scheduler.py',
     [("        arrival = team_arrival_min.get((div, team, day), -1)", "        arrival = -1")], ['python']),
    ('T3', 'Steps after the solve ignore playoff games a team may play', 'scheduler.py',
     [("                for t in members.get((div, m.group(1)), []):", "                for t in []:")], ['python']),
    ('T4', 'Requested training games are invisible to the later steps', 'scheduler.py',
     [("        sched['trainingGames'] = list(required_games)\n", "")], ['python']),
    ('T5', 'Requested training game may go where a team of its group is barred', 'scheduler.py',
     [("pick = _pick(eff_allowed, True) or _pick(eff_allowed, False)",
       "pick = _pick(eff_allowed, True) or _pick(div_allowed, True) or _pick(eff_allowed, False)")], ['python']),
    ('T6', 'Requested training game ignores late arrivals in its group', 'scheduler.py',
     [("        latest_arrival = max([team_arrival_min.get((div_name, tm, day), -1) for tm in group_teams] or [-1])",
       "        latest_arrival = -1")], ['python']),
    ('T7', 'Blank-day rotation ignores the games limit of a playoff day', 'scheduler.py',
     [("            day_limit = max(max_gpd - 1, 1)", "            day_limit = max_gpd"),
      ("        if _most_games(t1_load) >= max_gpd or _most_games(t2_load) >= max_gpd:\n            return None\n", "")],
     ['python']),
    ('T8', 'Blank-day rotation uses the slots kept for playoffs', 'scheduler.py',
     [("            if s_idx not in window:\n", "            if False:\n")], ['python']),
    ('T9', 'Blank-day rotation moves a group game after the playoffs began', 'scheduler.py',
     [("            if first_po is not None and (dest_day, s_min) >= first_po:\n", "            if False:\n")], ['python']),
    ('T10', "Blank-day rotation takes away a team's only main-venue group game", 'scheduler.py',
     [("                if must_stay_main and c_idx not in main_courts:\n", "                if False:\n")], ['python']),

    # ── Every result checked before you see it (story 3.6, server part) ──
    ('C1', 'A failed step after the solve loses the schedule', 'scheduler.py',
     [('    except Exception as e:\n        import traceback\n        traceback.print_exc()\n        out = assembled\n',
       '    except ZeroDivisionError as e:\n        import traceback\n        traceback.print_exc()\n        out = assembled\n')],
     ['python']),
    ('C2', 'A step after the solve that fails half way leaves its changes', 'scheduler.py',
     [('_apply_no_blank_day_check(copy.deepcopy(assembled), ctx)', '_apply_no_blank_day_check(assembled, ctx)')],
     ['python']),
    ('C3', 'Generate stops sending the rule check', 'app.py',
     [("        result['check'] = check_result(config, result)\n", '')], ['python']),
    ('C4', 'A blackout with a misspelt venue is not listed', 'scheduler.py',
     [('        if name not in venues:\n', '        if False:\n')], ['python']),

    # ── The solver model (caught by the fingerprint, story 2.6) ──
    ('E1', 'Phase 1: same-venue rest shortened to 120 minutes', 'scheduler.py',
     [('                                if rule_rest and same_v and gap < REST_SAME_VENUE:\n'
       '                                    model.add(x[g1, d, s1, c1] + x[g2, d, s2, c2] <= 1)',
       '                                if rule_rest and same_v and gap < 120:\n'
       '                                    model.add(x[g1, d, s1, c1] + x[g2, d, s2, c2] <= 1)')], ['fingerprint']),
    ('E2', 'Phase 1: one extra game per team per day', 'scheduler.py',
     [('model.add(sum(terms) <= effective_gpd)', 'model.add(sum(terms) <= effective_gpd + 1)')], ['fingerprint']),
    ('E3', 'Phase 2: venue-change rest shortened to 240 minutes', 'scheduler.py',
     [('required = REST_SAME_VENUE if v1 == v2 else po_venue_change_rest',
       'required = REST_SAME_VENUE if v1 == v2 else 240')], ['fingerprint']),

    # ── The referee itself (story 2.3) ──
    ('R1', 'Referee: venue-change rest shortened to 240 minutes', 'referee.py',
     [('                          MIN_GAMES_PER_TEAM, MAX_GAMES_PER_TEAM)\n',
       '                          MIN_GAMES_PER_TEAM, MAX_GAMES_PER_TEAM)\nREST_VENUE_CHANGE = 240\n')], ['python']),
    ('R2', 'Referee stops checking court double-booking', 'referee.py',
     [("            if b['start'] - a['start'] < SLOT_MINUTES:\n                _break(breaks, 'court_double_booked'",
       "            if False:\n                _break(breaks, 'court_double_booked'")], ['python']),
    ('R3', 'Referee stops checking the main-venue group game', 'referee.py',
     [('    _check_main_venue(setup, games, breaks, notes)\n', '')], ['python']),
    # Story 3.6, part 2: the playoff order, and unplaced games tried in every free slot.
    ('R4', 'Referee stops checking the playoff order', 'referee.py',
     [('    _check_playoff_order(games, tokens, breaks)\n', '')], ['python']),
    ('R5', 'Referee: a Final may start while its semi-final is still on', 'referee.py',
     [("(f['day'], f['start'] + SLOT_MINUTES) > (g['day'], g['start'])",
       "(f['day'], f['start']) > (g['day'], g['start'])")], ['python']),
    ('U1', 'Referee: unplaced games are not tried in the free slots', 'referee.py',
     [('found, tried, why = _free_slot(setup, games, court_venue, breaks, u)', "found, tried, why = None, 0, ''")],
     ['python']),
    ('U2', 'Referee: a free slot is judged without the game in it', 'referee.py',
     [('_hard_rules(setup, games + [g], court_venue)', '_hard_rules(setup, games, court_venue)')], ['python']),
    ('U3', 'Referee: a busy court counts as a free slot', 'referee.py',
     [('abs(start - s) < SLOT_MINUTES for s in busy', 'abs(start - s) < 0 for s in busy')], ['python']),
    ('U4', 'Nightly excuses an unplaced game that would fit', 'tools/nightly.py',
     [("        return not brk.get('freeSlot')", '        return True')], ['python']),

    # ── Brackets and 4 to 5 games per team (story 3.8, #51) ──
    ('B1', 'Two-group semi-finals: the group winners meet before the Final', 'scheduler.py',
     [("'t1': '1st Group A', 't2': '2nd Group B'})", "'t1': '1st Group A', 't2': '1st Group B'})")], ['python']),
    ('B2', 'Placement games against a team that does not exist come back', 'scheduler.py',
     [('    return _drop_ghost_placement_games(po_games, divisions)', '    return po_games')], ['python']),
    ('B3', 'Page: placement games against a team that does not exist come back', 'index.html',
     [('(_groupPlaceExists(groups, m.t1) && _groupPlaceExists(groups, m.t2))', 'true')], ['page-unit']),
    ('B4', 'Phase 2: semi-finals of one bracket may be on different days', 'scheduler.py',
     [('                po_model.add(on1 <= on2 + 1 - placed_vars[p2])\n'
       '                po_model.add(on2 <= on1 + 1 - placed_vars[p1])\n', '')], ['fingerprint']),
    ('B5', 'No training games for the teams the bracket leaves short', 'scheduler.py',
     [('    for r in _bracket_shortfall(divisions, po_games, min(min_games, max_games)):', '    for r in []:')],
     ['python']),
    ('B6', 'A training game for a group place may start before the group has finished', 'scheduler.py',
     [('                if s_min <= group_done_after:\n                    return True\n', '')], ['python']),
    ('B7', 'Two training games for the same place do not see each other', 'scheduler.py',
     [("        for key, entries in _team_day_load({'trainingGames': [game]}, ctx).items():\n"
       "            load[key].extend(entries)\n", '')], ['python']),
    ('R6', 'Referee stops checking games per team', 'referee.py',
     [('    _check_games_per_team(setup, games, tokens, breaks)\n', '')], ['python']),
    ('R7', "Referee stops checking that a bracket's semi-finals share a day", 'referee.py',
     [('    _check_semis_same_day(games, tokens, breaks)\n', '')], ['python']),
    ('N1', 'Nightly excuses too few games in a division whose layout has a bracket', 'tools/nightly.py',
     [("        return brk.get('div') in known_divs", '        return True')], ['python']),
    ('B8', 'Days without a game ignore the training games already placed', 'scheduler.py',
     [("    for tg in sched.get('trainingGames') or []:\n        if isinstance(tg.get('day'), int)",
       "    for tg in []:\n        if isinstance(tg.get('day'), int)")], ['python']),
    ('B9', 'Games per day count one game per group place at most', 'scheduler.py',
     [('    return named + max(max(by_place.values(), default=0), 1 if open_game else 0)',
       '    return named + (1 if by_place or open_game else 0)')], ['python']),
    ('B10', 'A training game for the last day never tries an earlier day', 'scheduler.py',
     [('        for try_day in (range(day, -1, -1) if last else [day]):', '        for try_day in [day]:')],
     ['python']),
    # ── Generate stops for divisions the scheduler has no logic for (story 3.8a, #106) ──
    ('G1', 'Generate no longer stops for a division it cannot schedule', 'index.html',
     [('    if (!validateSupportedDivisions()) return;\n', '')], ['page-unit', 'page-flow']),
    ('G2', 'The page accepts 3 groups of 3, which has no playoff plan', 'index.html',
     [('    [3, 3], [4, 3], [3, 4],', '    [3, 3, 3], [3, 3], [4, 3], [3, 4],')], ['page-unit']),
    ('G3', 'The stop message offers Cancel as well as OK', 'index.html',
     [("the groups, then Generate again.</div>',\n      okLabel: 'OK',\n      hideCancel: true\n",
       "the groups, then Generate again.</div>',\n      okLabel: 'OK'\n")], ['page-unit', 'page-flow']),
    ('G4', 'The Groups tab no longer marks a division Generate will stop for', 'index.html',
     [('      var _support = hasOversized ? null : divisionSupportProblem(d);', '      var _support = null;')],
     ['page-unit', 'page-flow']),

    # ── Show courts (#107) ──
    ('SC1', 'The solver no longer prefers the show courts for the ticked Finals', 'scheduler.py',
     [("        pen = SHOW_COURT_WEIGHT * _age_weight(po_games[p]['divName'])",
       "        pen = 0 * _age_weight(po_games[p]['divName'])")], ['show-courts']),
    ('SC2', 'Show courts are a hard rule again, so a Final can be left out', 'scheduler.py',
     [('                        obj_terms.append(pen * y[p, d, s, c])',
       '                        po_model.add(y[p, d, s, c] == 0)')], ['show-courts']),
    ('SC3', 'Show courts share the court ordering with the venue\'s other courts', 'scheduler.py',
     [('    if show_court_finals:\n        po_court_groups = []', '    if False:\n        po_court_groups = []')],
     ['show-courts']),
    ('SC4', 'The show-court weight is big enough to move a Final away from its time', 'scheduler.py',
     [('SHOW_COURT_WEIGHT = 4\n', 'SHOW_COURT_WEIGHT = 50\n')], ['python']),
    ('SC5', 'The page sends ticked divisions that are not in the team list', 'index.html',
     [('        showCourtDivs: showCourtDivsInUse(),', '        showCourtDivs: showCourts.divs.slice(),')],
     ['page-unit']),
    ('SC6', 'Load JSON forgets which divisions were ticked', 'index.html',
     [('divs: Array.isArray(sf.showCourtDivs) ? sf.showCourtDivs.slice() : DEFAULT_SHOW_COURT_DIVS.slice()',
       'divs: DEFAULT_SHOW_COURT_DIVS.slice()')], ['page-unit']),
    ('SC7', 'The warning misses Finals kept in the Playoffs group (as the solver stores them)', 'index.html',
     [("        _dayDivGames(dv).forEach(function (g) {\n          if (g.lbl !== 'FINAL'",
       "        (dv.games || []).forEach(function (g) {\n          if (g.lbl !== 'FINAL'")], ['page-unit']),
    ('SC8', 'No warning right after Generate', 'index.html',
     [("      'success');\n    warnShowCourtMisses();", "      'success');")], ['page-unit']),
    ('SC9', 'The Schedule tab no longer shows the show-court note', 'index.html',
     [('    if (_scMisses.length) {', '    if (false) {')], ['page-unit']),
    # ── Games per team: "At least" and "At most" in Setup (story 3.8c, #108) ──
    ('GP1', 'The engine ignores "At most" from Setup', 'scheduler.py',
     [("    max_games = MAX_GAMES_PER_TEAM if raw_max is None or raw_max == '' else int(raw_max)",
       '    max_games = MAX_GAMES_PER_TEAM')], ['python']),
    ('GP2', 'A blank day is filled with a paired training game even for a team already at "At most"', 'scheduler.py',
     [('            if totals[(div_name, t)] >= max_games:', '            if False:')], ['python']),
    ('GP3', 'A blank day gets a training game with an open opponent even for a team already at "At most"',
     'scheduler.py',
     [("        if totals[(div, team)] >= max_games:\n            still.append(dict(entry, reason='maxGamesPerTeam'))",
       "        if False:\n            still.append(dict(entry, reason='maxGamesPerTeam'))")], ['python']),
    ('GP4', "A training game just placed does not count for the team's next blank day", 'scheduler.py',
     [('        totals[(div, team)] += 1\n', '')], ['python']),
    ('GP5', 'The training games for a short place can take it above "At most"', 'scheduler.py',
     [('_bracket_shortfall(divisions, po_games, min(min_games, max_games))',
       '_bracket_shortfall(divisions, po_games, min_games)')], ['python']),
    ('GP6', 'A training game the page asks for is kept for a place already at "At most"', 'scheduler.py',
     [('    required_training_games = [r for r in required_training_games if not _place_full(r)]\n', '')],
     ['python']),
    ('GP7', 'The referee no longer says whether a place has too few or too many games', 'referee.py',
     [("breaks[-1].update({'group': letter, 'place': place, 'kind': kind,",
       "breaks[-1].update({'group': letter, 'place': place, 'kind': None,")], ['python']),
    ('GP8', 'The page does not send "At least" to the solver', 'index.html',
     [('        minGamesPerTeam: gpt.min,\n', '')], ['page-unit', 'page-flow']),
    ('GP9', 'Generate runs when "At least" is bigger than "At most"', 'index.html',
     [('    if (!problems.length && a.value > b.value) {', '    if (false) {')], ['page-unit']),
    ('GP10', 'The Schedule note leaves out the places with too many games', 'index.html',
     [("+ section('under', 'fewer than') + section('over', 'more than')", "+ section('under', 'fewer than')")],
     ['page-unit']),
    ('GP11', 'Load JSON forgets "At least"', 'index.html',
     [("        setField('minGamesPerTeam', sf.minGamesPerTeam != null && sf.minGamesPerTeam !== ''\n"
       "          ? sf.minGamesPerTeam : String(DEFAULT_MIN_GAMES_PER_TEAM));",
       "        setField('minGamesPerTeam', String(DEFAULT_MIN_GAMES_PER_TEAM));")], ['page-unit']),
    ('GP12', "A schedule from the fallback scheduler keeps the last solver schedule's note", 'index.html',
     [('    gamesPerTeamCheck = null;   // no server rule check for this schedule (#108)\n', '')], ['page-unit']),
    # Removing a team on Setup (#110).
    ('RT1', 'The x on Setup leaves the removed team in its group', 'index.html',
     [('        if (at !== -1) { groups[gi].splice(at, 1); break; }\n', '        if (at !== -1) { break; }\n')],
     ['page-unit']),
    # Never silently replaced by the backup scheduler (#48).
    ('FB1', 'A solver answer with no schedule falls back to the backup scheduler again', 'index.html',
     [('            _showNoSchedule(why.title, why.reason, why.what);\n',
       '            _runGreedyGenerate();\n')], ['page-flow']),
    ('FB2', 'A lost connection falls back to the backup scheduler again', 'index.html',
     [("        _showNoSchedule('Can\\u2019t reach the scheduler',\n          'The page lost its connection",
       "        _runGreedyGenerate(); if (0) _showNoSchedule('Can\\u2019t reach the scheduler',\n          'The page lost its connection")],
     ['page-flow']),
    ('FB3', 'With no server, the backup scheduler runs without asking', 'index.html',
     [('      else _askForDraft();\n', '      else _runGreedyGenerate();\n')], ['page-unit']),
    ('FB4', 'A failed server check at page load is not tried again at Generate', 'index.html',
     [('      if (ok) _runCPSatGenerate();\n', '      if (ok && _cpSatAvailable === null) _runCPSatGenerate();\n')],
     ['page-flow']),
    ('FB5', 'A schedule from the backup scheduler is not labelled', 'index.html',
     [("    schedEngine = 'fallback';   // labelled on screen and in every hand-out (#48)\n", '')], ['page-unit']),
    ('FB6', 'The CSV leaves out which scheduler made it', 'index.html',
     [('    if (schedEngine) { rows.push([]); rows.push([engineLabel(schedEngine)]); }\n', '')], ['page-unit']),
    ('FB7', 'The Excel Group Stage sheet leaves out which scheduler made it', 'index.html',
     [('      rows.push([engineLabel(schedEngine)]);\n      rows.push([]);\n', '')], ['page-unit']),
    ('FB8', 'The printed court grid leaves out which scheduler made it', 'index.html',
     [("        + '<div class=\"day-hdr\">' + day.label + '</div>'\n        + _printMadeByHtml()\n",
       "        + '<div class=\"day-hdr\">' + day.label + '</div>'\n")], ['page-unit']),
    ('FB9', 'Load JSON forgets which scheduler made the schedule', 'index.html',
     [("        schedEngine = (data.engine === 'solver' || data.engine === 'fallback') ? data.engine\n",
       "        schedEngine = false ? data.engine\n")], ['page-unit']),
    ('FB10', 'The backup scheduler learns a new rule', 'index.html',
     [("    schedEngine = 'fallback';   // labelled on screen and in every hand-out (#48)\n",
       "    schedEngine = 'fallback';   // labelled on screen and in every hand-out (#48)\n"
       "    if (teamAvailability.length > 999) scheduleWarnings.push('planted');\n")], ['page-unit']),
    ('FB11', 'A server error is shown without escaping', 'index.html',
     [(".replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;') + '</em>',\n",
       " + '</em>',\n")], ['page-flow']),
    ('FB12', 'The message for settings that do not fit leaves out the numbers', 'index.html',
     [('    var known = typeof games === \'number\' && typeof slots === \'number\';\n',
       '    var known = false;\n')], ['page-flow']),
    ('FB13', 'The server no longer sends the numbers for the message', 'scheduler.py',
     [("                        'groupGames': ctx['num_rr'],\n", '')], ['python']),
    # Safe Generate (#52).
    ('SG1', 'Generate replaces entered scores without asking', 'index.html',
     [('    if (work.scores || work.moved) {\n', '    if (false) {\n')], ['page-unit']),
    ('SG2', 'Games moved by hand are not counted before Generate', 'index.html',
     [('      if (g.manualOverride || g.isManual) moved++;\n', '')], ['page-unit']),
    ('SG3', 'Enter replaces the schedule instead of keeping it', 'index.html',
     [("        cancelLabel: 'Keep the current schedule',\n        focusCancel: true\n",
       "        cancelLabel: 'Keep the current schedule',\n        focusCancel: false\n")], ['page-unit']),
    ('SG4', 'A deleted default venue rule comes back when the team list is redrawn', 'index.html',
     [('      if (_venueDefaultsDone[d.name]) return;\n', '')], ['page-unit']),
    ('SG5', 'A new team list does not get its default venue rule', 'index.html',
     [('    _venueDefaultsDone = {};   // a new team list gets its default venue rules again (#52)\n', '')],
     ['page-unit']),
    # Story 3.3 (#46): every rule number written once, in rule_numbers.json.
    ('RN1', 'The shared list changes a rule number', 'rule_numbers.json',
     [('"restVenueChangeMinutes": 270,', '"restVenueChangeMinutes": 240,')], ['python', 'page-unit']),
    ('RN2', "The page's copy of the list drifts", 'index.html',
     [('    restVenueChangeMinutes: 270,', '    restVenueChangeMinutes: 240,')], ['page-unit']),
    ('RN3', 'The Audit writes the venue-change rest again, the old way', 'index.html',
     [('auditCheckVenueChangeRest(REST_VENUE_CHANGE));', 'auditCheckVenueChangeRest(180));')], ['page-unit']),
    ('RN4', 'The Audit lets back-to-back games at one venue through', 'index.html',
     [('auditCheckRestBetweenGames(REST_SAME_VENUE));', 'auditCheckRestBetweenGames(SLOT_MINUTES));')], ['page-unit']),
    ('RN5', "The Audit's semi-final check ignores a venue change", 'index.html',
     [('var need = (sf.loc && d.loc && sf.loc !== d.loc) ? across : REST_SAME_VENUE;',
       'var need = REST_SAME_VENUE;')], ['page-unit']),
    # RN6 was "High Priority venue changes count as Audit failures": since #58
    # the venue-change rest has no High Priority choice, so it checks the rest
    # that venue-change rest OFF still keeps.
    ('RN6', 'The Audit lets a back-to-back venue change through with venue-change rest off', 'index.html',
     [('auditCheckVenueChangeRest(REST_SAME_VENUE));', 'auditCheckVenueChangeRest(SLOT_MINUTES));')], ['page-unit']),
    ('RN7', 'Edit Mode warns about rest rules that are switched off', 'index.html',
     [('          var need = restNeeded(sameVenue, rules);',
       '          var need = sameVenue ? REST_SAME_VENUE : REST_VENUE_CHANGE;')], ['page-unit']),
    ('RN8', 'Edit Mode lets back-to-back games at one venue through', 'index.html',
     [('    if (sameVenue || !rules.venueRest) return rules.rest ? REST_SAME_VENUE : 0;',
       '    if (sameVenue || !rules.venueRest) return rules.rest ? SLOT_MINUTES : 0;')], ['page-unit']),
    ('RN9', 'The solver writes a rest number again', 'scheduler.py',
     [("    if ctx['rule_venue_rest']:\n        return REST_VENUE_CHANGE\n",
       "    if ctx['rule_venue_rest']:\n        return 240\n")], ['python']),
    ('RN10', 'The Excel checker keeps its own venue-change rest', 'validator.py',
     [('from rule_numbers import SLOT_MINUTES, REST_SAME_VENUE, REST_VENUE_CHANGE, PREFERRED_REST\n',
       'from rule_numbers import SLOT_MINUTES, REST_SAME_VENUE, REST_VENUE_CHANGE, PREFERRED_REST\n'
       'REST_VENUE_CHANGE = 180\n')], ['python']),
    ('RN11', "Setup's Team Rest text states other numbers than the list", 'index.html',
     [('sameStart: REST_SAME_VENUE, sameReal: realRest(REST_SAME_VENUE)', 'sameStart: 120, sameReal: 30')],
     ['page-unit']),
    # Story 3.4 (#47): the organiser decides when a long solve stops.
    ('AS1', 'A better schedule does not restart the wait before the question', 'solve_control.py',
     [('            elif not self._kept:\n                self._next_ask = now + self.ask_after',
       '            elif False:\n                self._next_ask = now + self.ask_after')], ['python']),
    ('AS2', 'A better schedule does not withdraw the open question', 'solve_control.py',
     [('            if self._question is not None:\n                # "No better', '            if False:\n                # "No better')],
     ['python']),
    ('AS3', '"Keep improving" does not restart the count of better schedules', 'solve_control.py',
     [('                self._better_since_kept = 0\n                self._next_ask', '                self._next_ask')], ['python']),
    ('AS4', 'An answer to an old question is taken', 'solve_control.py',
     [("            if q is None or q['id'] != question_id:", '            if q is None:')], ['python']),
    ('AS5', '"Use it" does not stop the solver', 'solve_control.py',
     [('                self._stop_requested = True\n                solver = self._solver\n        if solver is not None:\n            solver.stop_search()\n        return True\n\n    def use_best',
       '                self._stop_requested = True\n                solver = None\n        if solver is not None:\n            solver.stop_search()\n        return True\n\n    def use_best')],
     ['python']),
    ('AS6', 'A stop asked for before the solver started is lost', 'solve_control.py',
     [('            retry = self._solver if self._stop_requested else None', '            retry = None')], ['python']),
    ('AS7', 'Cancel does not reach the next step', 'solve_control.py',
     [('            self._stop_requested = self.cancelled', '            self._stop_requested = False')], ['python']),
    ('AS8', 'The page can make the solver run longer than the server allows', 'app.py',
     [("        time_limit = min(float(config.get('solverTimeLimit', SOLVER_STEP_SECONDS)),\n                         SOLVER_STEP_SECONDS)",
       "        time_limit = float(config.get('solverTimeLimit', SOLVER_STEP_SECONDS))")], ['python']),
    ('AS9', 'The server never forgets a finished Generate', 'app.py',
     [('                        del _runs[run_id]', '                        pass')], ['python']),
    ('AS10', '"Use this schedule" in the playoffs starts another round', 'scheduler.py',
     [('        if playoffs_chosen:\n', '        if False:\n')], ['python']),
    ('AS11', 'A Generate cancelled during the group games goes on to the playoffs', 'scheduler.py',
     [("            control=control, iteration=iteration + 1)\n        if control is not None and control.cancelled:",
       "            control=control, iteration=iteration + 1)\n        if False:")], ['python']),
    ('AS12', 'A stop before any schedule is reported as time running out', 'scheduler.py',
     [("'stoppedByUser': bool(control is not None and control.last_step_stopped),", "'stoppedByUser': False,")],
     ['python']),
    ('AS13', 'The page still sends its own time limit', 'index.html',
     [('    // No time limit is sent: the server sets how long the solver may run, and',
       '    config.solverTimeLimit = 3000;\n    // No time limit is sent: the server sets how long the solver may run, and')],
     ['page-flow']),
    ('AS14', 'Enter stops the solver instead of keeping it going', 'index.html',
     [('          // Enter keeps improving: stopping is the choice that can lose something.\n          focusCancel: true',
       '          // Enter keeps improving: stopping is the choice that can lose something.\n          focusCancel: false')],
     ['page-flow']),
    ('AS15', 'An answered question comes back while the server takes the answer', 'index.html',
     [('        if (q && !_question && !_answeredIds[q.id] && !c.stopping', '        if (q && !_question && !c.stopping')],
     ['page-flow']),
    ('AS16', 'The question stays on screen after the schedule arrives', 'index.html',
     [('        if (_question) { _question.handle.close(); _question = null; }\n      }', '      }')], ['page-flow']),
    ('AS17', 'A withdrawn question stays on screen', 'index.html',
     [('        if (_question && (!q || q.id !== _question.id || !_question.handle.isOpen())) {',
       '        if (_question && q && q.id !== _question.id) {')], ['page-flow']),
    ('AS18', 'Cancel does not tell the server to stop', 'index.html',
     [("          _sendSolveControl('cancel');\n", '')], ['page-flow']),
    ('AS19', 'The page waits forever when the server goes silent', 'index.html',
     [('        if (now - _lastPollOk > SOLVE_SILENCE_MS) { _lostServer(); return; }\n', '')], ['page-flow']),
    ('AS20', "The page's copy of the question's wait drifts", 'index.html',
     [('    askAfterQuietMinutes: 15,', '    askAfterQuietMinutes: 10,')], ['page-unit']),
    ('AS21', 'A stop before any schedule is reported as time running out (page)', 'index.html',
     [('    if (data && data.stoppedByUser) {', '    if (false) {')], ['page-flow']),
    ('AS22', '"Use the best so far" is offered before there is a schedule', 'index.html',
     [("        useBtn.style.display = (c.step && c.found && !c.stopping) ? '' : 'none';",
       "        useBtn.style.display = (c.step && !c.stopping) ? '' : 'none';")], ['page-flow']),
    ('AS23', 'A tab that slept in the background reports a lost connection', 'index.html',
     [('        if (now - _lastTick > SOLVE_ASLEEP_MS) _lastPollOk = now;\n', '')], ['page-flow']),
    ('AS24', 'A Generate cancelled elsewhere is shown as a server error', 'index.html',
     [('    if (data && data.cancelled) {', '    if (false) {')], ['page-flow']),
    ('AS25', '"Use the best so far" hides the playoff games it would leave out', 'index.html',
     [('        var missing = playoffs && c.total && c.placed < c.total',
       '        var missing = false && c.total && c.placed < c.total')], ['page-flow']),

    # ── The RULE CHECK box on the Schedule tab (story 3.6, #49) ──
    ('RC1', 'A schedule from the backup scheduler shows the last solver check', 'index.html',
     [("    if (schedEngine === 'fallback') return { kind: 'backup' };\n", '')], ['page-unit']),
    ('RC2', 'Games moved by hand do not make the check out of date', 'index.html',
     [('      moved: !!sched.editedByHand || countScheduleWork().moved > 0,',
       '      moved: false,')], ['page-unit', 'page-flow']),
    ('RC3', 'A Setup change after Generate is not noticed', 'index.html',
     [('      setupChanged: !!(key && key !== ruleCheck.setupKey)',
       '      setupChanged: false')], ['page-unit']),
    ('RC4', 'The Schedule tab is not redrawn after a Setup change', 'index.html',
     [("    if (id === 'schedule') refreshRuleCheckBox();\n", '')], ['page-unit']),
    ('RC5', 'Load JSON says the setup changed because the team order differs', 'index.html',
     [('      (c.divisions || []).forEach(function(d) { if (Array.isArray(d.teams)) d.teams.sort(); });\n', '')],
     ['page-unit']),
    ('RC6', 'A clean check lists a broken rule', 'index.html',
     [('    return ((c && c.rules) || []).filter(function(r) { return r && r.breaks > 0; })',
       '    return ((c && c.rules) || []).filter(function(r) { return r && r.breaks >= 0; })')], ['page-unit', 'page-flow']),
    ('RC7', 'Excel exports with broken rules without asking', 'index.html',
     [('    if (!broken.length) { go(); return; }', '    { go(); return; }')], ['page-unit']),
    ('RC8', 'Enter exports with broken rules (Export is the default)', 'index.html',
     [("      cancelLabel: 'Cancel',\n      focusCancel: true\n    }, function(ok) { if (ok) go(); });",
       "      cancelLabel: 'Cancel',\n      focusCancel: false\n    }, function(ok) { if (ok) go(); });")], ['page-unit']),
    ('RC9', 'A game the scheduler missed is not flagged in the red banner', 'index.html',
     [('    if (fc.freeSlot) {\n      var f = fc.freeSlot;', '    if (false) {\n      var f = fc.freeSlot;')], ['page-unit']),
    ('RC10', 'Save JSON drops the rule check', 'index.html',
     [("      ruleCheck: schedEngine === 'solver' ? ruleCheck : null,", '      ruleCheck: null,')], ['page-unit', 'page-flow']),
    ('RC11', 'Load JSON ignores the saved rule check', 'index.html',
     [("        ruleCheck = schedEngine === 'solver' ? _ruleCheckFrom(data.ruleCheck) : null;",
       '        ruleCheck = null;')], ['page-unit', 'page-flow']),
    ('RC12', 'Text from the server is put on the page as HTML', 'index.html',
     [("        + unmatched.map(function(t) { return '<li>' + escHtml(t) + '</li>'; }).join('') + '</ul>'",
       "        + unmatched.map(function(t) { return '<li>' + t + '</li>'; }).join('') + '</ul>'")], ['page-unit']),
    ('RC13', 'A new backup schedule keeps the old solver check', 'index.html',
     [('      ruleCheck = null;   // the backup\'s schedule is not checked (#49)\n', '')], ['page-unit']),
    ('RC14', 'Picking a training opponent leaves the check as if nothing changed', 'index.html',
     [('      sched.trainingGames[tgIdx].t2 = team;\n      _markEditedByHand();\n',
       '      sched.trainingGames[tgIdx].t2 = team;\n')], ['page-unit']),
    ('RC15', 'A check that could not run is shown as "All rules kept"', 'index.html',
     [("      kind: c && !c.error && Array.isArray(c.rules) ? 'checked' : 'failed',",
       "      kind: c && Array.isArray(c.rules || []) ? 'checked' : 'failed',")], ['page-unit']),
    # Progress you can see (#54): the bar on every tab, the browser tab's title, pop-ups.
    ('PB1', 'The progress bar never shows on the other tabs', 'index.html',
     [("bar.style.display = _solveUi && !onSetup ? '' : 'none';", "bar.style.display = 'none';")], ['page-flow']),
    ('PB2', 'The browser tab title does not say an answer is needed', 'index.html',
     [("(_solveUi.asking ? '❓ Your answer is needed'", "(false ? '❓ Your answer is needed'")], ['page-flow']),
    ('PB3', 'Closing the page during Generate does not ask first', 'index.html',
     [('    if (!_solveUi) return;\n    e.preventDefault();', '    return;\n    e.preventDefault();')], ['page-flow']),
    ('PB4', 'The page asks for notifications by itself', 'index.html',
     [("    _awayTitle = '';\n",
       "    _awayTitle = '';\n    if (window.Notification && !_notifyOn) window.Notification.requestPermission();\n")],
     ['page-flow']),
    ('PB5', 'A pop-up comes while the organiser is looking at the page', 'index.html',
     [("if (!_notifyOn || !N || N.permission !== 'granted' || !_pageAway()) return;",
       "if (!_notifyOn || !N || N.permission !== 'granted') return;")], ['page-flow']),
    ('PB6', '"Schedule ready" stays in the title after the organiser comes back', 'index.html',
     [("if (_awayTitle && !_pageAway()) { _awayTitle = ''; _refreshTitle(); }", 'return;')], ['page-flow']),
    ('PB7', 'The bar\'s Cancel button does nothing', 'index.html',
     [('if (cancel) cancel.onclick', 'if (false) cancel.onclick')], ['page-flow']),
    ('PB8', 'The bar stays after Generate ends', 'index.html',
     [('        _solveOver = true;\n        solveUiStop();\n', '        _solveOver = true;\n')], ['page-flow']),
    ('PB9', 'No schedule while away: the title does not say so', 'index.html',
     [("    solveUiOutcome('none');\n", '')], ['page-flow']),
    ('PB10', 'Between the solver steps the bar shows no progress', 'index.html',
     [('step: _solveControlText || _solveProgressText,', 'step: _solveControlText,')], ['page-flow']),
    # The opponent picker and "At most" games per team (#113).
    ('AM1', 'The opponent picker lets a team at "At most" be picked', 'index.html',
     [('      return n !== null && n >= gpt.max;', '      return false;')], ['page-flow']),
    ('AM2', 'The opponent picker greys out only teams above "At most" (off by one)', 'index.html',
     [('      return n !== null && n >= gpt.max;', '      return n !== null && n > gpt.max;')], ['page-flow']),
    ('AM3', 'A team can be picked before the count arrives', 'index.html',
     [("      if (gpt === 'checking') disabled = ' disabled';   // not before the count is known", '')],
     ['page-flow']),
    ('AM4', 'An answer for a closed picker is used by the next one', 'index.html',
     [("      if (ask !== _gptAsked || !modal.classList.contains('active')) return;",
       "      if (!modal.classList.contains('active')) return;")], ['page-flow']),
    ('AM5', 'The picker uses 5 instead of Setup\'s "At most"', 'index.html',
     [('      finish({ max: data.max, most: most });', '      finish({ max: 5, most: most });')], ['page-flow']),
    ('AM6', 'With no server the picker does not say games per team were not checked', 'index.html',
     [("    return _cpSatAvailable ? 'checking' : { notChecked: 'no server' };",
       "    return _cpSatAvailable ? 'checking' : { max: 99, most: {} };")], ['page-flow']),
    ('AM7', 'A broken "At most" in Setup is counted anyway', 'index.html',
     [("    if (readGamesPerTeam().problems.length) return { notChecked: 'first fix “Games per team” in Setup' };", '')],
     ['page-flow']),
    ('AM8', 'The count leaves out a group with a game missing', 'referee.py',
     [('_team_game_ranges(setup, games, tokens, complete_only=False)',
       '_team_game_ranges(setup, games, tokens, complete_only=True)')], ['python']),
    ('AM9', 'The count gives the fewest games, not the most', 'referee.py',
     [('(min(was[0], lo), max(was[1], hi))', '(min(was[0], lo), min(was[1], hi))')], ['python']),
    ('AM10', 'The games-per-team endpoint ignores the schedule', 'app.py',
     [("referee.games_per_team(body['config'], body['sched'])", "referee.games_per_team(body['config'], {})")],
     ['python']),
    # The server gives out the page and its calls only (#32).
    ('AH1', 'The server gives out project files', 'app.py',
     [("app = Flask(__name__, static_folder=None)", "app = Flask(__name__, static_folder='.', static_url_path='')")],
     ['python']),
    ('AH2', 'The laptop server is open to the whole network', 'app.py',
     [("host = os.environ.get('HOST', '127.0.0.1')", "host = os.environ.get('HOST', '0.0.0.0')")], ['python']),
    ('AH3', 'The hosted copy leaves out a file the server needs', '.dockerignore',
     [("!solve_control.py\n", "")], ['python']),
    # Nothing hidden: Generate uses only what today's setup has (#34).
    ('AN1', 'A people count for a team that is not playing switches the shuttle balance', 'scheduler.py',
     [("        if dn and tn and px > 0 and (dn, tn) in team_div:", "        if dn and tn and px > 0:")], ['python']),
    ('AN2', 'A zone for a team that is not playing decides which venues are balanced', 'scheduler.py',
     [("        if dn and tn and zn in ('white', 'black') and (dn, tn) in team_div:",
       "        if dn and tn and zn in ('white', 'black'):")], ['python']),
    ('AN3', 'The setup check leaves out people counts', 'scheduler.py',
     [("            add('peopleCount', ", "            0 and add('peopleCount', ")], ['python']),
    ('AN4', 'The panel above Generate hides the old entries', 'index.html',
     [("    } else if (st && st.leftovers && st.leftovers.length) {", "    } else if (false) {")], ['page-flow']),
    ('AN5', 'Errors fade after 6 seconds again', 'index.html',
     [("    if (!sticky && (type === 'info' || type === 'success')) {", "    if (!sticky) {")], ['page-flow']),
    ('AN6', 'A Venue Priority Rule whose division is gone shows another division', 'index.html',
     [("      if (divisions.length && rule.divName && !divisions.some(", "      if (false && rule.divName && !divisions.some(")],
     ['page-flow']),
    ('AN7', 'An old entry from the server is shown as page code', 'index.html',
     [("      var li = function(t) { return '<li>' + escHtml(t) + '</li>'; };",
       "      var li = function(t) { return '<li>' + t + '</li>'; };")], ['page-flow']),
    ('AN8', 'An older setup check replaces a newer one', 'index.html',
     [("      if (ask !== _setupUseAsked) return;   // a newer check is on its way\n", "")], ['page-flow']),
    # Add Training Game: the first team follows "At most" too (#128).
    ('AT1', 'Add Training Game lets a team at "At most" be the first team', 'index.html',
     [('      opt.disabled = _atgFull(opt.value);', '      opt.disabled = false;')], ['page-flow']),
    ('AT2', '"Pick opponent" accepts a first team already at "At most"', 'index.html',
     [('      if (_atgFull(raw)) {', '      if (false) {')], ['page-flow']),
    ('AT3', 'The first team can be chosen before the count arrives', 'index.html',
     [("    tSel.disabled = g === 'checking';", '    tSel.disabled = false;')], ['page-flow']),
    ('AT4', 'An answer for a closed Add Training Game window is used by the next one', 'index.html',
     [("      if (ask !== _gptAsked || !atgModal.classList.contains('active')) return;",
       "      if (!atgModal.classList.contains('active')) return;")], ['page-flow']),
    ('AT5', 'Add Training Game greys out only teams above "At most" (off by one)', 'index.html',
     [('    return n !== null && n >= _atgGpt.max;', '    return n !== null && n > _atgGpt.max;')], ['page-flow']),
    # Capacity Check (#130): counted the way the scheduler counts.
    ('CC1', 'Capacity Check counts group games wrong (off by one)', 'index.html',
     [('return s + k * (k - 1) / 2; }, 0);', 'return s + k * (k + 1) / 2; }, 0);')], ['page-unit', 'page-flow']),
    ('CC2', 'Capacity Check counts one playoff game too few', 'index.html',
     [('    row.po = po.length;\n', '    row.po = po.length - 1;\n')], ['page-unit', 'page-flow']),
    ('CC3', 'Capacity Check gives training games to semi-final places', 'index.html',
     [('      var short = inSemis[k] ? 0 : Math.max(0, target - games[k]);',
       '      var short = Math.max(0, target - games[k]);')], ['page-unit']),
    ('CC4', 'Capacity Check counts training games above "At most"', 'index.html',
     [('    var target = Math.min(minG, maxG);\n', '    var target = minG;\n')], ['page-unit']),
    ('CC5', 'Capacity Check keeps the first closed slot of a venue restriction open', 'index.html',
     [('            return (b.afterTime && t >= toM(b.afterTime)) || (b.beforeTime && t < toM(b.beforeTime));',
       '            return (b.afterTime && t > toM(b.afterTime)) || (b.beforeTime && t < toM(b.beforeTime));')],
     ['page-unit', 'page-flow']),
    ('CC6', 'Capacity Check matches a restriction\'s venue without case (the scheduler does not)', 'index.html',
     [('b && b.venue === s.name && b.day === d;', 'b && String(b.venue).toLowerCase() === String(s.name).toLowerCase() && b.day === d;')],
     ['page-unit']),
    ('CC7', 'A division Generate would stop for gets an ordinary row', 'index.html',
     [('    if (stop) {\n      var splitIssue', '    if (false) {\n      var splitIssue')], ['page-unit', 'page-flow']),
    ('CC8', 'A "what if" number changes the team list Generate sends', 'index.html',
     [('      else capWhatIf[div.name] = v;\n', '      else { capWhatIf[div.name] = v; div.teams = div.teams.slice(0, v); }\n')], ['page-flow']),
    ('CC9', 'The Capacity Check does not refresh when a court count changes', 'index.html',
     [("    page.addEventListener('input', onSetupEdit);\n", '')], ['page-flow']),
    ('CC10', 'A new team list keeps the old "what if" numbers', 'index.html',
     [('    capWhatIf = {};            // and the Capacity Check starts from it (#130)\n', '')], ['page-flow']),
    ('CC11', 'Capacity Check says "Fits" with less than 10% spare', 'index.html',
     [("    else if (tightest.ratio < 0.1) status = 'tight';", "    else if (tightest.ratio < 0.05) status = 'tight';")],
     ['page-unit', 'page-flow']),
    ('CC12', 'Capacity Check misses that a team can\'t play its group games at the games-per-day limit', 'index.html',
     [('      if (!d.stop && d.rrPerTeam > cfg.maxGPD * groupDays) {', '      if (false) {')], ['page-unit', 'page-flow']),

    # ── Event settings on the Setup screen (#58) ──
    ('EP1', 'Generate sends the default bus size, whatever the box says', 'index.html',
     [('        busSeats: busSeatsToSend(),\n', '        busSeats: DEFAULT_BUS_SEATS,\n')], ['page-settings', 'page-setup']),
    ('EP2', 'A bus size with decimals or other characters is taken', 'index.html',
     [('    var n = /^\\d+$/.test(raw) ? parseInt(raw, 10) : NaN;\n    if (!isNaN(n) && n >= 1 && n <= BUS_SEATS_LIMIT)',
       '    var n = parseInt(raw, 10);\n    if (!isNaN(n) && n >= 1 && n <= BUS_SEATS_LIMIT)')],
     ['page-settings']),
    ('EP3', 'Generate goes ahead with a bus size it can\'t use', 'index.html',
     [('    if (!validateBusSize()) return;\n', '')], ['page-settings']),
    ('EP4', 'Shuttles off still shows the shuttle fields', 'index.html',
     [("    b.classList.toggle('no-shuttles', !shuttlesOn());", "    b.classList.toggle('no-shuttles', false);")],
     ['page-settings']),
    ('EP5', 'Area 1\'s line does not show the bus size Generate uses', 'index.html',
     [("        : _saPart('shuttles on, bus size ' + sf.busSeats + ' seats'));",
       "        : _saPart('shuttles on'));")], ['page-settings', 'page-setup']),
    ('EP6', 'Zones off: Generate still sends the team zones', 'index.html',
     [('      teamZones: zonesOn() ? teamZones : [],\n', '      teamZones: teamZones,\n')], ['page-settings']),
    ('EP7', 'Zones off: Generate still sends the people counts', 'index.html',
     [('      teamPax: zonesOn() ? teamPax : [],\n', '      teamPax: teamPax,\n')], ['page-settings']),
    ('EP8', 'Zones off: Generate still sends the zone rules', 'index.html',
     [('      zoneVenueRules: zonesOn() ? zoneVenueRules : [],\n', '      zoneVenueRules: zoneVenueRules,\n')],
     ['page-settings']),
    ('EP9', 'Zones off: Generate still asks about "Shuttle data incomplete"', 'index.html',
     [('    if (!zonesOn()) { _unsetTeams = []; _unsetPax = []; }\n', '')], ['page-settings']),
    ('EP10', 'Zones off: the opponent picker still keeps a team away by its zone', 'index.html',
     [("    if (zonesOn() && (tz === 'white' || tz === 'black')) {", "    if (tz === 'white' || tz === 'black') {")],
     ['page-settings']),
    ('EP11', 'Zones off: the Excel Groups sheet still lists the zones', 'index.html',
     [('    (zonesOn() ? teamZones || [] : []).forEach(function(e) {', '    (teamZones || []).forEach(function(e) {')],
     ['page-settings']),
    ('EP12', 'Load JSON forgets that zones were off', 'index.html',
     [("        setChecked('zonesOn', sf.zonesOn !== false);\n", '')], ['page-settings']),
    ('EP13', 'Generate does not send "No main venue"', 'index.html',
     [('        noMainVenue: noMainVenue(),\n', '        noMainVenue: false,\n')], ['page-settings', 'page-setup']),
    ('EP14', 'With no main venue, show courts are still kept', 'index.html',
     [('    if (noMainVenue()) return [];\n    var main = _mainVenueName();', '    var main = _mainVenueName();')],
     ['page-settings']),
    ('EP15', 'With no main venue, Parse Teams still adds the U18 BOYS main-venue rule', 'index.html',
     [("      if (!isGirls && n.indexOf('18') !== -1 && !noMainVenue()) {", "      if (!isGirls && n.indexOf('18') !== -1) {")],
     ['page-settings']),
    ('EP16', 'Show courts match the main venue by part of its name again', 'index.html',
     [('    var mine = getCourts().filter(function (c) { return isMainVenueName(c.loc, main); });',
       '    var mine = getCourts().filter(function (c) { return String(c.loc).indexOf(main) !== -1; });')],
     ['page-settings']),
    ('EP17', "The Audit's main-venue row matches the venue by part of its name again", 'index.html',
     [('      var isMV = isMainVenueName(g.loc, mv);   // the whole name, as the engine (#141)',
       '      var isMV = String(g.loc).indexOf(mv) !== -1;')], ['page-settings']),
    ('EP18', 'Generate sends the main-venue group game as Mandatory, whatever is chosen', 'index.html',
     [('        mainVenueGroupGame: mainVenueGroupGame(),\n', "        mainVenueGroupGame: 'mandatory',\n")],
     ['page-settings', 'page-setup']),
    ('EP19', 'While that rule is Mandatory, a team or zone block takes in the main venue', 'index.html',
     [("  function mainVenueBlockable() { return mainGroupGameInUse() !== 'mandatory'; }",
       '  function mainVenueBlockable() { return true; }')], ['page-settings']),
    ('EP20', 'With no main venue, the Audit still checks the main-venue group game', 'index.html',
     [('    var mvg = mainGroupGameInUse();\n', '    var mvg = mainVenueGroupGame();\n')], ['page-settings']),
    ('EP21', 'The Audit counts a High Priority miss of the main-venue group game as a failure', 'index.html',
     [("auditCheckMainVenueGuarantee(rules.mainVenue), mvg === 'high-priority');",
       'auditCheckMainVenueGuarantee(rules.mainVenue), false);')], ['page-settings']),
    ('EP22', 'Generate sends the lunch break as on, whatever the switch says', 'index.html',
     [('        lunchBreak: lunchBreakOn(),\n', '        lunchBreak: true,\n')], ['page-settings', 'page-setup']),
    ('EP23', 'No lunch break: the page still leaves out the lunch slots', 'index.html',
     [('    return w ? { s: toM(w.s), e: toM(w.e) } : { s: -1, e: -1 };',
       "    return { s: toM(getFieldVal('lS') || '13:30'), e: toM(getFieldVal('lE') || '14:30') };")],
     ['page-settings']),
    ('EP24', 'Edit Mode: venue-change rest off allows no gap across venues again', 'index.html',
     [('    if (sameVenue || !rules.venueRest) return rules.rest ? REST_SAME_VENUE : 0;\n',
       '    if (sameVenue) return rules.rest ? REST_SAME_VENUE : 0;\n    if (!rules.venueRest) return 0;\n')],
     ['page-unit']),
    ('EP25', 'The venue-change rest can be set to High Priority again', 'index.html',
     [('id="venueRestModePriority" value="priority" disabled tabindex="-1">', 'id="venueRestModePriority" value="priority">')],
     ['page-settings', 'page-setup']),
    ('EP26', 'Load JSON keeps an old High Priority venue-change rest', 'index.html',
     [("        setChecked('venueRestModeMandatory', true);\n        setChecked('venueRestModePriority', false);\n",
       "        setChecked('venueRestModeMandatory', sf.venueRestModeMandatory);\n"
       "        setChecked('venueRestModePriority', sf.venueRestModeMandatory === false);\n")],
     ['page-setup']),
    ('EP27', 'The setup fingerprint counts the new settings at their defaults (every saved schedule looks changed)',
     'index.html',
     [('        if (Object.prototype.hasOwnProperty.call(sf, k) && sf[k] === EVENT_SETTING_DEFAULTS[k]) delete sf[k];',
       '        if (false) delete sf[k];')], ['page-setup']),
    ('EP28', '"What Generate will use" lists the settings notes among the old entries', 'index.html',
     [("        var k = SETTING_NOTE_KINDS[it && it.kind] || 'old';\n", "        var k = 'old';\n")],
     ['page-settings']),
    ('EP29', 'Venue-change rest off: the Audit still asks a Final at another venue for the full venue-change rest',
     'index.html',
     [('        auditCheckFinalsSequencing(poRestAcrossVenues(rules.venueRest)));',
       '        auditCheckFinalsSequencing(REST_VENUE_CHANGE));')], ['page-unit']),
    # The review of #58 (PR #155) and the screen check.
    ('EP30', "A bold word in a switch's text breaks its line again", 'index.html',
     [('.rule-lbl > strong{font-family',
       '.rule-lbl strong{font-family')],
     ['page-settings']),
    ('EP31', "With no main venue, 6 Rules' line does not list who goes first for the main venue's courts", 'index.html',
     [("      unused.push('who goes first for the courts at ' + main);\n",
       '')],
     ['page-settings']),
    ('EP32', 'With no main venue, "Who goes first" still shows the main venue\'s courts as used', 'index.html',
     [('    var none = noMainVenue(), showCourtsUsed = !none && showCourts.on;',
       '    var none = false, showCourtsUsed = showCourts.on;')],
     ['page-settings']),
    ('EP33', "A bus size Generate can't use is not marked on its box", 'index.html',
     [("    if (bad) el.setAttribute('aria-invalid', 'true'); else el.removeAttribute('aria-invalid');",
       "    el.removeAttribute('aria-invalid');")],
     ['page-settings']),
    ('EP34', 'Load JSON of a file from before #58 does not say Generate now uses its bus size', 'index.html',
     [('        if (oldFileBus) {\n',
       '        if (false) {\n')],
     ['page-settings']),
    ('EP35', 'Load JSON of a file with no usable bus size keeps the bus size on screen', 'index.html',
     [("        shuttleConfig.busCapacity = typeof fileBus === 'number' && isFinite(fileBus) && fileBus >= 1 ? fileBus : DEFAULT_BUS_SEATS;",
       "        if (typeof fileBus === 'number' && isFinite(fileBus) && fileBus >= 1) shuttleConfig.busCapacity = fileBus;")],
     ['page-settings']),
    ('EP36', 'A required training game asks for Blanes, whatever the main venue (or with none)', 'index.html',
     [("          preferredVenue: noMainVenue() ? '' : _mainVenueName(),\n",
       "          preferredVenue: 'Blanes',\n")],
     ['page-settings']),
    ('EP37', 'A schedule made with no lunch break does not remember it', 'index.html',
     [("    if (sched && typeof sched === 'object' && !_lunchSentWith(setupKey)) sched.lunchBreak = false;\n",
       '')],
     ['page-settings']),
    ('EP38', 'The hand-outs follow the lunch switch on Setup, not the schedule', 'index.html',
     [('    if (sched && sched.lunchBreak === false) return null;\n',
       '    if (!lunchBreakOn()) return null;\n')],
     ['page-settings']),
    ('EP39', "While every team must play a group game at the main venue, a zone block's kept main venue shows unticked", 'index.html',
     [("            var kept = isMain && venuesList.indexOf(v) !== -1;\n            var checked = venuesList.indexOf(v) !== -1 ? ' checked' : '';",
       "            var kept = isMain && venuesList.indexOf(v) !== -1;\n            var checked = !isMain && venuesList.indexOf(v) !== -1 ? ' checked' : '';")],
     ['page-settings']),
    ('EP40', "While every team must play a group game at the main venue, a team block's kept main venue shows unticked", 'index.html',
     [("            var checked = rule.venues.indexOf(v) !== -1 ? ' checked' : '';",
       "            var checked = !isMain && rule.venues.indexOf(v) !== -1 ? ' checked' : '';")],
     ['page-settings']),
    ('EP41', "6 Rules' line says a block on the main venue is used while every team must play a group game there", 'index.html',
     [('      var kept = mainOpen ? vs.filter(function(v) { return isMainVenueName(v, main); }) : [];',
       '      var kept = [];')],
     ['page-settings']),
    ('EP42', 'Zones off: Generate sends the bus size the box says', 'index.html',
     [('  function busSeatsToSend() { return zonesOn() ? readBusSize().seats : DEFAULT_BUS_SEATS; }',
       '  function busSeatsToSend() { return readBusSize().seats; }')],
     ['page-settings']),
    ('EP43', 'Zones off: Generate stops for a bus size nothing uses', 'index.html',
     [('    if (!zonesOn() || !b.problem) return true;',
       '    if (!b.problem) return true;')],
     ['page-settings']),
    ('EP44', "Zones off: 1 Event's line still shows a bus size", 'index.html',
     [("      p.push(_saPart('bus size not used (zones off)'));\n",
       "      p.push(_saPart('bus size ' + sf.busSeats + ' seats'));\n")],
     ['page-settings']),
    ('EP45', 'Shuttles off: Generate still sends the zones and people counts when zones are ticked', 'index.html',
     [("  function zonesOn() { return shuttlesOn() && _isChecked('zonesOn', true); }",
       "  function zonesOn() { return _isChecked('zonesOn', true); }")],
     ['page-settings']),
    ('EP46', 'The Finals time moves without a word when lunch or the hours change', 'index.html',
     [('  function _finalsDropdownAfterChange() { _sayFinalsTimeMove(renderFinalsDropdown); }',
       '  function _finalsDropdownAfterChange() { renderFinalsDropdown(); }')],
     ['page-settings']),
    ('EP47', 'Capacity Check leaves out the lunch slots with no lunch break', 'index.html',
     [('      var slots = cfg.lunch === false ? buildTimeSlots(',
       '      var slots = false ? buildTimeSlots(')],
     ['page-settings']),
    ('EP48', 'With the main venue box empty, Edit Mode takes a block on Blanes while every team must play a group game there', 'index.html',
     [('    if (!mainVenueBlockable() && isMainVenueName(venueName, _mainVenueName())) return false;',
       "    if (!mainVenueBlockable() && isMainVenueName(venueName, (document.getElementById('mainVenue') || {}).value || '')) return false;")],
     ['page-settings']),
    ('EP49', 'Opponent picker: venue-change rest off allows no gap across venues again', 'index.html',
     [('        if (gap < restNeeded(sameV, { rest: ruleRest, venueRest: ruleVenueRest })) restOK = false;',
       '        if (gap < (sameV || ruleVenueRest ? restNeeded(sameV, { rest: ruleRest, venueRest: ruleVenueRest }) : 0)) restOK = false;')],
     ['page-settings']),
    ('EP50', 'With no main venue, the main-venue rules in 6 Rules can still be changed', 'index.html',
     [("    if (rules) { rules.classList.toggle('mv-unused', none); rules.disabled = none; }",
       "    if (rules) { rules.classList.toggle('mv-unused', none); }")],
     ['page-settings']),
    ('EP51', '"What Generate will use" shows the settings no main venue leaves unused as a warning', 'index.html',
     [("        parts[k === 'unused' && it.kind === 'mainVenue' && sf.noMainVenue ? 'info' : k].push(it);",
       '        parts[k].push(it);')],
     ['page-settings']),
    ('EP52', "The draft question does not say which settings of today's setup the draft ignores", 'index.html',
     [('    var ignored = _draftIgnores();\n',
       '    var ignored = [];\n')],
     ['page-settings']),
    ('EP53', "The page's default bus size is not the engine's", 'index.html',
     [('  var DEFAULT_BUS_SEATS = 55;\n',
       '  var DEFAULT_BUS_SEATS = 50;\n')],
     ['event-settings-page']),

    # ── Event settings, the engine side (#141) ──
    ('ES1', 'The solver ignores "no main venue"', 'scheduler.py',
     [("    has_main_venue = not _setting_on(sf.get('noMainVenue'), False)\n", '    has_main_venue = True\n')],
     ['python']),
    ('ES2', 'With no main venue the Final and 3rd place are still kept at the main venue', 'scheduler.py',
     [('        main_venue_final = main_venue_3rd = main_venue_sf = False\n', '        pass\n')],
     ['python', 'fingerprint-settings']),
    ('ES3', 'With no main venue, phase 2 still prefers the main venue', 'scheduler.py',
     [('                    elif has_main_venue and c not in blanes_courts:\n',
       '                    elif c not in blanes_courts:\n')], ['fingerprint-settings']),
    ('ES4', 'High Priority "group game at the main venue" is a hard rule after all', 'scheduler.py',
     [("        if main_group_game == 'mandatory':\n            model.add(sum(blanes_terms) >= 1)",
       "        if main_group_game != 'off':\n            model.add(sum(blanes_terms) >= 1)")], ['event-settings']),
    ('ES5', 'A Mandatory block on the main venue is stripped even when the rule is High Priority', 'scheduler.py',
     [("    keep_main_open = has_main_venue and main_group_game == 'mandatory'\n",
       '    keep_main_open = True\n')], ['python']),
    ('ES6', 'Phase 1: venue-change rest off allows no gap across venues again', 'scheduler.py',
     [('                                elif not same_v and gap < venue_change_rest:\n',
       "                                elif ctx['rule_venue_rest'] and not same_v and gap < venue_change_rest:\n")],
     ['fingerprint-settings']),
    ('ES7', 'Phase 2: venue-change rest off still asks for the full venue-change rest', 'scheduler.py',
     [('    po_venue_change_rest = max(_venue_change_rest(ctx), REST_SAME_VENUE)\n',
       '    po_venue_change_rest = REST_VENUE_CHANGE\n')], ['fingerprint-settings']),
    ('ES8', 'Steps after the solve: venue-change rest off allows no gap across venues again', 'scheduler.py',
     [('    return REST_SAME_VENUE if ctx[\'rule_rest\'] else 0\n', '    return 0\n')], ['python']),
    ('ES9', 'No lunch break is ignored', 'scheduler.py',
     [('    if lunch_break:\n', '    if True:\n')], ['python']),
    ('ES10', 'The main venue is matched by part of its name again', 'scheduler.py',
     [("    return (venue or '').strip().lower() == (main_venue or '').strip().lower()\n",
       "    return (main_venue or '').strip().lower() in (venue or '').strip().lower()\n")], ['python']),
    ('ES11', 'Referee: "no main venue" is ignored', 'referee.py',
     [("        self.has_main_venue = not _truthy(sf.get('noMainVenue'), False)\n", '        self.has_main_venue = True\n')],
     ['python']),
    ('ES12', 'Referee: a High Priority miss of the main-venue group game is a break', 'referee.py',
     [("        if not at_main[(div, team)] and setup.main_group_game == 'high-priority':\n", '        if False:\n')],
     ['python']),
    ('ES13', 'Referee: venue-change rest off allows no gap across venues again', 'referee.py',
     [('                    elif not same_venue and not setup.rule_venue_rest and setup.rule_rest and gap < REST_SAME_VENUE:\n',
       '                    elif False:\n')], ['python']),
    ('ES14', 'Referee: the main venue is matched by part of its name again', 'referee.py',
     [("        return self.has_main_venue and (venue or '').strip().lower() == self.main_venue.lower()\n",
       "        return self.has_main_venue and self.main_venue.lower() in (venue or '').lower()\n")], ['python']),
    ('ES15', 'Referee: no lunch break is ignored', 'referee.py',
     [("        self.lunch_break = _truthy(sf.get('lunchBreak'), True)\n", '        self.lunch_break = True\n')],
     ['python']),
    ('ES16', 'Excel checker: venue-change rest off allows no gap across venues again', 'validator.py',
     [('            elif not same_v and gap < venue_change_rest:\n',
       "            elif ctx['rule_venue_rest'] and not same_v and gap < venue_change_rest:\n")], ['python']),
    ('ES17', 'Excel checker: a High Priority miss of the main-venue group game fails the check', 'validator.py',
     [("    if ctx['main_group_game'] == 'mandatory':\n        add('Every team plays", "    if True:\n        add('Every team plays")],
     ['python']),
    # The review fixes of #141.
    ('ES18', 'Setup check: a block on the main venue that leaves a Final no place is not listed', 'scheduler.py',
     [("            if on and mode == 'mandatory'}\n", "            if False}\n")], ['python']),
    ('ES19', 'Setup check with no main venue: a block on a venue that is not there is not listed', 'scheduler.py',
     [('        skip = skip_main and has_main\n', '        skip = skip_main\n')], ['python']),
    ('ES20', 'Setup check with no main venue: the main-venue settings it does not use are not listed', 'scheduler.py',
     [('    if not has_main:\n        unused = ', '    if False:\n        unused = ')], ['python']),
    ('ES21', 'An empty setting switches it off again (no lunch break)', 'scheduler.py',
     [("        if not v:\n            return default\n        return v not in ('0', 'false', 'no', 'off')\n",
       "        return v not in ('', '0', 'false', 'no', 'off')\n")], ['python']),
    ('ES22', 'Referee: an empty setting switches it off again (no lunch break)', 'referee.py',
     [("        if not s:\n            return default\n        return s not in ('0', 'false', 'no', 'off')\n",
       "        return s not in ('', '0', 'false', 'no', 'off')\n")], ['python']),
    ('ES23', 'The solver reads a null venue-change rest as off again', 'scheduler.py',
     [("    rule_venue_rest = _setting_on(sf.get('ruleVenueRest'), True)\n",
       "    rule_venue_rest = sf.get('ruleVenueRest', True)\n")], ['python']),
    ('ES24', 'The solver reads the same-venue rest switch as written again ("false" means on)', 'scheduler.py',
     [("    rule_rest = _setting_on(sf.get('ruleRest'), True)\n", "    rule_rest = sf.get('ruleRest', True)\n")],
     ['python']),
    ('ES25', 'Excel checker: with both rest rules off the title says 270 min again', 'validator.py',
     [("        across_text = 'venue-change rest off'\n",
       "        across_text = '%d min across venues' % REST_VENUE_CHANGE\n")], ['python']),
    ('ES26', 'Excel checker: the High Priority note lists a division kept away from the main venue', 'validator.py',
     [('for key in missed if key[0] not in kept_away]', 'for key in missed]')], ['python']),
    ('ES27', 'The High Priority main-venue weight goes above two games back to back', 'scheduler.py',
     [('MAIN_GROUP_GAME_MISS_WEIGHT = 10_000\n', 'MAIN_GROUP_GAME_MISS_WEIGHT = 30_000\n')], ['python']),
    # #58: what a switched-off setting keeps is not used by the engine
    # (tests/python/test_event_settings_page.py).
    ('ES28', 'No lunch break: the old lunch start still moves a game time', 'scheduler.py',
     [('        lunch_start = lunch_end = -1      # no lunch window: no slot falls in it\n',
       "        lunch_start = lunch_end = _time_to_min(sf.get('lS', '13:30'))\n")],
     ['event-settings-page']),
    ('ES29', 'With no main venue, ticked semi-finals are still kept at the main venue', 'scheduler.py',
     [('        main_venue_final = main_venue_3rd = main_venue_sf = False\n',
       '        main_venue_final = main_venue_3rd = False\n')],
     ['event-settings-page']),
    ('ES30', "With no main venue, the main venue's courts are still found (show courts)", 'scheduler.py',
     [("    blanes_courts = ([i for i, c in enumerate(courts) if _is_main_venue(c['venue'], main_venue)]\n                     if has_main_venue else [])\n",
       "    blanes_courts = [i for i, c in enumerate(courts) if _is_main_venue(c['venue'], main_venue)]\n")],
     ['event-settings-page']),
    ('ES31', 'A zone block takes in the main venue while every team must play a group game there', 'scheduler.py',
     [('        venues_lower = {v.lower() for v in rule_venues}\n        if keep_main_open:\n            venues_lower.discard(main_venue_lower)\n',
       '        venues_lower = {v.lower() for v in rule_venues}\n')],
     ['event-settings-page']),
    ('ES32', 'A team with no zone counts as White (shuttles off still balances buses)', 'scheduler.py',
     [("    team_zone = {}          # (div, team) -> 'white' | 'black'\n",
       "    team_zone = {key: 'white' for key in team_div}\n")],
     ['event-settings-page']),
    ('ES33', 'A required training game asked for at no venue still goes to Blanes first', 'scheduler.py',
     [("        pref_venue = (req.get('preferredVenue') or '').lower()\n",
       "        pref_venue = (req.get('preferredVenue') or 'Blanes').lower()\n")],
     ['event-settings-page']),
    ('ES34', 'A required training game goes to Blanes first, whatever venue it asks for', 'scheduler.py',
     [("                    tier = 0 if c['venue'].lower() == pref_venue else 1\n",
       "                    tier = 0 if c['venue'].lower() == 'blanes' else 1\n")],
     ['event-settings-page']),

    # ── The new engine (combined model, #60; off until #147 switches it) ──
    # Each hard rule of the model taken out in turn: a rule test of
    # tests/python/test_combined_engine.py ("Each hard rule binds") must fail.
    ('CE1', 'New engine: no rest between two group games at one venue', 'combined_engine.py',
     [('            same_clash = rule_rest and gap < REST_SAME_VENUE\n', '            same_clash = False\n')],
     ['combined']),
    ('CE2', 'New engine: a venue change needs only the rest of one venue', 'combined_engine.py',
     [('            diff_clash = rule_vrest and gap < REST_VENUE_CHANGE\n',
       '            diff_clash = rule_vrest and gap < REST_SAME_VENUE\n')], ['combined']),
    ('CE3', 'New engine: no rest between a group game and a playoff game', 'combined_engine.py',
     [('        p_days = sorted({d for (d, _s, _c) in po_cells[p]} & rr_day_set)\n', '        p_days = []\n')],
     ['combined']),
    ('CE4', 'New engine: no venue-change rest between a group game and a playoff game', 'combined_engine.py',
     [('                                po_lits = [lit for v2 in venues if v2 != v for lit in po_at_venue[p, d, s2, v2]]\n',
       '                                po_lits = []\n')], ['combined']),
    ('CE5', 'New engine: one slot is rest enough from a semi-final to the Final', 'combined_engine.py',
     [('                m.add(po_time[b] - po_time[a] >= REST_SAME_VENUE).only_enforce_if(both)\n',
       '                m.add(po_time[b] - po_time[a] >= SLOT_MINUTES).only_enforce_if(both)\n'),
      ('                    m.add(po_time[b] - po_time[a] >= REST_SAME_VENUE\n',
       '                    m.add(po_time[b] - po_time[a] >= SLOT_MINUTES\n')], ['combined']),
    ('CE6', 'New engine: no venue-change rest from a semi-final to the Final', 'combined_engine.py',
     [('                          + (REST_VENUE_CHANGE - REST_SAME_VENUE) * (po_venue[a, v] - po_venue[b, v])\n',
       '                          + 0 * (po_venue[a, v] - po_venue[b, v])\n')], ['combined']),
    ('CE7', 'New engine: a Final may be played before its semi-final', 'combined_engine.py',
     [('                m.add(po_time[b] - po_time[a] >= REST_SAME_VENUE).only_enforce_if(both)\n',
       '                m.add(po_time[b] - po_time[a] >= -horizon).only_enforce_if(both)\n'),
      ('                    m.add(po_time[b] - po_time[a] >= REST_SAME_VENUE\n',
       '                    m.add(po_time[b] - po_time[a] >= -horizon\n')], ['combined']),
    ('CE8', 'New engine: a Final may be played without both its semi-finals', 'combined_engine.py',
     [('                    m.add(po_placed[b] <= po_placed[a])\n', '                    pass\n')], ['combined']),
    ('CE9', "New engine: a bracket's semi-finals may be on different days", 'combined_engine.py',
     [('                    m.add(on_a <= on_b + 1 - po_placed[b])\n'
       '                    m.add(on_b <= on_a + 1 - po_placed[a])\n', '                    pass\n')], ['combined']),
    ('CE10', 'New engine: one game more per day along a playoff path', 'combined_engine.py',
     [('                                m.add(sum(day_lits) + onday[a, d] + nd <= max_gpd)\n',
       '                                m.add(sum(day_lits) + onday[a, d] + nd <= max_gpd + 1)\n')], ['combined']),
    ('CE11', 'New engine: one group game more per team per day', 'combined_engine.py',
     [('                m.add(sum(day_lits) <= max_gpd)\n', '                m.add(sum(day_lits) <= max_gpd + 1)\n')],
     ['combined']),
    ('CE12', 'New engine: a group game may start after the playoffs began', 'combined_engine.py',
     [('            m.add(boundary <= po_time[p]).only_enforce_if(po_placed[p])\n', '            pass\n')],
     ['combined']),
    ('CE13', 'New engine: a team may play no group game at the main venue', 'combined_engine.py',
     [('            m.add(sum(at_main) >= 1)\n', '            m.add(sum(at_main) >= 0)\n')], ['combined']),
    ('CE14', 'New engine, place what fits: playoffs for a division with a group game missing', 'combined_engine.py',
     [('                m.add(po_placed[p] <= complete)\n', '                pass\n')], ['combined']),
    ('CE15', 'New engine, place what fits: a team may lose its main-venue game', 'combined_engine.py',
     [('                    m.add(sum(at_main) >= rr_placed[g])\n', '                    pass\n')], ['combined']),
    ('CE16', 'New engine, place what fits: the last day is kept for the playoffs again', 'combined_engine.py',
     [("    if ctx['n_days'] <= 1 or partial:\n", "    if ctx['n_days'] <= 1:\n")], ['combined']),
    # What is said about games left out, and the steps after the solve.
    ('CE17', 'New engine: games left out are not checked again, so a reason may be untrue', 'combined_engine.py',
     [('    if left_out(ctx, *best):\n', '    if False:\n')], ['combined-fits']),
    ('CE18', 'New engine, place what fits: "At most" counts playoff games that did not fit', 'combined_engine.py',
     [("    post['place_games'] = {(d['name'], letter, place): n for d in ctx['divisions']\n",
       "    post['place_games'] = ctx['place_games'] or {(d['name'], letter, place): n for d in ctx['divisions']\n")],
     ['combined']),
    ('CE19', 'New engine, place what fits: training games for a division with group games missing',
     'combined_engine.py',
     [("    post['divisions'] = [d for d in ctx['divisions'] if d['name'] not in missing]\n",
       "    post['divisions'] = list(ctx['divisions'])\n")], ['combined']),
    ('CE20', 'New engine, place what fits: the blank-day rotation may free a slot', 'combined_engine.py',
     [("    post['rr_slot_mask'] = {d: set() for d in range(ctx['n_days'])}\n", '')], ['combined']),
    # "Use the best so far" (#47) with the new engine's stages.
    ('CE21', 'New engine: "Use the best so far" offered for the first plans again', 'combined_engine.py',
     [('                ctx, built, remaining() * share, control, t0, stage=aims, report=last,\n',
       '                ctx, built, remaining() * share, control, t0, stage=aims, report=True,\n')],
     ['combined-plans']),
    ('CE22', 'New engine: a stage without a plan throws the plan in hand away', 'combined_engine.py',
     [('            elif best is None and status == cp_model.INFEASIBLE:\n',
       '            else:\n')], ['combined-plans']),
    ('CE23', 'New engine: no warning when the schedule is an earlier plan', 'combined_engine.py',
     [("    if note:\n        result.setdefault('warnings', []).append(note)\n",
       "    if False:\n        result.setdefault('warnings', []).append(note)\n")], ['combined-plans']),
    ('CE24', 'New engine: the plan in hand is never offered while the full model is slow', 'combined_engine.py',
     [('        if offer is not None and watch.n_solutions == 0 and now - started >= OFFER_AFTER_SECONDS:\n',
       '        if False:\n')], ['combined']),
    # Each stage keeps what the plan in hand has (keep_the_plan_in_hand).
    ('CE25', 'New engine: a later stage may place fewer games than the plan in hand', 'combined_engine.py',
     [('        m.add(sum(placement_weight(po[p]) * built.po_placed[p] for p in range(len(po)))\n'
       '              >= sum(placement_weight(po[p]) for p in had))\n', '        pass\n')], ['combined']),
    ('CE26', 'New engine: a later stage may have more days without a game than the plan in hand',
     'combined_engine.py', [('        m.add(sum(built.slacks) <= blanks)\n', '        pass\n')], ['combined']),
    ('CE27', 'New engine, place what fits: a later stage may drop group games of the plan in hand',
     'combined_engine.py', [('        m.add(sum(built.rr_placed) >= len(had_rr))\n', '        pass\n')],
     ['combined']),
    ('CE28', 'New engine: a later stage is handed only the games of the plan in hand, not the whole plan',
     'combined_engine.py', [('        m.clear_hints()\n        for i, value in enumerate(values):\n'
                             '            m.add_hint(m.get_int_var_from_proto_index(i), value)\n',
                             '        pass\n')], ['combined']),
    ('CE29', 'New engine: venue-change rest off (#141) is ignored instead of stopping Generate', 'combined_engine.py',
     [("    if ctx.get('rule_rest') and not ctx.get('rule_venue_rest'):\n", '    if False:\n')], ['combined']),
]


def _tracked_files():
    out = subprocess.run(['git', 'ls-files', '-z'], cwd=ROOT, capture_output=True, check=True).stdout
    return [p for p in out.decode('utf-8').split('\0') if p and not p.startswith('tests/node_modules/')]


def _copy_repo(dst):
    for rel in _tracked_files():
        src = ROOT / rel
        if src.is_file():
            target = dst / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)


def _env():
    env = dict(os.environ)
    env['PYTHONDONTWRITEBYTECODE'] = '1'   # no stale bytecode between planted bugs
    env['NODE_PATH'] = str(ROOT / 'tests' / 'node_modules')
    env.pop('GITHUB_STEP_SUMMARY', None)   # the suites' own summaries are not wanted here
    return env


def _run(suite, cwd, timeout=900):
    try:
        r = subprocess.run(SUITES[suite], cwd=cwd, env=_env(), capture_output=True, text=True,
                           encoding='utf-8', errors='replace', timeout=timeout)
        return r.returncode, r.stdout + r.stderr
    except subprocess.TimeoutExpired:
        return 124, 'timed out'


def _first_failure(output):
    for line in output.splitlines():
        s = line.strip()
        if s.startswith(('FAIL', 'FAILED', 'E  ', 'Error')):
            return s[:110]
    return ''


def drill(bug_ids=None, log=print, shard=None):
    work = pathlib.Path(tempfile.mkdtemp(prefix='bug-drill-'))
    try:
        _copy_repo(work)
        bugs = [b for b in BUGS if not bug_ids or b[0] in bug_ids]
        if shard:
            # Every n-th bug, so the slow solver bugs are spread over the parts.
            k, n = shard
            bugs = bugs[k - 1::n]
        needed = sorted({s for b in bugs for s in b[4]})
        for suite in needed:
            code, out = _run(suite, work)
            if code != 0:
                log('The %s suite fails before any bug is planted, so the drill cannot run:' % suite)
                log(out[-3000:])
                return [], 2
            log('baseline  %-12s passes' % suite)
        results = []
        for bug_id, what, rel, edits, suites in bugs:
            path = work / rel
            original = path.read_text(encoding='utf-8')
            text = original
            stale = [find for find, _ in edits if text.count(find) != 1]
            if stale:
                results.append((bug_id, what, 'STALE', '', 'the code it changes is not found exactly once'))
                log('%-4s STALE   %s' % (bug_id, what))
                continue
            for find, replace in edits:
                text = text.replace(find, replace)
            t0 = time.time()
            try:
                path.write_text(text, encoding='utf-8')
                verdict, by, detail = 'MISSED', '', ''
                for suite in suites:
                    code, out = _run(suite, work)
                    if code != 0:
                        verdict, by, detail = 'CAUGHT', suite, _first_failure(out)
                        break
            finally:
                path.write_text(original, encoding='utf-8')
            results.append((bug_id, what, verdict, by, detail))
            log('%-4s %-7s %-55s %-11s %3.0fs' % (bug_id, verdict, what[:55], by, time.time() - t0))
        bad = [r for r in results if r[2] != 'CAUGHT']
        return results, 1 if bad else 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


def markdown(results):
    lines = ['| Bug | What breaks | Result | Caught by |', '| --- | --- | --- | --- |']
    for bug_id, what, verdict, by, _detail in results:
        lines.append('| %s | %s | %s | %s |' % (bug_id, what, verdict, by))
    return '\n'.join(lines)


def parse_shard(text):
    """'2/4' -> (2, 4): part 2 of 4. Anything else stops the drill with a message."""
    try:
        k, n = (int(x) for x in text.split('/'))
    except ValueError:
        raise SystemExit('--shard wants a part like 2/4, not %r' % text)
    if not 1 <= k <= n:
        raise SystemExit('--shard %s: the part must be from 1 to %d' % (text, n))
    return k, n


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if '--list' in args:
        for bug_id, what, rel, _edits, suites in BUGS:
            print('%-4s %-60s %-13s %s' % (bug_id, what, rel, ', '.join(suites)))
        return 0
    shard = None
    for i, a in enumerate(args):
        if a == '--shard' or a.startswith('--shard='):
            value = a.split('=', 1)[1] if '=' in a else (args[i + 1] if i + 1 < len(args) else '')
            shard = parse_shard(value)
            del args[i:i + (1 if '=' in a else 2)]
            break
    # Each result is printed as soon as it is known, so a run that is stopped
    # (a job's time limit) still shows how far it got.
    results, code = drill(set(args) or None, log=lambda line: print(line, flush=True), shard=shard)
    if results:
        caught = sum(1 for r in results if r[2] == 'CAUGHT')
        part = ' (part %d of %d)' % shard if shard else ''
        print('\n%d of %d planted bugs caught%s' % (caught, len(results), part))
        summary = os.environ.get('GITHUB_STEP_SUMMARY')
        if summary:
            with open(summary, 'a', encoding='utf-8') as f:
                f.write('\n### Bug drill%s: %d of %d caught\n\n%s\n' % (part, caught, len(results), markdown(results)))
    return code


if __name__ == '__main__':
    sys.exit(main())
