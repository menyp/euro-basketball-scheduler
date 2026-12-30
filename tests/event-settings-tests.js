'use strict';

/**
 * event-settings-tests.js — the event settings on the Setup screen (#58).
 *
 * Run: node event-settings-tests.js   (from tests/, after npm ci)
 *
 * One check per answer to "what could the user get wrong here?", switch by
 * switch: shuttles and the bus size, zones (1 Event); no main venue (3
 * Venues); the lunch break (4 Days); the venue-change rest (5 Games); every
 * team at the main venue (6 Rules); and the panel "What Generate will use".
 * A fake server answers the page (it is only asked, nothing is solved).
 *
 * At their defaults the new settings send what the page sent before: that is
 * checked against the saved requests in setup-layout-tests.js and, for the
 * solver, in tests/python/test_event_settings_page.py.
 */

const path = require('path');
const fs = require('fs');
const { JSDOM, VirtualConsole } = require('jsdom');
const sc = require('./tools/setup-cases');

const ROOT = path.resolve(__dirname, '..');
const html = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
const plain = (v) => JSON.parse(JSON.stringify(v));
const canon = sc.canon;

// ── Reporting ────────────────────────────────────────────────────────────────
let passed = 0, failed = 0;
function check(label, cond, detail) {
  if (cond) { passed++; console.log('  PASS  ' + label + (detail ? '  ->  ' + detail : '')); }
  else { failed++; console.log('  FAIL  ' + label + (detail ? '  ->  ' + detail : '')); }
}
function section(title) { console.log('\n─── ' + title + ' ' + '─'.repeat(Math.max(3, 60 - title.length))); }

const tick = (ms) => new Promise((r) => setTimeout(r, ms || 30));
async function until(cond, ms) {
  const end = Date.now() + (ms || 3000);
  while (Date.now() < end) { if (cond()) return true; await tick(20); }
  return false;
}

// ── A page with a fake server ────────────────────────────────────────────────
async function openPage(routesOver) {
  const requests = [];
  const errors = [];
  let closed = false;   // a closed page gets no more answers
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => { if (!/Not implemented/.test(e.message)) errors.push(e.message); });
  const routes = Object.assign({
    '/api/health': () => [200, { status: 'ok' }],
    '/api/generate': () => 'hold',    // asked, never answered: the test reads what was sent
    '/api/setup-check': () => [200, { leftovers: [] }]
  }, routesOver || {});
  const dom = new JSDOM(html, {
    runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    url: 'file://' + path.join(ROOT, 'index.html').split(path.sep).join('/'),
    beforeParse(win) {
      win.alert = win.prompt = win.scrollTo = function() {};
      win.confirm = function() { return true; };
      win.console = { log() {}, info() {}, warn() {}, error() {}, debug() {} };
      function FakeXHR() { this.readyState = 0; this.status = 0; this.responseText = ''; }
      FakeXHR.prototype.open = function(method, url) { this._url = url; };
      FakeXHR.prototype.setRequestHeader = function() {};
      FakeXHR.prototype.abort = function() {};
      FakeXHR.prototype.send = function(body) {
        const xhr = this;
        const url = String(xhr._url).split('?')[0];
        const data = body ? JSON.parse(body) : null;
        requests.push({ url, body: data });
        setTimeout(function() {
          if (closed) return;
          const route = routes[url];
          if (!route) { if (xhr.onerror) xhr.onerror(new Error('no route')); return; }
          const out = route(data);
          if (out === 'hold') return;
          xhr.readyState = 4; xhr.status = out[0]; xhr.responseText = JSON.stringify(out[1]);
          if (xhr.onload) xhr.onload();
        }, 5);
      };
      win.XMLHttpRequest = FakeXHR;
      win.fetch = function() { return Promise.resolve({ json: () => Promise.resolve({ active: false }) }); };
    }
  });
  const win = dom.window;
  await tick(150);
  await until(() => requests.some((r) => r.url === '/api/health'), 2000);
  await tick(50);
  const doc = win.document;
  const p = { dom, win, doc, fn: win._testExports, requests, routes, errors };
  p.byId = (id) => doc.getElementById(id);
  p.cfg = () => plain(p.fn.buildSolverConfig());
  p.sf = () => p.cfg().setupFields;
  p.line = (a) => { p.fn.renderSetupAreas(); return doc.getElementById('areaLine-' + a).textContent; };
  p.box = (a) => doc.getElementById('area-' + a);
  p.set = async (el, value, type) => {
    el.value = value;
    el.dispatchEvent(new win.Event(type || 'change', { bubbles: true }));
    await tick(30);
  };
  p.click = async (el) => { el.click(); await tick(30); };
  // Shown on screen: the element and every parent it sits in.
  p.shown = (el) => {
    if (!el) return false;
    for (let n = el; n && n.nodeType === 1; n = n.parentElement) if (win.getComputedStyle(n).display === 'none') return false;
    return true;
  };
  p.openAll = async () => {
    if (doc.getElementById('setupOpenAll').getAttribute('aria-pressed') !== 'true') await p.click(doc.getElementById('setupOpenAll'));
  };
  p.setup = async () => { doc.getElementById('tab-setup').click(); await tick(60); };
  p.groups = async () => { doc.getElementById('tab-groups').click(); await tick(60); };
  p.dialog = () => {
    const m = doc.getElementById('appConfirmModal');
    return m && m.classList.contains('active') ? {
      title: doc.getElementById('appConfirmTitle').textContent,
      body: doc.getElementById('appConfirmBody').textContent,
      okOnly: doc.getElementById('appConfirmCancel').style.display === 'none'
    } : null;
  };
  // Generate, clicking OK on every question: the titles seen, and the
  // request the server got (null if none). It waits until the request is
  // sent or a stop (a message with OK only) is shown, not a fixed time: on a
  // busy computer a fixed wait can be too short (#58).
  p.generate = async () => {
    const sent = () => requests.filter((r) => r.url === '/api/generate');
    const before = sent().length;
    const titles = [];
    let stopped = false;
    doc.getElementById('genBtn').click();
    const end = Date.now() + 10000;
    while (!stopped && sent().length === before && Date.now() < end) {
      await tick(25);
      const d = p.dialog();
      if (!d) continue;
      titles.push(d.title);
      stopped = d.okOnly;
      doc.getElementById('appConfirmOk').click();
    }
    // Anything that would follow: a question after the request, or a
    // request after the stop (neither should come).
    await tick(150);
    const late = p.dialog();
    if (late) { titles.push(late.title); doc.getElementById('appConfirmOk').click(); }
    const all = sent();
    return { titles, request: all.length > before ? all[all.length - 1].body : null };
  };
  p.close = () => { closed = true; win.close(); };
  return p;
}

