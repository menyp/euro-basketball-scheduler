"""Event settings, part 1: the engine side (#141).

Five settings the owner approved on #45, each with a default that keeps past
events exactly as they were (the page does not send the new keys yet; the
screen comes in #58):

1. noMainVenue: "No main venue: all venues are equal".
2. mainVenueGroupGame: "every team plays at least 1 group game at the main
   venue", 'mandatory' (default) / 'high-priority' / 'off'.
3. ruleVenueRest switched off still keeps the same-venue rest (one empty slot,
   180 min start to start) between a team's games at two venues.
4. lunchBreak: no lunch break.
5. The main venue is matched by its whole name.

For each: what the solver is told (fast), what the referee and the Excel
checker say about a planted break, and real solves (slow). The fingerprints
of the existing test setups prove the defaults change nothing
(test_solver_fingerprint.py); the two new setups, no-main-venue and
venue-rest-off, are fingerprinted there too.
"""
import copy

import pytest

import referee
import scheduler
from rule_numbers import REST_SAME_VENUE, REST_VENUE_CHANGE
from scheduler import _build_context, _keeps_rest, _unmatched_items, _venue_change_rest, solve_schedule
from validator import validate_schedule
from helpers import get_check, iter_sched_games, load_fixture, make_config, make_division

SITES = [{"name": "Blanes", "numCourts": 3}, {"name": "Pineda", "numCourts": 2}]


def ctx_for(setup=None, sites=None, **extra):
    return _build_context(make_config([make_division("U14 BOYS", [3, 3])], sites=sites or SITES,
                                      setup=setup, **extra))


# ── The defaults: nothing changes when the keys are missing ─────────────────

def test_missing_keys_mean_the_rules_as_they_always_were():
    ctx = ctx_for()
    assert ctx["has_main_venue"] is True
    assert ctx["main_group_game"] == "mandatory"
    assert ctx["lunch_break"] is True
    assert ctx["blanes_courts"] == [0, 1, 2]
    assert ctx["main_venue_final"] is True and ctx["main_venue_3rd"] is True
    assert ctx["show_courts"] == [1, 2]
    assert (ctx["lunch_start"], ctx["lunch_end"]) == (810, 870)
    assert _venue_change_rest(ctx) == REST_VENUE_CHANGE


@pytest.mark.parametrize("name", ["june-2026", "sample-default", "march-2027-planned",
                                  "awkward-a", "awkward-b", "awkward-c"])
def test_no_existing_setup_sends_a_new_key(name):
    """So their fingerprints prove the defaults (test_solver_fingerprint.py)."""
    sf = load_fixture(name)["setupFields"]
    assert not {"noMainVenue", "mainVenueGroupGame", "lunchBreak"} & set(sf)
    assert sf["ruleVenueRest"] is True


# ── 1. No main venue ────────────────────────────────────────────────────────

def test_no_main_venue_turns_off_every_main_venue_rule():
    ctx = ctx_for({"noMainVenue": True, "mainVenue": "Blanes", "showCourts": True,
                   "mainVenueFinal": True, "mainVenue3rd": True, "mainVenueSF": True})
    assert ctx["has_main_venue"] is False
    assert ctx["blanes_courts"] == []
    assert ctx["main_group_game"] == "off"
    assert not (ctx["main_venue_final"] or ctx["main_venue_3rd"] or ctx["main_venue_sf"])
    assert ctx["show_courts"] == [] and ctx["show_court_divs"] == set()


def test_no_main_venue_lets_a_team_block_take_in_every_venue():
    """Without a main venue nothing needs keeping open: a Mandatory block on
    Blanes applies as written (with a main venue Blanes it is stripped)."""
    rule = [{"teams": [{"div": "U14 BOYS", "team": "U14 BOYS A1"}], "venues": ["Blanes"], "mode": "mandatory"}]
    assert ctx_for(teamVenueRules=rule)["team_blocked_courts"] == {}
    blocked = ctx_for({"noMainVenue": True}, teamVenueRules=rule)["team_blocked_courts"]
    assert blocked == {("U14 BOYS", "U14 BOYS A1"): {0, 1, 2}}


