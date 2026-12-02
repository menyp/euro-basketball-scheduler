"""Story 2.6: the fingerprint of what the solver is sent.

A pull request that is not meant to change the engine must leave every
fingerprint identical. One that is meant to change it updates the baseline
(`python tools/solver_fingerprint.py --update`) and says why.
"""
import importlib.util
import json
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location('solver_fingerprint', ROOT / 'tools' / 'solver_fingerprint.py')
fp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fp)

HOW_TO = ('If this pull request is meant to change the engine, run '
          '`python tools/solver_fingerprint.py --update` and explain the change in the pull request. '
          'If it is not, it changed what the solver is asked to do by mistake.')


def _baseline():
    with open(fp.BASELINE, encoding='utf-8') as f:
        return json.load(f)


def test_requirements_pin_the_baseline_ortools_version():
    req = (ROOT / 'requirements.txt').read_text(encoding='utf-8')
    m = re.search(r'^ortools==([\d.]+)', req, re.M)
    assert m, 'OR-Tools must be pinned with == in requirements.txt'
    assert m.group(1) == _baseline()['ortools']


def test_every_fixture_has_a_baseline():
    assert set(_baseline()['fixtures']) == set(fp.fixture_names())


@pytest.mark.slow
def test_installed_ortools_matches_the_baseline():
    assert fp.ortools_version() == _baseline()['ortools'], (
        'Installed OR-Tools %s, baseline made with %s. ' % (fp.ortools_version(), _baseline()['ortools']) + HOW_TO)


@pytest.mark.slow
@pytest.mark.parametrize('name', sorted(_baseline()['fixtures']))
def test_fingerprint_unchanged(name):
    expected = _baseline()['fixtures'][name]
    cfg = fp._load(name)
    assert fp.fingerprint(cfg) == expected['phase1'], 'Phase 1 model changed for %s. %s' % (name, HOW_TO)
    if 'phase2' in expected:
        got = fp.fingerprint_phase2(cfg, fp.load_phase1(name))
        assert got == expected['phase2'], 'Phase 2 model changed for %s. %s' % (name, HOW_TO)


def test_phase2_setups_have_a_saved_phase1_result():
    for name in fp.PHASE2:
        saved = fp.load_phase1(name)
        assert saved['rr_result'] and saved['rr_occupied']


@pytest.mark.slow
def test_a_changed_rule_changes_the_fingerprint():
    """The fingerprint really notices a change: one rule number differs."""
    base = fp.fingerprint(fp._load('awkward-a'))
    cfg = fp._load('awkward-a')
    cfg['setupFields']['maxGPD'] = 3
    assert fp.fingerprint(cfg) != base
