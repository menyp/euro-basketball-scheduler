'use strict';

/**
 * setup-layout-tests.js — the Setup tab in six areas (story V2.1, #140).
 *
 * Run: node setup-layout-tests.js   (from tests/, after npm ci)
 *
 * The new layout only moves and relabels Setup's inputs. These checks prove:
 *   1. Generate sends exactly what it sent before the change (the request
 *      and the setup fingerprint), for the built-in sample and every test
 *      setup, with the areas closed, open, and opened then closed again.
 *      "Before" is tests/fixtures/setup-layout-before.json, read from the page
 *      on main before the layout changed (tests/tools/setup-cases.js).
 *   2. Every value Generate sends shows in some area's closed line: each is
 *      changed in turn, and the line of its area must change with it.
 *   3. "What could the user get wrong here?": one check per answer.
 *   4. A Generate kept for a reload (#151) brings back the setup it was
 *      started with: for every setup, the kept copy restored in a fresh page
 *      sends the same request and has the same fingerprint.
 * The frozen backup scheduler's own test (unit-tests.js, FROZEN_BACKUP_NAMES)
 * is not touched by this story.
 *
 * The event settings (#58) added four values Generate sends (busSeats,
 * noMainVenue, mainVenueGroupGame, lunchBreak; at their defaults they are the
 * rules as they were), so the "before" file was updated for them on purpose,
 * in a commit of its own. Their own checks are in event-settings-tests.js.
 */

const path = require('path');
const fs = require('fs');
const sc = require('./tools/setup-cases');

const ROOT = path.resolve(__dirname, '..');
const html = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
const BEFORE = JSON.parse(fs.readFileSync(sc.BEFORE_FILE, 'utf8'));
const tick = sc.tick;
const plain = (v) => JSON.parse(JSON.stringify(v));

// ── Reporting ────────────────────────────────────────────────────────────────
let passed = 0, failed = 0;
function check(label, cond, detail) {
  if (cond) { passed++; console.log('  PASS  ' + label + (detail ? '  ->  ' + detail : '')); }
  else { failed++; console.log('  FAIL  ' + label + (detail ? '  ->  ' + detail : '')); }
}
function section(title) { console.log('\n─── ' + title + ' ' + '─'.repeat(Math.max(3, 60 - title.length))); }
function firstDiff(a, b, at) {
  at = at || '';
  if (sc.canon(a) === sc.canon(b)) return null;
  if (a && b && typeof a === 'object' && typeof b === 'object') {
    for (const k of Array.from(new Set(Object.keys(a).concat(Object.keys(b)))).sort()) {
      const d = firstDiff(a[k], b[k], at + '.' + k);
      if (d) return d;
    }
  }
  return (at || '(top)') + ': ' + JSON.stringify(a) + ' -> ' + JSON.stringify(b);
}

// Every id the Setup tab had before #140: each must still be on the Setup tab.
const OLD_SETUP_IDS = ['page-setup', 'tName', 'sDate', 'lS', 'lE', 'pasteBox', 'parseBtn', 'divSummary', 'divList',
  'paxPasteBox', 'paxApplyBtn', 'siteList', 'addSiteBtn', 'totalBadge', 'nDays', 'dayHoursContainer', 'maxGPD',
  'gamesPerTeamRow', 'minGamesPerTeam', 'maxGamesPerTeam', 'finalTimes', 'capacityCard', 'capacityOut', 'ruleBlanes',
  'ruleClub', 'ruleRest', 'ruleVenueRest', 'venueRestModeWrap', 'venueRestModePriority', 'venueRestModeMandatory',
  'venueRestModeDesc', 'ruleNoBlankDay', 'mainVenue', 'secondaryVenue', 'venueExclRows', 'mainVenueFinal',
  'mainVenue3rd', 'mainVenueSF', 'showCourtsRow', 'showCourtsOn', 'showCourtsBody', 'venueRulesList',
  'addVenueRuleBtn', 'teamVenueRulesList', 'addTeamVenueRuleBtn', 'zoneVenueRulesList', 'addZoneVenueRuleBtn',
  'busCapacity', 'outLeadMin', 'retLastSlotExtendMin', 'shuttleFleetMatrix', 'shuttleCapacityMatrix',
  'teamAvailabilityList', 'addTeamAvailabilityBtn', 'venueBlackoutList', 'addBlackoutBtn'];
const AREAS = ['event', 'teams', 'venues', 'days', 'games', 'rules'];

async function freshPage() {
  const p = await sc.openPage(html);
  p.fn = p.win._testExports;
  p.lines = () => { p.fn.renderSetupAreas(); const l = p.fn.setupAreaLines(); const o = {}; AREAS.forEach((a) => { o[a] = l[a].text; }); return o; };
  p.lineEl = (a) => p.doc.getElementById('areaLine-' + a).textContent;
  p.set = async (el, value, type) => {
    el.value = value;
    el.dispatchEvent(new p.win.Event(type || 'change', { bubbles: true }));
    await tick(30);
  };
  p.click = async (el) => { el.click(); await tick(30); };
  return p;
}

// ── 1. Generate sends what it sent before ───────────────────────────────────
async function testGenerateUnchanged() {
  section('1. Generate sends exactly what it sent before the new layout');
  check('The "before" file was read from main before the layout changed',
    /^main [0-9a-f]{7}/.test(BEFORE.madeFrom || '') && Object.keys(BEFORE.cases).length === sc.cases().length, BEFORE.madeFrom);
  for (const c of sc.cases()) {
    const before = BEFORE.cases[c.name];
    for (const areas of ['closed', 'open', 'reopened']) {
      const r = await sc.capture(html, c, areas);
      const want = areas === 'open' ? 6 : 0;
      const same = before && r.setupKey === before.setupKey && r.configHash === before.configHash
        && sc.canon(r.config) === sc.canon(before.config);
      check(c.name + ', areas ' + areas + ': the same request and fingerprint (' + r.setupKey + ')',
        same && r.areaCount === 6 && r.openAreas === want && r.errors.length === 0,
        same ? (r.errors.join(' | ') || (r.areaCount + ' areas, ' + r.openAreas + ' open'))
          : (before ? firstDiff(before.config, r.config) || ('hash ' + before.configHash.slice(0, 10) + ' -> ' + r.configHash.slice(0, 10)) : 'no saved case'));
    }
  }
}

