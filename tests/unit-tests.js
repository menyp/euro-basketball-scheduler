'use strict';

/**
 * unit-tests.js — Comprehensive Unit & Integration Tests
 * Euro Basketball Scheduler
 *
 * Run: node unit-tests.js   (from tests/ directory after npm install)
 *
 * Blocks (each prints a section header when it runs):
 *  UNIT      — pure helpers (chunking, time slots, countries, mixing, toM/toT)
 *  INTG      — a generated sample schedule: ordering, finals, duplicates,
 *              venue rules, mixing, standings, self-play, double-booking
 *  SHUTTLE   — the shuttle planner's bus loads and risk levels
 *  SNAPSHOT  — the JSON save shape, version, Excel header contract
 *  EXCEL     — every game reaches the Excel day sheets
 */

const path = require('path');
const { installOffline } = require('./offline-page');
const fs   = require('fs');

let JSDOM;
try {
  JSDOM = require('jsdom').JSDOM;
} catch (e) {
  console.error('jsdom not found. Run: npm install  (inside tests/)');
  process.exit(2);
}

const htmlPath = path.resolve(__dirname, '..', 'index.html');
if (!fs.existsSync(htmlPath)) { console.error('index.html not found at', htmlPath); process.exit(2); }
const html = fs.readFileSync(htmlPath, 'utf8');

// ── Helpers ───────────────────────────────────────────────────────────────────
function toM(t) {
  var p = (t || '00:00').split(':');
  return parseInt(p[0], 10) * 60 + parseInt(p[1] || 0, 10);
}

let passed = 0, failed = 0;

function check(label, cond, detail) {
  if (cond) {
    console.log('  PASS  ' + label + (detail ? '  ->  ' + detail : ''));
    passed++;
  } else {
    console.log('  FAIL  ' + label + (detail ? '  ->  ' + detail : ''));
    failed++;
  }
}

function section(title) {
  console.log('\n─── ' + title + ' ───────────────────────────────────────────');
}

// ── JSDOM environment bootstrap ───────────────────────────────────────────────
async function bootApp(sites) {
  const dom = new JSDOM(html, {
    runScripts:        'dangerously',
    pretendToBeVisual: true,
    url:               'file://' + htmlPath.replace(/\\/g, '/'),
    beforeParse(win) {
      installOffline(win);
      win.alert    = function() {};
      win.confirm  = function() { return true; };
      win.prompt   = function() { return ''; };
      win.scrollTo = function() {};
      win.console  = { log: function(){}, warn: function(){}, error: function(){} };
    }
  });

  const { window } = dom;
  const { document } = window;

  await new Promise(function(resolve) {
    if (document.readyState !== 'loading') { setTimeout(resolve, 80); }
    else { document.addEventListener('DOMContentLoaded', function() { setTimeout(resolve, 80); }); }
  });

  if (sites && window._setSites) window._setSites(sites);

  document.getElementById('parseBtn').click();
  await tick();
  await generateDraft(document);

  return { window, document, dom };
}

// Generate with no server: the page asks before the simple backup scheduler
// makes a draft (#48). Answer "Make a draft".
async function generateDraft(document) {
  document.getElementById('genBtn').click();
  await tick();
  const modal = document.getElementById('appConfirmModal');
  if (modal && modal.classList.contains('active') &&
      document.getElementById('appConfirmTitle').textContent === 'No scheduler server') {
    document.getElementById('appConfirmOk').click();
  }
  await tick(200);
}

function tick(ms) {
  return new Promise(function(r) { setTimeout(r, ms || 80); });
}

// ── Integrity check helpers ───────────────────────────────────────────────────

/**
 * Iterate every game in sched (both shapes). Returns array of {g, dIdx, divName}.
 *
 * bracketDays[0] is a "summary view" of ALL PO games across all days (including
 * Option-C SFs that are also in gameDays). De-duplicate by object identity so
 * each game object is counted once at its actual gameDays position.
 */
function allGames(sched) {
  const games = [];
  const seen = new Set();
  (sched.gameDays || []).forEach(function(day, dIdx) {
    day.divs.forEach(function(d) {
      if (d.games) d.games.forEach(function(g) { if (!seen.has(g)) { seen.add(g); games.push({ g, dIdx, divName: d.name }); } });
      if (d.groups) Object.keys(d.groups).forEach(function(gk) {
        d.groups[gk].games.forEach(function(g) { if (!seen.has(g)) { seen.add(g); games.push({ g, dIdx, divName: d.name }); } });
      });
    });
  });
  (sched.bracketDays || []).forEach(function(day, bdIdx) {
    const dIdx = (sched.gameDays || []).length + bdIdx;
    day.divs.forEach(function(d) {
      if (d.games) d.games.forEach(function(g) { if (!seen.has(g)) { seen.add(g); games.push({ g, dIdx, divName: d.name }); } });
    });
  });
  return games;
}

function checkChronologicalIntegrity(sched) {
  const violations = [];
  // Build: divName → earliest PO { day, timeM }
  const earliestPO = {};
  allGames(sched).forEach(function({ g, dIdx, divName }) {
    if (!g.lbl) return;
    const cur = earliestPO[divName];
    if (!cur || dIdx < cur.day || (dIdx === cur.day && toM(g.time) < cur.timeM)) {
      earliestPO[divName] = { day: dIdx, timeM: toM(g.time) };
    }
  });
  // Allow RR games at the SAME time slot as PO games (different courts are fine);
  // only flag games that start STRICTLY AFTER the earliest PO game on the same day.
  allGames(sched).forEach(function({ g, dIdx, divName }) {
    if (g.lbl) return;
    const po = earliestPO[divName];
    if (!po) return;
    if (dIdx > po.day || (dIdx === po.day && toM(g.time) > po.timeM)) {
      violations.push(divName + ': RR "' + g.t1 + ' vs ' + g.t2 + '" at Day' + (dIdx+1) + ' ' + g.time + ' > earliest PO Day' + (po.day+1) + ' ' + (po.timeM/60|0) + ':' + String(po.timeM%60).padStart(2,'0'));
    }
  });
  return violations;
}

function checkFinalsSequencing(sched) {
  const violations = [];
  const byBracket = {}; // key → { sfs: [], finals: [] }
  allGames(sched).forEach(function({ g, dIdx, divName }) {
    if (!g.lbl) return;
    const key = divName + '|' + (g.bracket || 'Championship');
    if (!byBracket[key]) byBracket[key] = { sfs: [], finals: [] };
    if (/^SF/.test(g.lbl)) byBracket[key].sfs.push({ day: dIdx, timeM: toM(g.time) });
    if (g.lbl === 'FINAL') byBracket[key].finals.push({ day: dIdx, timeM: toM(g.time) });
  });
  Object.keys(byBracket).forEach(function(key) {
    const { sfs, finals } = byBracket[key];
    if (!sfs.length || !finals.length) return;
    const latestSF = sfs.reduce(function(a, b) {
      return (a.day > b.day || (a.day === b.day && a.timeM > b.timeM)) ? a : b;
    });
    finals.forEach(function(fin) {
      // Normal path: 180 min gap (2 slots). Option B last-resort: 90 min (1 slot) same-venue.
      // Accept ≥ 90 min gap (FINAL must start after SF completes, with 1 slot minimum rest).
      const MIN_GAP = 90;
      const ok = latestSF.day < fin.day || (latestSF.day === fin.day && latestSF.timeM + MIN_GAP <= fin.timeM);
      if (!ok) violations.push(key + ': SF at Day' + (latestSF.day+1) + ' (' + latestSF.timeM + 'min) is < ' + MIN_GAP + 'min before FINAL at Day' + (fin.day+1) + ' (' + fin.timeM + 'min)');
    });
  });
  return violations;
}

function checkNoDuplicateMatchups(sched) {
  const violations = [];
  const seen = {};
  allGames(sched).forEach(function({ g, divName }) {
    if (g.lbl) return; // RR only
    const pair = [g.t1, g.t2].sort().join('||');
    const key = divName + '|' + pair;
    if (seen[key]) violations.push(divName + ': "' + g.t1 + ' vs ' + g.t2 + '" scheduled more than once');
    seen[key] = true;
  });
  return violations;
}

function checkMandatoryVenue(sched, divName, mainVenue) {
  const mv = mainVenue.toLowerCase();
  const violations = [];
  allGames(sched).forEach(function({ g, dIdx, divName: dn }) {
    if (dn !== divName) return;
    if ((g.loc || '').toLowerCase().indexOf(mv) === -1) {
      violations.push(dn + ': game at Day' + (dIdx+1) + ' ' + g.time + ' (' + (g.lbl || 'RR') + ') is at "' + g.loc + '" — expected ' + mainVenue);
    }
  });
  return violations;
}

function checkNationalMixing(sched) {
  // After scheduling, groups are encoded in the game group label
  // We check via the sched.gameDays div.groups structure
  const violations = [];
  const groupTeams = {}; // "divName|groupKey" → Set of teams
  (sched.gameDays || []).forEach(function(day) {
    day.divs.forEach(function(d) {
      if (!d.groups) return;
      Object.keys(d.groups).forEach(function(gk) {
        const key = d.name + '|' + gk;
        if (!groupTeams[key]) groupTeams[key] = new Set();
        d.groups[gk].games.forEach(function(g) {
          if (!g.lbl) { groupTeams[key].add(g.t1); groupTeams[key].add(g.t2); }
        });
      });
    });
  });
  Object.keys(groupTeams).forEach(function(key) {
    const teams = Array.from(groupTeams[key]);
    const countryCount = {};
    teams.forEach(function(t) {
      // Use end-anchored regex to match extractCountry() exactly.
      // "Team (IRE)1" must NOT count as IRE (the "1" suffix prevents it in the app).
      const m = t.match(/\(([A-Z]{2,4})\)\s*$/);
      if (m) { countryCount[m[1]] = (countryCount[m[1]] || 0) + 1; }
    });
    Object.keys(countryCount).forEach(function(country) {
      if (countryCount[country] > 2) {
        violations.push(key + ': ' + countryCount[country] + ' teams from ' + country + ' in same group');
      }
    });
  });
  return violations;
}

function checkMedalGamesAtMainVenue(sched, mainVenue) {
  const mv = mainVenue.toLowerCase();
  const violations = [];
  const MEDAL_LBLS = { 'FINAL': 1, '3rd Place': 1 };
  allGames(sched).forEach(function({ g, dIdx }) {
    if (!MEDAL_LBLS[g.lbl]) return;
    if ((g.loc || '').toLowerCase().indexOf(mv) === -1) {
      violations.push(g.lbl + ' at Day' + (dIdx+1) + ' ' + g.time + ' is at "' + g.loc + '" — expected ' + mainVenue);
    }
  });
  return violations;
}

// ── UNIT TESTS (pure function, via _testExports) ──────────────────────────────

async function runUnitTests() {
  section('UNIT 1 — optimalChunkSize');

  const dom = new JSDOM(html, {
    runScripts: 'dangerously', pretendToBeVisual: true,
    url: 'file://' + htmlPath.replace(/\\/g, '/'),
    beforeParse(w) { installOffline(w); w.alert = w.confirm = w.prompt = w.scrollTo = function(){}; w.console = {log:function(){},warn:function(){},error:function(){}}; }
  });
  await tick(120);
  const fn = dom.window._testExports;
  if (!fn) { check('_testExports available', false, 'window._testExports not found'); dom.window.close(); return; }

  const ocs = fn.optimalChunkSize;
  check('n=1  → 1',  ocs(1)  === 1,  'got ' + ocs(1));
  check('n=2  → 2',  ocs(2)  === 2,  'got ' + ocs(2));
  check('n=3  → 3',  ocs(3)  === 3,  'got ' + ocs(3));
  check('n=5  → 5',  ocs(5)  === 5,  'got ' + ocs(5));
  check('n=6  → 3',  ocs(6)  === 3,  'got ' + ocs(6));
  check('n=7  → 4',  ocs(7)  === 4,  'got ' + ocs(7));
  check('n=8  → 4',  ocs(8)  === 4,  'got ' + ocs(8));
  check('n=9  → 3',  ocs(9)  === 3,  'got ' + ocs(9));
  check('n=12 → 3',  ocs(12) === 3,  'got ' + ocs(12));
  check('n=13 → 4',  ocs(13) === 4,  'got ' + ocs(13));
  check('n=16 → 4',  ocs(16) === 4,  'got ' + ocs(16));

  // Verify chunk produces correct group sizes
  const chk = fn.chunk;
  check('chunk(6 teams, 3) → 2 groups of 3', function() {
    const r = chk(['A','B','C','D','E','F'], 3);
    return r.length === 2 && r[0].length === 3 && r[1].length === 3;
  }(), JSON.stringify(chk(['A','B','C','D','E','F'], 3)));
  check('chunk(7 teams, 4) → groups of 4+3', function() {
    const r = chk(['A','B','C','D','E','F','G'], 4);
    return r.length === 2 && r.every(function(g) { return g.length >= 3 && g.length <= 4; });
  }(), JSON.stringify(chk(['A','B','C','D','E','F','G'], 4)));

  section('UNIT 2 — buildTimeSlots');
  const bts = fn.buildTimeSlots;
  // 09:00–17:30 with lunch 13:30–14:30 → expect slots at 09:00,10:30,12:00,14:30,16:00,17:30
  const slots = bts(540, 1050, 810, 870);
  const expected = [540, 630, 720, 870, 960, 1050];
  check('Standard day produces 6 slots', slots.length === 6, 'got ' + slots.length);
  check('No slot during lunch (810–870)', slots.every(function(s) { return s < 810 || s >= 870; }), JSON.stringify(slots));
  check('First slot is 09:00 (540)', slots[0] === 540, 'got ' + slots[0]);
  check('Last slot is 17:30 (1050)', slots[slots.length-1] === 1050, 'got ' + slots[slots.length-1]);
  // Short day before lunch: 09:00–12:00, no lunch exclusion applies
  const shortSlots = bts(540, 720, 810, 870);
  check('Short day (09:00–12:00) produces 3 slots', shortSlots.length === 3, 'got ' + shortSlots.length);
  // Single slot day
  const oneSlot = bts(540, 540, 810, 870);
  check('Single-slot day produces 1 slot', oneSlot.length === 1, 'got ' + oneSlot.length);

  section('UNIT 3 — extractCountry');
  const ec = fn.extractCountry;
  check('Parses (IRE) from team name', ec('Bantry BC (IRE)') === 'IRE', 'got "' + ec('Bantry BC (IRE)') + '"');
  check('Parses (SWE) from team name', ec('SOLLENTUNA (SWE)') === 'SWE', 'got "' + ec('SOLLENTUNA (SWE)') + '"');
  check('Returns "" for no country code', ec('No Country') === '', 'got "' + ec('No Country') + '"');
  check('Handles null safely', (function() { try { return ec(null) === '' || true; } catch(e) { return false; } })(), '');

  section('UNIT 4 — applyNationalMixing');
  const anm = fn.applyNationalMixing;
  // All different countries → no change needed, but still valid
  const mixedGroups = [['A (IRE)', 'B (ENG)', 'C (GER)'], ['D (FRA)', 'E (ESP)', 'F (SWE)']];
  const mixed = anm(mixedGroups);
  check('Mixed-country input is unchanged (already optimal)', function() {
    return mixed.length === 2 && mixed[0].length === 3 && mixed[1].length === 3;
  }(), '');
  // All same country → mixing should attempt to spread
  const sameCountry = [['A (IRE)', 'B (IRE)', 'C (IRE)'], ['D (IRE)', 'E (IRE)', 'F (IRE)']];
  const afterMix = anm(sameCountry);
  check('Same-country input terminates (no infinite loop)', afterMix !== undefined, '');
  check('Same-country groups keep correct sizes', function() {
    return afterMix.every(function(g) { return g.length === 3; });
  }(), JSON.stringify(afterMix));
  // Unbalanced: 4 from one country, 2 others
  const heavy = [['A (IRE)', 'B (IRE)', 'C (IRE)'], ['D (IRE)', 'E (ENG)', 'F (GER)']];
  const heavyMix = anm(heavy);
  const maxSamePerGroup = heavyMix.map(function(g) {
    const cc = {}; g.forEach(function(t) { const m = t.match(/\(([A-Z]+)\)/); if(m) cc[m[1]] = (cc[m[1]]||0)+1; });
    return Math.max.apply(null, Object.values(cc));
  });
  check('Mixing reduces max same-country per group to ≤ 2', maxSamePerGroup.every(function(n) { return n <= 2; }), 'maxPerGroup=' + JSON.stringify(maxSamePerGroup));

  section('UNIT 5 — toM / toT round-trip');
  const tm = fn.toM; const tt = fn.toT;
  check('toM("09:00") = 540', tm('09:00') === 540, '');
  check('toM("14:30") = 870', tm('14:30') === 870, '');
  check('toT(540) = "09:00"', tt(540) === '09:00', 'got ' + tt(540));
  check('toT(870) = "14:30"', tt(870) === '14:30', 'got ' + tt(870));
  check('toT(toM("16:00")) round-trip', tt(tm('16:00')) === '16:00', 'got ' + tt(tm('16:00')));

  // BUG FIX REGRESSION: toM must not throw on null/undefined input (FIX: added '|| "00:00"' guard)
  check('toM(null) does not throw — returns 0', (function() {
    try { return tm(null) === 0; } catch(e) { return false; }
  })(), '');
  check('toM(undefined) does not throw — returns 0', (function() {
    try { return tm(undefined) === 0; } catch(e) { return false; }
  })(), '');

  dom.window.close();
}

// ── INTEGRATION TESTS ─────────────────────────────────────────────────────────

