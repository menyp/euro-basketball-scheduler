"""Regression tests for _build_po_structure — the function where the phantom
`4th Group` playoff games shipped for the [4,4,3,3] U12 layout.

The bug: it branched only on max_grp_size, so 3-team groups in a 4-group
division still emitted 4th-place games. These tests pin the correct bracket per
layout so a recurrence fails loudly.
"""

import importlib.util
import pathlib

import pytest

import referee
import scheduler
from scheduler import _build_po_structure
from helpers import make_config, make_division

_ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location('bracket_contract', _ROOT / 'tools' / 'bracket_contract.py')
bracket_contract = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bracket_contract)


def build(div):
    # The second `groups` arg is unused by the function; pass None.
    return _build_po_structure([div], None)


def pairs_with_4th_group(games):
    """Every (lbl, t1, t2) tuple that references a '4th Group X' placeholder."""
    out = []
    for g in games:
        if "4th Group" in (g.get("t1") or "") or "4th Group" in (g.get("t2") or ""):
            out.append((g["lbl"], g.get("t1"), g.get("t2")))
    return out


def brackets(games):
    return {g.get("bracket") for g in games}


def labels(games):
    return [g["lbl"] for g in games]


# ── The exact regression: tiered 4-group layouts must NOT invent 4th-place games ──

def test_3333_is_tiered_with_no_4th_group_games():
    games = build(make_division("TEST 12", [3, 3, 3, 3]))
    assert len(games) == 12
    assert pairs_with_4th_group(games) == []  # the bug would add these
    assert brackets(games) == {
        "Championship (1st–4th)",
        "Silver (5th–8th)",
        "Bronze (9th–12th)",
    }
    # No 13-16 / 13th-place artifacts for a clean 12-team division.
    assert not any("13th" in l or "15th" in l for l in labels(games))


def test_4333_is_tiered_with_no_4th_group_games():
    """A4 (the single oversized-group runner-up) gets a training game elsewhere,
    NOT a bracket entry — so still zero '4th Group' games here."""
    games = build(make_division("TEST 13", [4, 3, 3, 3]))
    assert len(games) == 12
    assert pairs_with_4th_group(games) == []
    assert not any("13th" in l for l in labels(games))


def test_4433_has_exactly_one_13th_place_comp_game():
    games = build(make_division("TEST 14", [4, 4, 3, 3]))
    assert len(games) == 13  # 12 tiered + 1 compensation game
    # The ONLY 4th-group reference is the single 13th Place game, pairing the
    # two oversized groups' 4th-placers (groups A and B are the size-4 ones).
    comp = [g for g in games if g["lbl"] == "13th Place"]
    assert len(comp) == 1
    assert comp[0]["t1"] == "4th Group A"
    assert comp[0]["t2"] == "4th Group B"
    assert comp[0]["bracket"] == "13th Place"
    assert pairs_with_4th_group(games) == [("13th Place", "4th Group A", "4th Group B")]


def test_4444_uses_paired_silver_bronze_and_13_16():
    games = build(make_division("TEST 16", [4, 4, 4, 4]))
    assert len(games) == 10
    # Here 4th-group games ARE legitimate (the 13-16 placement bracket).
    refs = pairs_with_4th_group(games)
    assert ("13th/14th", "4th Group A", "4th Group B") in refs
    assert ("15th/16th", "4th Group C", "4th Group D") in refs
    assert "13th–16th Place" in brackets(games)
    # Paired (not tiered): Silver/Bronze have no semifinals here.
    silver_bronze = [g for g in games
                     if g.get("bracket") in ("Silver (5th–8th)", "Bronze (9th–12th)")]
    assert all(not g["lbl"].startswith("SF") for g in silver_bronze)


# ── The smaller layouts, pinned for completeness ──

def test_single_group_is_one_final():
    games = build(make_division("TEST 4", [4]))
    assert len(games) == 1
    assert games[0]["lbl"] == "FINAL"
    assert games[0]["t1"] == "1st Group A"
    assert games[0]["t2"] == "2nd Group A"


def test_two_groups_of_5_direct_seed():
    games = build(make_division("TEST 10", [5, 5]))
    assert sorted(labels(games)) == ["FINAL", "Semi Final"]


def test_two_groups_of_3_has_5th_but_no_7th_or_4th_group():
    games = build(make_division("TEST 6", [3, 3]))
    assert len(games) == 5  # SF1, SF2, 3rd, FINAL, 5th Place
    assert "5th Place" in labels(games)
    assert "7th Place" not in labels(games)
    assert pairs_with_4th_group(games) == []


def test_two_groups_of_4_has_5th_and_7th():
    games = build(make_division("TEST 8", [4, 4]))
    assert len(games) == 6  # SF1, SF2, 3rd, FINAL, 5th, 7th
    seventh = [g for g in games if g["lbl"] == "7th Place"]
    assert len(seventh) == 1
    assert seventh[0]["t1"] == "4th Group A"
    assert seventh[0]["t2"] == "4th Group B"