def test_no_main_venue_is_not_listed_as_a_main_venue_that_matches_nothing():
    cfg = make_config([make_division("U14 BOYS", [3, 3])], sites=SITES,
                      setup={"noMainVenue": True, "mainVenue": "Nowhere"})
    assert not [n for n in _unmatched_items(cfg, _build_context(cfg)) if n["kind"] == "mainVenue"]


@pytest.mark.parametrize("value, on", [(True, False), ("true", False), ("yes", False),
                                       (False, True), ("false", True), ("", True), (None, True)])
def test_no_main_venue_reads_yes_and_no_like_the_referee(value, on):
    setup = {} if value is None else {"noMainVenue": value}
    assert ctx_for(setup)["has_main_venue"] is on
    cfg = make_config([make_division("U14 BOYS", [3, 3])], sites=SITES, setup=setup)
    assert referee.Setup(cfg).has_main_venue is on


# ── 2. Every team plays a group game at the main venue ─────────────────────

@pytest.mark.parametrize("value, mode", [("mandatory", "mandatory"), ("high-priority", "high-priority"),
                                         ("High Priority", "high-priority"), ("high_priority", "high-priority"),
                                         ("off", "off"), ("OFF", "off"), (None, "mandatory"),
                                         ("sometimes", "mandatory")])
def test_the_main_venue_group_game_setting(value, mode):
    setup = {} if value is None else {"mainVenueGroupGame": value}
    assert ctx_for(setup)["main_group_game"] == mode
    cfg = make_config([make_division("U14 BOYS", [3, 3])], sites=SITES, setup=setup)
    assert referee.Setup(cfg).main_group_game == mode


def test_an_unknown_main_venue_group_game_value_is_listed():
    cfg = make_config([make_division("U14 BOYS", [3, 3])], sites=SITES, setup={"mainVenueGroupGame": "sometimes"})
    notes = [n["text"] for n in _unmatched_items(cfg, _build_context(cfg)) if n["kind"] == "mainVenue"]
    assert len(notes) == 1 and '"sometimes"' in notes[0] and "Mandatory is used" in notes[0]


@pytest.mark.parametrize("mode, stripped", [("mandatory", True), ("high-priority", False), ("off", False)])
def test_a_block_on_the_main_venue_is_kept_open_only_while_the_rule_is_mandatory(mode, stripped):
    rule = [{"teams": [{"div": "U14 BOYS", "team": "U14 BOYS A1"}], "venues": ["Blanes", "Pineda"],
             "mode": "mandatory"}]
    blocked = ctx_for({"mainVenueGroupGame": mode}, teamVenueRules=rule)["team_blocked_courts"]
    assert blocked[("U14 BOYS", "U14 BOYS A1")] == ({3, 4} if stripped else {0, 1, 2, 3, 4})


# ── 3. Venue-change rest switched off ───────────────────────────────────────

@pytest.mark.parametrize("rest, venue_rest, need", [(True, True, REST_VENUE_CHANGE), (False, True, REST_VENUE_CHANGE),
                                                    (True, False, REST_SAME_VENUE), (False, False, 0)])
def test_the_rest_after_a_venue_change(rest, venue_rest, need):
    assert _venue_change_rest(ctx_for({"ruleRest": rest, "ruleVenueRest": venue_rest})) == need


def test_the_steps_after_the_solve_keep_the_same_venue_rest_across_venues_when_the_rule_is_off():
    """Training games and the blank-day rotation use _keeps_rest."""
    ctx = ctx_for({"ruleVenueRest": False})
    at_blanes_9 = [{"time": "09:00", "loc": "Blanes"}]
    assert not _keeps_rest(at_blanes_9, 630, "Pineda", ctx)        # 10:30, 90 min: one slot, no rest
    assert _keeps_rest(at_blanes_9, 720, "Pineda", ctx)            # 12:00, 180 min
    on = ctx_for()
    assert not _keeps_rest(at_blanes_9, 720, "Pineda", on)         # on: 270 needed
    both_off = ctx_for({"ruleVenueRest": False, "ruleRest": False})
    assert _keeps_rest(at_blanes_9, 630, "Pineda", both_off)