// Every team of the page's sample with a zone (odd teams White, even Black)
// and a people count, plus a zone rule: the shuttle data the switches hide.
function shuttleData(p) {
  const zones = [], pax = [];
  p.cfg().divisions.forEach((d) => d.teams.forEach((t, i) => {
    zones.push({ div: d.name, team: t, zone: i % 2 ? 'white' : 'black' });
    pax.push({ div: d.name, team: t, pax: 20 + i });
  }));
  return { zones, pax, zoneRules: [{ zone: 'black', venues: ['Pineda'], mode: 'mandatory' }] };
}
async function withShuttleData(p) {
  const s = shuttleData(p);
  p.win._setTeamZones(s.zones);
  p.win._setTeamPax(s.pax);
  const file = plain(p.fn.buildSnapshot());
  file.sched = { gameDays: [] };
  file.teamZones = s.zones;
  file.teamPax = s.pax;
  file.zoneVenueRules = s.zoneRules;
  await sc.loadFile(p, file);
  await p.setup();
  return s;
}

// A small schedule (one division, one day) for the Audit.
function setGames(p, games) {
  const groups = { 'Group A': { group: 'A', games: [] } };
  games.forEach((g, i) => groups['Group A'].games.push({ time: g.time, court: 'C' + i, loc: g.loc, t1: g.t1, t2: g.t2, score1: null, score2: null }));
  p.win._setSched({ gameDays: [{ label: 'Day 1', divs: [{ name: 'U14 BOYS', color: '#fff', groups }] }], bracketDays: [], courts: [], daySlots: [] });
}
const auditRow = (p, start) => p.fn.runScheduleAudit().checks.find((c) => c.label.indexOf(start) === 0);