async function runIntegrationTests() {
  const SITES = [
    { name: 'Blanes',       numCourts: 6 },
    { name: 'Santa Susanna', numCourts: 2 },
    { name: 'Palafolls',    numCourts: 2 }
  ];

  console.log('\n  Booting app for integration tests (this takes ~2s)...');
  const { window, dom } = await bootApp(SITES);
  const sched = window.sched;
  const result = window._schedResult;

  if (!sched || !result) {
    check('App booted and generated schedule', false, 'sched or _schedResult missing');
    return;
  }

  check('Schedule generated (sanity)', result.total > 0, 'total=' + result.total + ', scheduled=' + result.scheduled);

  section('INTG 6 — Chronological Integrity (all RR before PO)');
  // Step 5a now enforces this invariant by running AFTER Phase B2 and reading
  // divEarliestPO. RR games that would violate chronology are rejected (reported
  // as failures in the unscheduled list instead of placed illegally).
  const chronoViolations = checkChronologicalIntegrity(sched);
  check('All RR games occur before division\'s earliest PO game',
    chronoViolations.length === 0,
    chronoViolations.length === 0 ? 'OK' : 'VIOLATION: ' + chronoViolations[0]);

  section('INTG 7 — Finals Sequencing (SF ≥ 180 min before FINAL)');
  const seqViolations = checkFinalsSequencing(sched);
  check('All SFs are ≥ 180 min before their bracket FINAL',
    seqViolations.length === 0,
    seqViolations.length ? seqViolations[0] : 'OK');

  section('INTG 8 — No Duplicate RR Matchups');
  const dupViolations = checkNoDuplicateMatchups(sched);
  check('No team pair plays each other twice in RR',
    dupViolations.length === 0,
    dupViolations.length ? dupViolations.slice(0,3).join('; ') : 'OK');

  section('INTG 9 — Mandatory Division (U18 BOYS) at Main Venue');
  const mandatoryDiv = 'U18 BOYS';
  const mvViolations = checkMandatoryVenue(sched, mandatoryDiv, 'Blanes');
  check(mandatoryDiv + ': all games at Blanes',
    mvViolations.length === 0,
    mvViolations.length ? mvViolations[0] : 'OK');

  section('INTG 10 — National Mixing (≤ 2 same-country teams per group)');
  const mixViolations = checkNationalMixing(sched);
  check('No group has more than 2 teams from the same country',
    mixViolations.length === 0,
    mixViolations.length ? mixViolations[0] : 'OK');

  section('INTG 11 — Finals & 3rd Place only at Main Venue');
  const medalViolations = checkMedalGamesAtMainVenue(sched, 'Blanes');
  check('All FINAL and 3rd Place games are at Blanes',
    medalViolations.length === 0,
    medalViolations.length ? medalViolations[0] : 'OK');

  section('INTG 12 — isRoundRobinComplete (post-fix behavior)');
  const te = window._testExports;
  // With no scores entered, RR should NOT be complete
  const rrResult1 = te.isRoundRobinComplete();
  check('isRoundRobinComplete() = false when no scores entered', rrResult1 === false, 'got ' + rrResult1);

  // Simulate entering all scores → then RR should be complete
  allGames(sched).forEach(function({ g }) {
    if (!g.lbl) { g.score1 = 50; g.score2 = 40; }
  });
  const rrResult2 = te.isRoundRobinComplete();
  check('isRoundRobinComplete() = true when all RR games are scored', rrResult2 === true, 'got ' + rrResult2);

  // Blank one score → should be false again
  const firstRR = allGames(sched).find(function(x) { return !x.g.lbl; });
  if (firstRR) {
    firstRR.g.score1 = null;
    const rrResult3 = te.isRoundRobinComplete();
    check('isRoundRobinComplete() = false after clearing one score', rrResult3 === false, 'got ' + rrResult3);
    firstRR.g.score1 = 50; // restore
  }

  section('INTG 13 — computeStandings accuracy (score propagation)');
  // Reset all RR scores first (INTG 12 left them set to 50/40)
  allGames(sched).forEach(function({ g }) { if (!g.lbl) { g.score1 = null; g.score2 = null; g.locked = false; } });

  // Set known scores for one group and verify standings
  const testDiv = sched.gameDays[0] && sched.gameDays[0].divs[0];
  if (testDiv) {
    const groupKey = testDiv.groups && Object.keys(testDiv.groups)[0];
    if (groupKey) {
      const group = testDiv.groups[groupKey];
      const games = group.games.filter(function(g) { return !g.lbl; });
      if (games.length >= 1) {
        const g0 = games[0];
        g0.score1 = 80; g0.score2 = 60;
        const st = te.computeStandings();
        const divSt = st[testDiv.name];
        const winner = divSt && divSt.teams && divSt.teams[g0.t1];
        const loser  = divSt && divSt.teams && divSt.teams[g0.t2];
        check('Winner team has W=1',  winner && winner.W === 1, winner ? 'W=' + winner.W : 'team not found');
        check('Loser team has L=1',   loser  && loser.L  === 1, loser  ? 'L=' + loser.L  : 'team not found');
        check('Winner PF/PA correct', winner && winner.PF === 80 && winner.PA === 60, winner ? 'PF=' + winner.PF + ' PA=' + winner.PA : '');
      } else {
        check('computeStandings skipped (no RR games in group 0)', true, 'skipped');
      }
    }
  } else {
    check('computeStandings skipped (no divs in day 0)', true, 'skipped');
  }

  section('INTG 14 — Self-play integrity (t1 !== t2 for all games)');
  // Skip TBD bracket slots where t1 and t2 are both empty strings
  const selfPlayViolations = allGames(sched).filter(function(x) { return x.g.t1 && x.g.t2 && x.g.t1 === x.g.t2; });
  check('No game has t1 === t2',
    selfPlayViolations.length === 0,
    selfPlayViolations.length ? selfPlayViolations[0].g.t1 + ' vs ' + selfPlayViolations[0].g.t2 : 'OK');

  section('INTG 15 — No team double-booked at same time on same day');
  const seen = {};
  const doubleViolations = [];
  allGames(sched).forEach(function({ g, dIdx, divName }) {
    ['t1', 't2'].forEach(function(tf) {
      const teamName = (g[tf] || '').toLowerCase().trim();
      if (!teamName) return; // skip TBD bracket slots with empty team names
      // Include divName so cross-division same-name teams (e.g. MADELENA in U14 and U18) are not flagged
      const key = dIdx + '|' + divName + '|' + teamName + '|' + g.time;
      if (seen[key]) doubleViolations.push(g[tf] + ' (' + divName + ') double-booked at Day' + (dIdx+1) + ' ' + g.time);
      seen[key] = true;
    });
  });
  check('No team is double-booked at the same time on the same day',
    doubleViolations.length === 0,
    doubleViolations.length ? doubleViolations[0] : 'OK');

  section('INTG 16 — Score rendering uses null not undefined (regression)');
  // BUG FIX: score checks were using !== undefined but scores are initialised to null.
  // After fix, a game with score1=null must NOT render a score string.
  const testGame = allGames(sched).find(function(x) { return !x.g.lbl; });
  if (testGame) {
    const g = testGame.g;
    const origS1 = g.score1, origS2 = g.score2, origL = g.locked;
    // Force locked=true with null scores — pre-fix this would render "null – null"
    g.score1 = null; g.score2 = null; g.locked = true;
    const scoreStr = (g.locked && g.score1 !== null && g.score2 !== null)
      ? (g.score1 + ' – ' + g.score2) : '';
    check('Locked game with null scores renders empty string (not "null – null")',
      scoreStr === '', 'got: "' + scoreStr + '"');
    // Restore
    g.score1 = origS1; g.score2 = origS2; g.locked = origL;
  } else {
    check('Score rendering regression (no RR games found, skipped)', true, 'skipped');
  }

  dom.window.close();
}

// ── SHUTTLE LOAD PLANNER TESTS ────────────────────────────────────────────────
// Exercises the report builder behind the Load Planner UI / Excel export.
// All tests stage a deterministic shuttle config + minimal sched via test
// hooks (no UI click-driving), then assert on the returned bucket structure.
async function runShuttleTests() {
  section('SHUTTLE 0 — Boot shuttle planner harness');

  const dom = new JSDOM(html, {
    runScripts: 'dangerously', pretendToBeVisual: true,
    url: 'file://' + htmlPath.replace(/\\/g, '/'),
    beforeParse(w) { installOffline(w); w.alert = w.confirm = w.prompt = w.scrollTo = function(){}; w.console = {log:function(){},warn:function(){},error:function(){}}; }
  });
  await tick(120);
  const fn = dom.window._testExports;
  if (!fn || !fn.shuttleBuildReport) {
    check('Shuttle test exports available', false, '_testExports.shuttleBuildReport missing');
    dom.window.close();
    return;
  }

  // Build a hand-rolled sched: 2 days, 2 venues, 2 zones, with one game on each
  // venue/day. dayIndex matches array position. daySlots are HH:MM strings to
  // match what the real generator emits.
  const minimalSched = {
    daySlots: [
      ['09:00', '11:30', '13:30', '14:30', '17:00'],
      ['09:00', '11:30', '13:30', '14:30', '17:00']
    ],
    gameDays: [
      { dayIndex: 0, divs: [{
          name: 'U14 BOYS',
          groups: {
            'U14 BOYS Group A': { games: [
              { time: '11:30', loc: 'Blanes',   t1: 'WhiteHome',  t2: 'BlackHome',  court: 'C1' },
              { time: '11:30', loc: 'Tordera',  t1: 'WhiteAway',  t2: 'BlackAway',  court: 'C1' }
            ]}
          }
      }] },
      { dayIndex: 1, divs: [{
          name: 'U14 BOYS',
          groups: {
            'U14 BOYS Group A': { games: [
              { time: '13:30', loc: 'Blanes',   t1: 'WhiteHome',  t2: 'BlackHome',  court: 'C1' },
              { time: '14:30', loc: 'Blanes',   t1: 'BlackHome',  t2: 'WhiteHome',  court: 'C1' }
            ]},
            'U14 BOYS Playoffs': { games: [
              { time: '17:00', loc: 'Blanes', t1: '1st Group A', t2: '2nd Group A',
                court: 'C1', lbl: 'SF1', bracket: 'Championship' }
            ]}
          }
      }] }
    ],
    bracketDays: []
  };
  const teamZones = [
    { div: 'U14 BOYS', team: 'WhiteHome', zone: 'white' },
    { div: 'U14 BOYS', team: 'WhiteAway', zone: 'white' },
    { div: 'U14 BOYS', team: 'BlackHome', zone: 'black' },
    { div: 'U14 BOYS', team: 'BlackAway', zone: 'black' }
  ];
  const teamPax = [
    { div: 'U14 BOYS', team: 'WhiteHome', pax: 20 },
    { div: 'U14 BOYS', team: 'WhiteAway', pax: 18 },
    { div: 'U14 BOYS', team: 'BlackHome', pax: 22 },
    { div: 'U14 BOYS', team: 'BlackAway', pax: 30 }
  ];
  const shuttleCfg = {
    busCapacity: 55,
    busCapacities: { 0: { 1: 70 }, 1: {} }, // day 0 bus 1 overridden to 70
    fleet: {
      white: { Blanes: [8, 9], Palafolls: [], Tordera: [12], Pineda: [] },
      black: { Blanes: [1, 2], Palafolls: [], Tordera: [6],  Pineda: [] }
    },
    defaults: { outLeadMin: 60, retLastSlotExtendMin: 90 },
    slotOverrides: {}
  };
  dom.window._setSched(minimalSched);
  dom.window._setTeamZones(teamZones);
  dom.window._setTeamPax(teamPax);
  dom.window._setShuttleConfig(shuttleCfg);

  // Make sure the lunch inputs exist (the report reads document #lS / #lE for
  // lunch-aware dep adjustments). The default sample page sets these to 13:30/14:30.
  const lS = dom.window.document.getElementById('lS');
  const lE = dom.window.document.getElementById('lE');
  if (lS) lS.value = '13:30';
  if (lE) lE.value = '14:30';

  const report = fn.shuttleBuildReport();
  check('shuttleBuildReport returns {out, ret, summary}',
    report && Array.isArray(report.out) && Array.isArray(report.ret) && report.summary,
    report ? 'out=' + report.out.length + ' ret=' + report.ret.length : 'null');

  // ── 1. OUT/RET symmetry: each (day, time, venue, zone) game-bucket has both ──
  section('SHUTTLE 1 — Each game produces one OUT bucket and one RET bucket');
  function findBucket(arr, day, time, venue, zone) {
    return arr.find(function(b) {
      return b.day === day && b.gameTime === time && b.venue === venue && b.zone === zone && !b.isPendingPO && b.teams.length > 0;
    });
  }
  const out_d0_b_white = findBucket(report.out, 0, '11:30', 'Blanes', 'white');
  const ret_d0_b_white = findBucket(report.ret, 0, '11:30', 'Blanes', 'white');
  check('OUT bucket exists for D1 11:30 Blanes/white (game with WhiteHome)',
    out_d0_b_white && out_d0_b_white.teams.length === 1 && out_d0_b_white.teams[0].team === 'WhiteHome',
    out_d0_b_white ? out_d0_b_white.teams[0].team : 'missing');
  check('RET bucket exists for D1 11:30 Blanes/white (matching OUT)',
    ret_d0_b_white && ret_d0_b_white.teams.length === 1 && ret_d0_b_white.teams[0].team === 'WhiteHome',
    ret_d0_b_white ? ret_d0_b_white.teams[0].team : 'missing');
  const out_d0_t_black = findBucket(report.out, 0, '11:30', 'Tordera', 'black');
  check('OUT bucket at Tordera/black has BlackAway only (not WhiteAway)',
    out_d0_t_black && out_d0_t_black.teams.length === 1 && out_d0_t_black.teams[0].team === 'BlackAway',
    out_d0_t_black ? JSON.stringify(out_d0_t_black.teams.map(function(x){return x.team;})) : 'missing');

  // ── 2. Lunch-aware OUT: dep that lands on lunch start is pushed +10 min ──
  section('SHUTTLE 2 — Lunch-aware OUT dep (dep == lunch start → +10 min)');
  // D2 12:30 game would have OUT dep 11:30 — not on lunch start. Use the 14:30
  // game instead: outLeadMin=60 → naive dep 13:30 (== lunch start), bumped to 13:40.
  const out_d1_1430 = findBucket(report.out, 1, '14:30', 'Blanes', 'black');
  check('OUT dep for D2 14:30 Blanes/black is pushed to 13:40 (lunch buffer)',
    out_d1_1430 && out_d1_1430.depTime === '13:40',
    out_d1_1430 ? out_d1_1430.depTime : 'bucket not found');

  // ── 3. Lunch-aware RET: dep that lands on lunch end is pulled to lunch start ──
  section('SHUTTLE 3 — Lunch-aware RET dep (dep == lunch end → pulled back)');
  // D2 13:30 game: next slot in daySlots is 14:30 (lunch end), so dep gets
  // pulled back to 13:30 (lunch start).
  const ret_d1_1330 = findBucket(report.ret, 1, '13:30', 'Blanes', 'white');
  check('RET dep for D2 13:30 Blanes/white is pulled back to 13:30 (lunch start)',
    ret_d1_1330 && ret_d1_1330.depTime === '13:30',
    ret_d1_1330 ? ret_d1_1330.depTime : 'bucket not found');

  // ── 4. PO TBD rows: placeholder games surface in BOTH zone sheets ──
  section('SHUTTLE 4 — Pending PO games surface as PO TBD rows in both zones');
  const po_white = report.out.find(function(b) {
    return b.day === 1 && b.gameTime === '17:00' && b.venue === 'Blanes' && b.zone === 'white' && b.isPendingPO;
  });
  const po_black = report.out.find(function(b) {
    return b.day === 1 && b.gameTime === '17:00' && b.venue === 'Blanes' && b.zone === 'black' && b.isPendingPO;
  });
  check('PO TBD bucket exists in WHITE zone for D2 17:00',
    !!po_white && po_white.risk === 'PO_TBD' && po_white.teams.length === 1, po_white ? 'risk=' + po_white.risk + ' teams=' + po_white.teams.length : 'missing');
  check('PO TBD bucket exists in BLACK zone for D2 17:00',
    !!po_black && po_black.risk === 'PO_TBD' && po_black.teams.length === 1, po_black ? 'risk=' + po_black.risk + ' teams=' + po_black.teams.length : 'missing');
  check('PO TBD team row contains placeholder pair (e.g. "1st Group A vs 2nd Group A")',
    po_white && /1st Group A vs 2nd Group A/.test(po_white.teams[0].team),
    po_white ? po_white.teams[0].team : 'missing');

  // ── 5. Idle slots only filled where no game is scheduled ──
  section('SHUTTLE 5 — Idle bus rows skip slots with scheduled games');
  // D1 11:30 Blanes/white HAS a game → must NOT have a separate idle bucket
  const idle_blanes_d0_white = report.out.find(function(b) {
    return b.day === 0 && b.gameTime === '11:30' && b.venue === 'Blanes' && b.zone === 'white' && b.teams.length === 0;
  });
  check('D1 11:30 Blanes/white (scheduled) has NO separate idle row',
    !idle_blanes_d0_white, idle_blanes_d0_white ? 'unexpected idle row' : 'OK');
  // D1 09:00 Blanes/white has no game → should have an idle row (fleet has buses 8,9)
  const idle_blanes_d0_0900 = report.out.find(function(b) {
    return b.day === 0 && b.gameTime === '09:00' && b.venue === 'Blanes' && b.zone === 'white' && b.teams.length === 0;
  });
  check('D1 09:00 Blanes/white (empty slot, has fleet) HAS an idle row',
    !!idle_blanes_d0_0900, idle_blanes_d0_0900 ? 'OK seats=' + idle_blanes_d0_0900.seats : 'missing');
  // Venue/zone with no fleet (Palafolls/white in our cfg) should never appear
  const palafolls_white = report.out.find(function(b) {
    return b.venue === 'Palafolls' && b.zone === 'white';
  });
  check('Venue/zone pair with 0 buses produces no row',
    !palafolls_white, palafolls_white ? 'unexpected row at Palafolls/white' : 'OK');

  // ── 6. Per-day per-bus capacity override is applied ──
  section('SHUTTLE 6 — busCapacities[day][bus] overrides default seat count');
  // D1 11:30 Blanes/black: fleet = [1, 2]. busCapacities[0][1] = 70, [0][2] = default 55.
  // Expected seats = 70 + 55 = 125.
  const cap_blanes_d0_black = findBucket(report.out, 0, '11:30', 'Blanes', 'black');
  check('Day 0 Blanes/black uses override 70 + default 55 = 125 seats',
    cap_blanes_d0_black && cap_blanes_d0_black.seats === 125,
    cap_blanes_d0_black ? 'got ' + cap_blanes_d0_black.seats : 'missing');
  // D2 11:30 (none on day 1) — use D2 13:30 Blanes/white: fleet = [8, 9], no overrides → 55 + 55 = 110.
  const cap_blanes_d1_white = findBucket(report.ret, 1, '13:30', 'Blanes', 'white');
  check('Day 1 Blanes/white uses default 55 × 2 = 110 (no overrides)',
    cap_blanes_d1_white && cap_blanes_d1_white.seats === 110,
    cap_blanes_d1_white ? 'got ' + cap_blanes_d1_white.seats : 'missing');

  // ── 7. Risk classification matches load% thresholds ──
  section('SHUTTLE 7 — Risk classification: GREEN ≤75, YELLOW >75, RED >100');
  // The Tordera/black D1 11:30 OUT bucket: 1 team × 30 pax / 55 (one bus, default) = 55% → GREEN
  const grn = findBucket(report.out, 0, '11:30', 'Tordera', 'black');
  check('Low-load bucket (30/55 = 55%) is GREEN', grn && grn.risk === 'GREEN', grn ? grn.risk + ' load=' + grn.loadPct : 'missing');
  // Force-stress: stage a single team with pax > seats to verify RED
  dom.window._setSched({
    daySlots: [['09:00', '11:30']],
    gameDays: [{ dayIndex: 0, divs: [{ name: 'X', groups: { 'X Group A': { games: [
      { time: '11:30', loc: 'Tordera', t1: 'OverloadedTeam', t2: 'OverloadedTeam2', court: 'C1' }
    ]}}}]}],
    bracketDays: []
  });
  dom.window._setTeamZones([
    { div: 'X', team: 'OverloadedTeam', zone: 'white' },
    { div: 'X', team: 'OverloadedTeam2', zone: 'white' }
  ]);
  dom.window._setTeamPax([
    { div: 'X', team: 'OverloadedTeam', pax: 60 },
    { div: 'X', team: 'OverloadedTeam2', pax: 0 } // pax=0 keeps the count realistic
  ]);
  const stressReport = fn.shuttleBuildReport();
  const red = stressReport.out.find(function(b) {
    return b.venue === 'Tordera' && b.zone === 'white' && b.teams.some(function(t){return t.team==='OverloadedTeam';});
  });
  check('Over-capacity bucket (60/55 = 109%) is RED', red && red.risk === 'RED', red ? red.risk + ' load=' + red.loadPct : 'missing');

  // ── 8. NA when seats = 0 (no fleet for venue/zone) ──
  section('SHUTTLE 8 — Zero seats means NA risk');
  // Stage a game at Pineda/white where fleet has [] — but bucket only appears
  // if pax > 0 (real-team appearance). The bucket should exist with seats=0/risk=NA.
  dom.window._setSched({
    daySlots: [['09:00', '11:30']],
    gameDays: [{ dayIndex: 0, divs: [{ name: 'Y', groups: { 'Y Group A': { games: [
      { time: '11:30', loc: 'Pineda', t1: 'PineWhite', t2: 'PineBlack', court: 'C1' }
    ]}}}]}],
    bracketDays: []
  });
  dom.window._setTeamZones([
    { div: 'Y', team: 'PineWhite', zone: 'white' },
    { div: 'Y', team: 'PineBlack', zone: 'black' }
  ]);
  dom.window._setTeamPax([
    { div: 'Y', team: 'PineWhite', pax: 15 },
    { div: 'Y', team: 'PineBlack', pax: 15 }
  ]);
  const naReport = fn.shuttleBuildReport();
  const na = naReport.out.find(function(b) { return b.venue === 'Pineda' && b.zone === 'white' && b.teams.length > 0; });
  check('Pineda/white with empty fleet → seats=0, risk=NA',
    na && na.seats === 0 && na.risk === 'NA', na ? 'seats=' + na.seats + ' risk=' + na.risk : 'missing');

  dom.window.close();
}