// ── 2. Every value Generate sends shows in a closed line ────────────────────
// Each mutation changes one sent value the way an organiser would (or as a
// loaded file does, for a choice the screen no longer offers) and names the
// area whose closed line must show it.
const MUTATIONS = [
  ['divisions', 'teams', async (p) => p.click(p.doc.querySelector('#divList .trm[data-rdi="0"][data-rti="0"]'))],
  ['sites', 'venues', async (p) => p.set(p.doc.querySelector('#siteList input.snum[data-si="3"]'), '2', 'input')],
  ['setupFields.nDays', 'event', async (p) => p.set(p.doc.getElementById('nDays'), '4')],
  ['setupFields.maxGPD', 'games', async (p) => p.set(p.doc.getElementById('maxGPD'), '3', 'input')],
  ['setupFields.minGamesPerTeam', 'games', async (p) => p.set(p.doc.getElementById('minGamesPerTeam'), '3', 'input')],
  ['setupFields.maxGamesPerTeam', 'games', async (p) => p.set(p.doc.getElementById('maxGamesPerTeam'), '6', 'input')],
  ['setupFields.lS', 'days', async (p) => p.set(p.doc.getElementById('lS'), '13:00')],
  ['setupFields.lE', 'days', async (p) => p.set(p.doc.getElementById('lE'), '14:00')],
  ['setupFields.dayHours', 'days', async (p) => p.set(p.doc.getElementById('dayEnd_0'), '18:00')],
  ['setupFields.finalTimes', 'games', async (p) => p.set(p.doc.getElementById('finalTimes'), '16:00')],
  ['setupFields.secondaryVenue', 'rules', async (p) => p.set(p.doc.getElementById('secondaryVenue'), 'Pineda')],
  ['setupFields.ruleRest', 'games', async (p) => p.click(p.doc.getElementById('ruleRest'))],
  ['setupFields.ruleVenueRest', 'games', async (p) => p.click(p.doc.getElementById('ruleVenueRest'))],
  ['setupFields.ruleNoBlankDay', 'games', async (p) => p.click(p.doc.getElementById('ruleNoBlankDay'))],
  ['setupFields.mainVenueFinalMode', 'rules', async (p) => p.click(p.doc.querySelector('input[name=mainVenueFinalMode][value="high-priority"]'))],
  ['setupFields.mainVenueFinal', 'rules', async (p) => p.click(p.doc.getElementById('mainVenueFinal'))],
  ['setupFields.mainVenue3rdMode', 'rules', async (p) => p.click(p.doc.querySelector('input[name=mainVenue3rdMode][value="high-priority"]'))],
  ['setupFields.mainVenue3rd', 'rules', async (p) => p.click(p.doc.getElementById('mainVenue3rd'))],
  ['setupFields.mainVenueSF', 'rules', async (p) => p.click(p.doc.getElementById('mainVenueSF'))],
  ['setupFields.mainVenueSFMode', 'rules', async (p) => p.click(p.doc.querySelector('input[name=mainVenueSFMode][value="high-priority"]'))],
  ['setupFields.showCourtDivs', 'rules', async (p) => p.click(p.doc.querySelector('#showCourtsBody input.sc-div[data-div="U16 BOYS"]'))],
  ['setupFields.showCourts', 'rules', async (p) => p.click(p.doc.getElementById('showCourtsOn'))],
  ['setupFields.mainVenue', 'venues', async (p) => p.click(p.doc.querySelector('#siteList input.smain[data-si="2"]'))],
  ['venueRules', 'rules', async (p) => p.click(p.doc.getElementById('addVenueRuleBtn'))],
  ['teamVenueRules', 'rules', async (p) => p.click(p.doc.getElementById('addTeamVenueRuleBtn'))],
  ['zoneVenueRules', 'rules', async (p) => p.click(p.doc.getElementById('addZoneVenueRuleBtn'))],
  ['venueBlackouts', 'days', async (p) => p.click(p.doc.getElementById('addBlackoutBtn'))],
  ['teamAvailability', 'rules', async (p) => p.click(p.doc.getElementById('addTeamAvailabilityBtn'))],
  ['teamZones', 'teams', async (p) => p.click(p.doc.querySelector('#divList .zone-btn[data-zone="white"]'))],
  ['teamPax', 'teams', async (p) => p.set(p.doc.querySelector('#divList .pax-in'), '31', 'input')],
  // The page asks for a training game for the 4th team of a 4+3+3+3 split.
  ['requiredTrainingGames', 'games', async (p) => {
    const d = p.fn.buildSolverConfig().divisions.find((x) => x.name === 'U14 BOYS');
    p.win._setManualGroups('U14 BOYS', [d.teams.slice(0, 4), d.teams.slice(4, 7), d.teams.slice(7, 10), d.teams.slice(10, 13)]);
    p.doc.getElementById('tab-setup').click();
    await tick(30);
  }],
  // The event settings (#58). Last, as an organiser would switch them: with
  // lunch off the lunch times are not used, and with no main venue none of
  // the main-venue settings above is.
  ['setupFields.busSeats', 'event', async (p) => p.set(p.doc.getElementById('busCapacity'), '40', 'input')],
  ['setupFields.mainVenueGroupGame', 'rules', async (p) => p.click(p.doc.getElementById('mainVenueGroupGamePriority'))],
  ['setupFields.lunchBreak', 'days', async (p) => p.click(p.doc.getElementById('lunchBreak'))],
  ['setupFields.noMainVenue', 'venues', async (p) => p.click(p.doc.getElementById('noMainVenue'))]
];
// Values Generate sends that the organiser can't change, and why.
const CONSTANT_KEYS = {
  'setupFields.venueRestMandatory': 'always true since #58: the venue-change rest has no High Priority choice, as Generate always kept it (checked in k)'
};
// Parts of a sent value no closed line spells out, and why.
const NOT_IN_A_LINE = {
  'divisions[].color': 'the division\'s colour on screen, not a setting (it follows the order of the team list)',
  'divisions[].teams (names)': 'every team name shows when 2 Teams is opened; the line gives the counts',
  'divisions[].manualGroups (who is in which group)': 'shown on the Groups tab; the line gives the group sizes'
};

