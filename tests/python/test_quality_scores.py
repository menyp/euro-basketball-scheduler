"""Story 2.5: quality scores with a baseline.

The quick setups are solved repeatably on every pull request; no score may
get worse than tests/fixtures/quality-baseline.json. The scores repeat only on
the same kind of machine, so the baseline comes from GitHub's Linux machines
and the comparison is skipped elsewhere. When a change makes a score better,
take the new baseline from the Nightly run (see tools/quality_scores.py).
"""
import importlib.util
import json
import os
import pathlib

import pytest

from test_referee import A1, A3, config, game, schedule

ROOT = pathlib.Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location('quality_scores', ROOT / 'tools' / 'quality_scores.py')
qs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(qs)

BASE = {'placed': 10, 'unplaced': 0, 'breaks': 1, 'breaks_by_rule': {'bracket_shape': 1},
        'blank_team_days': 0, 'short_rest': 2, 'venue_changes': 3, 'no_main_venue': 0}


def test_scores_of_a_clean_hand_made_schedule():
    s = qs.scores(config(), {'sched': schedule()})
    assert s['placed'] == 4 and s['unplaced'] == 0 and s['breaks'] == 0
    assert s['blank_team_days'] == 0          # the Final may involve every team on day 2
    assert s['short_rest'] == 1               # A1: 09:00 then 12:00, legal but under 4 hours
    assert s['venue_changes'] == 0 and s['no_main_venue'] == 0


def test_scores_count_short_rest_and_venue_changes():
    sched = schedule(day1=[game(A1, 'U14 BOYS A2', '09:00'), game(A1, A3, '12:00', court='Pineda'),
                           game('U14 BOYS A2', A3, '16:00')])
    s = qs.scores(config(ruleVenueRest=False), {'sched': sched})
    assert s['short_rest'] == 1               # A1: 09:00 then 12:00 (3 h)
    assert s['venue_changes'] == 2            # A1 and A3 change venue
    assert s['breaks'] == 0


def test_a_worse_score_is_reported_and_a_better_one_is_not():
    now = dict(BASE, short_rest=3, venue_changes=1, breaks_by_rule={'bracket_shape': 1})
    assert qs.compare(BASE, now) == [('short_rest', 2, 3)]
    assert qs.compare(BASE, dict(BASE, placed=9)) == [('placed', 10, 9)]
    assert qs.compare(BASE, dict(BASE, breaks_by_rule={'lunch': 1})) == [('breaks: lunch', 0, 1)]


def test_every_quick_setup_has_a_baseline():
    base = json.loads(qs.BASELINE.read_text(encoding='utf-8'))
    assert set(qs.QUICK) <= set(base)


def test_every_nightly_setup_has_a_baseline():
    # Without one, the nightly run would score the setup but compare it with nothing.
    base = json.loads(qs.BASELINE.read_text(encoding='utf-8'))
    assert set(qs.NIGHTLY) <= set(base)


def test_the_baseline_comes_from_githubs_machines():
    # The pull-request check runs on Linux; a baseline made elsewhere would compare
    # numbers from two kinds of machine (that went unnoticed until 2026-12-03).
    base = json.loads(qs.BASELINE.read_text(encoding='utf-8'))
    assert base.get(qs.MADE_ON) == 'Linux'


def _fake_tool(monkeypatch, tmp_path, made_on, now):
    baseline = tmp_path / 'baseline.json'
    baseline.write_text(json.dumps({'x': BASE, qs.MADE_ON: made_on}), encoding='utf-8')
    monkeypatch.setattr(qs, 'BASELINE', baseline)
    monkeypatch.setattr(qs, 'QUICK', {'x': 1})
    monkeypatch.setattr(qs, 'run', lambda name, budget: (dict(now), 0.0))
    return baseline


def test_a_worse_score_fails_on_the_same_kind_of_machine(monkeypatch, tmp_path, capsys):
    _fake_tool(monkeypatch, tmp_path, 'Linux', dict(BASE, short_rest=3))
    monkeypatch.setattr(qs, 'MACHINE', 'Linux')
    assert qs.main([]) == 1
    assert 'WORSE  x  short_rest: 2 -> 3' in capsys.readouterr().out


def test_on_another_kind_of_machine_scores_are_shown_not_compared(monkeypatch, tmp_path, capsys):
    _fake_tool(monkeypatch, tmp_path, 'Linux', dict(BASE, short_rest=3))
    monkeypatch.setattr(qs, 'MACHINE', 'Windows')
    assert qs.main([]) == 0
    out = capsys.readouterr().out
    assert '2 -> 3' in out and 'NOTE' in out and 'WORSE' not in out


def test_update_refuses_to_mix_kinds_of_machine(monkeypatch, tmp_path):
    baseline = _fake_tool(monkeypatch, tmp_path, 'Linux', dict(BASE, short_rest=0))
    before = baseline.read_text(encoding='utf-8')
    monkeypatch.setattr(qs, 'MACHINE', 'Windows')
    assert qs.main(['--update']) == 2
    assert baseline.read_text(encoding='utf-8') == before


def test_save_writes_a_baseline_file_naming_the_machine(monkeypatch, tmp_path):
    _fake_tool(monkeypatch, tmp_path, 'Linux', dict(BASE, short_rest=3))
    monkeypatch.setattr(qs, 'MACHINE', 'Linux')
    out = tmp_path / 'saved.json'
    assert qs.main(['--save', str(out)]) == 1            # still fails: the score got worse
    saved = json.loads(out.read_text(encoding='utf-8'))
    assert saved == {'x': dict(BASE, short_rest=3), qs.MADE_ON: 'Linux'}


@pytest.mark.slow
@pytest.mark.parametrize('name', sorted(qs.QUICK))
def test_quality_is_not_worse_than_the_baseline(name):
    base_all = json.loads(qs.BASELINE.read_text(encoding='utf-8'))
    made_on = base_all.get(qs.MADE_ON)
    if made_on != qs.MACHINE:
        # Never skipped on GitHub: there it is the check that counts.
        assert not os.environ.get('CI'), 'the quality baseline was made on %s, CI runs %s' % (made_on, qs.MACHINE)
        pytest.skip('the quality baseline was made on %s; scores on %s differ, so GitHub checks them'
                    % (made_on, qs.MACHINE))
    base = base_all[name]
    now, _secs = qs.run(name, qs.QUICK[name])
    worse = qs.compare(base, now)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:   # show the scores on the CI run page, so the CI machine's numbers are visible
        with open(summary, 'a', encoding='utf-8') as f:
            f.write('\n### Quality scores: %s\n\n%s\n' % (name, qs.table([(name, base, now)])))
    assert not worse, '\n'.join(['%s got worse:' % name] + ['  %s: %s -> %s' % w for w in worse]
                                + [qs.table([(name, base, now)]),
                                   'If this is intended, explain why in the pull request.'])
