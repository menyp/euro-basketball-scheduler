"""The playoff bracket for every supported group layout (story 3.8, #51).

Writes tests/fixtures/brackets.json: for each group layout, the playoff games
the engine builds (scheduler._build_po_structure) and the training games it
adds so that every team plays at least 4 games.

The page has its own bracket builder (getBracketGames, used when the server is
not there). tests/unit-tests.js checks it against the same file, so the two
builders cannot drift apart again. The training games are the engine's only:
the page's offline fallback does not add them.

Layouts with no working bracket yet are left out on purpose: three groups
(9 teams), five groups, a group of two (11 teams as 3+3+3+2), and a division
of 3 teams or fewer. The owner decided on 4 December 2026 that Generate will
stop with a clear message for those (#51, part 2).

    python tools/bracket_contract.py            # check the file is up to date
    python tools/bracket_contract.py --update   # rewrite it
"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import scheduler  # noqa: E402

FILE = ROOT / 'tests' / 'fixtures' / 'brackets.json'
DIV = 'U14 BOYS'

# Group sizes, A first. The ones the page makes on its own for 4 to 16 teams
# (9 and 11 aside), plus the uneven ones a move on the Groups tab can make.
LAYOUTS = [
    [4], [5],
    [3, 3], [4, 3], [3, 4], [4, 4], [5, 4], [4, 5], [5, 5],
    [3, 3, 3, 3], [4, 3, 3, 3], [3, 3, 3, 4], [4, 4, 3, 3], [3, 3, 4, 4],
    [4, 4, 4, 3], [3, 4, 4, 4], [4, 4, 4, 4],
]


def division(sizes):
    groups = [['%s %s%d' % (DIV, chr(65 + gi), i + 1) for i in range(n)] for gi, n in enumerate(sizes)]
    return {'name': DIV, 'teams': [t for g in groups for t in g], 'manualGroups': groups}


def layout(sizes):
    div = division(sizes)
    po = scheduler._build_po_structure([div], None)
    training = scheduler._bracket_shortfall([div], po, scheduler.MIN_GAMES_PER_TEAM)
    games = scheduler._games_per_place(div, po)
    for r in training:
        m = scheduler._GROUP_POS_RE.match(r['t1'])
        games[(m.group(2), int(m.group(1)))] += 1
    return {
        'groups': sizes,
        'bracket': [{'lbl': g['lbl'], 'bracket': g['bracket'], 't1': g['t1'], 't2': g['t2']} for g in po],
        'training': [r['t1'] for r in training],
        'games_per_team': '%d to %d' % (min(games.values()), max(games.values())),
    }


def build():
    return {
        '_about': 'Made by tools/bracket_contract.py from scheduler.py; do not edit by hand. '
                  'The page test (tests/unit-tests.js) checks getBracketGames against "bracket".',
        'layouts': [layout(s) for s in LAYOUTS],
    }


def text(data):
    return json.dumps(data, indent=1, ensure_ascii=False) + '\n'


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    want = text(build())
    if '--update' in argv:
        FILE.write_text(want, encoding='utf-8', newline='\n')
        print('Wrote %s' % FILE.relative_to(ROOT))
        return 0
    have = FILE.read_text(encoding='utf-8') if FILE.exists() else ''
    if have != want:
        print('%s is out of date: run python tools/bracket_contract.py --update' % FILE.relative_to(ROOT))
        return 1
    print('%s is up to date' % FILE.relative_to(ROOT))
    return 0


if __name__ == '__main__':
    sys.exit(main())