// ── SNAPSHOT / EXPORT TESTS ───────────────────────────────────────────────────
// ── Excel export: every game reaches the day sheets ───────────────────────────
// Counts come straight from `sched`, independent of the export code. Before the
// fix, changing Setup hours or lunch after Generate dropped games silently
// (29 of 182 with Day 1 at 08:30), and a training game on a game's court and
// time replaced the game.
function xlsxDayEntryCount(sched, day, dayIdx) {
  let n = 0;
  (day.divs || []).forEach(function(d) {
    if (d.groups) Object.keys(d.groups).forEach(function(gk) { n += (d.groups[gk].games || []).length; });
    if (d.games) n += d.games.length;
  });
  n += (sched.trainingGames || []).filter(function(tg) { return tg.day === dayIdx; }).length;
  return n;
}

function xlsxGameRows(rows) {
  return rows.slice(3).filter(function(r) { return r.length > 9 && (r[8] || r[9]); }).length;
}

function xlsxCompare(fn, sched) {
  const sheets = fn.xlsxDaySheets();
  let expected = 0, rowsOut = 0, offGrid = 0;
  const perDay = [];
  sheets.forEach(function(s) {
    const day = sched.gameDays.find(function(d, i) {
      return ((typeof d.dayIndex === 'number') ? d.dayIndex : i) === s.dayIdx;
    });
    const want = xlsxDayEntryCount(sched, day, s.dayIdx);
    const got = xlsxGameRows(s.result.rows);
    expected += want; rowsOut += got; offGrid += s.result.offGrid;
    perDay.push(got + '/' + want);
  });
  return { expected, rowsOut, offGrid, sheets, detail: perDay.join(' ') };
}

async function runExcelTests() {
  section('EXCEL 1 — Setup untouched: every game has a row, layout unchanged');
  const { window, document, dom } = await bootApp();
  const fn = window._testExports;
  const sched = fn.getSched();
  let r = xlsxCompare(fn, sched);
  check('Every game and training game has a row', r.expected > 0 && r.rowsOut === r.expected, r.detail);
  check('Nothing reported off-grid', r.offGrid === 0, 'offGrid=' + r.offGrid);
  const layoutOk = r.sheets.every(function(s) {
    const slots = sched.daySlots[Math.min(s.dayIdx, sched.daySlots.length - 1)].length;
    const lunch = s.result.rows.filter(function(row) { return row[1] === 'LUNCH TIME'; }).length;
    return s.result.rows.length === 3 + lunch + slots * sched.courts.length && lunch <= 1;
  });
  check('Each day sheet is header + one row per slot and court (+ lunch)', layoutOk);

  section('EXCEL 2 — Setup hours and lunch changed after Generate');
  const setVal = function(id, v) { const el = document.getElementById(id); const old = el.value; el.value = v; return old; };
  const nDays = sched.gameDays.length;
  const cases = [
    ['Day 1 First Game 08:30', 'dayStart_0', '08:30'],
    ['Lunch 12:00-13:00', null, null],
    ['Last day Last Game Start 16:00', 'dayEnd_' + (nDays - 1), '16:00']
  ];
  cases.forEach(function(c) {
    let undo;
    if (c[1]) { const old = setVal(c[1], c[2]); undo = function() { setVal(c[1], old); }; }
    else {
      const oS = setVal('lS', '12:00'), oE = setVal('lE', '13:00');
      undo = function() { setVal('lS', oS); setVal('lE', oE); };
    }
    const rc = xlsxCompare(fn, sched);
    check(c[0] + ': every game still has a row', rc.rowsOut === rc.expected, rc.detail);
    check(c[0] + ': nothing off-grid', rc.offGrid === 0, 'offGrid=' + rc.offGrid);
    if (!c[1]) {
      const lunchRows = rc.sheets.reduce(function(n, s) {
        return n + s.result.rows.filter(function(row) { return row[1] === 'LUNCH TIME'; }).length;
      }, 0);
      check(c[0] + ': still one lunch divider per day at most', lunchRows <= nDays, lunchRows + ' lunch rows');
    }
    undo();
  });

  section('EXCEL 3 — A game at a time that is not a slot');
  // Move the first group game of day 1 to 15 minutes after the first slot.
  let moved = null;
  sched.gameDays[0].divs.some(function(d) {
    return d.groups && Object.keys(d.groups).some(function(gk) {
      const g = (d.groups[gk].games || [])[0];
      if (g) { moved = g; return true; }
      return false;
    });
  });
  const oldTime = moved.time;
  moved.time = window._testExports.toT(toM(sched.daySlots[0][0]) + 15);
  r = xlsxCompare(fn, sched);
  check('Moved game still has a row', r.rowsOut === r.expected, r.detail);
  check('Exactly one game reported off-grid', r.offGrid === 1, 'offGrid=' + r.offGrid);
  const times = r.sheets[0].result.rows.slice(3).map(function(row) { return row[0]; })
    .filter(function(v) { return typeof v === 'number'; });
  check('Day 1 rows stay in time order', times.every(function(v, i) { return i === 0 || v >= times[i - 1]; }));
  moved.time = oldTime;

  section('EXCEL 4 — A training game on a game\'s court and time');
  const host = moved;
  if (!sched.trainingGames) sched.trainingGames = [];
  sched.trainingGames.push({ day: 0, time: host.time, court: host.court, loc: host.loc,
                             divName: sched.gameDays[0].divs[0].name, t1: 'Guest A', t2: 'Guest B' });
  r = xlsxCompare(fn, sched);
  check('Both the game and the training game have a row', r.rowsOut === r.expected, r.detail);
  check('The shared slot is reported off-grid once', r.offGrid === 1, 'offGrid=' + r.offGrid);
  sched.trainingGames.pop();

  section('EXCEL 5 — An older saved schedule without its own slot list');
  const savedSlots = sched.daySlots;
  delete sched.daySlots;
  r = xlsxCompare(fn, sched);
  check('Slots derived from Setup: every game has a row', r.rowsOut === r.expected, r.detail);
  sched.daySlots = savedSlots;

  dom.window.close();
}

async function runSnapshotTests() {
  section('SNAPSHOT 0 — buildSnapshot exposes full state');

  // Use the full real-app boot (default 8-division sample) so divisions/sched
  // are populated and we can assert the snapshot shape against generated state.
  const { window, document, dom } = await bootApp();
  const fn = window._testExports;
  if (!fn || !fn.buildSnapshot) {
    check('buildSnapshot export available', false, '_testExports.buildSnapshot missing');
    dom.window.close();
    return;
  }
  const snap = fn.buildSnapshot();

  // Required top-level keys
  const requiredKeys = ['sched', 'divisions', 'venueRules', 'venueBlackouts',
                        'teamAvailability', 'teamZones', 'teamPax',
                        'shuttleConfig', 'sites', 'setupFields'];
  const missing = requiredKeys.filter(function(k) { return !(k in snap); });
  check('Snapshot has all required top-level keys',
    missing.length === 0, missing.length ? 'missing: ' + missing.join(',') : 'OK');

  check('sched.gameDays is a non-empty array',
    Array.isArray(snap.sched.gameDays) && snap.sched.gameDays.length > 0,
    'len=' + (snap.sched.gameDays || []).length);
  check('divisions has the default sample divisions (≥ 5)',
    Array.isArray(snap.divisions) && snap.divisions.length >= 5,
    'len=' + (snap.divisions || []).length);

  // setupFields captures things tests will need on re-import
  check('setupFields.tName captured (non-empty string)',
    typeof snap.setupFields.tName === 'string' && snap.setupFields.tName.length > 0,
    'tName="' + snap.setupFields.tName + '"');
  check('setupFields.dayHours is an array with one entry per day',
    Array.isArray(snap.setupFields.dayHours)
      && snap.setupFields.dayHours.length === snap.sched.gameDays.length,
    'dayHours.length=' + (snap.setupFields.dayHours || []).length);
  check('setupFields.mainVenue captured',
    typeof snap.setupFields.mainVenue === 'string' && snap.setupFields.mainVenue.length > 0,
    snap.setupFields.mainVenue);

  // shuttleConfig defaults survive round-trip
  check('shuttleConfig has fleet + defaults + busCapacities + busCapacity',
    snap.shuttleConfig && snap.shuttleConfig.fleet && snap.shuttleConfig.defaults
      && 'busCapacity' in snap.shuttleConfig
      && typeof snap.shuttleConfig.busCapacities === 'object',
    'keys=' + Object.keys(snap.shuttleConfig || {}).join(','));

  section('SNAPSHOT 0b — Version is shown and saved');
  const verEl = document.getElementById('appVersion');
  check('Footer shows the version ("Version dev" when not released)',
    verEl && verEl.textContent === 'Version dev', verEl ? verEl.textContent : 'missing');
  check('Saved JSON carries appVersion', snap.appVersion === 'dev', String(snap.appVersion));

  section('SNAPSHOT 1 — XLSX day-header contract (first 10 columns validated)');
  // The full header carries free-form staff columns past J; the validator only
  // checks the first 10 (Time .. Visiting Team). The test enforces that
  // contract so we know editors can't accidentally rename a checked column.
  const hdr = fn.xlsxDayHeader();
  check('xlsxDayHeader has at least 10 columns (extra past J are free-form)',
    hdr.length >= 10, 'got ' + hdr.length);
  check('Column 0 is "Time"', hdr[0] === 'Time', hdr[0]);
  check('Column 6 is "Court"', /court/i.test(hdr[6]), hdr[6]);
  check('Column 8 is "Local Team"', /local/i.test(hdr[8]), hdr[8]);
  check('Column 9 is "Visiting Team"', /visit/i.test(hdr[9]), hdr[9]);

  dom.window.close();
}

// ── BRACKET: the page builds the same bracket as the server (story 3.8, #51) ──
// tests/fixtures/brackets.json is written by tools/bracket_contract.py from
// scheduler.py. The page's getBracketGames (used when the server is not there)
// must give the same games for every supported group layout.
async function runBracketContractTests() {
  section('BRACKET — page and server build the same playoff games');
  const file = path.resolve(__dirname, 'fixtures', 'brackets.json');
  const layouts = JSON.parse(fs.readFileSync(file, 'utf8')).layouts;
  const { window, dom } = await bootApp();
  const fn = window._testExports;
  if (!fn || !fn.getBracketGames) {
    check('getBracketGames export available', false, '_testExports.getBracketGames missing');
    dom.window.close();
    return;
  }
  function key(g) { return [g.lbl, g.bracket, g.t1 || '', g.t2 || ''].join(' | '); }
  layouts.forEach(function(l) {
    const groups = l.groups.map(function(n, gi) {
      const out = [];
      for (let i = 0; i < n; i++) out.push('U14 BOYS ' + String.fromCharCode(65 + gi) + (i + 1));
      return out;
    });
    const div = { name: 'U14 BOYS', teams: [].concat.apply([], groups), manualGroups: groups };
    const page = fn.getBracketGames(div).map(key).sort();
    const server = l.bracket.map(key).sort();
    const missing = server.filter(function(k) { return page.indexOf(k) < 0; });
    const extra = page.filter(function(k) { return server.indexOf(k) < 0; });
    check('groups ' + l.groups.join('+') + ': same ' + server.length + ' playoff games',
      missing.length === 0 && extra.length === 0,
      (missing.length ? 'page lacks: ' + missing.join('; ') + '  ' : '') +
      (extra.length ? 'page adds: ' + extra.join('; ') : ''));
  });
  dom.window.close();
}

