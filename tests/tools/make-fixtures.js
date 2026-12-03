'use strict';

/**
 * make-fixtures.js — builds test setups from the page itself.
 *
 * Run from the repo root:  node tests/tools/make-fixtures.js <out-dir>
 *
 * Writes solver configs exactly as the page would send them to /api/generate:
 *   sample-default.raw.json  — the page's built-in sample (real names: run it
 *                              through tools/anonymise_setup.py before committing)
 *   awkward-a.config.json    — divisions of 7, 9 and 11 teams
 *   awkward-b.config.json    — divisions of 15 and 17 teams
 *   awkward-c.config.json    — divisions of 18, 19 and 20 teams
 *   march-2027-planned.config.json — the March 2027 plan (synthetic names)
 * The awkward setups use the page's own grouping, so they show what the page
 * really does with those sizes. Their team names are synthetic.
 */

const path = require('path');
const fs = require('fs');
const { JSDOM } = require(path.resolve(__dirname, '..', 'node_modules', 'jsdom'));

const root = path.resolve(__dirname, '..', '..');
const htmlPath = path.join(root, 'index.html');
const html = fs.readFileSync(htmlPath, 'utf8');
const outDir = path.resolve(process.argv[2] || '.');
const tick = (ms) => new Promise((r) => setTimeout(r, ms || 100));

async function pageConfig(pasteText, prepare) {
  const dom = new JSDOM(html, {
    runScripts: 'dangerously', pretendToBeVisual: true,
    url: 'file://' + htmlPath.split(path.sep).join('/'),
    beforeParse(w) {
      w.alert = w.confirm = w.prompt = w.scrollTo = function() {};
      w.console = { log() {}, warn() {}, error() {} };
      w.XMLHttpRequest = function() { this.open = this.send = this.setRequestHeader = function() {}; };
    }
  });
  await tick(150);
  const d = dom.window.document;
  if (prepare) prepare(dom.window, d);
  if (pasteText) d.getElementById('pasteBox').value = pasteText;
  d.getElementById('parseBtn').click();
  await tick(150);
  d.getElementById('tab-groups').click();   // the page forms groups when the Groups tab opens
  await tick(150);
  const cfg = dom.window._testExports.buildSolverConfig();
  const out = JSON.parse(JSON.stringify(cfg));
  dom.window.close();
  return out;
}

function synthetic(divs) {
  return divs.map(([name, n]) => {
    const teams = [];
    for (let i = 1; i <= n; i++) teams.push(name + ' T' + String(i).padStart(2, '0'));
    return name + ': ' + teams.join(', ');
  }).join('\n');
}

function write(file, obj, about) {
  const body = about ? Object.assign({ _about: about }, obj) : obj;
  fs.writeFileSync(path.join(outDir, file), JSON.stringify(body, null, 1) + '\n');
  const teams = obj.divisions.reduce((n, d) => n + d.teams.length, 0);
  const shape = obj.divisions.map((d) => d.name + ' ' + d.manualGroups.map((g) => g.length).join('+')).join(', ');
  console.log(file + ': ' + teams + ' teams — ' + shape);
}

(async function main() {
  fs.mkdirSync(outDir, { recursive: true });
  write('sample-default.raw.json', await pageConfig(null));
  const sets = {
    'awkward-a.config.json': [['U12 MIXED', 7], ['U14 GIRLS', 9], ['U16 BOYS', 11]],
    'awkward-b.config.json': [['U14 BOYS', 15], ['U16 GIRLS', 17]],
    'awkward-c.config.json': [['U12 MIXED', 18], ['U14 BOYS', 19], ['U18 GIRLS', 20]]
  };
  // March 2027 as planned (owner decision pending, #57): two venues; Calella
  // afternoons only. The engine has no split halls yet (story 4.4), so each
  // hall counts as one full court here. It is known not to fit as planned.
  const march = await pageConfig(
    synthetic([['U12 MIXED', 5], ['U14 GIRLS', 5], ['U14 BOYS', 8], ['U16 GIRLS', 5], ['U16 BOYS', 8], ['U18 BOYS', 5]]),
    function(w, d) {
      w._setSites([{ name: 'Sant Pol', numCourts: 1 }, { name: 'Calella', numCourts: 1 }]);
      w._setVenueBlackouts([0, 1, 2].map(function(day) {
        return { venue: 'Calella', day: day, afterTime: '', beforeTime: '14:30' };
      }));
      d.getElementById('mainVenue').value = 'Sant Pol';
      [0, 1, 2].forEach(function(i) {
        const st = d.getElementById('dayStart_' + i), en = d.getElementById('dayEnd_' + i);
        if (st) st.value = '09:00';
        if (en) en.value = '19:00';
      });
    });
  // The main-venue dropdown is not redrawn by the test hook, and the sample's
  // "U18 BOYS only at Blanes" rule would name a venue March does not have.
  march.setupFields.mainVenue = 'Sant Pol';
  march.venueRules = [];
  write('march-2027-planned.config.json', march,
    'March 2027 as planned before the format decision (#57): 6 divisions, 36 teams, Sant Pol all day, '
    + 'Calella afternoons only. Split halls are not modelled yet (story 4.4): each hall is one court. '
    + 'It does not fit as planned. Synthetic names. Made with tests/tools/make-fixtures.js.');
  for (const [file, divs] of Object.entries(sets)) {
    write(file, await pageConfig(synthetic(divs)),
      'Awkward division sizes (' + divs.map((d) => d[1]).join(', ') + ' teams) grouped by the page itself. '
      + 'Synthetic names. Made with tests/tools/make-fixtures.js.');
  }
})().catch((e) => { console.error(e); process.exit(1); });
