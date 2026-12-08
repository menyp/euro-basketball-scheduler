"""Flask route tests via the test client. The fast tests cover the request
guards (no solving); the happy-path /api/generate is marked slow.
"""
import pytest

from app import app as flask_app
from helpers import make_division, make_config


@pytest.fixture
def client():
    flask_app.config["TESTING"] = True
    return flask_app.test_client()


def test_health(client):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["status"] == "ok"
    assert body["solver"] == "cp-sat"


def test_generate_rejects_empty_config(client):
    resp = client.post("/api/generate", json={})
    assert resp.status_code == 400
    assert "error" in resp.get_json()


def test_validate_requires_config_and_games(client):
    resp = client.post("/api/validate", json={"config": {}})  # missing 'games'
    assert resp.status_code == 400
    assert "error" in resp.get_json()


def test_games_per_team_requires_config_and_sched(client):
    resp = client.post("/api/games-per-team", json={"config": {}})  # missing 'sched'
    assert resp.status_code == 400
    assert "error" in resp.get_json()


def test_games_per_team_counts_each_team(client):
    # #113: the Edit Mode opponent picker asks this before it opens.
    teams = ["T1", "T2", "T3", "T4"]
    cfg = {"divisions": [{"name": "U14 BOYS", "teams": teams, "manualGroups": [teams]}],
           "setupFields": {"maxGamesPerTeam": 5}}
    pairs = [(a, b) for i, a in enumerate(teams) for b in teams[i + 1:]]
    sched = {"gameDays": [{"label": "Day 1", "divs": [{"name": "U14 BOYS", "groups": {"U14 BOYS Group A": {
        "games": [{"t1": a, "t2": b, "time": "09:00", "court": "Court %d" % i} for i, (a, b) in enumerate(pairs)]}}}]}],
        "trainingGames": [{"day": 0, "divName": "U14 BOYS", "t1": "T1", "t2": "TBD", "time": "12:00", "court": "Court 1"}]}
    resp = client.post("/api/games-per-team", json={"config": cfg, "sched": sched})
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["max"] == 5
    assert {t["team"]: t["most"] for t in data["teams"]} == {"T1": 4, "T2": 3, "T3": 3, "T4": 3}


def test_health_report_requires_config_and_games(client):
    resp = client.post("/api/health-report", json={"games": []})  # missing 'config'
    assert resp.status_code == 400


def test_progress_endpoint_returns_json(client):
    resp = client.get("/api/progress")
    assert resp.status_code == 200
    assert isinstance(resp.get_json(), dict)


@pytest.mark.slow
def test_generate_happy_path(client):
    cfg = make_config(
        [make_division("U16 BOYS", [4])],
        sites=[{"name": "Blanes", "numCourts": 4}],
        setup={"nDays": 3},
    )
    cfg["solverTimeLimit"] = 15
    resp = client.post("/api/generate", json=cfg)
    assert resp.status_code == 200
    body = resp.get_json()
    assert "sched" in body
    assert body["sched"].get("gameDays")