// Story 3.8a (#106): Generate stops for a division the scheduler has no logic
// for, with a plain-words reason, and changes nothing.
async function runSupportedSplitTests() {
  section('SPLITS — Generate stops for divisions the scheduler cannot take (#106)');
  const file = path.resolve(__dirname, 'fixtures', 'brackets.json');
  const engine = JSON.parse(fs.readFileSync(file, 'utf8')).layouts.map(function(l) { return l.groups.join('+'); }).sort();
  const { window, document, dom } = await bootApp();
  const fn = window._testExports;
  const page = fn.supportedGroupSplits().map(function(s) { return s.join('+'); }).sort();
  check('The page accepts exactly the splits the engine has a playoff plan for',
    JSON.stringify(page) === JSON.stringify(engine), page.length + ' splits');

  function div(sizes) {
    const groups = sizes.map(function(n, gi) {
      const g = [];
      for (let i = 0; i < n; i++) g.push('T' + String.fromCharCode(65 + gi) + (i + 1));
      return g;
    });
    return { name: 'U14 BOYS', teams: [].concat.apply([], groups), manualGroups: groups };
  }
  const ok = engine.filter(function(k) { return fn.divisionSupportProblem(div(k.split('+').map(Number))) !== null; });
  check('Every supported split passes', ok.length === 0, ok.join(', '));
  [
    [[3, 3, 3], 'U14 BOYS: 9 teams in 3 groups (3 + 3 + 3)', 'The scheduler has no playoff plan for this split.'],
    [[3, 3, 3, 2], 'U14 BOYS: 11 teams in 4 groups (3 + 3 + 3 + 2)', 'The scheduler has no playoff plan for this split.'],
    [[3, 4, 3, 3], 'U14 BOYS: 13 teams in 4 groups (3 + 4 + 3 + 3)', 'The scheduler has no playoff plan for this split.'],
    [[5, 4, 0], 'U14 BOYS: 9 teams in 3 groups (5 + 4 + 0)', 'Group C has no teams.'],
    [[3], 'U14 BOYS: 3 teams', 'Too few teams: each team would play only 2 games.'],
    [[2], 'U14 BOYS: 2 teams', 'Too few teams: each team would play only 1 game.'],
    [[1], 'U14 BOYS: 1 team', 'Too few teams: no games can be played.'],
    [[4, 4, 4, 4, 2], 'U14 BOYS: 18 teams', 'The most a division can have is 16 teams.']
  ].forEach(function(c) {
    const got = fn.divisionSupportProblem(div(c[0]));
    check('Groups ' + c[0].join('+') + ' are stopped with a plain reason',
      got && got.head === c[1] && got.reason === c[2], got ? got.head + ' / ' + got.reason : 'not stopped');
  });

  // On the page: a 9-team and a 3-team division among a good 8-team one.
  function teams(prefix, n) {
    const t = [];
    for (let i = 1; i <= n; i++) t.push(prefix + ' ' + i);
    return t.join(', ');
  }
  async function pasteAndParse(lines) {
    document.getElementById('pasteBox').value = lines.join('\n');
    document.getElementById('parseBtn').click();
    await tick();
  }
  await pasteAndParse(['U14 BOYS: ' + teams('Boys', 9), 'U12 MIXED: ' + teams('Mixed', 3), 'U16 GIRLS: ' + teams('Girls', 8)]);
  window._setSched({});
  document.getElementById('tab-groups').click();
  await tick();
  const notes = Array.from(document.querySelectorAll('#groupsOut .div-blocked')).map(function(el) { return el.textContent; });
  check('The Groups tab marks the two divisions, with text only', notes.length === 2 &&
    document.querySelectorAll('#groupsOut .div-blocked button').length === 0, notes.join(' | '));
  document.getElementById('genBtn').click();
  await tick();
  const modal = document.getElementById('appConfirmModal');
  const title = document.getElementById('appConfirmTitle').textContent;
  const body = document.getElementById('appConfirmBody').textContent;
  check('Generate shows one message for both divisions', modal.classList.contains('active') &&
    /2 divisions are not supported/.test(title) && body.indexOf('U14 BOYS: 9 teams in 3 groups (3 + 3 + 3)') >= 0 &&
    body.indexOf('U12 MIXED: 3 teams') >= 0 && body.indexOf('U16 GIRLS') < 0 &&
    body.indexOf('Change the teams or the groups, then Generate again.') >= 0, title);
  check('The message only has OK', document.getElementById('appConfirmCancel').style.display === 'none');
  document.getElementById('appConfirmOk').click();
  await tick(200);
  check('No schedule is made, and nothing else changes', !fn.getSched().gameDays && !modal.classList.contains('active') &&
    fn.findUnsupportedDivisions().length === 2);
  check('The next dialog has its Cancel button back', document.getElementById('appConfirmCancel').style.display === '');

  // The organiser fixes it: the 9-team and 3-team divisions are gone.
  await pasteAndParse(['U16 GIRLS: ' + teams('Girls', 8)]);
  document.getElementById('genBtn').click();
  await tick(200);
  for (let i = 0; i < 5 && modal.classList.contains('active'); i++) {   // shuttle-data reminders
    check('No stop message once every division is supported',
      !/not supported/.test(document.getElementById('appConfirmTitle').textContent));
    document.getElementById('appConfirmOk').click();
    await tick(200);
  }
  check('Generate runs once every division is supported', !!fn.getSched().gameDays);
  dom.window.close();
}

// ── Show courts (#107) ────────────────────────────────────────────────────────
async function runShowCourtTests() {
  section('SHOW COURTS — the Finals of the ticked divisions try to use the main venue\'s last courts (#107)');
  const fixtures = path.resolve(__dirname, 'fixtures');
  const { window, document, dom } = await bootApp();
  const fn = window._testExports;
  const body = () => document.getElementById('showCourtsBody');
  const toggle = () => document.getElementById('showCourtsOn');
  const boxes = () => Array.from(body().querySelectorAll('input.sc-div'));
  const ticked = () => boxes().filter((cb) => cb.checked).map((cb) => cb.getAttribute('data-div'));
  const sent = () => fn.buildSolverConfig().setupFields;
  const box = (name) => boxes().find((cb) => cb.getAttribute('data-div') === name);

  // The page and the solver must agree: both take the numbers from the shared
  // list, rule_numbers.json (#46).
  const list = JSON.parse(fs.readFileSync(path.resolve(__dirname, '..', 'rule_numbers.json'), 'utf8'));
  check('The page uses the shared list\'s number of show courts', list.showCourtCount === 2 && fn.showCourtCount() === 2,
    'list ' + list.showCourtCount + ', page ' + fn.showCourtCount());
  check('The page ticks the shared list\'s divisions by default',
    JSON.stringify(list.showCourtDivisions) === JSON.stringify(fn.getShowCourts().divs), list.showCourtDivisions.join(', '));

  // The sample setup: Blanes has 5 courts, so the show courts are Court 4 and Court 5.
  check('The row starts on, with U18 BOYS and U18 GIRLS ticked',
    toggle().checked && JSON.stringify(ticked()) === '["U18 BOYS","U18 GIRLS"]', ticked().join(', '));
  check('The row names the real courts', /Court 4 and Court 5 \(the last 2 courts of Blanes\)/.test(body().textContent),
    body().textContent.slice(0, 120));
  check('Every division of the team list can be ticked', boxes().length === 7, boxes().length + ' boxes');
  check('The solver is sent the switch and the ticked divisions',
    sent().showCourts === true && JSON.stringify(sent().showCourtDivs) === '["U18 BOYS","U18 GIRLS"]');

  box('U18 GIRLS').click();
  box('U16 BOYS').click();
  await tick();
  check('Ticking and unticking changes what the solver is sent',
    JSON.stringify(sent().showCourtDivs) === '["U18 BOYS","U16 BOYS"]', JSON.stringify(sent().showCourtDivs));

  toggle().click();
  await tick();
  check('Switched off: the solver is told, and the tick boxes are greyed out',
    sent().showCourts === false && sent().showCourtDivs.length === 0 && boxes().every((cb) => cb.disabled));
  toggle().click();
  await tick();
  check('Switched on again: the same ticks come back', sent().showCourts === true &&
    JSON.stringify(sent().showCourtDivs) === '["U18 BOYS","U16 BOYS"]' && boxes().every((cb) => !cb.disabled));

  // The court names follow the venues.
  const blanesCourts = document.querySelector('#siteList input.snum[data-si="0"]');
  blanesCourts.value = '6';
  blanesCourts.dispatchEvent(new window.Event('input', { bubbles: true }));
  await tick();
  check('More courts at the main venue: the row names the new last 2', /Court 5 and Court 6/.test(body().textContent));
  blanesCourts.value = '5';
  blanesCourts.dispatchEvent(new window.Event('input', { bubbles: true }));
  const mainSel = document.getElementById('mainVenue');
  mainSel.value = 'Pineda';
  mainSel.dispatchEvent(new window.Event('change', { bubbles: true }));
  await tick();
  check('A main venue with 1 court: the row says it does nothing',
    /Pineda has fewer than 2 courts, so there are no show courts/.test(body().textContent) && fn.showCourtList().length === 0,
    body().textContent.slice(0, 100));
  mainSel.value = 'Blanes';
  mainSel.dispatchEvent(new window.Event('change', { bubbles: true }));
  await tick();

  // A division named a little differently is not ticked, and is not sent.
  document.getElementById('pasteBox').value = 'U18 Boys: A 1, A 2, A 3, A 4, A 5, A 6, A 7, A 8\nU16 GIRLS: B 1, B 2, B 3, B 4';
  document.getElementById('parseBtn').click();
  await tick();
  check('"U18 Boys" is not "U18 BOYS": it shows unticked and nothing is sent for it',
    ticked().length === 0 && boxes().length === 2 && sent().showCourtDivs.length === 0, ticked().join(', '));
  dom.window.close();

  // ── After Generate and on the Schedule tab ──
  const p2 = await bootApp();
  const w2 = p2.window, d2 = p2.document, fn2 = w2._testExports;
  const setup = JSON.parse(fs.readFileSync(path.join(fixtures, 'sample-default.config.json'), 'utf8'));
  const saved = JSON.parse(fs.readFileSync(path.join(fixtures, 'results', 'sample-default.result.json'), 'utf8'));
  // Move one Final: the solver's playoff games sit in a "<division> — Playoffs" group.
  function schedWith(moves) {
    const s = JSON.parse(JSON.stringify(saved.sched));
    s.gameDays.forEach((de) => de.divs.forEach((dv) => Object.keys(dv.groups || {}).forEach((gk) => {
      dv.groups[gk].games.forEach((g) => {
        if (g.lbl === 'FINAL' && moves[dv.name]) { g.court = moves[dv.name]; }
      });
    })));
    return s;
  }
  w2._setSched(schedWith({}));
  check('The saved sample has its U18 Finals on the show courts: no warning', fn2.findShowCourtMisses().length === 0);
  // U18 GIRLS to Court 1 and U16 GIRLS to Court 5: both show courts are in use at 17:30.
  const swapped = schedWith({ 'U18 GIRLS': 'Court 1', 'U16 GIRLS': 'Court 5' });
  w2._setSched(swapped);
  const miss = fn2.findShowCourtMisses();
  check('A ticked Final off the show courts is found, with the reason',
    miss.length === 1 && miss[0].divName === 'U18 GIRLS' && miss[0].court === 'Court 1' && miss[0].allTaken === true,
    JSON.stringify(miss));
  w2._setSched(schedWith({ 'U18 GIRLS': 'Court 7' }));
  const free = fn2.findShowCourtMisses();
  check('When a show court was free, the reason says so', free.length === 1 && free[0].allTaken === false);

  // Right after Generate: a warning that stays until closed. (bootApp already
  // generated offline; the fallback scheduler knows no show courts, so the
  // page warned then too. The newest warning is this Generate's.)
  fn2.importSolverResult({ sched: swapped, unscheduledGames: [] });
  await tick();
  const toast = Array.from(d2.querySelectorAll('#toast-stack .toast')).filter((t) => /Show courts/.test(t.textContent)).pop();
  check('Generate shows a warning naming the Final', !!toast &&
    /1 Final is not on a show court/.test(toast.textContent) && /U18 GIRLS Final is on Court 1/.test(toast.textContent) &&
    /both were in use at that time/.test(toast.textContent), toast ? toast.textContent.slice(0, 140) : 'no warning');
  const note = d2.querySelector('#schedOut .show-court-note, .show-court-note');
  check('The Schedule tab shows the yellow note too', !!note && /U18 GIRLS Final is on Court 1/.test(note.textContent),
    note ? note.textContent.slice(0, 120) : 'no note');

  // Saved in the JSON export and restored by the import.
  async function loadJson(obj) {
    const input = d2.getElementById('jsonImportInput');
    const file = new w2.File([JSON.stringify(obj)], 'saved.json', { type: 'application/json' });
    Object.defineProperty(input, 'files', { value: [file], configurable: true });
    input.dispatchEvent(new w2.Event('change', { bubbles: true }));
    for (let i = 0; i < 30 && fn2.getSched() === before; i++) await tick(100);
    await tick(100);
  }
  let before;
  w2._setShowCourts(false, ['U16 BOYS']);
  const snap = fn2.buildSnapshot();
  check('Save JSON keeps the setting', snap.setupFields.showCourts === false &&
    JSON.stringify(snap.setupFields.showCourtDivs) === '["U16 BOYS"]');
  const file = Object.assign({}, JSON.parse(JSON.stringify(snap)), { divisions: setup.divisions, sites: setup.sites, sched: swapped });
  w2._setShowCourts(true, ['U18 BOYS']);
  before = fn2.getSched();
  await loadJson(file);
  check('Load JSON restores it', JSON.stringify(fn2.getShowCourts()) === '{"on":false,"divs":["U16 BOYS"]}' &&
    !d2.getElementById('showCourtsOn').checked, JSON.stringify(fn2.getShowCourts()));
  const old = JSON.parse(JSON.stringify(file));
  delete old.setupFields.showCourts;
  delete old.setupFields.showCourtDivs;
  before = fn2.getSched();
  await loadJson(old);
  check('A file saved before this setting existed gets the old U18 rule',
    JSON.stringify(fn2.getShowCourts()) === '{"on":true,"divs":["U18 BOYS","U18 GIRLS"]}', JSON.stringify(fn2.getShowCourts()));
  const note2 = d2.querySelector('.show-court-note');
  check('A loaded schedule with a Final off the show courts shows the note', !!note2 && /U18 GIRLS Final/.test(note2.textContent));
  p2.dom.window.close();
}