function valueAt(cfg, key) { return key.split('.').reduce((o, k) => (o == null ? o : o[k]), cfg); }

async function testEveryKeyInALine() {
  section('2. Every value Generate sends shows in a closed line');
  const p = await freshPage();
  p.doc.getElementById('tab-groups').click();
  await tick(60);
  p.doc.getElementById('tab-setup').click();
  await tick(60);
  const cfg0 = plain(p.fn.buildSolverConfig());
  const sent = Object.keys(cfg0).filter((k) => k !== 'setupFields').concat(Object.keys(cfg0.setupFields).map((k) => 'setupFields.' + k));
  const covered = MUTATIONS.map((m) => m[0]);
  const missing = sent.filter((k) => covered.indexOf(k) < 0 && !CONSTANT_KEYS[k]);
  const extra = covered.filter((k) => sent.indexOf(k) < 0);
  check('Every key Generate sends has a closed-line check (' + sent.length + ' keys)', !missing.length && !extra.length,
    (missing.length ? 'no check for: ' + missing.join(', ') : '') + (extra.length ? ' not sent any more: ' + extra.join(', ') : '') || 'all covered');
  Object.keys(NOT_IN_A_LINE).forEach((k) => console.log('        (not in a line: ' + k + ': ' + NOT_IN_A_LINE[k] + ')'));
  Object.keys(CONSTANT_KEYS).forEach((k) => console.log('        (not changeable: ' + k + ': ' + CONSTANT_KEYS[k] + ')'));
  const constant = Object.keys(CONSTANT_KEYS).map((k) => [k, valueAt(cfg0, k)]);
  const areaOf = {};
  for (const [key, area, mutate] of MUTATIONS) {
    const beforeCfg = plain(p.fn.buildSolverConfig());
    const before = p.lines();
    await mutate(p);
    const afterCfg = plain(p.fn.buildSolverConfig());
    const after = p.lines();
    const valueChanged = sc.canon(valueAt(beforeCfg, key)) !== sc.canon(valueAt(afterCfg, key));
    const changedAreas = AREAS.filter((a) => before[a] !== after[a]);
    areaOf[key] = changedAreas;
    check(key + ': changing it changes the closed line of ' + area, valueChanged && changedAreas.indexOf(area) >= 0,
      !valueChanged ? 'the test did not change it: ' + JSON.stringify(valueAt(afterCfg, key))
        : 'lines changed: ' + (changedAreas.join(', ') || 'none') + ' | ' + area + ': ' + after[area].slice(0, 160));
  }
  check('…and the values no one can change did not change on the way', constant.every(([k, v]) => sc.canon(valueAt(plain(p.fn.buildSolverConfig()), k)) === sc.canon(v)),
    constant.map(([k]) => k + ' = ' + JSON.stringify(valueAt(plain(p.fn.buildSolverConfig()), k))).join(', '));
  // The line on screen is the same text.
  p.fn.renderSetupAreas();
  const l = p.fn.setupAreaLines();
  check('The lines on screen are the lines checked', AREAS.every((a) => p.lineEl(a).replace(/⚠ /g, '') === l[a].text),
    AREAS.filter((a) => p.lineEl(a).replace(/⚠ /g, '') !== l[a].text).join(', ') || 'all six');
  p.win.close();
}