// ── 0. Defaults ──────────────────────────────────────────────────────────────
async function testDefaults() {
  section('0. Every new setting starts at the rule as it was');
  const p = await openPage();
  const s = p.fn.eventSettings();
  check('A fresh page: shuttles on, zones on, a main venue, lunch on, every team at the main venue Mandatory',
    s.shuttlesOn && s.zonesOn && !s.noMainVenue && s.lunchBreak && s.mainVenueGroupGame === 'mandatory'
    && p.byId('mainVenueGroupGameMandatory').checked, JSON.stringify(s));
  const sf = p.sf();
  check('Generate sends the four settings at their defaults',
    sf.busSeats === 55 && sf.noMainVenue === false && sf.mainVenueGroupGame === 'mandatory' && sf.lunchBreak === true,
    JSON.stringify({ busSeats: sf.busSeats, noMainVenue: sf.noMainVenue, mainVenueGroupGame: sf.mainVenueGroupGame, lunchBreak: sf.lunchBreak }));
  const py = fs.readFileSync(path.join(ROOT, 'scheduler.py'), 'utf8');
  const m = /bus_seats = int\(sf\.get\('busSeats', (\d+)\)\)/.exec(py);
  check('The page\'s bus size is the engine\'s default (scheduler.py)', !!m && +m[1] === p.fn.busSeatsDefault() && p.byId('busCapacity').value === m[1],
    m ? m[1] + ' / ' + p.fn.busSeatsDefault() : 'not found in scheduler.py');
  check('1 Event\'s line: shuttles on, the bus size, the zones', /shuttles on, bus size 55 seats · zones White, Black/.test(p.line('event')), p.line('event'));
  check('No page errors', !p.errors.length, p.errors.join(' | '));
  p.close();
}

// ── 1. Shuttles and the bus size ─────────────────────────────────────────────
async function testBusSize() {
  section('1a. "What could go wrong with the bus size?" Empty, 0, text, too big, not whole');
  const p = await openPage();
  const bus = p.byId('busCapacity');
  // A number box gives "" for text, as a browser does.
  for (const [typed, says] of [['', 'the box is empty, or not a number'], ['0', 'it says “0”'], ['abc', 'the box is empty, or not a number'],
    ['201', 'it says “201”'], ['55.5', 'it says “55.5”'], ['-4', 'it says “-4”']]) {
    await p.set(bus, typed, 'input');
    const line = p.line('event');
    const g = await p.generate();
    check('Bus size "' + typed + '": the line stops in red, Generate stops with one OK-only message, nothing is sent',
      line.indexOf('⛔ The bus size can’t be used: it must be a whole number of seats from 1 to 200 (' + says + ')') !== -1
      && p.box('event').classList.contains('has-stop') && g.titles.length === 1
      && g.titles[0] === '⛔ Can’t generate yet: check the bus size' && !g.request, line + ' | ' + g.titles.join(' / '));
    check('…and the last good size stays what Generate and the bus plan use', p.sf().busSeats === 55
      && p.fn.buildSnapshot().shuttleConfig.busCapacity === 55, String(p.sf().busSeats));
  }
  await p.set(bus, '40', 'input');
  check('Bus size 40: sent as busSeats, shown in the line, and the bus plan\'s size for every bus without its own',
    p.sf().busSeats === 40 && /shuttles on, bus size 40 seats/.test(p.line('event')) && !p.box('event').classList.contains('has-stop')
    && p.fn.buildSnapshot().shuttleConfig.busCapacity === 40, p.line('event'));
  const g = await p.generate();
  check('…and Generate sends 40', !!g.request && g.request.setupFields.busSeats === 40, g.titles.join(' / '));
  p.close();

  section('1b. "Shuttles off with a wrong bus size": nothing uses it, so Generate does not stop');
  const q = await openPage();
  await q.set(q.byId('busCapacity'), '0', 'input');
  await q.click(q.byId('shuttlesOn'));
  const off = await q.generate();
  check('Shuttles off: the bus size is not checked, and the engine\'s default goes (nothing uses it)',
    !!off.request && off.request.setupFields.busSeats === 55 && off.titles.indexOf('⛔ Can’t generate yet: check the bus size') === -1
    && /shuttles off/.test(q.line('event')) && !q.box('event').classList.contains('has-stop'), off.titles.join(' / ') + ' | ' + q.line('event'));
  q.close();
}