# ── 4. No lunch break ───────────────────────────────────────────────────────

def test_no_lunch_break_keeps_every_slot_of_the_day():
    ctx = ctx_for({"lunchBreak": False, "lS": "13:30", "lE": "14:30",
                   "dayHours": [{"start": "09:00", "end": "18:00"}] * 3})
    assert ctx["day_slots"][0] == [540, 630, 720, 810, 900, 990, 1080]   # 13:30 is a slot
    with_lunch = ctx_for({"dayHours": [{"start": "09:00", "end": "18:00"}] * 3})
    assert 810 not in with_lunch["day_slots"][0]


def test_the_referee_reads_no_lunch_break_the_same_way():
    cfg = make_config([make_division("U14 BOYS", [3, 3])], sites=SITES,
                      setup={"lunchBreak": False, "dayHours": [{"start": "09:00", "end": "18:00"}] * 3})
    assert referee.Setup(cfg).day_slots == _build_context(cfg)["day_slots"]


# ── 5. The main venue is matched by its whole name ──────────────────────────

def test_a_venue_whose_name_only_contains_the_main_venue_is_not_the_main_venue():
    sites = [{"name": "Blanes", "numCourts": 2}, {"name": "Blanes Annex", "numCourts": 2}]
    assert ctx_for(sites=sites)["blanes_courts"] == [0, 1]
    cfg = make_config([make_division("U14 BOYS", [3, 3])], sites=sites)
    setup = referee.Setup(cfg)
    assert setup.is_main("Blanes") and not setup.is_main("Blanes Annex")


def test_upper_and_lower_case_and_outer_spaces_do_not_matter():
    assert ctx_for({"mainVenue": " blanes "})["blanes_courts"] == [0, 1, 2]
    cfg = make_config([make_division("U14 BOYS", [3, 3])], sites=SITES, setup={"mainVenue": " blanes "})
    assert referee.Setup(cfg).is_main("Blanes")


def test_a_main_venue_that_is_only_part_of_a_venue_name_is_listed_with_the_venue_meant():
    cfg = make_config([make_division("U14 BOYS", [3, 3])],
                      sites=[{"name": "Blanes Sports Hall", "numCourts": 3}, {"name": "Pineda", "numCourts": 2}])
    ctx = _build_context(cfg)
    assert ctx["blanes_courts"] == []
    notes = [n["text"] for n in _unmatched_items(cfg, ctx) if n["kind"] == "mainVenue"]
    assert len(notes) == 1 and 'did you mean "Blanes Sports Hall"' in notes[0]


def test_an_empty_main_venue_is_blanes_as_the_page_and_the_referee_read_it():
    assert ctx_for({"mainVenue": ""})["main_venue"] == "Blanes"
    assert ctx_for({"mainVenue": ""})["blanes_courts"] == [0, 1, 2]


# ── The referee: a planted break for each setting ───────────────────────────
# The same small schedule as test_referee.py: one group of three, a Final.

DIV = "U14 BOYS"
A1, A2, A3 = "U14 BOYS A1", "U14 BOYS A2", "U14 BOYS A3"


def ref_config(**setup):
    return {
        "divisions": [{"name": DIV, "teams": [A1, A2, A3], "manualGroups": [[A1, A2, A3]]}],
        "sites": [{"name": "Blanes", "numCourts": 2}, {"name": "Pineda", "numCourts": 1}],
        "setupFields": dict({"nDays": 2, "maxGPD": 2, "lS": "13:30", "lE": "14:30", "mainVenue": "Blanes",
                             "ruleRest": True, "ruleVenueRest": True, "venueRestMandatory": True,
                             "dayHours": [{"start": "09:00", "end": "19:00"}, {"start": "09:00", "end": "17:30"}],
                             "minGamesPerTeam": 0}, **setup),
    }


