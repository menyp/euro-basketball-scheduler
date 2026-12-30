"""Story 2.2: the test setups in tests/fixtures load, and contain no real names."""
import re

import pytest

import scheduler
from helpers import fixture_names, load_fixture

EXPECTED = {"june-2026", "sample-default", "march-2027-planned", "awkward-a", "awkward-b", "awkward-c",
            "no-main-venue", "venue-rest-off"}
ANON = r" T\d{2}( \([A-Z]{2,4}\))?"


def test_all_expected_setups_are_there():
    assert EXPECTED <= set(fixture_names())


def _team_names(cfg):
    for d in cfg["divisions"]:
        for t in d["teams"]:
            yield d["name"], t
        for grp in d["manualGroups"]:
            for t in grp:
                yield d["name"], t
    for key in ("teamVenueRules", "teamAvailability"):
        for rule in cfg.get(key) or []:
            for ref in rule.get("teams") or []:
                yield (ref.get("div"), ref.get("team")) if isinstance(ref, dict) else (None, ref)
    for key in ("teamZones", "teamPax"):
        for e in cfg.get(key) or []:
            yield e.get("div"), e.get("team")


def _is_anonymous(div, team):
    team = team or ""
    if re.fullmatch(r"Unknown \d{2}", team):
        return True
    if div is not None:
        return re.fullmatch(re.escape(div) + ANON, team) is not None
    return re.fullmatch(r".+" + ANON, team) is not None


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_every_name_is_anonymous(name):
    cfg = load_fixture(name)
    bad = [team for div, team in _team_names(cfg) if not _is_anonymous(div, team)]
    assert not bad, "not anonymous: %s" % bad[:5]


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_groups_match_teams(name):
    cfg = load_fixture(name)
    for d in cfg["divisions"]:
        grouped = [t for grp in d["manualGroups"] for t in grp]
        assert sorted(grouped) == sorted(d["teams"]), d["name"]
        assert len(set(d["teams"])) == len(d["teams"]), d["name"]


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_solver_accepts_the_setup(name):
    ctx = scheduler._build_context(load_fixture(name))
    assert ctx["divisions"] and ctx["courts"] and ctx["day_slots"]