async function testShuttlesOff() {
  section('1c. "Shuttles off while zones and people counts are filled in"');
  const p = await openPage();
  const s = await withShuttleData(p);
  const on = p.cfg();
  check('With shuttles on, Generate gets the zones, the people counts and the zone rule',
    on.teamZones.length === s.zones.length && on.teamPax.length === s.pax.length && on.zoneVenueRules.length === 1);
  await p.openAll();
  await p.click(p.byId('shuttlesOn'));
  const off = p.cfg();
  check('Shuttles off: no zones, no people counts, no zone rules are sent, and the default bus size',
    !off.teamZones.length && !off.teamPax.length && !off.zoneVenueRules.length && off.setupFields.busSeats === 55,
    off.teamZones.length + ' zones, ' + off.teamPax.length + ' people counts');
  check('…the engine then has no shuttle balance to make: everything else is the same request',
    canon(Object.assign({}, on, { teamZones: [], teamPax: [], zoneVenueRules: [] })) === canon(off));
  const hidden = ['busSizeRow', 'zonesRow', 'busPlanBlock', 'zoneRulesBlock'].filter((id) => p.shown(p.byId(id)));
  check('…the bus size, zones, bus plan and zone rules are hidden', !hidden.length, hidden.join(', ') || 'all hidden');
  check('…and so are the zone buttons and people counts on each team',
    !p.shown(p.doc.querySelector('#divList .zone-btn')) && !p.shown(p.doc.querySelector('#divList .pax-in')));
  check('1 Event\'s line says "shuttles off"; 2 Teams\' line no longer counts zones',
    /shuttles off/.test(p.line('event')) && !/zone/.test(p.line('teams')), p.line('event') + ' | ' + p.line('teams'));
  const g = await p.generate();
  check('Generate asks no "Shuttle data incomplete" question and sends no zones',
    !!g.request && g.titles.indexOf('Shuttle data incomplete') === -1 && !g.request.teamZones.length, g.titles.join(' / ') || 'no question');
  p.close();

  const q = await openPage();
  await withShuttleData(q);
  await q.click(q.byId('shuttlesOn'));
  await q.click(q.byId('shuttlesOn'));
  check('Shuttles on again: everything comes back, the same request as before', canon(q.cfg()) === canon(on));
  q.close();

  // An event without shuttles usually has no zone set at all: switched off,
  // Generate asks nothing about them. With them on it asks, as before.
  const r = await openPage();
  const asked = await r.generate();
  check('(Control) With zones on and no zones set, Generate still asks "Shuttle data incomplete"',
    asked.titles.indexOf('Shuttle data incomplete') !== -1, asked.titles.join(' / '));
  r.close();
  for (const [what, id] of [['Shuttles', 'shuttlesOn'], ['Zones', 'zonesOn']]) {
    const t = await openPage();
    await t.click(t.byId(id));
    const none = await t.generate();
    check(what + ' off and no zone set for any team: Generate asks no "Shuttle data incomplete" question',
      !!none.request && none.titles.indexOf('Shuttle data incomplete') === -1, none.titles.join(' / ') || 'no question');
    t.close();
  }
}

// ── 2. Zones ─────────────────────────────────────────────────────────────────
async function testZones() {
  section('2. "Zones off, then on": hidden and not sent, kept and back again');
  const p = await openPage();
  const s = await withShuttleData(p);
  const on = p.cfg();
  const black = s.zones.find((z) => z.zone === 'black');
  check('(Before) zones on: a Black team is blocked from Pineda by the zone rule (the opponent picker greys it)',
    p.fn.isTeamBlockedFromVenue(black.div, black.team, 'Pineda'));
  const rowsOn = p.fn.xlsxGroupsSheetRows();
  await p.openAll();
  await p.click(p.byId('zonesOn'));
  const off = p.cfg();
  check('Zones off: no zones, people counts or zone rules are sent; the bus size still is',
    !off.teamZones.length && !off.teamPax.length && !off.zoneVenueRules.length && off.setupFields.busSeats === 55);
  check('…the zone rules and the bus plan are hidden, with a note why; the bus size stays',
    !p.shown(p.byId('zoneRulesBlock')) && !p.shown(p.byId('busPlanBlock')) && p.shown(p.byId('busPlanNeedsZones'))
    && p.shown(p.byId('busSizeRow')) && !p.shown(p.doc.querySelector('#divList .zone-btn')));
  check('…the Add Training Game window has no zone choice', !p.shown(p.byId('atgZoneRow')));
  check('1 Event\'s line says "zones off"', /shuttles on, bus size 55 seats · zones off/.test(p.line('event')), p.line('event'));
  check('…2 Teams\' line has no zone counts', !/shuttle zones set/.test(p.line('teams')), p.line('teams'));
  check('…the opponent picker no longer greys a team for a zone rule', !p.fn.isTeamBlockedFromVenue(black.div, black.team, 'Pineda'));
  const zoneCells = (rows) => rows.filter((r) => r[1] === 'White' || r[1] === 'Black').length;
  check('…the Excel Groups sheet leaves Zone and PAX empty', zoneCells(rowsOn) > 0 && zoneCells(p.fn.xlsxGroupsSheetRows()) === 0
    && p.fn.xlsxGroupsSheetRows().every((r) => r[2] === undefined || r[2] === '' || r[2] === 'PAX'), zoneCells(rowsOn) + ' zone cells before');
  check('…but the zones and people counts are kept', p.fn.getTeamZones().length === s.zones.length && p.fn.getTeamPax().length === s.pax.length
    && p.fn.getZoneVenueRules().length === 1);
  const g = await p.generate();
  check('…Generate asks no "Shuttle data incomplete" question', !!g.request && g.titles.indexOf('Shuttle data incomplete') === -1, g.titles.join(' / '));
  // Save JSON with zones off, then load it into a fresh page.
  const saved = plain(p.fn.buildSnapshot());
  check('Save JSON keeps the zones, and that they are off', saved.setupFields.zonesOn === false && saved.teamZones.length === s.zones.length);
  await p.click(p.byId('zonesOn'));
  check('Zones on again: the same request as before', canon(p.cfg()) === canon(on));
  check('…2 Teams\' line counts the zones again', /shuttle zones set for \d+ of \d+ teams/.test(p.line('teams')), p.line('teams'));
  p.close();

  const q = await openPage();
  saved.sched = { gameDays: [] };
  await sc.loadFile(q, saved);
  await q.setup();
  check('Load JSON: zones off comes back off, with the zones kept', !q.fn.eventSettings().zonesOn && q.fn.eventSettings().shuttlesOn
    && !q.cfg().teamZones.length && q.fn.getTeamZones().length === s.zones.length && /zones off/.test(q.line('event')));
  q.close();
}

