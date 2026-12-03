"""Turn a saved setup into an anonymous test setup.

Usage (from the repo root):
    python tools/anonymise_setup.py <input.json> <output.json> [--label "June 2026"]

The input can be a solver config (what the page sends to /api/generate) or a
page snapshot (Save JSON). The output is a solver config in which every team
name is replaced:

    "KILKENNY STARS (IRE)"  ->  "U14 GIRLS T07 (IRE)"

- Names are numbered per division in group order, so the structure (groups,
  sizes, countries) stays exactly the same. The country tag is kept because
  national mixing uses it.
- The same real name maps to the same anonymous name everywhere: teams,
  groups, team venue rules, late arrivals, zones, passenger numbers and
  requested training games.
- Names that are not in any division (left over from an older setup) become
  "Unknown NN", so tests can still see that they are left over.
- Placeholders such as "1st Group A", "4th Group B" and "TBD" are kept.
- Venues, hours, rules and numbers are kept. The schedule, scores and
  anything else not sent to the solver are dropped.

The script refuses to write the output if any original team name, or any word
of one longer than three letters, can still be found in it.
"""
import argparse
import json
import re
import sys

SOLVER_KEYS = ['divisions', 'sites', 'setupFields', 'venueRules', 'teamVenueRules',
               'zoneVenueRules', 'venueBlackouts', 'teamAvailability', 'teamZones',
               'teamPax', 'requiredTrainingGames']
PLACEHOLDER_RE = re.compile(r'^(TBD|\d+(st|nd|rd|th) (Group|Place) .+|Winner .+|Loser .+)$', re.I)
COUNTRY_RE = re.compile(r'\(([A-Z]{2,4})\)\s*$')
# Words that are safe to leave in the output even if they appear in a real name.
COMMON_WORDS = {'TEAM', 'BASKET', 'BASKETBALL', 'CLUB', 'GIRLS', 'BOYS', 'MIXED', 'ELITE',
                'ACADEMY', 'STARS', 'GROUP', 'PLACE', 'BLANES', 'PINEDA', 'TORDERA',
                'PALAFOLLS', 'SANTA', 'SUSANNA', 'CALELLA'}


class Anonymiser:
    def __init__(self, divisions):
        self.map = {}          # (div, real) -> anonymous; also (None, real)
        self.unknown = 0
        for d in divisions:
            order = []
            for grp in d.get('manualGroups') or []:
                order.extend(grp)
            for t in d.get('teams') or []:
                if t not in order:
                    order.append(t)
            for i, real in enumerate(order, start=1):
                m = COUNTRY_RE.search(real or '')
                anon = '%s T%02d%s' % (d['name'], i, (' (%s)' % m.group(1)) if m else '')
                self.map[(d['name'], real)] = anon
                self.map.setdefault((None, real), anon)

    def name(self, real, div=None):
        if not isinstance(real, str) or not real.strip() or PLACEHOLDER_RE.match(real.strip()):
            return real
        if (div, real) in self.map:
            return self.map[(div, real)]
        if (None, real) in self.map:
            return self.map[(None, real)]
        self.unknown += 1
        anon = 'Unknown %02d' % self.unknown
        self.map[(None, real)] = anon
        return anon


def _team_ref(a, ref):
    """A team reference is either a string or {div, team}."""
    if isinstance(ref, dict):
        out = dict(ref)
        out['team'] = a.name(ref.get('team'), ref.get('div'))
        return out
    return a.name(ref)


def anonymise(src):
    config = {k: src[k] for k in SOLVER_KEYS if k in src}
    divisions = config.get('divisions') or []
    a = Anonymiser(divisions)

    config['divisions'] = [
        dict(d, teams=[a.name(t, d['name']) for t in d.get('teams') or []],
             manualGroups=[[a.name(t, d['name']) for t in grp] for grp in d.get('manualGroups') or []])
        for d in divisions
    ]
    config['teamVenueRules'] = [dict(r, teams=[_team_ref(a, t) for t in r.get('teams') or []])
                                for r in config.get('teamVenueRules') or []]
    config['teamAvailability'] = [dict(r, teams=[_team_ref(a, t) for t in r.get('teams') or []])
                                  for r in config.get('teamAvailability') or []]
    config['teamZones'] = [dict(z, team=a.name(z.get('team'), z.get('div')))
                           for z in config.get('teamZones') or []]
    config['teamPax'] = [dict(p, team=a.name(p.get('team'), p.get('div')))
                         for p in config.get('teamPax') or []]
    config['requiredTrainingGames'] = [
        dict(r, t1=a.name(r.get('t1'), r.get('divName')), t2=a.name(r.get('t2'), r.get('divName')))
        for r in config.get('requiredTrainingGames') or []]
    return config, a


def leaks(original_names, text):
    """Real names, or distinctive words of them, still present in the output."""
    found = []
    upper = text.upper()
    for real in original_names:
        if not isinstance(real, str) or PLACEHOLDER_RE.match(real.strip()):
            continue
        bare = COUNTRY_RE.sub('', real).strip()
        if bare and bare.upper() in upper and not re.fullmatch(r'(TEAM|T)\s*\d+', bare, re.I):
            found.append(real)
            continue
        for word in re.findall(r'[A-Za-z]{4,}', bare):
            if word.upper() not in COMMON_WORDS and re.search(r'\b%s\b' % re.escape(word.upper()), upper):
                found.append('%s (word "%s")' % (real, word))
                break
    return found


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    p.add_argument('input')
    p.add_argument('output')
    p.add_argument('--label', default='', help='a short description stored in the output')
    args = p.parse_args(argv)

    with open(args.input, encoding='utf-8') as f:
        src = json.load(f)
    if not src.get('divisions'):
        print('No divisions in %s: not a setup or snapshot file.' % args.input)
        return 2
    config, a = anonymise(src)
    if args.label:
        config = dict({'_about': args.label}, **config)
    text = json.dumps(config, indent=1, ensure_ascii=False)

    originals = {real for (_div, real) in a.map}
    found = leaks(originals, text)
    if found:
        print('Refusing to write: %d original name(s) still present, e.g. %s' % (len(found), found[:3]))
        return 1
    with open(args.output, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text + '\n')
    n_teams = sum(len(d['teams']) for d in config['divisions'])
    print('Wrote %s: %d divisions, %d teams, %d left-over name(s).'
          % (args.output, len(config['divisions']), n_teams, a.unknown))
    return 0


if __name__ == '__main__':
    sys.exit(main())