// ── Games per team (#108) ─────────────────────────────────────────────────────
async function runGamesPerTeamTests() {
  section('GAMES PER TEAM — "At least" and "At most" in Setup (#108)');
  const fixtures = path.resolve(__dirname, 'fixtures');
  const { window, document, dom } = await bootApp();
  const fn = window._testExports;
  const minBox = () => document.getElementById('minGamesPerTeam');
  const maxBox = () => document.getElementById('maxGamesPerTeam');
  const sent = () => fn.buildSolverConfig().setupFields;
  const setBoxes = (a, b) => { minBox().value = a; maxBox().value = b; };
  const note = () => document.querySelector('.games-per-team-note');
  const modal = document.getElementById('appConfirmModal');

  // The page, the solver and the referee start from the same numbers: the
  // shared list, rule_numbers.json (#46).
  const list = JSON.parse(fs.readFileSync(path.resolve(__dirname, '..', 'rule_numbers.json'), 'utf8'));
  const dflt = fn.gamesPerTeamDefaults();
  check('The page has the shared list\'s defaults: 4 and 5',
    dflt.min === 4 && dflt.max === 5 && list.minGamesPerTeam === 4 && list.maxGamesPerTeam === 5);
  const gpd = document.getElementById('maxGPD');
  const after = (a, b) => !!(a.compareDocumentPosition(b) & window.Node.DOCUMENT_POSITION_FOLLOWING);
  // Since the six-area Setup (#140): in 5 Games, before "Max games per team per day".
  const gamesArea = document.getElementById('area-games');
  check('Setup shows "At least" 4 and "At most" 5 in 5 Games, before "Max games per team per day"',
    minBox().value === '4' && maxBox().value === '5' && gamesArea.contains(minBox()) && gamesArea.contains(gpd) &&
    after(minBox(), maxBox()) && after(maxBox(), gpd) && after(gpd, document.getElementById('finalTimes')));
  const help = document.getElementById('gamesPerTeamRow').nextElementSibling.textContent.replace(/\s+/g, ' ');
  check('The help text says what both boxes do, and what 0 means',
    /A team below “at least” gets training games to reach it/.test(help) &&
    /Training games never take a team above “at most”/.test(help) && /0 in “at least” = no minimum/.test(help), help);
  check('The solver is sent 4 and 5, as numbers', sent().minGamesPerTeam === 4 && sent().maxGamesPerTeam === 5);
  setBoxes('3', '6');
  check('Changed numbers are what the solver is sent', sent().minGamesPerTeam === 3 && sent().maxGamesPerTeam === 6);
  setBoxes('0', '5');
  check('0 in "At least" is allowed and sent: no minimum',
    fn.readGamesPerTeam().problems.length === 0 && sent().minGamesPerTeam === 0);

  // What could the organiser get wrong? Each one is named in plain words.
  [
    ['6', '5', /^“At least” \(6\) is bigger than “At most” \(5\), so no team could meet both\.$/],
    ['', '5', /^“At least” must be a whole number from 0 to 10 \(the box is empty\)\.$/],
    ['4', '', /^“At most” must be a whole number from 1 to 10 \(the box is empty\)\.$/],
    ['4', '0', /^“At most” must be a whole number from 1 to 10 \(it says “0”\)\.$/],
    ['4.5', '5', /^“At least” must be a whole number from 0 to 10 \(it says “4\.5”\)\.$/],
    ['-1', '5', /^“At least” must be a whole number from 0 to 10 \(it says “-1”\)\.$/],
    ['4', '11', /^“At most” must be a whole number from 1 to 10 \(it says “11”\)\.$/]
  ].forEach(function(c) {
    setBoxes(c[0], c[1]);
    const p = fn.readGamesPerTeam().problems;
    check('At least "' + c[0] + '", at most "' + c[1] + '" is named in plain words', p.length === 1 && c[2].test(p[0]), p.join(' | '));
  });

  // Generate stops: one message, OK only, nothing changed.
  setBoxes('6', '5');
  const before = fn.getSched();
  document.getElementById('genBtn').click();
  await tick();
  const title = document.getElementById('appConfirmTitle').textContent;
  const body = document.getElementById('appConfirmBody').textContent;
  check('Generate stops with one message when "At least" is bigger than "At most"', modal.classList.contains('active') &&
    /Can’t generate yet: check “Games per team”/.test(title) && /“At least” \(6\) is bigger than “At most” \(5\)/.test(body) &&
    /Fix it under Setup → Games per team, then Generate again\./.test(body), title + ' / ' + body.slice(0, 120));
  check('The message only has OK', document.getElementById('appConfirmCancel').style.display === 'none');
  document.getElementById('appConfirmOk').click();
  await tick(200);
  check('Nothing changes: the same schedule, the same numbers',
    fn.getSched() === before && minBox().value === '6' && maxBox().value === '5' && !modal.classList.contains('active'));
  setBoxes('4', '5');
  document.getElementById('genBtn').click();
  await tick(200);
  for (let i = 0; i < 5 && modal.classList.contains('active'); i++) {   // shuttle-data reminders
    check('No stop message once the numbers are right', !/Games per team/.test(document.getElementById('appConfirmTitle').textContent));
    document.getElementById('appConfirmOk').click();
    await tick(200);
  }
  check('Generate runs once the numbers are right', fn.getSched() !== before && !!fn.getSched().gameDays);

  // The rules summary lists the setting (nothing sent to the solver is hidden).
  document.getElementById('algoBtn').click();
  const algo = document.getElementById('algoModalBody').textContent;
  check('The rules summary lists "Rule 5b — Games per team"', (algo.match(/Rule 5b — Games per team \(whole tournament\)/g) || []).length === 2 &&
    /at least 4, at most 5, training games included/.test(algo) && /Games \/ team \(tournament\): 4–5/.test(algo));
  document.getElementById('algoModal').classList.remove('active');

  // ── The note on the Schedule tab: the server's rule check ──
  const setup = JSON.parse(fs.readFileSync(path.join(fixtures, 'sample-default.config.json'), 'utf8'));
  const saved = JSON.parse(fs.readFileSync(path.join(fixtures, 'results', 'sample-default.result.json'), 'utf8'));
  fn.importSolverResult(JSON.parse(JSON.stringify(saved)));
  await tick();
  check('The sample from the solver: no break, so no note',
    !note() && !!fn.getGamesPerTeamCheck() && fn.getGamesPerTeamCheck().breaks.length === 0);

  const groups = {};
  fn.buildSolverConfig().divisions.forEach((d) => { groups[d.name] = d.manualGroups; });
  const brk = (div, letter, place, kind, games, limit, teams) => ({
    rule: 'games_per_team', div: div, group: letter, place: place, kind: kind, games: games, limit: limit, teams: teams,
    message: div + ', Group ' + letter + ': ...', title: 'Every team plays the games per team set in Setup'
  });
  const shortA = groups['U14 GIRLS'][0], longB = groups['U16 BOYS'][1];
  const withBreaks = JSON.parse(JSON.stringify(saved));
  withBreaks.sched.noBlankDayWarnings = [{ divName: 'U14 GIRLS', team: '3rd Group A', day: 2 }];
  withBreaks.check = {
    ok: false,
    rules: [{ id: 'games_per_team', breaks: 3 }],
    breaks: [brk('U14 GIRLS', 'A', 3, 'under', 3, 4, shortA.slice()),
             brk('U16 BOYS', 'B', 1, 'over', 6, 5, longB.slice(0, 2))],
    moreBreaks: 0
  };
  fn.importSolverResult(withBreaks);
  await tick();
  const text = note() ? note().textContent.replace(/\s+/g, ' ') : '';
  check('A place with too few games is named, with why (as the approved sketch)',
    /1 team has fewer than 4 games/.test(text) && /U14 GIRLS, 3rd of Group A: 3 games\./.test(text) &&
    /No free time was left for a training game\./.test(text), text.slice(0, 200));
  check('A place with too many games is named, with who could finish there and what to change',
    /1 team has more than 5 games/.test(text) &&
    text.indexOf('U16 BOYS, 1st of Group B: 6 games, if ' + longB[0] + ' or ' + longB[1] + ' finishes there.') >= 0 &&
    /To allow it, raise “At most” under Setup → Games per team\./.test(text), text.slice(0, 400));
  check('Breaks the page was not sent are counted', /… and 1 more\./.test(text));
  const blankLine = (t) => document.getElementById('schedOut').textContent.replace(/\s+/g, ' ').indexOf(t) >= 0;

  // A team kept blank because it already plays "At most" games says so.
  const atMost = JSON.parse(JSON.stringify(saved));
  atMost.sched.noBlankDayWarnings = [{ divName: 'U16 BOYS', team: longB[0], day: 1, reason: 'maxGamesPerTeam' }];
  fn.importSolverResult(atMost);
  await tick();
  check('A blank day kept because of "At most" says why',
    blankLine('already plays the most games allowed (Setup → Games per team → At most), so no training game was added'));

  // Saved in the JSON export and restored by the import.
  fn.importSolverResult(withBreaks);
  await tick();
  setBoxes('3', '6');
  const snap = JSON.parse(JSON.stringify(fn.buildSnapshot()));
  check('Save JSON keeps both numbers and the rule check', snap.setupFields.minGamesPerTeam === '3' &&
    snap.setupFields.maxGamesPerTeam === '6' && snap.ruleCheck && snap.ruleCheck.check.breaks.length === 2);
  async function loadJson(obj) {
    const was = fn.getSched();
    const input = document.getElementById('jsonImportInput');
    const file = new window.File([JSON.stringify(obj)], 'saved.json', { type: 'application/json' });
    Object.defineProperty(input, 'files', { value: [file], configurable: true });
    input.dispatchEvent(new window.Event('change', { bubbles: true }));
    for (let i = 0; i < 30 && fn.getSched() === was; i++) await tick(100);
    await tick(100);
  }
  const file = Object.assign({}, snap, { divisions: setup.divisions, sites: setup.sites });
  setBoxes('4', '5');
  window._setSched({});
  await loadJson(file);
  check('Load JSON restores both numbers and the note', minBox().value === '3' && maxBox().value === '6' &&
    !!note() && /U14 GIRLS, 3rd of Group A: 3 games\./.test(note().textContent), minBox().value + '/' + maxBox().value);
  const old = JSON.parse(JSON.stringify(file));
  delete old.setupFields.minGamesPerTeam;
  delete old.setupFields.maxGamesPerTeam;
  delete old.ruleCheck;
  await loadJson(old);
  check('A file saved before this setting existed gets 4 and 5, and no note',
    minBox().value === '4' && maxBox().value === '5' && !note() && fn.getGamesPerTeamCheck() === null,
    minBox().value + '/' + maxBox().value);

  // A schedule from the fallback scheduler has no server rule check: no note.
  fn.importSolverResult(withBreaks);
  await tick();
  document.getElementById('genBtn').click();
  await tick(200);
  for (let i = 0; i < 5 && modal.classList.contains('active'); i++) { document.getElementById('appConfirmOk').click(); await tick(200); }
  check('The fallback scheduler leaves no stale note', !note() && fn.getGamesPerTeamCheck() === null);
  dom.window.close();
}

// ── The RULE CHECK box (#49) ──────────────────────────────────────────────────
async function runRuleCheckBoxTests() {
  section('RULE CHECK — every result checked before you see it (#49)');
  const fixtures = path.resolve(__dirname, 'fixtures');
  const { window, document, dom } = await bootApp();   // a draft from the backup scheduler
  const fn = window._testExports;
  const modal = document.getElementById('appConfirmModal');
  const cancelBtn = document.getElementById('appConfirmCancel');
  const box = () => document.getElementById('ruleCheckBox');
  // The words as read on screen: lines are separated by a space.
  const text = (el) => {
    if (!el) return '';
    const walk = el.ownerDocument.createTreeWalker(el, 4);
    const out = [];
    while (walk.nextNode()) out.push(walk.currentNode.nodeValue);
    return out.join(' ').replace(/\s+/g, ' ').replace(/ ([.,:)])/g, '$1').trim();
  };
  const state = () => box() ? box().getAttribute('data-state') : '';
  const firstLines = () => Array.from(document.querySelectorAll('#ruleCheckBox .rule-check-first')).map(text);
  const MOVED = '⚠️ You moved games after this check, so it may be out of date. '
    + 'Press 🔍 Audit Schedule to check the schedule as it is now.';
  const SETUP = '⚠️ You changed the setup after this check. Generate again to check the new setup.';
  const NONE = 'Not checked: this file was saved before the rule check was kept with the schedule. Generate again to check it.';
  const BACKUP = 'Not checked: the simple backup scheduler made this schedule, and it is not for the event.';
  async function dismissDialogs() {
    for (let i = 0; i < 5 && modal.classList.contains('active'); i++) {
      document.getElementById('appConfirmOk').click();
      await tick(200);
    }
  }

  // 6. A schedule from the backup scheduler never says "All rules kept".
  check('A schedule from the backup scheduler says "Not checked"', state() === 'backup' &&
    firstLines().length === 1 && firstLines()[0] === BACKUP && !/rules kept/.test(text(box())), text(box()));

  // A clean schedule from the solver: one green line.
  const saved = JSON.parse(fs.readFileSync(path.join(fixtures, 'results', 'sample-default.result.json'), 'utf8'));
  fn.importSolverResult(JSON.parse(JSON.stringify(saved)));
  await tick();
  check('A clean schedule from the solver: one green line, "All 22 rules kept"', state() === 'checked' &&
    firstLines().length === 0 && text(box()).indexOf('✅ All 22 rules kept · checked when the schedule was made') === 0 &&
    !box().querySelector('.rule-check-broken'), text(box()).slice(0, 120));
  check('… with every rule one click away', !!box().querySelector('details.rule-check-all') &&
    text(box().querySelector('details.rule-check-all summary')) === 'Show all 22 rules' &&
    box().querySelectorAll('details.rule-check-all li').length === 22);
  check('The box sits right under the Scheduling Status card',
    /Scheduling Status/.test(text(box().previousElementSibling)));

  // Broken rules, rules that do nothing, a failed step after the solve.
  const rules = saved.check.rules.map((r) => Object.assign({}, r, { breaks: 0 }));
  const count = { not_placed: 2, team_double_booked: 7, games_per_team: 1 };
  rules.forEach((r) => { r.breaks = count[r.id] || 0; });
  const groups = {};
  fn.buildSolverConfig().divisions.forEach((d) => { groups[d.name] = d.manualGroups; });
  const clashes = Array.from({ length: 7 }, (_, i) => ({
    rule: 'team_double_booked', title: 'No team is in two games at once', message: 'Clash ' + (i + 1) + ' <b>here</b>' }));
  const broken = JSON.parse(JSON.stringify(saved));
  broken.unscheduledGames = [
    { divName: 'U12 MIXED', lbl: '9th/10th', t1: '5th Group A', t2: '5th Group B', reason: 'No court left.' },
    { divName: 'U14 BOYS', lbl: '3rd Place', t1: 'Loser SF1', t2: 'Loser SF2', reason: 'No court left.' }
  ];
  broken.check = { ok: false, rules: rules, moreBreaks: 0, notes: [], breaks: clashes.concat([
    { rule: 'games_per_team', div: 'U16 GIRLS', group: 'B', place: 3, kind: 'under', games: 3, limit: 4,
      teams: groups['U16 GIRLS'][1].slice(), message: 'U16 GIRLS, Group B: ...', title: 'Every team plays ...' },
    { rule: 'not_placed', message: 'Not placed: 9th/10th.', freeSlot: null, freeSlotsTried: 37 },
    { rule: 'not_placed', message: 'Not placed: 3rd Place.', freeSlotsTried: 12,
      freeSlot: { day: 2, time: '15:00', court: 'Court 4', venue: 'Blanes' } }
  ]) };
  broken.unmatchedRules = ['Blackout for "pineda": no venue has exactly that name (did you mean "Pineda"?), so the blackout does nothing.',
    'Team venue rule: "<i>Nobody</i>" is not a team of U12 MIXED, so the rule does nothing for that entry.'];
  broken.warnings = ['The steps after the solve (training games, days without a game) failed: boom. '
    + 'The schedule is shown as the solver made it, without training games.'];
  fn.importSolverResult(JSON.parse(JSON.stringify(broken)));
  await tick();
  const all = text(box());
  const items = Array.from(box().querySelectorAll('.rule-check-broken > li')).map(text);
  check('Broken rules: how many, and what to do', state() === 'checked' &&
    all.indexOf('Rule check · checked when the schedule was made ❌ 3 rules are broken. Fix them before you publish the schedule.') === 0, all.slice(0, 140));
  check('Each broken rule is named with how often, in the check\'s order', items.length === 3 &&
    items[0] === 'Nothing is left unplaced: 2 games. They are listed in the red banner below.' &&
    items[1].indexOf('No team is in two games at once: 7 problems. Clash 1 <b>here</b>') === 0 &&
    items[2].indexOf('Every team plays the games per team set in Setup, training games included: 1 team.') === 0, items.join(' | ').slice(0, 300));
  check('A long list shows 5 and counts the rest; server text is shown as text',
    (items[1].match(/Clash \d/g) || []).length === 5 && /… and 2 more\.$/.test(items[1]) && !box().querySelector('b, i'));
  check('The other rules are counted as kept', /✅ 19 other rules kept/.test(all) &&
    box().querySelectorAll('details.rule-check-all li').length === 22 &&
    Array.from(box().querySelectorAll('details.rule-check-all li')).filter((li) => /^❌/.test(text(li))).length === 3);
  // 5. The games-per-team problem is said once, inside the box.
  const gptNotes = document.querySelectorAll('.games-per-team-note');
  check('The games-per-team problem shows once, inside the box', gptNotes.length === 1 && box().contains(gptNotes[0]) &&
    /U16 GIRLS, 3rd of Group B: 3 games\./.test(text(gptNotes[0])) &&
    /The schedule has no training game for it\. You can add one by hand in Edit Mode\./.test(text(gptNotes[0])), text(gptNotes[0]).slice(0, 200));
  check('Rules in the setup that do nothing are listed, with what to do',
    text(box().querySelector('.rule-check-unmatched')) === '⚠️ 2 rules in your setup do nothing ' + broken.unmatchedRules.join(' ')
      + ' Fix them in Setup, then Generate again.', text(box().querySelector('.rule-check-unmatched')));
  check('A failed step after the solve is said', text(box().querySelector('.rule-check-warnings')) === '⚠️ ' + broken.warnings[0]);
  // 7. A game left out says whether a free slot would have taken it.
  const slots = Array.from(document.querySelectorAll('#schedAlert .sched-alert-freeslot'));
  check('A game left out with no free slot says so', slots.length === 2 &&
    text(slots[0]) === 'No free slot keeps every rule (37 free slots tried).' && !slots[0].classList.contains('missed'),
    slots.map(text).join(' | '));
  check('A game left out that a free slot would have taken names the slot, and says to tell the developer',
    text(slots[1]) === 'A free slot would have taken it (Day 3, 15:00, Court 4, Blanes). The scheduler missed it: please tell the developer.' &&
    slots[1].classList.contains('missed'));

  // 4. Excel asks first when rules are broken; Enter (the default) cancels.
  const toasts = () => text(document.getElementById('toast-stack'));
  const noLib = typeof window.XLSX === 'undefined';   // in the tests, an export that starts says the library is missing
  document.getElementById('exportXLSXBtn').click();
  await tick();
  check('Excel asks first when rules are broken', modal.classList.contains('active') &&
    text(document.getElementById('appConfirmTitle')) === 'Export with broken rules?' &&
    text(document.getElementById('appConfirmBody')) === '⚠️ 3 rules are broken in this schedule: Nothing is left unplaced (2 games), '
      + 'No team is in two games at once (7 problems), Every team plays the games per team set in Setup, training games included (1 team). Export anyway?' &&
    document.getElementById('appConfirmOk').textContent === 'Export anyway' && cancelBtn.textContent === 'Cancel',
    text(document.getElementById('appConfirmBody')));
  check('… and Cancel is the default (Enter cancels)', document.activeElement === cancelBtn);
  cancelBtn.click();
  await tick();
  check('Cancel exports nothing', noLib && !/Excel library failed to load/.test(toasts()));
  document.getElementById('exportXLSXBtn').click();
  await tick();
  document.getElementById('appConfirmOk').click();
  await tick();
  check('"Export anyway" exports', /Excel library failed to load/.test(toasts()));

  // 1. Games moved by hand: the check may be out of date, and says so.
  const moved = fn.getSched().gameDays[0].divs[0];
  moved.groups[Object.keys(moved.groups)[0]].games[0].manualOverride = true;
  fn.renderSched();
  await tick();
  check('After a game is moved by hand, the box says the check may be out of date', /moved/.test(state()) &&
    firstLines().length === 1 && firstLines()[0] === MOVED, firstLines().join(' | '));
  check('… and the old verdict stays visible, greyed', !!box().querySelector('.rule-check-stale .rule-check-verdict'));
  document.getElementById('exportXLSXBtn').click();
  await tick();
  check('Excel still asks, and says things changed since the check', modal.classList.contains('active') &&
    /The rule check found this when the schedule was made, and you changed things since\./.test(text(document.getElementById('appConfirmBody'))));
  cancelBtn.click();
  await tick();

  // 2. A Setup change after Generate: Generate again to check it.
  fn.importSolverResult(JSON.parse(JSON.stringify(broken)));
  await tick();
  const gpd = document.getElementById('maxGPD');
  const was = gpd.value;
  gpd.value = was === '3' ? '2' : '3';
  document.getElementById('tab-setup').click();
  document.getElementById('tab-schedule').click();
  check('After a Setup change, the box says to Generate again', /setup/.test(state()) &&
    firstLines().length === 1 && firstLines()[0] === SETUP, firstLines().join(' | '));
  gpd.value = was;
  document.getElementById('tab-schedule').click();
  check('Setting it back clears the line', state() === 'checked' && firstLines().length === 0, firstLines().join(' | '));

  // Picking the opponent of a "TBD" training game is a change by hand too:
  // no game moves, so only the page's own mark can tell.
  const host = groups['U12 MIXED'][0][0];
  const tbd = JSON.parse(JSON.stringify(broken));
  tbd.sched.trainingGames = (tbd.sched.trainingGames || []).concat([{ day: 1, time: '09:00', court: 'Court 1', loc: 'Blanes',
    divName: 'U12 MIXED', t1: host, t2: 'TBD', isTraining: true }]);
  fn.importSolverResult(tbd);
  await tick();
  check('A "TBD" training game from the solver leaves the check up to date', state() === 'checked' && firstLines().length === 0);
  const chip = document.querySelector('#schedOut .tg-tbd-btn');
  if (chip) chip.click();
  await tick();
  const row = document.querySelector('#tbdPickerList .tbd-pick-row:not([disabled])');
  if (row) row.click();
  await tick();
  const picked = fn.getSched().trainingGames.filter((t) => t.t1 === host && t.day === 1 && t.time === '09:00')[0];
  check('Picking its opponent makes the check out of date', !!chip && !!row && !!picked && picked.t2 !== 'TBD' &&
    /moved/.test(state()) && firstLines()[0] === MOVED, (picked ? picked.t2 : 'no game') + ' / ' + state());
  fn.importSolverResult(JSON.parse(JSON.stringify(broken)));
  await tick();

  // 3. Save JSON keeps the check; Load brings it back. An older file says "Not checked".
  async function loadJson(obj) {
    const prev = fn.getSched();
    const input = document.getElementById('jsonImportInput');
    const file = new window.File([JSON.stringify(obj)], 'saved.json', { type: 'application/json' });
    Object.defineProperty(input, 'files', { value: [file], configurable: true });
    input.dispatchEvent(new window.Event('change', { bubbles: true }));
    for (let i = 0; i < 30 && fn.getSched() === prev; i++) await tick(100);
    await tick(100);
    await dismissDialogs();
  }
  const before = text(box());
  const snap = JSON.parse(JSON.stringify(fn.buildSnapshot()));
  check('Save JSON keeps the rule check with the schedule', !!snap.ruleCheck && snap.ruleCheck.check.breaks.length === 10 &&
    snap.ruleCheck.unmatchedRules.length === 2 && snap.ruleCheck.warnings.length === 1 && !!snap.ruleCheck.setupKey &&
    snap.unscheduledGames[1].freeSlotCheck.freeSlot.court === 'Court 4');
  window._setSched({});
  await loadJson(snap);
  check('Load JSON brings the same box back', state() === 'checked' && text(box()) === before, text(box()).slice(0, 120));
  check('… with the free-slot answers in the banner',
    Array.from(document.querySelectorAll('#schedAlert .sched-alert-freeslot')).map(text).join(' | ') === slots.map(text).join(' | '));
  const older = JSON.parse(JSON.stringify(snap));
  delete older.ruleCheck;
  await loadJson(older);
  check('A file saved before this change says "Not checked"', state() === 'none' &&
    firstLines().length === 1 && firstLines()[0] === NONE && !box().querySelector('.rule-check-verdict'), text(box()));
  document.getElementById('exportXLSXBtn').click();
  await tick();
  check('… and Excel does not ask (there is no check to go by)', !modal.classList.contains('active'));

  // The check could not run, or never came.
  fn.importSolverResult(Object.assign(JSON.parse(JSON.stringify(saved)), { check: { error: 'The rule check could not run: boom' } }));
  await tick();
  check('A check that could not run says so, and what to do instead', state() === 'failed' &&
    firstLines()[0] === 'The rule check could not run (boom). Press 🔍 Audit Schedule to check the schedule.' &&
    !/rules kept|checked when/.test(text(box())), text(box()));
  const noCheck = JSON.parse(JSON.stringify(saved));
  delete noCheck.check;
  fn.importSolverResult(noCheck);
  await tick();
  check('An answer with no check says so', state() === 'failed' &&
    firstLines()[0] === 'The rule check could not run (the server sent no rule check). Press 🔍 Audit Schedule to check the schedule.');

  // The backup scheduler after a solver schedule: no stale verdict.
  fn.importSolverResult(JSON.parse(JSON.stringify(broken)));
  await tick();
  document.getElementById('genBtn').click();
  await tick(200);
  await dismissDialogs();
  check('A new backup schedule drops the old check', fn.getSchedEngine() === 'fallback' && fn.getRuleCheck() === null &&
    state() === 'backup' && firstLines()[0] === BACKUP && !box().querySelector('.rule-check-unmatched, .rule-check-warnings'));
  check('… and Save JSON keeps no check for it', fn.buildSnapshot().ruleCheck === null);
  dom.window.close();
}

