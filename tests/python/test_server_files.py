"""The server gives out the page and the /api calls, nothing else (#32).

Also checks that the hosted copy's package (the allow-list in .dockerignore)
holds every file the server needs: a server started from exactly those files
answers the page and /api/health.
"""
import os
import shutil
import subprocess
import sys

import pytest

from app import app as flask_app

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture
def client():
    flask_app.config["TESTING"] = True
    return flask_app.test_client()


@pytest.mark.parametrize("path", ["/", "/index.html"])
def test_the_page_is_served(client, path):
    resp = client.get(path)
    assert resp.status_code == 200
    assert b"<!DOCTYPE html>" in resp.data[:200] or b"<!doctype html>" in resp.data[:200].lower()


@pytest.mark.parametrize("path", [
    "/app.py",
    "/scheduler.py",
    "/rule_numbers.json",
    "/requirements.txt",
    "/README.md",
    "/CLAUDE.md",
    "/docs/decisions.md",
    "/tests/fixtures/brackets.json",
    "/tools/check_all.py",
    "/.git/HEAD",
    "/.gitignore",
    "/scratch/anything.md",
    "/index.html/../app.py",
    "/%2e%2e/app.py",
])
def test_no_other_file_is_served(client, path):
    resp = client.get(path)
    assert resp.status_code == 404, path


def test_the_api_still_answers(client):
    assert client.get("/api/health").status_code == 200
    assert client.get("/api/progress").status_code == 200


def _allowed_files():
    with open(os.path.join(ROOT, ".dockerignore"), encoding="utf-8") as f:
        lines = [ln.strip() for ln in f if ln.strip() and not ln.lstrip().startswith("#")]
    assert lines[0] == "*", ".dockerignore must leave everything out first, then list what goes in"
    allowed = [ln[1:] for ln in lines[1:]]
    assert all(lines[i].startswith("!") for i in range(1, len(lines))), lines
    return allowed


def test_package_lists_every_server_file():
    allowed = set(_allowed_files())
    # Every Python file at the top of the repository is part of the server.
    top_py = {n for n in os.listdir(ROOT) if n.endswith(".py")}
    assert top_py <= allowed, "add to .dockerignore: %s" % sorted(top_py - allowed)
    for name in ("index.html", "rule_numbers.json", "requirements.txt"):
        assert name in allowed


def test_server_starts_from_the_package_alone(tmp_path):
    for name in _allowed_files():
        shutil.copy(os.path.join(ROOT, name), tmp_path / name)
    script = (
        "import app\n"
        "c = app.app.test_client()\n"
        "assert c.get('/').status_code == 200\n"
        "assert c.get('/api/health').status_code == 200\n"
        "print('ok')\n"
    )
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    out = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, env=env,
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "ok"


def test_local_server_accepts_this_computer_only():
    # `python app.py` binds to 127.0.0.1 unless HOST says otherwise.
    with open(os.path.join(ROOT, "app.py"), encoding="utf-8") as f:
        src = f.read()
    assert "os.environ.get('HOST', '127.0.0.1')" in src
    assert "host='0.0.0.0'" not in src
