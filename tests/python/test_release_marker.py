"""The release workflow stamps the version into index.html by replacing one
exact line. If that line is edited or duplicated, a release would stop (or
stamp the wrong place). This test catches it before merge."""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[2]
MARKER = "var APP_VERSION = 'dev';"


def test_version_marker_appears_exactly_once():
    html = (ROOT / 'index.html').read_text(encoding='utf-8')
    assert html.count(MARKER) == 1


def test_release_workflow_replaces_that_marker():
    wf = (ROOT / '.github' / 'workflows' / 'sync-to-hf.yml').read_text(encoding='utf-8')
    assert MARKER in wf
    assert re.search(r'^\s+release:\s*$', wf, re.M), 'deploys on published releases'
    assert not re.search(r'^\s+push:\s*$', wf, re.M), 'must not deploy on push'