// ── 3. What could the user get wrong here? ──────────────────────────────────
async function testWhatCouldGoWrong() {
  section('3. What could the user get wrong here?');

  // a) "Which of my old settings went where?" Every old input is still on Setup.
  let p = await freshPage();
  const setup = p.doc.getElementById('page-setup');
  const gone = OLD_SETUP_IDS.filter((id) => { const el = p.doc.getElementById(id); return !el || !(id === 'page-setup' || setup.contains(el)); });
  check('Every input the Setup tab had is still on it, with its id (' + OLD_SETUP_IDS.length + ')', !gone.length, gone.join(', ') || 'all there');
  const areas = Array.from(setup.querySelectorAll(':scope > .setup-area')).map((a) => a.id);
  check('Six areas in the order an event is prepared, then the Capacity Check',
    areas.join(',') === AREAS.map((a) => 'area-' + a).join(',') && setup.lastElementChild.id === 'capacityCard', areas.join(', '));
  const where = { tName: 'event', sDate: 'event', nDays: 'event', busCapacity: 'event', pasteBox: 'teams', divList: 'teams',
    shuttlesOn: 'event', zonesOn: 'event', noMainVenue: 'venues', lunchBreak: 'days', mainVenueGroupGameMandatory: 'rules',
    siteList: 'venues', mainVenue: 'venues', dayHoursContainer: 'days', lS: 'days', lE: 'days', venueBlackoutList: 'days',
    minGamesPerTeam: 'games', maxGamesPerTeam: 'games', maxGPD: 'games', ruleRest: 'games', ruleVenueRest: 'games', ruleNoBlankDay: 'games',
    finalTimes: 'games', venueRulesList: 'rules', mainVenueFinal: 'rules', showCourtsOn: 'rules', secondaryVenue: 'rules',
    teamVenueRulesList: 'rules', zoneVenueRulesList: 'rules', teamAvailabilityList: 'rules', ruleBlanes: 'rules' };
  const wrong = Object.keys(where).filter((id) => !p.doc.getElementById('area-' + where[id]).contains(p.doc.getElementById(id)));
  check('Each input sits in its area (lunch in 4 Days, first day and days in 1 Event, …)', !wrong.length, wrong.join(', ') || 'all');

  // b) "I opened nothing, so are my settings used?" Closed areas start closed,
  //    hidden by style only; the lines are there from the start.
  const closedBodies = AREAS.filter((a) => p.win.getComputedStyle(p.doc.getElementById('areaBody-' + a)).display === 'none');
  check('The page starts with every area closed, each with its line', closedBodies.length === 6 &&
    AREAS.every((a) => p.lineEl(a).length > 20), closedBodies.length + ' closed');
  check('Event: name, dates with weekdays, days', /^Euro Youth Basketball Cup 2026 · Fri 19 – Sun 21 Jun 2026 \(3 days\)/.test(p.lineEl('event')), p.lineEl('event'));
  check('Games: 4–5 a team, 2 a day, rest in empty slots, Finals time',
    /4–5 games a team · at most 2 a day · rest: 1 empty slot at the same venue · 2 empty slots when changing venue · no blank days · Finals at 17:30/.test(p.lineEl('games')), p.lineEl('games'));
  check('Rules: U18 BOYS only at Blanes, the main-venue group game, Final and 3rd place, show courts, who goes first',
    /U18 BOYS only at Blanes \(Mandatory\) · every team plays a group game at Blanes \(Mandatory\) · Final at Blanes \(Mandatory\) · 3rd place at Blanes \(Mandatory\) · semi-finals anywhere · Finals on a show court: U18 BOYS, U18 GIRLS/.test(p.lineEl('rules'))
    && /older divisions go first · no team blocks · no zone blocks · no late arrivals/.test(p.lineEl('rules')), p.lineEl('rules'));

  // c) "Open all" opens every area, and closes them again.
  await p.click(p.doc.getElementById('setupOpenAll'));
  const openNow = AREAS.filter((a) => p.doc.getElementById('area-' + a).classList.contains('open')
    && p.doc.querySelector('#area-' + a + ' .area-head').getAttribute('aria-expanded') === 'true'
    && p.win.getComputedStyle(p.doc.getElementById('areaBody-' + a)).display !== 'none');
  const allText = p.doc.getElementById('setupOpenAll').textContent;
  await p.click(p.doc.getElementById('setupOpenAll'));
  check('"Open all" opens all six; it then says "Close all" and closes them',
    openNow.length === 6 && allText === 'Close all' && AREAS.every((a) => !p.doc.getElementById('area-' + a).classList.contains('open'))
    && p.doc.getElementById('setupOpenAll').textContent === 'Open all', openNow.length + ' opened, button "' + allText + '"');
  await p.click(p.doc.querySelector('#area-games .area-head'));
  check('Clicking a line opens just that area', p.doc.getElementById('area-games').classList.contains('open') &&
    AREAS.filter((a) => p.doc.getElementById('area-' + a).classList.contains('open')).length === 1);

  // d) "I changed it and closed the area: does the line still show the old value?"
  const gpd = p.doc.getElementById('maxGPD');
  gpd.value = '3';
  gpd.dispatchEvent(new p.win.Event('input', { bubbles: true }));
  await p.click(p.doc.querySelector('#area-games .area-head'));
  await tick(250);
  check('A change shows in the closed line by itself (no button to press)', /at most 3 a day/.test(p.lineEl('games')), p.lineEl('games'));
  await p.set(gpd, '2', 'input');

  // e) "A problem inside a closed area": it shows on the line, marked.
  await p.set(p.doc.getElementById('minGamesPerTeam'), '6', 'input');
  await tick(250);
  check('"At least" above "At most": the closed 5 Games line says Generate can\'t use it, in red',
    /⛔ Games per team can’t be used: “At least” \(6\) is bigger than “At most” \(5\)/.test(p.lineEl('games'))
    && p.doc.getElementById('area-games').classList.contains('has-stop') && !p.doc.getElementById('area-games').classList.contains('open'), p.lineEl('games'));
  await p.set(p.doc.getElementById('minGamesPerTeam'), '4', 'input');
  p.doc.getElementById('pasteBox').value = 'U12 MIXED: A1, A2, A3\nU14 BOYS: B1, B2, B3, B4, B5, B6, B7, B8';
  await p.click(p.doc.getElementById('parseBtn'));
  await tick(250);
  check('A division Generate would stop for: the closed 2 Teams line says so before Generate, in red',
    /⛔ Generate would stop: U12 MIXED: 3 teams\. Too few teams: each team would play only 2 games\./.test(p.lineEl('teams'))
    && p.doc.getElementById('area-teams').classList.contains('has-stop'), p.lineEl('teams'));
  check('…and before the Groups tab was opened, the line says the groups are not made yet',
    /U14 BOYS 8 \(groups not made yet: open the Groups tab\)/.test(p.lineEl('teams')), p.lineEl('teams'));
  p.win.close();

  // f) A file with rules for things the setup no longer has: the lines warn.
  p = await freshPage();
  const old = sc.readFixture('sample-default');
  old.venueRules.push({ divName: 'U20 BOYS', venues: ['Blanes'], mode: 'mandatory' });
  old.venueBlackouts = [{ venue: 'Tordera', day: 1, afterTime: '16:00', beforeTime: '' }];
  old.teamZones = [{ div: 'U20 BOYS', team: 'Gone', zone: 'white' }];
  await sc.loadFile(p, sc.snapshotOf(old));
  p.doc.getElementById('tab-setup').click();
  await tick(250);
  check('A rule for a division the teams don\'t have: the 6 Rules line warns it is not used',
    /⚠ U20 BOYS only at Blanes \(Mandatory\) \(not in your teams: not used\)/.test(p.lineEl('rules')) && p.doc.getElementById('area-rules').classList.contains('has-warn'), p.lineEl('rules'));
  check('A closed time for a venue that is gone: the 4 Days line warns it is not used',
    /⚠ Tordera closed Sat 20 Jun from 16:00 \(not one of your venues: not used\)/.test(p.lineEl('days')), p.lineEl('days'));
  check('A shuttle zone for a team not in the list: the 2 Teams line says Generate won\'t use it',
    /⚠ 1 shuttle zone for teams not in the list: Generate won’t use it/.test(p.lineEl('teams')), p.lineEl('teams'));
  p.win.close();

  // g) A loaded file: the lines show the loaded setup, not the sample.
  p = await freshPage();
  await sc.loadFile(p, sc.snapshotOf(sc.readFixture('june-2026')));
  p.doc.getElementById('tab-setup').click();
  await tick(250);
  check('After Load JSON the lines show the loaded setup (June 2026: Tordera, Pineda closed from 16:00, its venue rules)',
    /Tordera 2/.test(p.lineEl('venues')) && /Pineda closed Fri 19 Jun from 16:00/.test(p.lineEl('days'))
    && /U16 BOYS only at Blanes, Pineda, Tordera \(Mandatory\)/.test(p.lineEl('rules')), p.lineEl('venues') + ' | ' + p.lineEl('days'));
  p.win.close();

  // h) Main venue picked on the venue: the same value as the old drop-down.
  const viaTick = await freshPage();
  const viaSelect = await freshPage();
  await viaTick.click(viaTick.doc.querySelector('#siteList input.smain[data-si="3"]'));
  const sel = viaSelect.doc.getElementById('mainVenue');
  sel.value = 'Pineda';
  sel.dispatchEvent(new viaSelect.win.Event('change', { bubbles: true }));
  await tick(60);
  const a = plain(viaTick.fn.buildSolverConfig()), b = plain(viaSelect.fn.buildSolverConfig());
  check('Ticking "main venue" on Pineda sends exactly what picking Pineda in the old drop-down sent',
    a.setupFields.mainVenue === 'Pineda' && sc.canon(a) === sc.canon(b) && viaTick.doc.getElementById('mainVenue').value === 'Pineda',
    firstDiff(b, a) || a.setupFields.mainVenue);
  const ticks = Array.from(viaSelect.doc.querySelectorAll('#siteList input.smain')).map((r) => r.checked);
  check('…and the other way round: the drop-down\'s value moves the tick', JSON.stringify(ticks) === '[false,false,false,true]', JSON.stringify(ticks));
  check('…the next-choice list can\'t pick the main venue (as before)',
    viaTick.doc.querySelector('#secondaryVenue option[value="Pineda"]').disabled, '');
  viaSelect.win.close();
  // Renaming the main venue moves the main venue (as the drop-down did): the line says which.
  const blanes = viaTick.doc.querySelector('#siteList input.sname[data-si="3"]');
  await viaTick.set(blanes, 'Pineda Nord', 'input');
  check('Renaming the main venue: the main venue moves, and 3 Venues\' line names the new one',
    /Blanes 5 \(main venue\)/.test(viaTick.lines().venues) && viaTick.fn.buildSolverConfig().setupFields.mainVenue === 'Blanes', viaTick.lines().venues);
  // A venue with no name can't be the main venue.
  await viaTick.set(blanes, '', 'input');
  await tick(250);
  check('A venue with no name: its "main venue" tick is greyed, and the closed line warns',
    viaTick.doc.querySelector('#siteList input.smain[data-si="3"]').disabled && /⚠ a venue with no name \(1\)/.test(viaTick.lineEl('venues'))
    && viaTick.doc.getElementById('area-venues').classList.contains('has-warn'), viaTick.lineEl('venues'));
  viaTick.win.close();

  // i) Court names as Generate uses them; ★ = show court.
  p = await freshPage();
  const courts = Array.from(p.doc.querySelectorAll('#siteList .site-courts')).map((e) => e.textContent);
  check('Each venue lists its courts as Generate names them, show courts starred',
    courts.join(' | ') === 'Courts: Court 1 · Court 2 · Court 3 · Court 4 ★ · Court 5 ★ | Courts: Santa Susanna Court 1 · Santa Susanna Court 2 | Courts: Court 7 · Court 8 | Courts: Court 11',
    courts.join(' | '));
  await p.click(p.doc.getElementById('showCourtsOn'));
  check('Show courts switched off: no star, and 3 Venues\' line says so',
    !/★/.test(p.doc.getElementById('siteList').textContent) && /show courts off \(6 Rules\)/.test(p.lines().venues), p.lines().venues);
  p.win.close();

  // j) Dates: every day shows its date; the header follows the first day and the days.
  p = await freshPage();
  check('The header shows the event dates from the first day and the number of days', p.doc.getElementById('hdrDates').textContent === '19–21 Jun 2026',
    p.doc.getElementById('hdrDates').textContent);
  const labels = () => Array.from(p.doc.querySelectorAll('#dayHoursContainer .dh-lbl')).map((e) => e.textContent).join(' | ');
  check('Each day row shows its date, the last one marked Finals', labels() === 'Day 1 · Fri 19 Jun | Day 2 · Sat 20 Jun | Day 3 · Sun 21 JunFinals', labels());
  const times = p.doc.querySelector('#dayHoursContainer .dh-times[data-day="2"]').textContent;
  check('…with the game times of that day (lunch left out)', times === '09:00 · 10:30 · 12:00 · 14:30 · 16:00 · 17:30 (6 game times)', times);
  await p.click(p.doc.getElementById('addBlackoutBtn'));
  await p.click(p.doc.getElementById('addTeamAvailabilityBtn'));
  const sentBefore = sc.canon(p.fn.buildSolverConfig());
  await p.set(p.doc.getElementById('sDate'), '2026-06-30');
  await p.set(p.doc.getElementById('nDays'), '4');
  await tick(250);
  const picker = (cls) => Array.from(p.doc.querySelectorAll('select.' + cls + ' option')).map((o) => o.textContent).join(', ');
  check('A new first day: the header, the day rows and every day picker follow',
    p.doc.getElementById('hdrDates').textContent === '30 Jun – 3 Jul 2026' && /^Day 1 · Tue 30 Jun \| Day 2 · Wed 1 Jul/.test(labels())
    && picker('vb-day') === 'Day 1 · Tue 30 Jun, Day 2 · Wed 1 Jul, Day 3 · Thu 2 Jul, Day 4 · Fri 3 Jul'
    && picker('tav-day') === picker('vb-day'), p.doc.getElementById('hdrDates').textContent + ' / ' + picker('vb-day'));
  await p.set(p.doc.getElementById('nDays'), '3');
  await p.set(p.doc.getElementById('sDate'), '2026-06-19');
  await tick(250);
  check('…and the first day is not sent to Generate: the request is the same', sc.canon(p.fn.buildSolverConfig()) === sentBefore);
  check('Across a year: 31 Dec 2026 – 2 Jan 2027', (p.doc.getElementById('sDate').value = '2026-12-31', p.fn.datesText(3, false)) === '31 Dec 2026 – 2 Jan 2027'
    && p.fn.datesText(1, true) === 'Thu 31 Dec 2026', p.fn.datesText(3, false));
  await p.set(p.doc.getElementById('sDate'), '');
  await tick(250);
  check('No first day: the days are "Day 1", "Day 2", the header says so, and 1 Event warns',
    p.fn.dayName(0) === 'Day 1' && p.doc.getElementById('hdrDates').textContent === 'Dates not set'
    && /⚠ First day not set \(3 days\)/.test(p.lineEl('event')), p.lineEl('event'));
  p.win.close();

  // k) Venue-change rest "High Priority": gone (#58), as Generate always kept it as Mandatory.
  p = await freshPage();
  check('"High Priority" for the venue-change rest can\'t be picked (Generate always keeps it as Mandatory)',
    p.doc.getElementById('venueRestModePriority').disabled && p.doc.getElementById('venueRestModeMandatory').checked
    && p.win.getComputedStyle(p.doc.getElementById('venueRestModeWrap')).display === 'none');
  const hp = sc.readFixture('sample-default');
  hp.setupFields.venueRestMandatory = false;
  await sc.loadFile(p, sc.snapshotOf(hp));
  p.doc.getElementById('tab-setup').click();
  await tick(250);
  check('A file saved with High Priority loads as Mandatory: sent as Mandatory, and the line has no High Priority',
    p.fn.buildSolverConfig().setupFields.venueRestMandatory === true && !p.doc.getElementById('venueRestModePriority').checked
    && /2 empty slots when changing venue/.test(p.lineEl('games')) && !/High Priority/.test(p.lineEl('games')), p.lineEl('games'));
  p.win.close();

  // l) Groups moved on the Groups tab: back on Setup, 2 Teams' line shows them.
  p = await freshPage();
  const u18g = p.fn.buildSolverConfig().divisions.find((d) => d.name === 'U18 GIRLS');
  p.win._setManualGroups('U18 GIRLS', [u18g.teams.slice(0, 5), u18g.teams.slice(5)]);
  p.doc.getElementById('tab-groups').click();
  await tick(60);
  p.doc.getElementById('tab-setup').click();
  await tick(250);
  check('Groups changed on the Groups tab: back on Setup, the line shows the new sizes', /U18 GIRLS 8 \(5\+3\)/.test(p.lineEl('teams')), p.lineEl('teams'));
  p.win.close();

  // m) The Capacity Check, folded at the end to one line: its verdict is never hidden.
  p = await freshPage();
  await tick(300);
  const card = p.doc.getElementById('capacityCard');
  const shown = (id) => p.win.getComputedStyle(p.doc.getElementById(id)).display !== 'none';
  const foldLine = () => p.doc.getElementById('capFoldLine');
  check('Folded: one line with the verdict; the count itself is hidden', card.classList.contains('cap-folded') && shown('capFoldLine')
    && !shown('capacityOut') && foldLine().textContent === '⚠ Very tight. It fits on paper with 18 spare court slots out of 200 (9%).'
    && foldLine().classList.contains('tight'), foldLine().textContent);
  check('…its full verdict is in the line\'s tooltip', /Aim for at least 10% spare\.$/.test(foldLine().title), foldLine().title);
  await p.set(p.doc.getElementById('maxGPD'), '1', 'input');
  await tick(300);
  check('"Doesn\'t fit" shows on the folded line, in red', /^⛔ Doesn’t fit\. U14 BOYS: each team has 3 group games/.test(foldLine().textContent)
    && foldLine().classList.contains('short') && shown('capFoldLine'), foldLine().textContent.slice(0, 90));
  await p.set(p.doc.getElementById('maxGPD'), '2', 'input');
  await p.set(p.doc.getElementById('maxGamesPerTeam'), '3', 'input');
  await tick(300);
  check('The card\'s own warning (games per team can\'t be used) shows on the folded line too',
    /· “Games per team” in Setup can’t be used, so training games are not counted\.$/.test(foldLine().textContent), foldLine().textContent);
  await p.set(p.doc.getElementById('maxGamesPerTeam'), '5', 'input');
  await tick(300);
  await p.click(p.doc.getElementById('capFoldBtn'));
  check('"Show the count" opens it in place: the verdict and the tables, no folded line', !card.classList.contains('cap-folded')
    && shown('capVerdict') && shown('capChecks') && shown('capDivs') && !shown('capFoldLine')
    && p.doc.getElementById('capFoldBtn').textContent === 'Hide the count' && p.doc.getElementById('capFoldBtn').getAttribute('aria-expanded') === 'true');
  await p.click(p.doc.getElementById('capNextBtn'));
  check('"Next: Groups" goes to the Groups tab', p.doc.getElementById('page-groups').classList.contains('active'));
  p.win.close();
  p = await freshPage();
  for (let guard = 0; guard < 20 && p.doc.querySelector('#divList .div-rm'); guard++) p.doc.querySelector('#divList .div-rm').click();
  await tick(300);
  check('Every division removed: 2 Teams\' line and the folded Capacity Check both say to add the teams',
    /⚠ No teams yet: paste the team list and press Parse Teams/.test(p.lineEl('teams')) && p.doc.getElementById('area-teams').classList.contains('has-warn')
    && p.doc.getElementById('capFoldLine').textContent === 'Add your teams in 2 Teams (Parse Teams) to see whether they fit.',
    p.lineEl('teams') + ' | ' + p.doc.getElementById('capFoldLine').textContent);
  p.win.close();

  // n) Who goes first: shown as the scheduler does it (read from scheduler.py).
  p = await freshPage();
  const py = fs.readFileSync(path.join(ROOT, 'scheduler.py'), 'utf8');
  const older = (/OLDER_DIVS = \{([^}]*)\}/.exec(py) || [])[1] || '';
  const pyOlder = older.split(',').map((x) => x.trim().replace(/^'|'$/g, '')).filter(Boolean);
  check('Long games: the page shows scheduler.py\'s divisions', JSON.stringify(pyOlder) === JSON.stringify(p.fn.longGameDivs()), pyOlder.join(', '));
  const ages = (/def _age_weight[\s\S]*?return \{([^}]*)\}\.get/.exec(py) || [])[1] || '';
  const pyAges = {};
  ages.split(',').forEach((kv) => { const m = /(\d+)\s*:\s*(\d+)/.exec(kv); if (m) pyAges[m[1]] = +m[2]; });
  check('Best times: the page shows scheduler.py\'s age order', JSON.stringify(pyAges) === JSON.stringify(p.fn.ageWeights()), JSON.stringify(pyAges));
  check('Main venue order: scheduler.py ranks oldest first, boys before girls',
    /sorted\(divisions, key=lambda d: \(-_age_num\(d\), 1 if _is_girls\(d\) else 0\)\)/.test(py)
    && p.fn.mainVenueOrder().join(' › ') === 'U18 BOYS › U18 GIRLS › U16 BOYS › U16 GIRLS › U14 BOYS › U14 GIRLS › U12 MIXED', p.fn.mainVenueOrder().join(' › '));
  check('6 Rules shows the three orders, read-only', p.doc.querySelectorAll('#whoGoesFirst tr').length === 3
    && !p.doc.querySelector('#whoGoesFirst input, #whoGoesFirst select'));
  check('…and what the main-venue group game\'s choice does (Mandatory by default)',
    /^Mandatory: every team plays at least 1 group game at Blanes\. While it is Mandatory, Blanes can’t be blocked/.test(p.doc.getElementById('mainVenueGroupRule').textContent),
    p.doc.getElementById('mainVenueGroupRule').textContent);

  // o) The help window's group sizes are the page's real groups.
  p.doc.getElementById('algoBtn').click();
  const help = p.doc.getElementById('algoModalBody').textContent;
  check('Help: 7 teams → 2 groups (3 + 4); 9 → 3 groups, Generate stops; 11 → 4 groups, Generate stops; 12 → 4 groups of 3',
    /7 teams → 2 groups \(3 \+ 4\)/.test(help) && /9 teams → 3 groups \(3 \+ 3 \+ 3\) — Generate stops/.test(help)
    && /11 teams → 4 groups \(3 \+ 3 \+ 3 \+ 2\) — Generate stops/.test(help) && /12 teams → 4 groups \(3 \+ 3 \+ 3 \+ 3\)(?! —)/.test(help));
  const helpNow = () => { p.doc.getElementById('algoBtn').click(); return p.doc.getElementById('algoModalBody').textContent; };
  await p.click(p.doc.getElementById('ruleVenueRest'));
  const helpOff = helpNow();
  await p.click(p.doc.getElementById('ruleRest'));
  const helpBothOff = helpNow();
  check('Help: the venue-change rest says what ON and OFF really do (#58: OFF still keeps the same-venue rest)',
    /Hard constraint \(Mandatory\)/.test(help) && !/High Priority version/.test(help)
    && /a change of venue still keeps the same-venue rest \(Rule 6\)/.test(helpOff)
    && /there is no rest at all between games at two different venues/.test(helpBothOff));
  p.win.close();
  for (const n of [7, 9, 11, 12, 13, 17]) {
    p = await freshPage();
    const names = Array.from({ length: n }, (_, i) => 'T' + i);
    p.doc.getElementById('pasteBox').value = 'U14 BOYS: ' + names.join(', ');
    await p.click(p.doc.getElementById('parseBtn'));
    p.doc.getElementById('tab-groups').click();
    await tick(60);
    const real = p.fn.buildSolverConfig().divisions[0].manualGroups.map((g) => g.length);
    const shownRow = p.fn.groupSizeRows(20)[n - 1].sizes;
    check(n + ' teams: the help\'s groups are the Groups tab\'s (' + real.join('+') + ')', JSON.stringify(real) === JSON.stringify(shownRow), shownRow.join('+'));
    p.win.close();
  }
}