def g(t1, t2, time, court="Blanes Court 1", lbl=None):
    out = {"t1": t1, "t2": t2, "time": time, "court": court, "loc": "Pineda" if court == "Pineda" else "Blanes"}
    if lbl:
        out["lbl"] = lbl
    return out


def ref_schedule(day1, day2=None):
    day2 = day2 if day2 is not None else [g("1st Group A", "2nd Group A", "12:00", lbl="FINAL")]
    return {
        "gameDays": [
            {"label": "Day 1", "divs": [{"name": DIV, "groups": {DIV + " Group A": {"games": day1}}}]},
            {"label": "Day 2", "divs": [{"name": DIV, "groups": {DIV + " — Playoffs": {"games": day2}}}]},
        ],
        "courts": [{"court": "Blanes Court 1", "loc": "Blanes"}, {"court": "Blanes Court 2", "loc": "Blanes"},
                   {"court": "Pineda", "loc": "Pineda"}],
        "trainingGames": [],
    }


def broken(report):
    return {r for r, n in report["counts"].items() if n}


# A3 plays both its group games at Pineda; the Final is at Pineda too.
AWAY = ref_schedule([g(A1, A2, "09:00"), g(A1, A3, "14:30", court="Pineda"), g(A2, A3, "19:00", court="Pineda")],
                    [g("1st Group A", "2nd Group A", "12:00", court="Pineda", lbl="FINAL")])


def test_referee_without_the_settings_finds_both_main_venue_breaks():
    report = referee.check(ref_config(mainVenueFinal=True), copy.deepcopy(AWAY))
    assert broken(report) == {"main_venue_group_game", "finals_venue"}


def test_referee_with_no_main_venue_asks_nothing_of_the_main_venue():
    report = referee.check(ref_config(mainVenueFinal=True, noMainVenue=True), copy.deepcopy(AWAY))
    assert report["ok"], referee.summary(report)
    assert not report["notes"]


def test_referee_high_priority_main_venue_game_missed_is_a_note_not_a_break():
    report = referee.check(ref_config(mainVenueGroupGame="high-priority"), copy.deepcopy(AWAY))
    assert report["ok"], referee.summary(report)
    assert [n for n in report["notes"] if "High Priority" in n and A3 in n]


def test_referee_main_venue_group_game_off_is_not_checked():
    report = referee.check(ref_config(mainVenueGroupGame="off"), copy.deepcopy(AWAY))
    assert report["ok"] and not report["notes"]


def test_referee_mandatory_main_venue_game_is_still_a_break():
    report = referee.check(ref_config(mainVenueGroupGame="mandatory"), copy.deepcopy(AWAY))
    assert broken(report) == {"main_venue_group_game"}


def test_referee_a_venue_whose_name_only_contains_the_main_venue_does_not_count():
    cfg = ref_config()
    cfg["sites"] = [{"name": "Blanes", "numCourts": 1}, {"name": "Blanes Annex", "numCourts": 1},
                    {"name": "Pineda", "numCourts": 1}]
    s = ref_schedule([g(A1, A2, "09:00"), g(A1, A3, "14:30", court="Annex"), g(A2, A3, "19:00", court="Annex")])
    s["courts"] = [{"court": "Blanes Court 1", "loc": "Blanes"}, {"court": "Annex", "loc": "Blanes Annex"},
                   {"court": "Pineda", "loc": "Pineda"}]
    report = referee.check(cfg, s)
    assert broken(report) == {"main_venue_group_game"}
    assert [b["teams"] for b in report["breaks"]] == [[A3]]


@pytest.mark.parametrize("second, is_broken", [("10:30", True), ("12:00", False)])
def test_referee_venue_change_rest_off_still_needs_the_same_venue_rest(second, is_broken):
    s = ref_schedule([g(A1, A2, "09:00"), g(A1, A3, second, court="Pineda"), g(A2, A3, "16:00")])
    report = referee.check(ref_config(ruleVenueRest=False), s)
    assert ("rest_venue_change" in broken(report)) is is_broken
    if is_broken:
        assert "venue-change rest is off" in report["breaks"][0]["message"]