// ── 3. No main venue ─────────────────────────────────────────────────────────
async function testNoMainVenue() {
  section('3. "No main venue" while a rule says a Final must be at the main venue');
  const p = await openPage();
  check('(Before) the Final, 3rd place and the group game are at the main venue, Mandatory',
    p.sf().mainVenueFinal && p.sf().mainVenueFinalMode === 'mandatory' && p.fn.showCourtList().length === 2);
  await p.openAll();
  await p.click(p.byId('noMainVenue'));
  const sf = p.sf();
  check('Ticked: Generate sends noMainVenue; the Final setting is kept as it is (the engine does not use it)',
    sf.noMainVenue === true && sf.mainVenueFinal === true && sf.mainVenueGroupGame === 'mandatory');
  check('6 Rules\' line says which settings are not used, marked',
    /⚠ no main venue, so these are not used: every team plays a group game at Blanes \(Mandatory\), Final at Blanes \(Mandatory\), 3rd place at Blanes \(Mandatory\), Finals on a show court: U18 BOYS, U18 GIRLS/.test(p.line('rules'))
    && p.box('rules').classList.contains('has-warn'), p.line('rules'));
  check('…and the settings themselves say "Not used", greyed', p.shown(p.byId('mainVenueUnusedNote'))
    && /^Not used: there is no main venue/.test(p.byId('mainVenueUnusedNote').textContent) && p.byId('mainVenueRules').classList.contains('mv-unused'));
  check('3 Venues: the main-venue tick on each venue is gone, and the line says all venues are equal',
    !Array.from(p.doc.querySelectorAll('#siteList .site-main')).some(p.shown)
    && /no main venue: all venues are equal/.test(p.line('venues')) && !/\(main venue\)/.test(p.line('venues')), p.line('venues'));
  check('…no show courts: none starred, and the help says why', !p.fn.showCourtList().length && !/★/.test(p.byId('siteList').textContent)
    && p.byId('venuesShowCourts').textContent === 'There is no main venue, so there are no show courts.');
  check('…the main-venue group game says it is not used', /^There is no main venue \(3 Venues\), so this rule is not used\./.test(p.byId('mainVenueGroupRule').textContent));
  setGames(p, [{ time: '09:00', loc: 'Pineda', t1: 'Lions', t2: 'Bears' }, { time: '12:00', loc: 'Pineda', t1: 'Wolves', t2: 'Hawks' }]);
  check('…the Audit has no main-venue row', !auditRow(p, 'Every team plays ≥1 RR game at main venue'));
  await p.click(p.byId('addTeamVenueRuleBtn'));
  const blanesBox = () => p.doc.querySelector('#teamVenueRulesList input.tvr-venue[data-venue="Blanes"]');
  check('…and every venue can be blocked for a team, Blanes too', !!blanesBox() && !blanesBox().disabled);
  // A new team list with no main venue: no U18 BOYS rule is added for it.
  p.byId('pasteBox').value = p.byId('pasteBox').value + '\nU18 BOYS B: Q1, Q2, Q3, Q4';
  await p.click(p.byId('parseBtn'));
  check('Parse Teams with no main venue: no "U18 BOYS only at the main venue" rule is added',
    !p.cfg().venueRules.some((r) => r.divName === 'U18 BOYS B'), JSON.stringify(p.cfg().venueRules));
  await p.click(p.byId('noMainVenue'));
  check('Unticked: everything comes back (6 Rules\' line, show courts, the tick on the main venue)',
    /every team plays a group game at Blanes \(Mandatory\) · Final at Blanes \(Mandatory\)/.test(p.line('rules'))
    && p.fn.showCourtList().length === 2 && p.shown(p.doc.querySelector('#siteList .site-main'))
    && !p.shown(p.byId('mainVenueUnusedNote')) && p.sf().noMainVenue === false, p.line('rules'));
  check('…and the Audit\'s main-venue row is back', !!auditRow(p, 'Every team plays ≥1 RR game at main venue'));
  p.byId('pasteBox').value = p.byId('pasteBox').value + '\nU18 BOYS C: R1, R2, R3, R4';
  await p.click(p.byId('parseBtn'));
  check('(Control) Parse Teams with a main venue adds the U18 BOYS rule as before',
    p.cfg().venueRules.some((r) => r.divName === 'U18 BOYS C' && r.mode === 'mandatory'));
  check('No page errors', !p.errors.length, p.errors.join(' | '));
  p.close();

  section('3b. The main venue is matched by its whole name (owner, #58)');
  const q = await openPage();
  // The owner's case: "Blanes Annex" listed after "Blanes". Matched by part
  // of the name, the last 2 courts "at Blanes" would be the Annex's.
  q.win._setSites([{ name: 'Blanes', numCourts: 3 }, { name: 'Blanes Annex', numCourts: 2 }, { name: 'Pineda', numCourts: 1 }]);
  q.doc.getElementById('tab-groups').click();
  await tick(60);
  await q.setup();
  check('A venue "Blanes Annex" after "Blanes" is not the main venue "Blanes": its courts are never show courts',
    q.fn.showCourtList().length === 2 && q.fn.showCourtList().every((c) => c.loc === 'Blanes'), JSON.stringify(q.fn.showCourtList()));
  check('…isMainVenueName: whole name, any case, spaces trimmed', q.fn.isMainVenueName(' blanes ', 'Blanes')
    && !q.fn.isMainVenueName('Blanes Annex', 'Blanes') && !q.fn.isMainVenueName('Blanes', ''));
  setGames(q, [{ time: '09:00', loc: 'Blanes Annex', t1: 'Lions', t2: 'Bears' }, { time: '12:00', loc: 'Blanes', t1: 'Wolves', t2: 'Hawks' }]);
  const row = auditRow(q, 'Every team plays ≥1 RR game at main venue');
  check('…the Audit does not count a game at "Blanes Annex" as one at the main venue', !!row && !row.pass
    && row.violations.some((v) => /Lions/.test(v)) && !row.violations.some((v) => /Wolves/.test(v)), row && row.violations.join(' | '));
  q.close();
}