// ── 4. A kept Generate brings back its setup (#151) ─────────────────────────
// The page keeps each running Generate in the browser's storage with the
// setup it was started with (Save JSON's copy, without the schedule). After
// a reload, "Follow it" and "Show the schedule" put that setup back: it must
// be exactly the one Generate sent, or the schedule would not match it.
async function testKeptSetupRoundTrip() {
  section('4. A Generate kept for a reload brings back the setup it was started with (#151)');
  // Load JSON lists a division's teams in group order; the solver gets the
  // groups on their own, and the fingerprint takes teams in name order.
  const teamsSorted = (cfg) => { const c = plain(cfg); (c.divisions || []).forEach((d) => { d.teams = (d.teams || []).slice().sort(); }); return c; };
  for (const c of sc.cases()) {
    const p = await freshPage();
    await c.load(p);
    const sent = plain(p.fn.buildSolverConfig());
    const key = p.fn.setupKey();
    const kept = JSON.parse(JSON.stringify(p.fn.keptSnapshot()));   // as the browser's storage keeps it
    p.win.close();
    const q = await freshPage();   // after a reload: the built-in sample, then the kept setup
    q.fn.restoreKeptSetup(kept);
    await tick(60);
    const back = plain(q.fn.buildSolverConfig());
    const same = sc.canon(teamsSorted(back)) === sc.canon(teamsSorted(sent));
    const warned = /could not be brought back/.test(q.doc.getElementById('toast-stack').textContent);
    check(c.name + ': the restored setup sends the same request, with the same fingerprint',
      same && q.fn.setupKey() === key && !('sched' in kept) && !warned && p.errors.length === 0 && q.errors.length === 0,
      !same ? firstDiff(teamsSorted(sent), teamsSorted(back)) : sc.canon(back) === sc.canon(sent)
        ? 'identical' : 'identical but for the order of the teams in a division, as Load JSON gives it');
    q.win.close();
  }

  // The event settings of #58 come back too: they are part of the setup
  // Generate sends, so a reload's "Follow it" must bring them back exactly.
  const defaults = await freshPage();
  const defaultSettings = JSON.stringify(defaults.fn.eventSettings());
  defaults.win.close();
  const flip = async (pg, id) => { pg.doc.getElementById(id).click(); await tick(30); };
  const changes = [
    { name: 'lunch off, the group game at the main venue High Priority, a bus of 40 seats',
      set: async (pg) => {
        await flip(pg, 'lunchBreak');
        await flip(pg, 'mainVenueGroupGamePriority');
        const bus = pg.doc.getElementById('busCapacity');
        bus.value = '40';
        bus.dispatchEvent(new pg.win.Event('input', { bubbles: true }));
        bus.dispatchEvent(new pg.win.Event('change', { bubbles: true }));
        await tick(30);
      },
      sentOk: (sf) => sf.lunchBreak === false && sf.mainVenueGroupGame === 'high-priority' && sf.busSeats === 40 },
    { name: 'no main venue, shuttles off',
      set: async (pg) => { await flip(pg, 'noMainVenue'); await flip(pg, 'shuttlesOn'); },
      sentOk: (sf) => sf.noMainVenue === true },
  ];
  for (const v of changes) {
    const p = await freshPage();
    await v.set(p);
    const sent = plain(p.fn.buildSolverConfig());
    const key = p.fn.setupKey();
    const settings = JSON.stringify(p.fn.eventSettings());
    const kept = JSON.parse(JSON.stringify(p.fn.keptSnapshot()));
    p.win.close();
    const q = await freshPage();
    q.fn.restoreKeptSetup(kept);
    await tick(60);
    const back = plain(q.fn.buildSolverConfig());
    const same = sc.canon(teamsSorted(back)) === sc.canon(teamsSorted(sent));
    check('The event settings come back with the kept setup (#58): ' + v.name,
      v.sentOk(sent.setupFields || {}) && settings !== defaultSettings && same && q.fn.setupKey() === key &&
        JSON.stringify(q.fn.eventSettings()) === settings && p.errors.length === 0 && q.errors.length === 0,
      !same ? firstDiff(teamsSorted(sent), teamsSorted(back)) : JSON.stringify(q.fn.eventSettings()));
    q.win.close();
  }

  // A default venue rule the organiser deleted stays deleted (#52): the kept
  // run also keeps the divisions already given their default rule.
  const p = await freshPage();
  const u18 = (cfg) => (cfg.venueRules || []).filter((r) => r.divName === 'U18 BOYS');
  const hadDefault = u18(plain(p.fn.buildSolverConfig())).length === 1;
  const idx = plain(p.fn.buildSolverConfig()).venueRules.findIndex((r) => r.divName === 'U18 BOYS');
  const del = p.doc.querySelector('#venueRulesList .vr-del[data-idx="' + idx + '"]');
  if (del) await p.click(del);
  const sent = plain(p.fn.buildSolverConfig());
  const kept = JSON.parse(JSON.stringify(p.fn.keptSnapshot()));
  const done = p.fn.venueDefaultsDone();
  p.win.close();
  const q = await freshPage();
  q.fn.restoreKeptSetup(kept, done);
  await tick(60);
  const back = plain(q.fn.buildSolverConfig());
  check('A deleted default venue rule stays deleted when the setup comes back',
    hadDefault && !!del && u18(sent).length === 0 && u18(back).length === 0 &&
    sc.canon(teamsSorted(back)) === sc.canon(teamsSorted(sent)) && done.indexOf('U18 BOYS') >= 0 &&
    q.fn.venueDefaultsDone().indexOf('U18 BOYS') >= 0 && q.errors.length === 0,
    firstDiff(teamsSorted(sent), teamsSorted(back)) || done.join(', '));
  q.win.close();
}

(async function main() {
  console.log('Setup in six areas (#140)');
  await testGenerateUnchanged();
  await testEveryKeyInALine();
  await testWhatCouldGoWrong();
  await testKeptSetupRoundTrip();
  console.log('\n' + passed + ' passed, ' + failed + ' failed');
  process.exit(failed ? 1 : 0);
}()).catch((e) => { console.error(e); process.exit(1); });
