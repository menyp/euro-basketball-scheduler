'use strict';

/**
 * setup-cases.js — what Generate sends, for a fixed list of setups (#140).
 *
 * The new Setup layout (story V2.1, #140) only moves and relabels inputs, so
 * Generate must send exactly what it sent before. This file loads each setup
 * into the page the way an organiser does, then reads what Generate would send
 * (_buildSolverConfig) and the setup fingerprint (_setupKey).
 *
 * Used two ways:
 *   node tests/tools/setup-cases.js --write   (once, on the page BEFORE the
 *       change: writes tests/fixtures/setup-layout-before.json)
 *   require('./tools/setup-cases') from tests/setup-layout-tests.js, which
 *       compares today's page against that file, with the areas closed and open.
 *
 * Team names are replaced by "<division> T<nn>" in the saved copy (the page's
 * built-in sample has real names). The fingerprint and a hash of the whole
 * request are kept as well, so a changed name is still caught.
 */

const path = require('path');
const fs = require('fs');
const crypto = require('crypto');
// tests/node_modules, found from here (the bug drill's copy has none: it sets NODE_PATH).
const { JSDOM, VirtualConsole } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const FIXTURES = path.join(ROOT, 'tests', 'fixtures');
const BEFORE_FILE = path.join(FIXTURES, 'setup-layout-before.json');
// Every test setup the page can load (Load JSON), in tests/fixtures.
const SETUP_FILES = ['sample-default', 'june-2026', 'march-2027-planned', 'awkward-a', 'awkward-b', 'awkward-c'];

const tick = (ms) => new Promise((r) => setTimeout(r, ms || 60));
const plain = (v) => JSON.parse(JSON.stringify(v));

function canon(v) {   // JSON with sorted keys
  if (Array.isArray(v)) return '[' + v.map(canon).join(',') + ']';
  if (v && typeof v === 'object') return '{' + Object.keys(v).sort().map((k) => JSON.stringify(k) + ':' + canon(v[k])).join(',') + '}';
  return JSON.stringify(v === undefined ? null : v);
}
function hash(v) { return crypto.createHash('sha1').update(canon(v)).digest('hex'); }

// Every team name becomes "<division> T<nn>", wherever it appears.
function anonymise(cfg) {
  const map = {};
  (cfg.divisions || []).forEach((d) => (d.teams || []).forEach((t, i) => {
    if (!(t in map)) map[t] = d.name + ' T' + String(i + 1).padStart(2, '0');
  }));
  (function walk(v) {
    if (Array.isArray(v)) { v.forEach((x, i) => { if (typeof x === 'string' && x in map) v[i] = map[x]; else walk(x); }); return; }
    if (v && typeof v === 'object') Object.keys(v).forEach((k) => { if (typeof v[k] === 'string' && v[k] in map) v[k] = map[v[k]]; else walk(v[k]); });
  }(cfg));
  return cfg;
}

async function openPage(html) {
  const htmlPath = path.join(ROOT, 'index.html');
  const errors = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => { if (!/Not implemented/.test(e.message)) errors.push(e.message); });
  const dom = new JSDOM(html, {
    runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    url: 'file://' + htmlPath.split(path.sep).join('/'),
    beforeParse(w) {
      w.alert = w.prompt = w.scrollTo = function() {};
      w.confirm = function() { return true; };
      w.console = { log() {}, info() {}, warn() {}, error() {}, debug() {} };
      // No server: nothing answers.
      w.XMLHttpRequest = function() { this.open = this.send = this.setRequestHeader = this.abort = function() {}; };
      w.fetch = function() { return new Promise(function() {}); };
    }
  });
  await tick(150);
  return { dom, win: dom.window, doc: dom.window.document, errors };
}

// A test setup (a solver config) as a Load JSON file: the setup fields under
// the names Save JSON uses, and an empty schedule. The bus size Generate is
// sent (busSeats, #58) is saved as the bus plan's size, shuttleConfig.busCapacity.
function snapshotOf(cfg) {
  const c = plain(cfg);
  const sf = Object.assign({}, c.setupFields, { venueRestModeMandatory: c.setupFields.venueRestMandatory });
  delete sf.venueRestMandatory;
  const bus = sf.busSeats;
  delete sf.busSeats;
  const out = {
    sched: { gameDays: [] }, divisions: c.divisions, sites: c.sites, setupFields: sf,
    venueRules: c.venueRules || [], teamVenueRules: c.teamVenueRules || [], zoneVenueRules: c.zoneVenueRules || [],
    venueBlackouts: c.venueBlackouts || [], teamAvailability: c.teamAvailability || [],
    teamZones: c.teamZones || [], teamPax: c.teamPax || []
  };
  if (bus !== undefined) out.shuttleConfig = { busCapacity: bus };
  return out;
}

async function loadFile(p, data) {
  const input = p.doc.getElementById('jsonImportInput');
  const file = new p.win.File([JSON.stringify(data)], 'setup.json', { type: 'application/json' });
  Object.defineProperty(input, 'files', { value: [file], configurable: true });
  // Wait until the page's own file reader is done (its onload, then
  // loadend), not a fixed time: on a busy computer a fixed wait can be too
  // short (#58).
  let done = false;
  const proto = p.win.FileReader.prototype;
  const readAsText = proto.readAsText;
  proto.readAsText = function() {
    this.addEventListener('loadend', () => { done = true; });
    return readAsText.apply(this, arguments);
  };
  try {
    input.dispatchEvent(new p.win.Event('change', { bubbles: true }));
    const end = Date.now() + 10000;
    while (!done && Date.now() < end) await tick(20);
  } finally {
    proto.readAsText = readAsText;
  }
  await tick(50);
}