@pytest.mark.parametrize("name", ["U18 GIRLS", "U14 BOYS", "U12 MIXED", "TEST 8"])
@pytest.mark.parametrize("sizes", [[3, 3], [4, 3], [4, 4]])
def test_every_two_group_division_uses_crossover_semis(name, sizes):
    """Story 3.8 (#51): the two group winners meet only in the Final, whatever
    the division is called. Before, only U18 GIRLS had this and every other
    division paired 1st A v 1st B in both semi-finals' places."""
    games = build(make_division(name, sizes))
    sf1 = next(g for g in games if g["lbl"] == "SF 1")
    sf2 = next(g for g in games if g["lbl"] == "SF 2")
    assert (sf1["t1"], sf1["t2"]) == ("1st Group A", "2nd Group B")
    assert (sf2["t1"], sf2["t2"]) == ("1st Group B", "2nd Group A")


@pytest.mark.parametrize("sizes", [[4, 3], [3, 4], [4, 4, 4, 3], [3, 4, 4, 4]])
def test_no_placement_game_against_a_team_that_does_not_exist(sizes):
    """[4,3] used to get '7th Place: 4th Group A v 4th Group B' with no 4th in
    Group B; [4,4,4,3] a '15th/16th' against a 4th of Group D."""
    games = build(make_division("TEST", sizes))
    for g in games:
        for side in ("t1", "t2"):
            m = scheduler._GROUP_POS_RE.match(g.get(side) or "")
            if m:
                assert int(m.group(1)) <= sizes[ord(m.group(2)) - 65], (g["lbl"], g[side])


@pytest.mark.parametrize("sizes", bracket_contract.LAYOUTS, ids=lambda s: "+".join(map(str, s)))
def test_every_team_plays_4_to_5_games_with_the_training_games(sizes):
    """Owner rule (4 December 2026): every team plays 4 to 5 games; training
    games fill the gap, only where needed."""
    div = make_division("TEST", sizes)
    po = build(div)
    games = scheduler._games_per_place(div, po)
    for r in scheduler._bracket_shortfall([div], po, 4):
        m = scheduler._GROUP_POS_RE.match(r["t1"])
        games[(m.group(2), int(m.group(1)))] += 1
    assert set(games) == {(chr(65 + gi), p) for gi, n in enumerate(sizes) for p in range(1, n + 1)}
    assert all(4 <= n <= 5 for n in games.values()), games


def test_no_training_games_where_every_team_already_has_4():
    for sizes in ([4, 4], [5, 5], [3, 3, 3, 3], [4, 4, 3, 3], [4, 4, 4, 4]):
        div = make_division("TEST", sizes)
        assert scheduler._bracket_shortfall([div], build(div), 4) == [], sizes


def test_training_games_name_the_place_that_falls_short():
    div = make_division("TEST", [4, 3])
    need = scheduler._bracket_shortfall([div], build(div), 4)
    # 4th of A: 3 group games and no playoff game; 3rd of B: 2 group games
    # and the 5th Place game.
    assert [(r["t1"], r["t2"], r["day"]) for r in need] == [("4th Group A", "TBD", "last"),
                                                           ("3rd Group B", "TBD", "last")]


def test_a_division_without_playoffs_gets_no_training_games_here():
    """Three groups have no bracket yet (Generate will stop for them, #51
    part 2); the referee reports the short teams instead of a silent guess."""
    div = make_division("TEST", [3, 3, 3])
    assert build(div) == []
    assert scheduler._bracket_shortfall([div], [], 4) == []


def _ctx(sizes, setup=None, **extra):
    return scheduler._build_context(make_config([make_division("U14 BOYS", sizes)], setup=setup, **extra))


def test_the_context_adds_the_training_games_the_bracket_needs():
    req = [(r["t1"], r["t2"]) for r in _ctx([4, 3])["required_training_games"]]
    assert req == [("4th Group A", "TBD"), ("3rd Group B", "TBD")]


def test_the_page_request_for_the_13_team_case_is_not_doubled():
    page = [{"divName": "U14 BOYS", "t1": "4th Group A", "t2": "TBD", "preferredVenue": "Blanes", "day": "last"}]
    req = _ctx([4, 3, 3, 3], requiredTrainingGames=page)["required_training_games"]
    assert [(r["t1"], r["preferredVenue"]) for r in req] == [("4th Group A", "Blanes")]


@pytest.mark.parametrize("value, expected", [(0, 0), ("0", 0), (None, 2), ("", 2), (3, 0), (5, 5)])
def test_the_minimum_games_setting(value, expected):
    """0 switches the training games for the minimum off; empty means 4.
    With 5, groups of 4+3 need: 4th A two, 3rd B two, 3rd A one."""
    setup = {} if value is None else {"minGamesPerTeam": value}
    assert len(_ctx([4, 3], setup=setup)["required_training_games"]) == expected


def test_the_engine_and_the_referee_agree_on_4_to_5_games():
    assert scheduler.MIN_GAMES_PER_TEAM == referee.MIN_GAMES_PER_TEAM == 4
    assert referee.MAX_GAMES_PER_TEAM == 5


def test_the_bracket_file_the_page_is_checked_against_is_up_to_date():
    """tests/fixtures/brackets.json is the server's bracket for every supported
    layout; tests/unit-tests.js checks the page's getBracketGames against it."""
    assert bracket_contract.main([]) == 0, "run: python tools/bracket_contract.py --update"


def test_multiple_divisions_are_all_emitted():
    games = _build_po_structure(
        [make_division("TEST 12", [3, 3, 3, 3]), make_division("TEST 16", [4, 4, 4, 4])],
        None,
    )
    names = {g["divName"] for g in games}
    assert names == {"TEST 12", "TEST 16"}
    assert len(games) == 12 + 10