// ── 4. Every team at the main venue: Off / High Priority / Mandatory ────────
async function testGroupGame() {
  section('4. "Every team plays at least 1 group game at the main venue"');
  const p = await openPage();
  const team = p.cfg().divisions[0].teams[0], div = p.cfg().divisions[0].name;
  const file = plain(p.fn.buildSnapshot());
  file.sched = { gameDays: [] };
  file.teamVenueRules = [{ teams: [{ div, team }], venues: ['Blanes', 'Pineda'], mode: 'mandatory' }];
  file.zoneVenueRules = [{ zone: 'white', venues: ['Blanes'], mode: 'mandatory' }];
  await sc.loadFile(p, file);
  await p.setup();
  await p.openAll();
  const tBox = () => p.doc.querySelector('#teamVenueRulesList input.tvr-venue[data-venue="Blanes"]');
  const zBox = () => p.doc.querySelector('#zoneVenueRulesList input.zvr-venue[data-venue="Blanes"]');
  check('Mandatory (default): Blanes can\'t be blocked for a team or a zone (as the engine keeps it open)',
    tBox().disabled && !tBox().checked && zBox().disabled && !zBox().checked
    && !p.fn.isTeamBlockedFromVenue(div, team, 'Blanes') && p.fn.isTeamBlockedFromVenue(div, team, 'Pineda'));
  check('…its text says what Mandatory does', /^Mandatory: every team plays at least 1 group game at Blanes\./.test(p.byId('mainVenueGroupRule').textContent));
  await p.click(p.byId('mainVenueGroupGamePriority'));
  check('High Priority: sent, and 6 Rules\' line says it', p.sf().mainVenueGroupGame === 'high-priority'
    && /every team plays a group game at Blanes \(High Priority\)/.test(p.line('rules')), p.line('rules'));
  check('…Blanes can now be blocked: the saved block on Blanes shows ticked and is used', !tBox().disabled && tBox().checked
    && !zBox().disabled && zBox().checked && p.fn.isTeamBlockedFromVenue(div, team, 'Blanes'));
  check('…its text says a team that misses it is named, not broken', /^High Priority: Generate tries hard/.test(p.byId('mainVenueGroupRule').textContent));
  setGames(p, [{ time: '09:00', loc: 'Pineda', t1: 'Lions', t2: 'Bears' }]);
  let row = auditRow(p, 'Every team plays ≥1 RR game at main venue');
  check('…the Audit lists a team with no game at Blanes as a note, not a failure', !!row && row.pass && row.soft && / — High Priority$/.test(row.label), row && row.label);
  await p.click(p.byId('mainVenueGroupGameOff'));
  check('Off: sent, the line says no group game is needed there, and the Audit has no row',
    p.sf().mainVenueGroupGame === 'off' && /no group game needed at Blanes \(Off\)/.test(p.line('rules'))
    && !auditRow(p, 'Every team plays ≥1 RR game at main venue'), p.line('rules'));
  await p.click(p.byId('mainVenueGroupGameMandatory'));
  row = auditRow(p, 'Every team plays ≥1 RR game at main venue');
  check('Mandatory again: Blanes can\'t be blocked (the block is kept, not used), and the Audit fails the team',
    tBox().disabled && !tBox().checked && !p.fn.isTeamBlockedFromVenue(div, team, 'Blanes')
    && p.cfg().teamVenueRules[0].venues.indexOf('Blanes') !== -1 && !!row && !row.pass && !row.soft);
  check('No page errors', !p.errors.length, p.errors.join(' | '));
  p.close();
}

