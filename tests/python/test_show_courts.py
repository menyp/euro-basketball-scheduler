"""Show courts (story #107): the Finals of the ticked divisions prefer the main
venue's last courts. A preference only: a Final is never left out because of
it, and (owner decision of 6 December 2026) the Final time wins over the court.
"""
import pytest

import referee
import scheduler
from scheduler import _build_context, solve_schedule
from helpers import make_division, make_config, iter_sched_games


def _ctx(setup=None, sites=None, divisions=None):
    divs = divisions or [make_division("U18 BOYS", [3, 3]), make_division("U16 BOYS", [3, 3])]
    return _build_context(make_config(divs, sites=sites, setup=setup))


# ── What the solver is told (fast) ─────────────────────────────────────────

def test_a_setup_without_the_setting_keeps_the_old_u18_rule():
    ctx = _ctx(sites=[{"name": "Blanes", "numCourts": 5}, {"name": "Pineda", "numCourts": 1}])
    assert ctx["show_courts"] == [3, 4]                 # Blanes' last 2 courts
    assert ctx["show_court_divs"] == {"U18 BOYS", "U18 GIRLS"}


def test_the_ticked_divisions_come_from_setup():
    ctx = _ctx(setup={"showCourts": True, "showCourtDivs": ["U16 BOYS"]})
    assert ctx["show_court_divs"] == {"U16 BOYS"}


def test_switched_off_means_no_show_courts():
    ctx = _ctx(setup={"showCourts": False, "showCourtDivs": ["U18 BOYS"]})
    assert ctx["show_courts"] == [] and ctx["show_court_divs"] == set()


def test_a_main_venue_with_too_few_courts_has_no_show_courts():
    ctx = _ctx(sites=[{"name": "Pineda", "numCourts": 1}, {"name": "Blanes", "numCourts": 4}],
               setup={"mainVenue": "Pineda"})
    assert ctx["show_courts"] == [] and ctx["show_court_divs"] == set()


def test_the_show_court_weight_never_moves_a_final_in_time():
    # The owner's rule: the Final time wins. The largest show-court penalty
    # (oldest division) must stay below the cheapest one-slot move of a Final
    # (youngest division: 18 per 90 minutes, minus 1 for the earlier slot).
    assert scheduler.SHOW_COURT_WEIGHT * 4 < 18 * 1 - 1


# ── What the solver does (slow: real CP-SAT runs) ─────────────────────────

def _solve(cfg, seed=7):
    cfg["solverSettings"] = {"randomSeed": seed, "numWorkers": 8}
    result = solve_schedule(cfg, time_limit=60)
    assert "error" not in result, result.get("error")
    return result


# With the show-court preference switched off, the two U18 Finals still land on
# the show courts by luck in about 1 solve in 6 (3 of 20 seeds, measured
# 2026-12-08; the nightly drill missed bug SC1 once, #119). Checking 4 solves
# with different seeds makes a lucky pass about 1 in 2,000.
SEEDS = (7, 11, 13, 17)


def _finals(result):
    """{division: (day index, time, court, venue)} for every placed Final."""
    out = {}
    for g, div, day_i in iter_sched_games(result["sched"]):
        if g.get("lbl") == "FINAL":
            out[div] = (day_i, g["time"], g["court"], g["loc"])
    return out


@pytest.mark.slow
@pytest.mark.parametrize("seed", SEEDS)
def test_more_ticked_finals_than_show_courts_keep_their_time(seed):
    """3 ticked Finals, 2 show courts: all 3 stay at the Final time, the 2
    oldest divisions get the show courts, the third plays next to them."""
    divs = [make_division("U18 BOYS", [3, 3]), make_division("U18 GIRLS", [3, 3]),
            make_division("U16 BOYS", [3, 3])]
    cfg = make_config(divs, sites=[{"name": "Blanes", "numCourts": 4}, {"name": "Pineda", "numCourts": 2}],
                      setup={"showCourts": True, "showCourtDivs": ["U18 BOYS", "U18 GIRLS", "U16 BOYS"]})
    result = _solve(cfg, seed)
    finals = _finals(result)
    assert set(finals) == {"U18 BOYS", "U18 GIRLS", "U16 BOYS"}, result.get("unscheduledGames")
    last_day = len(result["sched"]["gameDays"]) - 1
    for name, (day_i, time, _court, _loc) in finals.items():
        assert (day_i, time) == (last_day, "17:30"), (name, finals[name])
    assert {finals["U18 BOYS"][2], finals["U18 GIRLS"][2]} == {"Court 3", "Court 4"}
    assert finals["U16 BOYS"][2] not in ("Court 3", "Court 4")
    assert referee.check(cfg, result["sched"], result.get("unscheduledGames") or [])["breaks"] == []


def test_the_show_courts_are_on_the_venue_with_exactly_the_main_venue_name():
    """Since #141 the main venue is matched by its whole name: "Blanes Annex"
    is another venue, not part of "Blanes" (before, it counted as the main
    venue and its courts became the show courts)."""
    ctx = _ctx(sites=[{"name": "Blanes", "numCourts": 2}, {"name": "Blanes Annex", "numCourts": 2},
                      {"name": "Pineda", "numCourts": 1}])
    assert ctx["blanes_courts"] == [0, 1]
    assert ctx["show_courts"] == [0, 1]


@pytest.mark.slow
def test_a_final_is_never_left_out_because_of_the_show_courts():
    """U18 BOYS may only play at Pineda (a Mandatory division venue rule), so
    its Final can't use the show courts at Blanes. The old fixed rule left that
    Final out; now it is placed at Pineda. (Before #141 this test used a main
    venue of two halls, "Blanes" and "Blanes Annex", matched by part of the
    name; the main venue is now matched by its whole name.) The main-venue
    group game is switched off: the solver still asks it of a division kept
    away from the main venue, and finds no schedule then."""
    cfg = make_config([make_division("U18 BOYS", [3, 3])],
                      sites=[{"name": "Blanes", "numCourts": 2}, {"name": "Pineda", "numCourts": 2}],
                      setup={"mainVenueFinal": False, "mainVenue3rd": False, "mainVenueGroupGame": "off"},
                      venueRules=[{"divName": "U18 BOYS", "venues": ["Pineda"], "mode": "mandatory"}])
    ctx = _build_context(cfg)
    assert ctx["show_courts"] == [0, 1] and "U18 BOYS" in ctx["show_court_divs"]
    result = _solve(cfg)
    finals = _finals(result)
    assert "U18 BOYS" in finals, result.get("unscheduledGames")
    assert finals["U18 BOYS"][3] == "Pineda"
    assert not [u for u in result.get("unscheduledGames") or [] if u.get("lbl") == "FINAL"]