def test_referee_venue_change_rest_and_same_venue_rest_both_off():
    s = ref_schedule([g(A1, A2, "09:00"), g(A1, A3, "10:30", court="Pineda"), g(A2, A3, "16:00")])
    assert referee.check(ref_config(ruleVenueRest=False, ruleRest=False), s)["ok"]


def test_referee_no_lunch_break_accepts_a_game_at_lunch_time():
    # 13:30 and 16:30 are slots only without a lunch break.
    s = ref_schedule([g(A1, A2, "09:00"), g(A1, A3, "13:30"), g(A2, A3, "16:30")])
    assert "lunch" in broken(referee.check(ref_config(), s))
    report = referee.check(ref_config(lunchBreak=False), s)
    assert report["ok"], referee.summary(report)


# ── The Excel checker (validator.py) ────────────────────────────────────────

def vgame(t1, t2, court, time, loc, day=0):
    return {"day": day, "time": time, "court": court, "loc": loc, "divName": "D", "group": "D Group A",
            "t1": t1, "t2": t2, "lbl": ""}


def vconfig(**setup):
    return make_config([make_division("D", [4])], setup=setup)    # Blanes 6 courts, Palafolls 2


def test_validator_venue_change_rest_off_still_needs_the_same_venue_rest():
    short = [vgame("D A1", "D A2", "Court 1", "09:00", "Blanes"), vgame("D A1", "D A3", "Court 7", "10:30", "Palafolls")]
    ok = [vgame("D A1", "D A2", "Court 1", "09:00", "Blanes"), vgame("D A1", "D A3", "Court 7", "12:00", "Palafolls")]
    assert not get_check(validate_schedule(vconfig(ruleVenueRest=False), short), "rest between games")["passed"]
    assert get_check(validate_schedule(vconfig(ruleVenueRest=False), ok), "rest between games")["passed"]
    assert not get_check(validate_schedule(vconfig(), ok), "rest between games")["passed"]   # on: 270


def test_validator_main_venue_group_game_follows_the_setting():
    away = [vgame("D A1", "D A2", "Court 7", "09:00", "Palafolls")]
    assert not get_check(validate_schedule(vconfig(), away), "round-robin game at")["passed"]
    hp = validate_schedule(vconfig(mainVenueGroupGame="high-priority"), away)
    assert not [c for c in hp["checks"] if "round-robin game at" in c["rule"]]
    assert [n for n in hp["notes"] if "High Priority" in n]
    for setup in ({"mainVenueGroupGame": "off"}, {"noMainVenue": True}):
        res = validate_schedule(vconfig(**setup), away)
        assert not [c for c in res["checks"] if "round-robin game at" in c["rule"]]
        assert not [n for n in res["notes"] if "round-robin game at" in n]


# ── Real solves (slow) ──────────────────────────────────────────────────────

def _solve(cfg, seed=7):
    cfg = dict(cfg, solverSettings={"randomSeed": seed, "numWorkers": 8})
    result = solve_schedule(cfg, time_limit=60)
    assert "error" not in result, result.get("error")
    return result


def _games(result):
    return [(div, day, gm) for gm, div, day in iter_sched_games(result["sched"])]


@pytest.mark.slow
def test_solve_no_main_venue_places_a_final_the_main_venue_could_not_take():
    """Blanes is closed on the two playoff days. With a main venue the Final
    must be there (Mandatory), so it can't be placed; with no main venue it is
    placed at Pineda, and nothing asks for the main venue."""
    base = make_config([make_division("U14 BOYS", [3, 3])], sites=SITES,
                       setup={"mainVenueFinal": True, "mainVenue3rd": True},
                       venueBlackouts=[{"venue": "Blanes", "day": d, "afterTime": "08:00", "beforeTime": ""}
                                       for d in (1, 2)])
    with_main = _solve(copy.deepcopy(base))
    assert [u for u in with_main["unscheduledGames"] if u.get("lbl") == "FINAL"]
    cfg = copy.deepcopy(base)
    cfg["setupFields"]["noMainVenue"] = True
    result = _solve(cfg)
    finals = [gm for div, day, gm in _games(result) if gm.get("lbl") == "FINAL"]
    assert len(finals) == 1 and finals[0]["loc"] == "Pineda"
    report = referee.check(cfg, result["sched"], result.get("unscheduledGames") or [])
    assert report["ok"], referee.summary(report)