// ── 5. Lunch ─────────────────────────────────────────────────────────────────
async function testLunch() {
  section('5. "Lunch off": the times are hidden and not used anywhere');
  const p = await openPage();
  await p.openAll();
  await p.set(p.byId('finalTimes'), '16:00');
  await p.set(p.byId('dayEnd_0'), '13:30');
  const slotsBefore = p.fn.capacityModel(p.fn.capacityConfig()).dayTotals[0];
  const before = p.cfg();
  await p.click(p.byId('lunchBreak'));
  const sf = p.sf();
  check('Lunch off: Generate sends lunchBreak false; the lunch times are kept as they were',
    sf.lunchBreak === false && sf.lS === '13:30' && sf.lE === '14:30');
  check('…the lunch times are hidden', !p.shown(p.byId('lS')) && !p.shown(p.byId('lE')));
  check('…4 Days\' line says "no lunch break"', /no lunch break/.test(p.line('days')) && !/lunch 13:30/.test(p.line('days')), p.line('days'));
  const times = p.doc.querySelector('#dayHoursContainer .dh-times[data-day="2"]').textContent;
  check('…each day\'s game times run on through the day', times === '09:00 · 10:30 · 12:00 · 13:30 · 15:00 · 16:30 (6 game times)', times);
  const opts = Array.from(p.byId('finalTimes').options).map((o) => o.value).join(',');
  check('…the Finals time picks from those times; 16:00 is not one, so the last one goes, and the line says so',
    opts === '09:00,10:30,12:00,13:30,15:00,16:30' && p.sf().finalTimes === '16:30' && /Finals at 16:30/.test(p.line('games')), opts);
  const slotsAfter = p.fn.capacityModel(p.fn.capacityConfig()).dayTotals[0];
  check('…the Capacity Check counts the slot the lunch break took (Day 1 to 13:30: 4 slots, not 3)', slotsAfter > slotsBefore
    && slotsAfter / slotsBefore === 4 / 3, slotsBefore + ' -> ' + slotsAfter);
  check('…the panel "What Generate will use" says no lunch break', (await p.groups(), /no lunch break/.test(p.byId('setupUsePanel').textContent)));
  await p.setup();
  const help = (p.byId('algoBtn').click(), p.byId('algoModalBody').textContent);
  check('…the help window says there is no lunch break', /No lunch break/.test(help) && /There is no lunch break/.test(help));
  await p.click(p.byId('lunchBreak'));
  check('Lunch on again: the same request as before, the Finals time back at 16:00', canon(p.cfg()) === canon(before), p.sf().finalTimes);
  check('…and the times show again', p.shown(p.byId('lS')) && /lunch 13:30–14:30/.test(p.line('days')), p.line('days'));
  check('No page errors', !p.errors.length, p.errors.join(' | '));
  p.close();
}

