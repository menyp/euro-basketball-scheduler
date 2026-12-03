"""Story 2.2: tools/anonymise_setup.py replaces every team name consistently."""
import importlib.util
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("anonymise_setup", ROOT / "tools" / "anonymise_setup.py")
anon = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(anon)

# Made-up names that look real.
REAL = {
    "divisions": [{
        "name": "U14 BOYS", "color": "#123456",
        "teams": ["RIVERSIDE HAWKS (IRE)", "MAPLE WOLVES (USA)", "NORTHGATE (ENG)", "Team 11"],
        "manualGroups": [["MAPLE WOLVES (USA)", "RIVERSIDE HAWKS (IRE)"], ["NORTHGATE (ENG)", "Team 11"]],
    }],
    "sites": [{"name": "Blanes", "numCourts": 5}],
    "setupFields": {"nDays": 3, "mainVenue": "Blanes"},
    "teamVenueRules": [{"teams": [{"div": "U14 BOYS", "team": "NORTHGATE (ENG)"}],
                        "venues": ["Blanes"], "mode": "mandatory"}],
    "teamAvailability": [{"teams": [{"div": "U14 BOYS", "team": "MAPLE WOLVES (USA)"}],
                          "day": 0, "notBefore": "16:00"}],
    "teamZones": [{"div": "U14 BOYS", "team": "RIVERSIDE HAWKS (IRE)", "zone": "white"},
                  {"div": "U14 BOYS", "team": "OLD SEASON CLUB (FRA)", "zone": "black"}],
    "teamPax": [{"div": "U14 BOYS", "team": "MAPLE WOLVES (USA)", "pax": 14}],
    "requiredTrainingGames": [{"divName": "U14 BOYS", "t1": "4th Group A", "t2": "TBD"}],
    "sched": {"gameDays": [{"divs": []}]},
}


def _copy():
    return json.loads(json.dumps(REAL))


def test_names_are_replaced_consistently():
    out, _ = anon.anonymise(_copy())
    d = out["divisions"][0]
    assert d["manualGroups"] == [["U14 BOYS T01 (USA)", "U14 BOYS T02 (IRE)"],
                                 ["U14 BOYS T03 (ENG)", "U14 BOYS T04"]]
    assert sorted(d["teams"]) == sorted(t for g in d["manualGroups"] for t in g)
    assert out["teamVenueRules"][0]["teams"][0]["team"] == "U14 BOYS T03 (ENG)"
    assert out["teamAvailability"][0]["teams"][0]["team"] == "U14 BOYS T01 (USA)"
    assert out["teamPax"][0] == {"div": "U14 BOYS", "team": "U14 BOYS T01 (USA)", "pax": 14}
    assert out["teamZones"][0]["team"] == "U14 BOYS T02 (IRE)"


def test_left_over_names_and_placeholders():
    out, a = anon.anonymise(_copy())
    assert out["teamZones"][1]["team"] == "Unknown 01"
    assert a.unknown == 1
    assert out["requiredTrainingGames"][0]["t1"] == "4th Group A"
    assert out["requiredTrainingGames"][0]["t2"] == "TBD"


def test_schedule_and_extra_fields_are_dropped():
    out, _ = anon.anonymise(_copy())
    assert "sched" not in out
    assert out["sites"] == REAL["sites"] and out["setupFields"] == REAL["setupFields"]


def test_no_real_name_survives_and_leaks_are_detected(tmp_path):
    src = tmp_path / "real.json"
    dst = tmp_path / "out.json"
    src.write_text(json.dumps(REAL), encoding="utf-8")
    assert anon.main([str(src), str(dst)]) == 0
    text = dst.read_text(encoding="utf-8").upper()
    for word in ("RIVERSIDE", "HAWKS", "MAPLE", "WOLVES", "NORTHGATE", "OLD SEASON"):
        assert word not in text
    # The leak check itself: a real word left in the output is reported.
    assert anon.leaks(["RIVERSIDE HAWKS (IRE)"], "x RIVERSIDE y")
    assert not anon.leaks(["Team 11"], "U14 BOYS T04")