@pytest.mark.slow
def test_solve_high_priority_main_venue_game_gives_way_to_a_mandatory_block():
    """A1 may not play at Blanes (a Mandatory team block). Mandatory main-venue
    game (the default): the block on Blanes is stripped and A1 plays there.
    High Priority: the block wins, A1 plays only at Pineda, and the referee
    notes the miss without a break."""
    rule = [{"teams": [{"div": "U14 BOYS", "team": "U14 BOYS A1"}], "venues": ["Blanes"], "mode": "mandatory"}]
    # The Final and 3rd place are not kept at the main venue here: a group's
    # playoff games may not go where one of its teams is blocked.
    base = make_config([make_division("U14 BOYS", [3, 3])], sites=SITES, teamVenueRules=rule,
                       setup={"mainVenueFinal": False, "mainVenue3rd": False})

    def a1_venues(result):
        return {gm["loc"] for div, day, gm in _games(result) if not gm.get("lbl") and "U14 BOYS A1" in (gm["t1"], gm["t2"])}

    assert "Blanes" in a1_venues(_solve(copy.deepcopy(base)))
    cfg = copy.deepcopy(base)
    cfg["setupFields"]["mainVenueGroupGame"] = "high-priority"
    result = _solve(cfg)
    assert a1_venues(result) == {"Pineda"}
    report = referee.check(cfg, result["sched"], result.get("unscheduledGames") or [])
    assert report["ok"], referee.summary(report)
    assert [n for n in report["notes"] if "High Priority" in n and "U14 BOYS A1" in n]


@pytest.mark.slow
def test_solve_high_priority_still_gives_every_team_a_main_venue_game_when_it_can():
    cfg = make_config([make_division("U14 BOYS", [3, 3])], sites=SITES, setup={"mainVenueGroupGame": "high-priority"})
    result = _solve(cfg)
    report = referee.check(cfg, result["sched"], result.get("unscheduledGames") or [])
    assert report["ok"] and not [n for n in report["notes"] if "High Priority" in n], report["notes"]


@pytest.mark.slow
def test_solve_without_a_lunch_break_can_use_lunch_time():
    cfg = make_config([make_division("U14 BOYS", [3, 3])], sites=[{"name": "Blanes", "numCourts": 1}],
                      setup={"lunchBreak": False})
    result = _solve(cfg)
    assert "13:30" in result["sched"]["daySlots"][0]
    report = referee.check(cfg, result["sched"], result.get("unscheduledGames") or [])
    assert report["ok"], referee.summary(report)


@pytest.mark.slow
@pytest.mark.parametrize("name", ["no-main-venue", "venue-rest-off"])
def test_the_new_test_setups_solve_with_no_rule_broken(name):
    cfg = load_fixture(name)
    result = solve_schedule(dict(cfg, solverSettings={"randomSeed": 7, "numWorkers": 1, "deterministicTime": 5}),
                            time_limit=600)
    assert "error" not in result, result.get("error")
    assert not result["unscheduledGames"]
    report = referee.check(cfg, result["sched"], [])
    assert report["ok"], referee.summary(report)


def test_a_high_priority_miss_costs_more_than_tight_rest_and_less_than_a_day_without_a_game():
    """Rest fairness costs 3,600 for two games 180 minutes apart; a day
    without a game costs at least 100,000 (NBD_PH1_WEIGHT)."""
    assert 3_600 < scheduler.MAIN_GROUP_GAME_MISS_WEIGHT < 100_000