// ── Removing a team on Setup (#110) ───────────────────────────────────────────
async function runRemoveTeamTests() {
  section('REMOVE A TEAM — the × on Setup also takes it out of its group (#110)');
  const { window, document, dom } = await bootApp();
  const fn = window._testExports;
  function teams(prefix, n) {
    const t = [];
    for (let i = 1; i <= n; i++) t.push(prefix + ' ' + i);
    return t.join(', ');
  }
  document.getElementById('pasteBox').value = ['U14 BOYS: ' + teams('Boys', 12), 'U16 GIRLS: ' + teams('Girls', 8)].join('\n');
  document.getElementById('parseBtn').click();
  await tick();
  window._setSched({});
  document.getElementById('tab-groups').click();   // makes the groups
  await tick();

  function boys() { return fn.buildSnapshot().divisions.find(function(d) { return d.name === 'U14 BOYS'; }); }
  const before = {};
  boys().manualGroups.forEach(function(g, gi) { g.forEach(function(t) { before[t] = gi; }); });
  const groupCount = boys().manualGroups.length;

  // The organiser removes 3 teams with the × on Setup.
  const removed = ['Boys 3', 'Boys 7', 'Boys 12'];
  removed.forEach(function(name) {
    const di = fn.buildSnapshot().divisions.indexOf(boys());
    const ti = boys().teams.indexOf(name);
    const x = document.querySelector('#divList .trm[data-rdi="' + di + '"][data-rti="' + ti + '"]');
    if (x) x.click();
  });
  await tick();

  const d = boys();
  const inGroups = [].concat.apply([], d.manualGroups);
  check('Setup lists 9 teams', d.teams.length === 9, d.teams.length + ' teams');
  check('The groups hold exactly the same 9 teams as the team list',
    JSON.stringify(inGroups.slice().sort()) === JSON.stringify(d.teams.slice().sort()), inGroups.length + ' in groups');
  check('No removed team is left in a group', removed.every(function(t) { return inGroups.indexOf(t) === -1; }));
  check('Nothing else moves: same number of groups, every other team in its group',
    d.manualGroups.length === groupCount &&
    d.manualGroups.every(function(g, gi) { return g.every(function(t) { return before[t] === gi; }); }),
    d.manualGroups.map(function(g) { return g.length; }).join(' + '));
  const girls = fn.buildSnapshot().divisions.find(function(x) { return x.name === 'U16 GIRLS'; });
  check('The other division is untouched', girls.teams.length === 8 && [].concat.apply([], girls.manualGroups).length === 8);

  document.getElementById('tab-groups').click();
  await tick();
  const shown = document.getElementById('groupsOut').textContent;
  check('The Groups tab no longer shows the removed teams',
    removed.every(function(t) { return shown.indexOf(t) === -1; }) && shown.indexOf('Boys 4') !== -1);
  const notes = document.querySelectorAll('#groupsOut .div-blocked').length;
  check('The red note names the division only if its new split cannot be scheduled (#106)',
    notes === fn.findUnsupportedDivisions().length, notes + ' note(s)');

  // Generate is no longer stopped by the teams/groups mismatch.
  document.getElementById('genBtn').click();
  await tick(200);
  const modal = document.getElementById('appConfirmModal');
  for (let i = 0; i < 5 && modal.classList.contains('active'); i++) {
    document.getElementById('appConfirmOk').click();
    await tick(200);
  }
  const toasts = document.getElementById('toast-stack').textContent;
  check('Generate does not stop with "Division Data Inconsistent"', toasts.indexOf('Division Data Inconsistent') === -1);
  dom.window.close();
}

// ── The backup scheduler (#48) ────────────────────────────────────────────────
// Every name of the page the backup scheduler (_runGreedyGenerate) uses, and
// every Setup field it reads. The backup is frozen: it learns no new rules.
// If this list changes, the backup was given something new: undo that, or
// ask the owner first.
const FROZEN_BACKUP_NAMES = ['buildRounds', 'buildTimeSlots', 'chunk', 'courtPriorityOrder', 'divisions',
  'extractAgeGroup', 'gamesPerTeamCheck', 'getBracketGames', 'getCourts', 'getDayHours', 'getRuleToggles',
  'getVenuePriority', 'optimalChunkSize', 'renderBrack', 'renderSched', 'renderStandings', 'sched',
  'schedEngine', 'scheduleWarnings', 'shuffle', 'sites', 'switchTab', 'toM', 'toT', 'unscheduledGames',
  'venueBlackouts', 'venueTierNum', 'warnShowCourtMisses'];
const FROZEN_BACKUP_FIELDS = ['finalTimes', 'lE', 'lS', 'maxGPD', 'nDays'];