// ── 6. Venue-change rest: no High Priority ───────────────────────────────────
async function testVenueRest() {
  section('6. Venue-change rest: always Mandatory, and OFF still keeps 1 empty slot');
  const p = await openPage();
  await p.openAll();
  check('No Mandatory / High Priority choice on screen (Generate always kept it Mandatory)',
    !p.shown(p.byId('venueRestModeWrap')) && p.byId('venueRestModePriority').disabled && p.sf().venueRestMandatory === true);
  const text = p.byId('ruleVenueRest').closest('div[style*="display:flex"]').textContent.replace(/\s+/g, ' ');
  check('Its text says OFF still keeps the rest at the same venue, 1 empty slot', /OFF: a change of venue still keeps the rest at the same venue, 1 empty slot/.test(text)
    && /Generate always keeps this rest \(Mandatory\)/.test(text), text.slice(0, 240));
  await p.click(p.byId('ruleVenueRest'));
  check('OFF: 5 Games\' line says a venue change keeps 1 empty slot', /changing venue: 1 empty slot, as at the same venue \(venue-change rest OFF\)/.test(p.line('games')), p.line('games'));
  await p.click(p.byId('ruleRest'));
  check('…both off: no rest when changing venue', /no rest when changing venue \(OFF\)/.test(p.line('games')), p.line('games'));
  p.close();
}

// ── 7. What Generate will use: the setup check's notes on settings ──────────
async function testSetupUsePanel() {
  section('7. "What Generate will use": settings that clash, settings not used, old entries');
  const leftovers = [
    { kind: 'mainVenueClash', text: 'U14 BOYS: the Final can\'t be placed. It must be at the main venue Blanes (Mandatory), but a team that could reach it may not play at Blanes: T1 (Team Venue Block).' },
    { kind: 'mainVenue', text: 'There is no main venue ("No main venue: all venues are equal"), so these settings are not used: Finals at the main venue.' },
    { kind: 'teamZone', text: 'Shuttle zone: "OLD CLUB" is not a team of U14 BOYS, so that zone setting does nothing.' }
  ];
  const p = await openPage({ '/api/setup-check': () => [200, { leftovers }] });
  await p.groups();
  const panel = p.byId('setupUsePanel');
  // The setup check is asked a moment after the tab opens; wait for its answer.
  await until(() => panel.querySelector('.setup-use-clash, .setup-use-unused, .setup-use-warn'), 5000);
  await tick(50);
  const clash = panel.querySelector('.setup-use-clash'), unused = panel.querySelector('.setup-use-unused'), old = panel.querySelector('.setup-use-warn');
  check('A clash has its own red heading: "Settings that clash", with the game Generate will leave out',
    !!clash && /^⛔ Settings that clash\. As they stand, this game can’t be placed, so Generate will leave it out:/.test(clash.textContent)
    && /the Final can't be placed/.test(clash.textContent), clash ? clash.textContent.slice(0, 120) : 'none');
  check('A setting not used has its own heading: "Settings not used"', !!unused && /^⚠ Settings not used\./.test(unused.textContent)
    && /so these settings are not used: Finals at the main venue/.test(unused.textContent), unused ? unused.textContent.slice(0, 120) : 'none');
  check('Old entries stay under their own heading, without the two above', !!old && /^⚠ 1 entry doesn’t match today’s setup/.test(old.textContent)
    && !/can't be placed|not used/.test(old.textContent), old ? old.textContent.slice(0, 120) : 'none');
  check('The Shuttles row says what Generate gets', /zones · \d+ people counts · bus size 55 seats|none set · bus size 55 seats/.test(panel.textContent), panel.textContent.slice(0, 300));
  await p.setup();
  await p.click(p.byId('zonesOn'));
  await p.groups();
  check('…zones off: "zones off"', /Shuttleszones off · bus size 55 seats/.test(panel.textContent));
  await p.setup();
  await p.click(p.byId('shuttlesOn'));
  await p.groups();
  check('…shuttles off: "off"', /Shuttlesoff/.test(panel.textContent));
  p.close();
}

(async function main() {
  console.log('Event settings on the Setup screen (#58)');
  await testDefaults();
  await testBusSize();
  await testShuttlesOff();
  await testZones();
  await testNoMainVenue();
  await testGroupGame();
  await testLunch();
  await testVenueRest();
  await testSetupUsePanel();
  console.log('\n' + passed + ' passed, ' + failed + ' failed');
  process.exit(failed ? 1 : 0);
}()).catch((e) => { console.error(e); process.exit(1); });
