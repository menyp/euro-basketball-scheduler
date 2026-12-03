"""Story 2.5: quality scores with a baseline.

The quick setups are solved repeatably on every pull request; no score may
get worse than tests/fixtures/quality-baseline.json. When a change makes a
score better, update the baseline: `python tools/quality_scores.py --update`.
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


@pytest.mark.slow
@pytest.mark.parametrize('name', sorted(qs.QUICK))
def test_quality_is_not_worse_than_the_baseline(name):
    base = json.loads(qs.BASELINE.read_text(encoding='utf-8'))[name]
    now, _secs = qs.run(name, qs.QUICK[name])
    worse = qs.compare(base, now)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:   # show the scores on the CI run page, so the CI machine's numbers are visible
        with open(summary, 'a', encoding='utf-8') as f:
            f.write('\n### Quality scores: %s\n\n%s\n' % (name, qs.table([(name, base, now)])))
    assert not worse, '\n'.join(['%s got worse:' % name] + ['  %s: %s -> %s' % w for w in worse]
                                + [qs.table([(name, base, now)]),
                                   'If this is intended, explain why in the pull request.'])