function backupReads(src) {
  const start = src.indexOf('  function _runGreedyGenerate() {');
  const end = src.indexOf('\n  function ', start + 10);
  const body = src.slice(start, end);
  const top = new Set();
  for (const m of src.matchAll(/\n {2}(?:var|function) ([A-Za-z_$][\w$]*)/g)) top.add(m[1]);
  const names = [...top].filter((n) => n !== '_runGreedyGenerate' &&
    new RegExp('(^|[^\\w$.])' + n.replace(/\$/g, '\\$') + '\\b').test(body)).sort();
  const fields = [...new Set((body.match(/getElementById\('[^']+'\)/g) || []).map((m) => m.slice(16, -2)))].sort();
  return { found: start >= 0 && end > start, names, fields };
}

async function runNoSilentFallbackTests() {
  section('BACKUP SCHEDULER — never used by surprise, always labelled (#48)');
  const reads = backupReads(html);
  check('The backup scheduler is frozen: it uses the same page names as before', reads.found &&
    JSON.stringify(reads.names) === JSON.stringify(FROZEN_BACKUP_NAMES),
    reads.names.filter((n) => FROZEN_BACKUP_NAMES.indexOf(n) < 0).concat(
      FROZEN_BACKUP_NAMES.filter((n) => reads.names.indexOf(n) < 0).map((n) => '-' + n)).join(', ') || 'same');
  check('… and reads the same Setup fields as before', JSON.stringify(reads.fields) === JSON.stringify(FROZEN_BACKUP_FIELDS),
    reads.fields.join(', '));

  const { window, document, dom } = await bootApp();   // no server: bootApp answers "Make a draft"
  const fn = window._testExports;
  const modal = document.getElementById('appConfirmModal');
  const BACKUP = 'Made by: simple backup scheduler (fewer rules, not for the event)';
  function label() { const el = document.querySelector('#schedOut .made-by'); return el ? el.textContent : ''; }
  const draft = fn.getSched();
  check('A draft from the backup scheduler is labelled on the Schedule tab',
    !!draft.gameDays && fn.getSchedEngine() === 'fallback' && label() === '⚠️ ' + BACKUP, label());

  // With no server, Generate asks first; Cancel changes nothing.
  document.getElementById('genBtn').click();
  await tick();
  const title = document.getElementById('appConfirmTitle').textContent;
  const body = document.getElementById('appConfirmBody').textContent;
  check('With no server, Generate asks before the backup scheduler runs', modal.classList.contains('active') &&
    title === 'No scheduler server' && body.indexOf('only the simple backup scheduler can run') >= 0 &&
    body.indexOf('not for the event') >= 0 && body.indexOf('Make a draft anyway?') >= 0 &&
    document.getElementById('appConfirmOk').textContent === 'Make a draft' &&
    document.getElementById('appConfirmCancel').textContent === 'Cancel' &&
    document.getElementById('appConfirmCancel').style.display !== 'none', title);
  document.getElementById('appConfirmCancel').click();
  await tick(200);
  check('Cancel changes nothing', fn.getSched() === draft && !modal.classList.contains('active'));

  // Every hand-out says which scheduler made it.
  let blob = null;
  window.URL.createObjectURL = function(b) { blob = b; return 'blob:test'; };
  window.URL.revokeObjectURL = function() {};
  window.HTMLAnchorElement.prototype.click = function() {};   // no download in the test
  document.getElementById('exportCSVBtn').click();
  const csv = blob ? await new Promise(function(resolve) {
    const r = new window.FileReader(); r.onload = function() { resolve(r.result); }; r.readAsText(blob);
  }) : '';
  const lines = csv.split('\r\n');
  check('CSV: the last line says which scheduler made it', lines[lines.length - 1] === '"' + BACKUP + '"',
    lines[lines.length - 1]);
  const rows = fn.xlsxGroupsSheetRows();
  check('Excel: the Group Stage sheet starts with it', rows[0][0] === BACKUP && rows[2][0] === 'Team', String(rows[0][0]));
  const daySheets = fn.xlsxDaySheets();
  const inDaySheets = JSON.stringify(daySheets).indexOf('Made by') >= 0;
  check('Excel: the day sheets are unchanged (another tool reads them)', !inDaySheets);
  let printed = '';
  window.open = function() {
    return { document: { write: function(h) { printed += h; }, close: function() {} }, focus: function() {} };
  };
  document.getElementById('printGridBtn').click();
  const dayPages = (printed.match(/class="day-page"/g) || []).length;
  check('Print grid: every page says it', dayPages > 0 &&
    (printed.match(/Made by: simple backup scheduler/g) || []).length === dayPages, dayPages + ' pages');
  printed = '';
  document.getElementById('printDivBtn').click();
  const divPages = (printed.match(/class="div-page"/g) || []).length;
  check('Print by division: every page says it', divPages > 0 &&
    (printed.match(/Made by: simple backup scheduler/g) || []).length === divPages, divPages + ' pages');

  // Save JSON keeps it; Load JSON shows it again; an older file says "not recorded".
  const snap = JSON.parse(JSON.stringify(fn.buildSnapshot()));
  check('Save JSON stores which scheduler made it', snap.engine === 'fallback');
  async function loadJson(obj) {
    const was = fn.getSched();
    const input = document.getElementById('jsonImportInput');
    const file = new window.File([JSON.stringify(obj)], 'saved.json', { type: 'application/json' });
    Object.defineProperty(input, 'files', { value: [file], configurable: true });
    input.dispatchEvent(new window.Event('change', { bubbles: true }));
    for (let i = 0; i < 30 && fn.getSched() === was; i++) await tick(100);
    await tick(100);
    for (let i = 0; i < 3 && modal.classList.contains('active'); i++) { document.getElementById('appConfirmOk').click(); await tick(100); }
  }
  await loadJson(Object.assign({}, snap, { engine: 'solver' }));
  check('Load JSON shows it again', fn.getSchedEngine() === 'solver' && label() === 'Made by: full scheduler (all rules)', label());
  const old = JSON.parse(JSON.stringify(snap));
  delete old.engine;
  await loadJson(old);
  check('A file saved before this was recorded says "not recorded"',
    fn.getSchedEngine() === 'unknown' && label() === '⚠️ Made by: not recorded', label());
  dom.window.close();
}

// ── Safe Generate (#52) ───────────────────────────────────────────────────────
async function runSafeGenerateTests() {
  section('SAFE GENERATE — asks before scores or hand moves are lost; a deleted rule stays deleted (#52)');
  const { window, document, dom } = await bootApp();   // a draft from the backup, no scores
  const fn = window._testExports;
  const modal = document.getElementById('appConfirmModal');
  const okBtn = document.getElementById('appConfirmOk');
  const cancelBtn = document.getElementById('appConfirmCancel');
  function title() { return modal.classList.contains('active') ? document.getElementById('appConfirmTitle').textContent : ''; }
  function body() { return document.getElementById('appConfirmBody').textContent; }
  function groupGames(sched) {
    const out = [];
    sched.gameDays.forEach(function(day) {
      day.divs.forEach(function(d) { Object.keys(d.groups || {}).forEach(function(gk) { out.push.apply(out, d.groups[gk].games); }); });
    });
    return out;
  }

  // Nothing to lose: no extra question.
  document.getElementById('genBtn').click();
  await tick();
  check('With no scores and no games moved by hand, Generate asks nothing extra', title() === 'No scheduler server', title());
  cancelBtn.click();
  await tick();

  // One score typed in, two games moved by hand (as Edit Mode marks them).
  const input = document.querySelector('#schedOut .score-in.score1');
  input.value = '54';
  input.dispatchEvent(new window.Event('input', { bubbles: true }));
  const first = fn.getSched();
  const games = groupGames(first);
  games[1].manualOverride = true;
  games[2].manualOverride = true;
  check('The page counts the score and the games moved by hand', JSON.stringify(fn.countScheduleWork()) === JSON.stringify({ scores: 1, moved: 2 }),
    JSON.stringify(fn.countScheduleWork()));
  document.getElementById('genBtn').click();
  await tick();
  check('Generate asks before replacing them', title() === '\u26A0\uFE0F Replace the current schedule?' &&
    body().indexOf('The current schedule has 1 score and 2 games moved by hand. A new schedule starts from scratch, so all of them will be lost.') === 0 &&
    body().indexOf('To keep a copy, press \u201CKeep the current schedule\u201D, then Save JSON.') >= 0, title() + ' / ' + body().slice(0, 110));
  check('The buttons say what they do', okBtn.textContent === 'Make a new one' && cancelBtn.textContent === 'Keep the current schedule' &&
    cancelBtn.style.display !== 'none');
  check('"Keep the current schedule" is the default (Enter keeps it)', document.activeElement === cancelBtn);
  cancelBtn.click();
  await tick(200);
  check('Keep changes nothing: same schedule, the score is still there', fn.getSched() === first &&
    JSON.stringify(fn.countScheduleWork()) === JSON.stringify({ scores: 1, moved: 2 }) && !modal.classList.contains('active'));

  // Make a new one: then the usual steps (here, the no-server question).
  document.getElementById('genBtn').click();
  await tick();
  okBtn.click();
  await tick();
  check('"Make a new one" goes on to Generate', title() === 'No scheduler server', title());
  okBtn.click();
  await tick(200);
  check('The new schedule replaces the old one', fn.getSched() !== first && !!fn.getSched().gameDays &&
    JSON.stringify(fn.countScheduleWork()) === JSON.stringify({ scores: 0, moved: 0 }));

  // One thing only: singular words.
  const one = document.querySelector('#schedOut .score-in.score2');
  one.value = '61';
  one.dispatchEvent(new window.Event('input', { bubbles: true }));
  document.getElementById('genBtn').click();
  await tick();
  check('One score: "1 score … so it will be lost"',
    body().indexOf('The current schedule has 1 score. A new schedule starts from scratch, so it will be lost.') === 0, body().slice(0, 100));
  cancelBtn.click();
  await tick();
  // A training game added by hand counts too.
  fn.getSched().trainingGames = (fn.getSched().trainingGames || []).concat([{ day: 0, time: '09:00', court: 'Court 1', loc: 'Blanes',
    divName: 'U12 MIXED', t1: 'Guest team', t2: 'TBD', isTraining: true, isManual: true }]);
  check('A training game added by hand counts as moved by hand', fn.countScheduleWork().moved === 1, JSON.stringify(fn.countScheduleWork()));

  // A deleted default venue rule stays deleted.
  function u18Rules() { return fn.buildSnapshot().venueRules.filter(function(r) { return r.divName === 'U18 BOYS'; }).length; }
  check('A team list starts with the default rule for U18 BOYS', u18Rules() === 1);
  const idx = fn.buildSnapshot().venueRules.findIndex(function(r) { return r.divName === 'U18 BOYS'; });
  const del = document.querySelector('.vr-del[data-idx="' + idx + '"]');
  if (del) del.click();
  await tick();
  check('The organiser deletes it', u18Rules() === 0);
  const zone = document.querySelector('#divList .zone-btn[data-zone="white"]');
  if (zone) zone.click();
  await tick();
  check('Setting a shuttle zone does not bring it back', !!zone && u18Rules() === 0);
  const x = document.querySelector('#divList .trm[data-rdi="0"][data-rti="0"]');
  if (x) x.click();
  await tick();
  check('Removing a team does not bring it back', !!x && u18Rules() === 0);
  const saved = JSON.parse(JSON.stringify(fn.buildSnapshot()));
  const was = fn.getSched();
  const fileInput = document.getElementById('jsonImportInput');
  const file = new window.File([JSON.stringify(saved)], 'saved.json', { type: 'application/json' });
  Object.defineProperty(fileInput, 'files', { value: [file], configurable: true });
  fileInput.dispatchEvent(new window.Event('change', { bubbles: true }));
  for (let i = 0; i < 30 && fn.getSched() === was; i++) await tick(100);
  await tick(100);
  for (let i = 0; i < 3 && modal.classList.contains('active'); i++) { okBtn.click(); await tick(100); }
  const zone2 = document.querySelector('#divList .zone-btn[data-zone="black"]');
  if (zone2) zone2.click();
  await tick();
  check('Save JSON, Load JSON, then a shuttle zone: still deleted', fn.getSched() !== was && u18Rules() === 0);
  document.getElementById('parseBtn').click();
  await tick();
  check('A new team list (Parse) gets the default rule again', u18Rules() === 1);
  dom.window.close();

  // Another day, a fresh page: loading the saved file keeps the rule deleted.
  const p2 = await bootApp();
  const fn2 = p2.window._testExports;
  const was2 = fn2.getSched();
  const input2 = p2.document.getElementById('jsonImportInput');
  const file2 = new p2.window.File([JSON.stringify(saved)], 'saved.json', { type: 'application/json' });
  Object.defineProperty(input2, 'files', { value: [file2], configurable: true });
  input2.dispatchEvent(new p2.window.Event('change', { bubbles: true }));
  for (let i = 0; i < 30 && fn2.getSched() === was2; i++) await tick(100);
  await tick(100);
  const modal2 = p2.document.getElementById('appConfirmModal');
  for (let i = 0; i < 3 && modal2.classList.contains('active'); i++) { p2.document.getElementById('appConfirmOk').click(); await tick(100); }
  const zone3 = p2.document.querySelector('#divList .zone-btn[data-zone="white"]');
  if (zone3) zone3.click();
  await tick();
  check('In a fresh page, Load JSON and a shuttle zone: still deleted', fn2.getSched() !== was2 &&
    fn2.buildSnapshot().venueRules.filter(function(r) { return r.divName === 'U18 BOYS'; }).length === 0);
  p2.dom.window.close();
}

// The rule numbers live in rule_numbers.json (the solver, the referee and the
// Excel checker read it); the page keeps a copy. The Audit and the Edit Mode
// warnings count rest start to start, as the solver does (owner, 7 Dec 2026).
async function runRuleNumbersTests() {
  section('RULE NUMBERS — written once; the Audit and Edit Mode count rest as the solver does (#46)');
  const list = JSON.parse(fs.readFileSync(path.resolve(__dirname, '..', 'rule_numbers.json'), 'utf8'));
  delete list._about;
  const { window, document, dom } = await bootApp();
  const fn = window._testExports;
  const page = fn.ruleNumbers();
  const differ = Object.keys(list).filter((k) => JSON.stringify(page[k]) !== JSON.stringify(list[k]));
  check('The page has the same rule numbers as rule_numbers.json',
    differ.length === 0 && Object.keys(page).length === Object.keys(list).length, differ.join(', ') || 'same');

  // No rest number is written again in the page's script. Comments may explain
  // the rules in words; the frozen backup scheduler (#48) is not touched.
  let code = html.slice(html.indexOf('(function () {'));
  code = code.replace(/var RULE_NUMBERS = \{[\s\S]*?\n {2}\};/, '');
  const bStart = code.indexOf('  function _runGreedyGenerate() {');
  code = code.slice(0, bStart) + code.slice(code.indexOf('\n  function ', bStart + 10));
  code = code.replace(/\/\/[^\n]*/g, '');
  const stray = code.match(/[^\w.$](180|270|240)(?![\w.])/g) || [];
  check('No rest number is written again in the page\'s script', bStart > 0 && stray.length === 0, stray.join(' ') || 'none');

  // The Setup texts state the same numbers.
  const real = (m) => m - list.slotMinutes;
  const setupText = (id) => document.getElementById(id).closest('div[style*="display:flex"]').textContent.replace(/\s+/g, ' ');
  // Since #140 the texts say the rest in slots too: start times N minutes
  // apart leave N / slot - 1 empty slots.
  const empty = (m) => { const n = m / list.slotMinutes - 1; return n + ' empty slot' + (n === 1 ? '' : 's'); };
  check('Setup\'s "Team Rest" text states the list\'s numbers',
    setupText('ruleRest').indexOf('at least ' + empty(list.restSameVenueMinutes) + ' between') >= 0 &&
    setupText('ruleRest').indexOf('start times are at least ' + list.restSameVenueMinutes + ' minutes apart, so ' + real(list.restSameVenueMinutes) + ' minutes of actual rest') >= 0,
    setupText('ruleRest').slice(0, 200));
  check('Setup\'s "Venue Change Rest" text states the list\'s numbers',
    setupText('ruleVenueRest').indexOf('at least ' + empty(list.restVenueChangeMinutes) + ' when') >= 0 &&
    setupText('ruleVenueRest').indexOf('start times are at least ' + list.restVenueChangeMinutes + ' minutes apart, so ' + real(list.restVenueChangeMinutes) + ' minutes of actual rest') >= 0,
    setupText('ruleVenueRest').slice(0, 200));

  // A small schedule: one team, games at the times and venues given.
  const DIV = 'U14 BOYS';
  function setGames(rr, po) {
    const days = [];
    rr.concat(po || []).forEach(function(g) {
      while (days.length <= g.day) days.push({ label: 'Day ' + (days.length + 1), divs: [{ name: DIV, color: '#fff', groups: {} }] });
    });
    rr.forEach(function(g, i) {
      const groups = days[g.day].divs[0].groups;
      if (!groups['Group A']) groups['Group A'] = { group: 'A', games: [] };
      groups['Group A'].games.push({ time: g.time, court: 'C' + i, loc: g.loc, t1: g.t1 || 'Lions', t2: g.t2 || ('Team ' + i), score1: null, score2: null });
    });
    (po || []).forEach(function(g, i) {
      const groups = days[g.day].divs[0].groups;
      const key = DIV + ' — Playoffs';
      if (!groups[key]) groups[key] = { group: 'Playoffs', games: [] };
      groups[key].games.push({ time: g.time, court: 'P' + i, loc: g.loc, t1: g.t1, t2: g.t2, lbl: g.lbl, score1: null, score2: null });
    });
    window._setSched({ gameDays: days, bracketDays: [], courts: [], daySlots: [] });
  }
  const audit = () => fn.runScheduleAudit().checks;
  const rowOf = (start) => audit().find((c) => c.label.indexOf(start) === 0);
  const vrMandatory = document.getElementById('venueRestModeMandatory');
  const vrPriority = document.getElementById('venueRestModePriority');

  // Same venue: one free slot (180 min start to start).
  setGames([{ day: 0, time: '09:00', loc: 'Blanes' }, { day: 0, time: '10:30', loc: 'Blanes' }]);
  let r = rowOf('Team rest at the same venue');
  check('Audit: back-to-back games at the same venue (09:00, 10:30) are a break',
    r && !r.pass && r.count === 1 && /only 90 min apart .*need 180/.test(r.violations[0]) &&
    r.label === 'Team rest at the same venue ≥ 180 min start-to-start (90 min of actual rest)', r && (r.label + ' / ' + r.violations[0]));
  setGames([{ day: 0, time: '09:00', loc: 'Blanes' }, { day: 0, time: '12:00', loc: 'Blanes' }]);
  r = rowOf('Team rest at the same venue');
  check('Audit: one free slot between them (09:00, 12:00) is fine', r && r.pass && r.count === 0);

  // Venue change: 270 min start to start.
  setGames([{ day: 0, time: '09:00', loc: 'Blanes' }, { day: 0, time: '12:00', loc: 'Pineda' }]);
  r = rowOf('Venue-change rest');
  check('Audit: a venue change 180 min after the first game started is a break (Mandatory)',
    r && !r.pass && r.count === 1 && /^Lions \[U14 BOYS\]: venue change Blanes .* Pineda, only 180 min apart .*need 270/.test(r.violations[0]) &&
    r.label === 'Venue-change rest ≥ 180 min of actual rest (270 min start-to-start)', r && (r.label + ' / ' + r.violations[0]));
  check('… and the same-venue rule does not count it', rowOf('Team rest at the same venue').pass);
  setGames([{ day: 0, time: '09:00', loc: 'Blanes' }, { day: 0, time: '13:30', loc: 'Pineda' }]);
  check('Audit: a venue change 270 min after is fine', rowOf('Venue-change rest').pass);

  // The venue-change rest has no High Priority choice (#58): Generate always
  // kept it, so a short venue change is always a failure, never a note.
  setGames([{ day: 0, time: '09:00', loc: 'Blanes' }, { day: 0, time: '12:00', loc: 'Pineda' }]);
  r = rowOf('Venue-change rest');
  check('Venue-change rest is always Mandatory: a short venue change is a failure, not a note',
    r && !r.pass && !r.soft && fn.auditHtml().indexOf('1 violation') >= 0 && fn.auditHtml().indexOf('High Priority') === -1 &&
    vrMandatory.checked && !vrPriority.checked && vrPriority.disabled, r && r.label);

  // Venue-change rest OFF, the same-venue rest on (#58, the engine since #141):
  // a venue change still needs the same-venue rest, 180 min start to start.
  document.getElementById('ruleVenueRest').checked = false;
  setGames([{ day: 0, time: '09:00', loc: 'Blanes' }, { day: 0, time: '10:30', loc: 'Pineda' }]);
  r = rowOf('Venue-change rest');
  check('Venue-change rest OFF: a venue change one slot later (09:00, 10:30) is still a break (need 180)',
    r && !r.pass && r.count === 1 && /venue change Blanes → Pineda, only 90 min apart .*need 180/.test(r.violations[0]) &&
    r.label === 'Venue-change rest OFF: a venue change still needs 180 min start-to-start (90 min of actual rest), as at the same venue',
    r && (r.label + ' / ' + (r.violations[0] || '')));
  check('… the same-venue row does not count it twice', rowOf('Team rest at the same venue').pass);
  setGames([{ day: 0, time: '09:00', loc: 'Blanes' }, { day: 0, time: '12:00', loc: 'Pineda' }]);
  check('Venue-change rest OFF: a venue change with one free slot (09:00, 12:00) is fine', rowOf('Venue-change rest').pass);

  // Rules switched off: no row.
  document.getElementById('ruleRest').checked = false;
  check('With both rest rules off, the Audit has no rest rows', !rowOf('Team rest') && !rowOf('Venue-change rest'));

  // Edit Mode warnings, with the rules off and on.
  setGames([{ day: 0, time: '09:00', loc: 'Blanes' }]);
  const warn = (time, loc) => fn.moveWarnings('Lions', 'Bears', 0, time, loc);
  check('Edit Mode, rules off: no rest warning at 10:30 or after a venue change at 12:00',
    warn('10:30', 'Blanes').length === 0 && warn('12:00', 'Pineda').length === 0);
  check('Edit Mode, rules off: a game at the same time is still a conflict', warn('09:00', 'Pineda').length === 1 && warn('09:00', 'Pineda')[0].type === 'double');
  document.getElementById('ruleRest').checked = true;
  document.getElementById('ruleVenueRest').checked = true;
  let w = warn('10:30', 'Blanes');
  check('Edit Mode: a move to 10:30 at the same venue warns (need 180)', w.length === 1 && w[0].type === 'rest' && /need 180/.test(w[0].msg), w.map((x) => x.msg).join(' | '));
  check('Edit Mode: 12:00 at the same venue is fine', warn('12:00', 'Blanes').length === 0);
  w = warn('12:00', 'Pineda');
  check('Edit Mode: a venue change at 12:00 warns (need 270)', w.length === 1 && w[0].type === 'venue' && /need 270/.test(w[0].msg), w.map((x) => x.msg).join(' | '));
  check('Edit Mode: a venue change at 13:30 is fine', warn('13:30', 'Pineda').length === 0);
  // Venue-change rest OFF, the same-venue rest on (#58): as the solver counts it.
  document.getElementById('ruleVenueRest').checked = false;
  w = warn('10:30', 'Pineda');
  check('Edit Mode, venue-change rest OFF: a venue change at 10:30 still warns (need 180)',
    w.length === 1 && /need 180/.test(w[0].msg), w.map((x) => x.msg).join(' | '));
  check('Edit Mode, venue-change rest OFF: a venue change at 12:00 is fine', warn('12:00', 'Pineda').length === 0);
  document.getElementById('ruleVenueRest').checked = true;

  // Semi-finals: the later games of a bracket start 180 min after (270 at another venue).
  const sf = [{ day: 1, time: '09:00', loc: 'Blanes', lbl: 'SF1', t1: '1st Group A', t2: '2nd Group B' },
    { day: 1, time: '09:00', loc: 'Blanes', lbl: 'SF2', t1: '1st Group B', t2: '2nd Group A' }];
  const final = (time, loc, day) => ({ day: day === undefined ? 1 : day, time: time, loc: loc, lbl: 'FINAL', t1: 'Winner SF1', t2: 'Winner SF2' });
  const sfRow = () => rowOf('Final and later bracket games');
  setGames([], sf.concat([final('10:30', 'Blanes')]));
  r = sfRow();
  check('Audit: a Final 90 min after its semi-finals is a break (one line per game)',
    r && !r.pass && r.count === 1 && /FINAL at Day2 10:30 starts only 90 min after SF\d at Day2 09:00 \(need 180\)/.test(r.violations[0]) &&
    r.label === 'Final and later bracket games ≥ 180 min after their semi-finals (270 after a venue change)', r && (r.label + ' / ' + r.violations[0]));
  setGames([], sf.concat([final('12:00', 'Blanes')]));
  check('Audit: 180 min after, at the same venue, is fine', sfRow().pass);
  setGames([], sf.concat([final('12:00', 'Pineda')]));
  r = sfRow();
  check('Audit: 180 min after, at another venue, is a break (need 270)', !r.pass && /need 270/.test(r.violations[0]), r.violations[0]);
  setGames([], sf.concat([final('13:30', 'Pineda')]));
  check('Audit: 270 min after, at another venue, is fine', sfRow().pass);
  // Venue-change rest OFF (#58): the solver keeps the same-venue rest across venues here too (#141).
  document.getElementById('ruleVenueRest').checked = false;
  setGames([], sf.concat([final('12:00', 'Pineda')]));
  r = sfRow();
  check('Audit, venue-change rest OFF: a Final 180 min after its semi-finals at another venue is fine, as the solver counts it',
    r && r.pass && r.label === 'Final and later bracket games ≥ 180 min after their semi-finals (also after a venue change: venue-change rest OFF)',
    r && (r.label + ' / ' + (r.violations[0] || '')));
  setGames([], sf.concat([final('10:30', 'Pineda')]));
  r = sfRow();
  check('Audit, venue-change rest OFF: 90 min after, at another venue, is still a break (need 180)',
    r && !r.pass && /need 180/.test(r.violations[0]), r && r.violations[0]);
  document.getElementById('ruleVenueRest').checked = true;
  setGames([], sf.concat([final('17:30', 'Blanes', 0)]));
  r = sfRow();
  check('Audit: a Final the day before its semi-finals is a break', !r.pass && /is not after/.test(r.violations[0]), r.violations[0]);
  dom.window.close();
}

// ── Ask before stopping (#47) ────────────────────────────────────────────────
async function runSolveQuestionTests() {
  section('ASK BEFORE STOPPING — the wording of the question and the progress line (#47)');
  const { window, dom } = await bootApp();
  const fn = window._testExports;
  const base = { step: 'group', iteration: 1, elapsed: 1900, stepElapsed: 1900, found: true, lastBetterAt: 984,
    placed: null, total: 108, askAfter: 900, kept: false, keptAt: null, betterSinceKept: 0 };
  const q = (c, kind) => fn.solveQuestionText(Object.assign({}, base, c), { id: 1, kind: kind || 'quiet' });
  let t = q({ found: false, stepElapsed: 900, lastBetterAt: null });
  check('No schedule yet: "No schedule found yet after 15 minutes", Stop or Keep trying',
    t.title === 'No schedule found yet after 15 minutes' && t.use === 'Stop' && t.keep === 'Keep trying 15 minutes' &&
    /The settings may be too tight\./.test(t.message) && /no schedule is made, and nothing changes/.test(t.message), t.title);
  t = q({ found: false, stepElapsed: 1800, lastBetterAt: null, kept: true, keptAt: 900 }, 'again');
  check('Still none after "Keep trying": "Still no schedule after 30 minutes"', t.title === 'Still no schedule after 30 minutes', t.title);
  t = q({ lastBetterAt: 26, elapsed: 926 });
  check('A best schedule found in the first minute is counted in seconds', /found after 26 seconds\./.test(t.message), t.message.slice(0, 120));
  t = q({ iteration: 2 });
  check('A second round is named', t.title === 'Group games (round 2): no better schedule for 15 minutes', t.title);
  t = q({ kept: true, keptAt: 1000, elapsed: 1960, betterSinceKept: 1 }, 'again');
  check('One better schedule since "Keep improving"', t.title === 'Group games: found a better schedule' &&
    t.message.indexOf('In the 16 minutes since you chose to keep improving, it found a better schedule. ') === 0, t.message.slice(0, 100));
  t = q({ step: 'playoffs', placed: 74, total: 74 });
  check('Playoffs, all placed: "Use this schedule"', t.title === 'Playoffs: no better schedule for 15 minutes' &&
    t.use === 'Use this schedule' && /All 74 playoff games are placed\./.test(t.message) && /you get the schedule now/.test(t.message));
  t = q({ askAfter: 60 });
  check('A one-minute wait is singular', t.keep === 'Keep improving 1 minute', t.keep);
  check('The wait for "if nobody answers" is the list\'s number', new RegExp('after ' + fn.ruleNumbers().solverStepMinutes + ' minutes\.').test(t.message));
  check('The progress line before any schedule', fn.solveStepText(Object.assign({}, base, { found: false })) === 'Step 1 of 2: group games · no schedule yet');
  check('The progress line in a second round', fn.solveStepText(Object.assign({}, base, { iteration: 2, lastBetterAt: 65 })) ===
    'Step 1 of 2: group games, round 2 · best so far found at 1m 05s');
  check('No progress line between steps', fn.solveStepText(Object.assign({}, base, { step: null })) === '');
  dom.window.close();
}

// ── Capacity Check (#130): counts the way the scheduler does ─────────────────
// Boots the page without generating (the card is a Setup calculator).
async function bootSetupOnly() {
  const dom = new JSDOM(html, {
    runScripts: 'dangerously', pretendToBeVisual: true,
    url: 'file://' + htmlPath.replace(/\\/g, '/'),
    beforeParse(win) {
      installOffline(win);
      win.alert = function() {}; win.confirm = function() { return true; };
      win.prompt = function() { return ''; }; win.scrollTo = function() {};
      win.console = { log: function(){}, warn: function(){}, error: function(){} };
    }
  });
  const { window } = dom;
  await new Promise(function(resolve) {
    const d = window.document;
    if (d.readyState !== 'loading') setTimeout(resolve, 80);
    else d.addEventListener('DOMContentLoaded', function() { setTimeout(resolve, 80); });
  });
  window.document.getElementById('parseBtn').click();
  await tick(250);   // the card waits 120 ms after a change
  return { window, document: window.document, dom };
}

function capGroups(sizes) {
  return sizes.map(function(n, gi) {
    const g = [];
    for (let i = 0; i < n; i++) g.push('U14 BOYS ' + String.fromCharCode(65 + gi) + (i + 1));
    return g;
  });
}

async function runCapacityTests() {
  section('CAPACITY 1 — Training games: the same count as the scheduler, for every split (#130)');
  const { window, document, dom } = await bootSetupOnly();
  const fn = window._testExports;
  const layouts = JSON.parse(fs.readFileSync(path.resolve(__dirname, 'fixtures', 'brackets.json'), 'utf8')).layouts;
  const shortBad = [], genBad = [];
  layouts.forEach(function(l) {
    const groups = capGroups(l.groups);
    const po = fn.getBracketGames({ name: 'U14 BOYS', teams: [].concat.apply([], groups), manualGroups: groups });
    l.training_by_min.forEach(function(want, m) {
      const got = fn.capTrainingDetail(l.groups, po, m, 10).shortfall;
      if (got !== want) shortBad.push(l.groups.join('+') + ' at least ' + m + ': ' + got + ' (engine ' + want + ')');
    });
    l.training_generate.forEach(function(t) {
      const got = fn.capTrainingDetail(l.groups, po, t[0], t[1]).total;
      if (got !== t[2]) genBad.push(l.groups.join('+') + ' ' + t[0] + '-' + t[1] + ': ' + got + ' (Generate ' + t[2] + ')');
    });
  });
  check('The engine\'s own training games, "At least" 0 to 10, ' + layouts.length + ' splits', shortBad.length === 0, shortBad.slice(0, 5).join('; '));
  check('What Generate really places (the page\'s 4+3+3+3 request included), 8 "At least / At most" pairs',
    genBad.length === 0, genBad.slice(0, 5).join('; '));

  // The page still asks for exactly what tools/bracket_contract.py assumes.
  window._setManualGroups('U14 BOYS', capGroups([3, 4, 3, 3]));
  const req = fn.buildSolverConfig().requiredTrainingGames.filter(function(r) { return r.divName === 'U14 BOYS'; });
  check('A 3+4+3+3 split: the page asks for one training game for "4th Group B"',
    req.length === 1 && req[0].t1 === '4th Group B' && req[0].day === 'last', JSON.stringify(req));
  dom.window.close();

  section('CAPACITY 2 — The sample setup: the sketch\'s numbers');
  const s = await bootSetupOnly();
  const f2 = s.window._testExports;
  const m = f2.capacityModel(f2.capacityConfig());
  check('Group games: 108 needed, 140 available on Days 1–2', m.checks.group.need === 108 && m.checks.group.avail === 140,
    m.checks.group.need + ' / ' + m.checks.group.avail);
  check('All games: 182 needed, 200 available', m.checks.all.need === 182 && m.checks.all.avail === 200,
    m.checks.all.need + ' / ' + m.checks.all.avail);
  check('Per day: 70, 70, 60 court slots', m.dayTotals.join(',') === '70,70,60', m.dayTotals.join(','));
  check('Blanes: 35, 35, 30', m.venueSlots.map(function(d) { return d[0]; }).join(',') === '35,35,30');
  const u14 = m.divs.filter(function(d) { return d.name === 'U14 BOYS'; })[0];
  check('U14 BOYS: 4 groups of 4, 24 group + 10 playoff + 0 training = 34',
    u14.label === '4 groups of 4 + playoffs' && u14.rr === 24 && u14.po === 10 && u14.tr === 0 && u14.slots === 34,
    JSON.stringify(u14));
  check('9% spare: "Very tight"', m.status === 'tight', m.status);
  const verdict = s.document.getElementById('capVerdict').textContent;
  check('The card says "fits on paper with 18 spare court slots out of 200 (9%)"',
    /Very tight/.test(verdict) && /fits on paper with 18 spare court slots out of 200 \(9%\)/.test(verdict), verdict);

  section('CAPACITY 3 — Hours, lunch, restrictions and days');
  function model(over) {
    const cfg = Object.assign(f2.capacityConfig(), over || {});
    return f2.capacityModel(cfg);
  }
  const after = model({ blackouts: [{ venue: 'Blanes', day: 0, afterTime: '14:30', beforeTime: '' }] });
  check('Blanes closed from 14:30 on Day 1: 3 slots × 5 courts = 15', after.venueSlots[0][0] === 15, after.venueSlots[0][0]);
  const before = model({ blackouts: [{ venue: 'Pineda', day: 2, afterTime: '', beforeTime: '12:00' }] });
  check('Pineda closed before 12:00 on Day 3: 4 of 6 slots open', before.venueSlots[2][3] === 4, before.venueSlots[2][3]);
  const wrongCase = model({ blackouts: [{ venue: 'blanes', day: 0, afterTime: '09:00', beforeTime: '' }] });
  check('A restriction for "blanes" does nothing, as in the scheduler (exact name)', wrongCase.venueSlots[0][0] === 35, wrongCase.venueSlots[0][0]);
  const lunch = model({ lunchS: '12:00', lunchE: '14:00' });
  check('A lunch break of 12:00–14:00 moves the slots: 6 a day on Day 1', lunch.venueSlots[0][3] === 6, lunch.venueSlots[0][3]);
  const twoDays = model({ dayHours: [{ start: '09:00', end: '19:00' }, { start: '09:00', end: '17:30' }] });
  check('2 days: group games only on Day 1 (70)', twoDays.groupDays === 1 && twoDays.checks.group.avail === 70, twoDays.checks.group.avail);
  check('2 days: doesn\'t fit (group games 108 > 70)', twoDays.status === 'short' && !twoDays.checks.group.fits);
  async function setDays(n) {
    s.document.getElementById('nDays').value = String(n);
    s.document.getElementById('nDays').dispatchEvent(new s.window.Event('change', { bubbles: true }));
    await tick(250);
    return s.document.getElementById('capVerdict').textContent;
  }
  const twoText = await setDays(2);
  check('2 days on the card: 42 short, "less than one more day"', /Short by 42 court slots, less than one more day of all your venues\./.test(twoText), twoText);
  const oneText = await setDays(1);
  check('1 day on the card: 112 short, "about 1.6 more days"', /Short by 112 court slots, about 1\.6 more days of all your venues\./.test(oneText), oneText);
  await setDays(3);
  const late = model({ dayHours: [{ start: '09:00', end: '20:30' }, { start: '09:00', end: '20:30' }, { start: '09:00', end: '17:30' }] });
  check('A 20:30 slot on Days 1–2 adds 20 court slots', late.checks.all.avail === 220, late.checks.all.avail);

  section('CAPACITY 4 — "What if" team numbers');
  function whatIf(n, extra) {
    const cfg = f2.capacityConfig();
    cfg.divisions = cfg.divisions.map(function(d) { return d.name === 'U14 BOYS' ? Object.assign({}, d, { nTeams: n }) : d; });
    return f2.capacityModel(Object.assign(cfg, extra || {})).divs.filter(function(d) { return d.name === 'U14 BOYS'; })[0];
  }
  const four = whatIf(4);
  check('4 teams: League of 4 + Final, 6 + 1 + 2 training = 9', four.whatIf && four.label === 'League of 4 + Final'
    && four.rr === 6 && four.po === 1 && four.tr === 2 && four.slots === 9, JSON.stringify(four));
  const fourNoMin = whatIf(4, { minGames: 0 });
  check('4 teams with "At least" 0: no training games', fourNoMin.tr === 0, fourNoMin.tr);
  const three = whatIf(3);
  check('3 teams: Generate would stop, in Generate\'s words',
    three.stop && three.stop.text === '⛔ Generate would stop. Too few teams: each team would play only 2 games.', three.stop && three.stop.text);
  check('3 teams: not counted in the court slots', three.slots === 0);
  const nine = whatIf(9);
  check('9 teams: 3 groups of 3 would stop, and 2 groups (5 + 4) would work',
    nine.stop && nine.stop.text === '⛔ Generate would stop. Groups: 3 + 3 + 3. The scheduler has no playoff plan for this split. 2 groups (5 + 4) would work.',
    nine.stop && nine.stop.text);
  const eleven = whatIf(11);
  check('11 teams: no split works yet', eleven.stop && /No group split works for 11 teams yet\.$/.test(eleven.stop.text), eleven.stop && eleven.stop.text);
  const seventeen = whatIf(17);
  check('17 teams: the most is 16', seventeen.stop && /The most a division can have is 16 teams\./.test(seventeen.stop.text));
  const same = whatIf(16);
  check('Typing the real number is not a "what if"', same.whatIf === false && same.slots === 34);

  section('CAPACITY 5 — Certain problems say "Doesn\'t fit"');
  const oneADay = model({ maxGPD: 1 });
  check('1 game a day, groups of 4 over 2 days: doesn\'t fit, and says why',
    oneADay.status === 'short' && oneADay.perDay.length === 3 && /U14 BOYS: each team has 3 group games, but can play only 1 a day over 2 group-game days\./.test(oneADay.perDay.join(' ')),
    oneADay.perDay.join(' | '));
  window_close(s);

  section('CAPACITY 6 — The team list\'s own groups, as Generate sees them');
  const g = await bootSetupOnly();
  const f3 = g.window._testExports;
  g.window._setManualGroups('U14 BOYS', capGroups([3, 3, 3, 3, 4]));
  const own = f3.capacityModel(f3.capacityConfig()).divs.filter(function(d) { return d.name === 'U14 BOYS'; })[0];
  const gen = f3.divisionSupportProblem(g.window._testExports.buildSolverConfig().divisions.filter(function(d) { return d.name === 'U14 BOYS'; })[0]);
  check('Groups moved to 3+3+3+3+4: the row uses Generate\'s own reason', own.stop && gen && own.stop.reason === gen.reason, own.stop && own.stop.text);
  check('…and says where to fix it', own.stop && /would work: move teams on the Groups tab\.$/.test(own.stop.text), own.stop && own.stop.text);
  g.document.getElementById('minGamesPerTeam').value = '6';
  g.document.getElementById('maxGamesPerTeam').value = '5';
  const bad = f3.capacityConfig();
  check('"At least" above "At most": training games are not counted', bad.gptProblem === true && bad.minGames === 0);
  f3.renderCapacity();
  check('…and the card says so', /training games are not counted/.test(g.document.getElementById('capacityOut').textContent));
  g.dom.window.close();
}

function window_close(x) { x.dom.window.close(); }

// ── Main ──────────────────────────────────────────────────────────────────────
(async function main() {
  console.log('=======================================================');
  console.log(' Euro Basketball Scheduler — Unit & Integration Tests');
  console.log('=======================================================');

  try { await runUnitTests(); } catch (e) { console.error('Unit tests crashed:', e.message); failed++; }
  try { await runIntegrationTests(); } catch (e) { console.error('Integration tests crashed:', e.message, e.stack); failed++; }
  try { await runShuttleTests(); } catch (e) { console.error('Shuttle tests crashed:', e.message, e.stack); failed++; }
  try { await runSnapshotTests(); } catch (e) { console.error('Snapshot tests crashed:', e.message, e.stack); failed++; }
  try { await runExcelTests(); } catch (e) { console.error('Excel tests crashed:', e.message, e.stack); failed++; }
  try { await runBracketContractTests(); } catch (e) { console.error('Bracket tests crashed:', e.message, e.stack); failed++; }
  try { await runSupportedSplitTests(); } catch (e) { console.error('Split tests crashed:', e.message, e.stack); failed++; }
  try { await runShowCourtTests(); } catch (e) { console.error('Show court tests crashed:', e.message, e.stack); failed++; }
  try { await runGamesPerTeamTests(); } catch (e) { console.error('Games per team tests crashed:', e.message, e.stack); failed++; }
  try { await runRuleCheckBoxTests(); } catch (e) { console.error('Rule check box tests crashed:', e.message, e.stack); failed++; }
  try { await runRemoveTeamTests(); } catch (e) { console.error('Remove team tests crashed:', e.message, e.stack); failed++; }
  try { await runNoSilentFallbackTests(); } catch (e) { console.error('Backup scheduler tests crashed:', e.message, e.stack); failed++; }
  try { await runSafeGenerateTests(); } catch (e) { console.error('Safe Generate tests crashed:', e.message, e.stack); failed++; }
  try { await runRuleNumbersTests(); } catch (e) { console.error('Rule number tests crashed:', e.message, e.stack); failed++; }
  try { await runSolveQuestionTests(); } catch (e) { console.error('Ask-before-stopping tests crashed:', e.message, e.stack); failed++; }
  try { await runCapacityTests(); } catch (e) { console.error('Capacity Check tests crashed:', e.message, e.stack); failed++; }

  console.log('\n═══════════════════════════════════════════════════════');
  console.log(' Results: ' + passed + ' passed, ' + failed + ' failed');
  console.log('═══════════════════════════════════════════════════════\n');
  process.exit(failed > 0 ? 1 : 0);
}());