// sample-default with every switch and list changed from its default, so
// every Setup input is loaded with a value of its own.
function flipped() {
  const c = readFixture('sample-default');
  const t = (div, i) => c.divisions.find((d) => d.name === div).teams[i];
  Object.assign(c.setupFields, {
    nDays: '4', maxGPD: '3', minGamesPerTeam: 0, maxGamesPerTeam: 6, lS: '12:00', lE: '13:00',
    mainVenue: 'Blanes', secondaryVenue: 'Pineda', ruleRest: false, ruleVenueRest: true, venueRestMandatory: false,
    ruleNoBlankDay: false, mainVenueFinal: true, mainVenue3rd: false, mainVenueSF: true,
    mainVenueFinalMode: 'high-priority', mainVenue3rdMode: 'mandatory', mainVenueSFMode: 'high-priority',
    showCourts: true, showCourtDivs: ['U14 BOYS'],
    dayHours: [{ start: '08:30', end: '20:30' }, { start: '09:00', end: '19:00' }, { start: '10:00', end: '18:00' }, { start: '09:00', end: '16:00' }],
    finalTimes: '14:30'
  });
  c.venueRules = [{ divName: 'U16 GIRLS', venues: ['Blanes', 'Palafolls'], mode: 'high-priority' }];
  c.teamVenueRules = [{ teams: [{ div: 'U14 BOYS', team: t('U14 BOYS', 0) }], venues: ['Pineda'], mode: 'mandatory' }];
  c.zoneVenueRules = [{ zone: 'black', venues: ['Santa Susanna'], mode: 'high-priority' }];
  c.venueBlackouts = [{ venue: 'Palafolls', day: 1, afterTime: '16:00', beforeTime: '10:30' }];
  c.teamAvailability = [{ teams: [{ div: 'U12 MIXED', team: t('U12 MIXED', 2) }], day: 0, notBefore: '14:30' }];
  c.teamZones = [{ div: 'U12 MIXED', team: t('U12 MIXED', 0), zone: 'white' }, { div: 'U18 GIRLS', team: t('U18 GIRLS', 1), zone: 'black' }];
  c.teamPax = [{ div: 'U12 MIXED', team: t('U12 MIXED', 0), pax: 31 }];
  c.sites = [{ name: 'Blanes', numCourts: 6 }, { name: 'Santa Susanna', numCourts: 2 }, { name: 'Palafolls', numCourts: 3 }, { name: 'Pineda', numCourts: 1 }];
  return c;
}

function readFixture(name) {
  const c = JSON.parse(fs.readFileSync(path.join(FIXTURES, name + '.config.json'), 'utf8'));
  delete c._about;
  return c;
}

// The setups, each as "how to put it in the page".
function cases() {
  const list = [{
    name: 'built-in sample',
    // A fresh page: the built-in team list, parsed at start; the Groups tab
    // opened once, as an organiser does before Generate.
    load: async function(p) {
      p.doc.getElementById('tab-groups').click();
      await tick();
      p.doc.getElementById('tab-setup').click();
      await tick();
    }
  }];
  SETUP_FILES.forEach((name) => list.push({
    name: name,
    load: async function(p) { await loadFile(p, snapshotOf(readFixture(name))); p.doc.getElementById('tab-setup').click(); await tick(); }
  }));
  list.push({
    name: 'sample-default, every switch changed',
    load: async function(p) { await loadFile(p, snapshotOf(flipped())); p.doc.getElementById('tab-setup').click(); await tick(); }
  });
  return list;
}

// What Generate sends for one setup. `areas` = 'closed' (as the page starts),
// 'open' (every area clicked open) or 'reopened' (opened, then closed again).
// A page without areas (the page before #140) ignores it.
async function capture(html, c, areas) {
  const p = await openPage(html);
  await c.load(p);
  const heads = () => Array.from(p.doc.querySelectorAll('#page-setup .area-head'));
  const isOpen = (h) => h.getAttribute('aria-expanded') === 'true';
  if (areas === 'open' || areas === 'reopened') {
    heads().forEach((h) => { if (!isOpen(h)) h.click(); });
    await tick();
  }
  if (areas === 'reopened') {
    heads().forEach((h) => { if (isOpen(h)) h.click(); });
    await tick();
  }
  const fn = p.win._testExports;
  const cfg = plain(fn.buildSolverConfig());
  const out = {
    setupKey: fn.setupKey(),
    configHash: hash(cfg),
    config: anonymise(plain(cfg)),
    areaCount: heads().length,
    openAreas: heads().filter(isOpen).length,
    errors: p.errors.slice()
  };
  p.win.close();
  return out;
}

module.exports = { cases, capture, canon, hash, BEFORE_FILE, SETUP_FILES, openPage, snapshotOf, loadFile, readFixture, flipped, tick };

if (require.main === module && process.argv.includes('--write')) {
  (async function() {
    const html = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
    const out = {
      _about: 'What Generate sent before the new Setup layout (#140), read from the page on main at '
        + 'the commit below. Written once by `node tests/tools/setup-cases.js --write`; never rewrite it to make '
        + 'a test pass. Team names are replaced by "<division> T<nn>"; setupKey and configHash cover the real request.',
      madeFrom: process.argv[process.argv.indexOf('--write') + 1] || '',
      cases: {}
    };
    for (const c of cases()) {
      const r = await capture(html, c, 'closed');
      if (r.errors.length) throw new Error(c.name + ': page errors: ' + r.errors.join(' | '));
      out.cases[c.name] = { setupKey: r.setupKey, configHash: r.configHash, config: r.config };
      console.log(c.name + ': ' + r.setupKey + ' ' + r.configHash.slice(0, 10));
    }
    fs.writeFileSync(BEFORE_FILE, JSON.stringify(out, null, 1) + '\n');
  }()).catch((e) => { console.error(e); process.exit(1); });
}
