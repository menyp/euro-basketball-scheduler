'use strict';

/**
 * flow-tests.js — the whole page flow on a real solver result (story 2.7).
 *
 * Run: node flow-tests.js            (from tests/, after npm ci)
 *      node flow-tests.js --update   (rewrite the saved validate request)
 *      node flow-tests.js --only 0i  (one flow; --skip 0i: all but one. The
 *                                     bug drill runs flow 0i on its own)
 *
 * A fake server hands the page a saved solver result
 * (fixtures/results/<setup>.result.json, made by tools/save_solver_result.py),
 * then the test drives the page the way an organiser does:
 *
 *   Page 1: type the teams -> Generate -> the solver result arrives
 *           -> enter every group score -> standings -> playoff seeding
 *           -> Audit Schedule -> Save JSON -> one Edit Mode move
 *   Page 2: Load JSON -> same data as saved -> Excel export (every game has a row)
 *           -> Validate Edited Excel on the unchanged file -> same games as the original
 *
 * Nothing is fetched from the internet: the Excel library is the same
 * version the page loads from its CDN, installed from npm.
 *
 * Page 0 checks, with the server there, that Generate stops for a setup the
 * scheduler has no logic for (awkward-a: 9 teams in 3 groups, 11 in 4) and
 * sends nothing (story 3.8a, #106). Pages 1 and 2 use sample-default, the
 * page's own sample, because awkward-a can no longer be generated.
 *
 * The fake server runs each Generate as a job, as the real one does (#151).
 * Page 0i checks that a Generate is never lost: a reload is played by closing
 * the page and opening another on the same browser storage and server.
 *
 * Known engine/page bugs that later stories fix are checked with known():
 * they print KNOWN and do not fail. When one is fixed, the check fails with
 * "FIXED?" so the test gets tightened in the same pull request.
 */

const path = require('path');
const fs = require('fs');
const { JSDOM, VirtualConsole } = require('jsdom');

const ROOT = path.resolve(__dirname, '..');
const FIXTURES = path.join(__dirname, 'fixtures');
const SETUP = 'sample-default';
const BLOCKED_SETUP = 'awkward-a';   // Generate must stop for it (#106)
const UPDATE = process.argv.includes('--update');
const argAfter = (flag) => { const i = process.argv.indexOf(flag); return i >= 0 ? process.argv[i + 1] : null; };
const ONLY = argAfter('--only'), SKIP = argAfter('--skip');
const html = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
let XLSX_PKG, XLSX_SRC;
try {
  XLSX_PKG = require('xlsx-js-style/package.json');
  XLSX_SRC = fs.readFileSync(require.resolve('xlsx-js-style/dist/xlsx.bundle.js'), 'utf8');
} catch (e) {
  console.error('The Excel library for the tests is missing. Run: npm ci  (inside tests/)');
  process.exit(2);
}

function readJson(file) { return JSON.parse(fs.readFileSync(file, 'utf8')); }
const config = readJson(path.join(FIXTURES, SETUP + '.config.json'));
delete config._about;
const savedResult = readJson(path.join(FIXTURES, 'results', SETUP + '.result.json'));
const blockedConfig = readJson(path.join(FIXTURES, BLOCKED_SETUP + '.config.json'));
const VALIDATE_REQUEST = path.join(FIXTURES, 'results', SETUP + '.validate-request.json');

// ── Reporting ────────────────────────────────────────────────────────────────
let passed = 0, failed = 0, knownCount = 0;
function check(label, cond, detail) {
  if (cond) { passed++; console.log('  PASS  ' + label + (detail ? '  ->  ' + detail : '')); }
  else { failed++; console.log('  FAIL  ' + label + (detail ? '  ->  ' + detail : '')); }
}
function known(label, stillBroken, story, detail) {
  if (stillBroken) { knownCount++; console.log('  KNOWN ' + label + ' (' + story + ')' + (detail ? '  ->  ' + detail : '')); }
  else { failed++; console.log('  FAIL  FIXED? ' + label + ' (' + story + '): tighten this check'); }
}
function section(title) { console.log('\n─── ' + title + ' ' + '─'.repeat(Math.max(3, 60 - title.length))); }

// ── Small helpers ────────────────────────────────────────────────────────────
const tick = (ms) => new Promise((r) => setTimeout(r, ms || 30));
async function until(cond, ms) {
  const end = Date.now() + (ms || 8000);
  while (Date.now() < end) { if (cond()) return true; await tick(20); }
  return false;
}
function canon(v) {   // JSON with sorted keys, for comparing data
  if (Array.isArray(v)) return '[' + v.map(canon).join(',') + ']';
  if (v && typeof v === 'object') return '{' + Object.keys(v).sort().map((k) => JSON.stringify(k) + ':' + canon(v[k])).join(',') + '}';
  return JSON.stringify(v === undefined ? null : v);
}
const plain = (v) => JSON.parse(JSON.stringify(v));
// Loading a saved file lists each division's teams in group order
// (sanitizeDivisionsAfterImport). The solver model is the same either way
// (checked with tools/solver_fingerprint.py), so team order is not compared.
function setupData(v) {
  const c = plain(v);
  (c.divisions || []).forEach((d) => { if (Array.isArray(d.teams)) d.teams = d.teams.slice().sort(); });
  return c;
}
// The event settings of #58. Since #58 the page always sends them; a setup
// saved before #58, like the one here, has none, and that means the same:
// at their defaults the solver input is what it was (checked in
// tests/python/test_event_settings_page.py; the page's own setup fingerprint,
// _setupKey, leaves them out the same way). So they are compared on their own.
const EVENT_SETTING_DEFAULTS = { busSeats: 55, noMainVenue: false, mainVenueGroupGame: 'mandatory', lunchBreak: true };
function withoutEventSettings(v) {
  const c = plain(v);
  Object.keys(EVENT_SETTING_DEFAULTS).forEach((k) => { if (c && c.setupFields) delete c.setupFields[k]; });
  return c;
}
function eventSettingsOf(v) {
  const sf = (v && v.setupFields) || {};
  const out = {};
  Object.keys(EVENT_SETTING_DEFAULTS).forEach((k) => { out[k] = sf[k]; });
  return out;
}
function hasDefaultEventSettings(v) { return canon(eventSettingsOf(v)) === canon(EVENT_SETTING_DEFAULTS); }
function firstDiff(a, b, at) {   // the first path where two values differ, for messages
  at = at || '';
  if (canon(a) === canon(b)) return null;
  if (a && b && typeof a === 'object' && typeof b === 'object') {
    for (const k of Array.from(new Set(Object.keys(a).concat(Object.keys(b)))).sort()) {
      const d = firstDiff(a[k], b[k], at + '.' + k);
      if (d) return d;
    }
  }
  return (at || '(top)') + ': ' + JSON.stringify(a) + ' -> ' + JSON.stringify(b);
}
function multisetDiff(a, b) {   // items of a that are not matched in b
  const pool = {};
  b.forEach((x) => { const k = canon(x); pool[k] = (pool[k] || 0) + 1; });
  return a.filter((x) => { const k = canon(x); if (pool[k]) { pool[k]--; return false; } return true; });
}

// Every game in a sched, both shapes, with where it lives.
function gamesOf(sched) {
  const out = [];
  (sched.gameDays || []).forEach((day, di) => day.divs.forEach((d) => {
    if (d.groups) Object.keys(d.groups).forEach((gk) => d.groups[gk].games.forEach((g) => out.push({ g, day: di, div: d.name, gk })));
    if (d.games) d.games.forEach((g) => out.push({ g, day: di, div: d.name, gk: '' }));
  }));
  return out;
}
const slotKey = (x) => [x.day, x.div, x.g.t1, x.g.t2, x.g.lbl || '', x.g.time, x.g.court].join('|');

// Deterministic, never-tied scores for a pairing.
function scoreFor(t1, t2) {
  let h = 7;
  for (const c of t1 + '|' + t2) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  const a = 40 + (h % 50), b = 40 + ((h >>> 8) % 50);
  return a === b ? [a, b + 3] : [a, b];
}

// ── A page with a fake server ────────────────────────────────────────────────
// A browser storage kept in memory (#151): give the same one to two pages to
// play a reload. full: every write fails, as in a full storage.
function memoryStorage(full) {
  const data = new Map();
  return {
    getItem: (k) => (data.has(k) ? data.get(k) : null),
    setItem: (k, v) => {
      if (full) { const e = new Error('The quota has been exceeded.'); e.name = 'QuotaExceededError'; throw e; }
      data.set(k, String(v));
    },
    removeItem: (k) => { data.delete(k); },
    clear: () => { data.clear(); },
    key: (i) => Array.from(data.keys())[i] || null,
    get length() { return data.size; },
    data
  };
}

// The fake server runs each Generate as a job, as app.py does (#151): the
// start answers 202 at once, the progress poll says how the job stands, and
// /api/generate/result gives its answer. routes['/api/generate'] says how a
// Generate ends: [status, body] at once, 'hold' (it runs until the test calls
// release() or finish()), or { start: [status, body] } for the start's own
// answer (409 busy). With no such route the server can't be reached.
// opts.storage: the page's browser storage (none by default: a file:// page
// has none). opts.jobs: the server's jobs, shared with an earlier page to
// play a reload. opts.routes: routes in place before the page loads (a
// server check at page load that fails).
async function openPage(opts) {
  opts = opts || {};
  const requests = [];
  const fetches = [];
  const held = [];        // requests and Generate jobs a test answers later (#47)
  const jobs = opts.jobs || {};
  const pageErrors = [];
  const downloads = { blobs: [], workbooks: [] };
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => {
    if (/Not implemented: navigation/.test(e.message)) return;   // download links
    pageErrors.push(e.message + (e.detail && e.detail.stack ? '\n' + e.detail.stack.split('\n').slice(0, 3).join('\n') : ''));
  });
  const routes = {
    '/api/health': () => [200, { status: 'ok' }],
    '/api/generate': () => [200, plain(savedResult)],
    '/api/validate': () => [200, { checks: [{ rule: 'Test server: request received', passed: true, violations: [] }], notes: [] }],
    '/api/health-report': () => [200, { metrics: [] }],
    '/api/setup-check': () => [200, { leftovers: [] }]
  };
  Object.assign(routes, opts.routes || {});
  function endJob(job, out) { job.answer = out; job.endedAt = Date.now(); }
  function startJob(args) {
    const route = routes['/api/generate'];
    if (!route) return null;
    const run = args.get('run');
    if (jobs[run]) return [202, { run, startedAt: jobs[run].startedAt }];   // the same start again
    const out = route(args);
    if (out && out.start) return out.start;
    const job = { run, startedAt: Date.now(), endedAt: null, answer: null, replace: args.get('replace') === '1' };
    jobs[run] = job;
    if (out === 'hold') held.push(job); else endJob(job, out);
    return [202, { run, startedAt: job.startedAt }];
  }
  function jobAnswer(args) {
    const job = jobs[args.get('run')];
    if (!job) return [404, { error: 'The scheduler has no Generate of that name.', unknown: true }];
    return job.answer || [202, { run: job.run, state: 'running' }];
  }
  function jobState(run) {
    const job = jobs[run];
    if (!job) return { state: 'unknown' };
    return { state: job.answer ? 'done' : 'running', startedAt: job.startedAt, endedAt: job.endedAt, waiting: false,
      ok: job.answer ? job.answer[0] === 200 : null };
  }
  function answer(xhr, status, data) {
    xhr.readyState = 4; xhr.status = status;
    xhr.responseText = typeof data === 'string' ? data : JSON.stringify(data);
    if (xhr.onload) xhr.onload();
  }
  // fetch: the progress poll and the organiser's answers (#47). A route may
  // return a Promise (one that never settles plays a silent server).
  const fetchRoutes = {};
  const dom = new JSDOM(html, {
    runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    url: 'file://' + path.join(ROOT, 'index.html').split(path.sep).join('/'),
    beforeParse(win) {
      win.alert = win.prompt = win.scrollTo = function() {};
      win.confirm = function() { return true; };
      win.console = { log() {}, info() {}, warn() {}, error() {}, debug() {} };
      if (opts.storage) Object.defineProperty(win, 'localStorage', { configurable: true, get: () => opts.storage });
      win.eval(XLSX_SRC);   // the page's own Excel library, offline
      win.XLSX.writeFile = function(wb, name) { downloads.workbooks.push({ wb, name }); };
      win.URL.createObjectURL = function(blob) { downloads.blobs.push(blob); return 'blob:test'; };
      win.URL.revokeObjectURL = function() {};
      function FakeXHR() { this.readyState = 0; this.status = 0; this.responseText = ''; }
      FakeXHR.prototype.open = function(method, url) { this._url = url; };
      FakeXHR.prototype.setRequestHeader = function() {};
      FakeXHR.prototype.abort = function() {};
      FakeXHR.prototype.send = function(body) {
        const xhr = this;
        const [url, query] = xhr._url.split('?');
        requests.push({ url, query: query || '', body: body ? JSON.parse(body) : null });
        setTimeout(function() {
          const args = new URLSearchParams(query || '');
          let out;
          if (url === '/api/generate' && args.get('job') === '1') out = startJob(args);
          else if (url === '/api/generate/result' && !routes[url]) out = jobAnswer(args);
          else out = routes[url] ? routes[url](args) : null;
          if (!out) { if (xhr.onerror) xhr.onerror(new Error('no route')); return; }
          if (out === 'hold') { held.push(xhr); return; }
          answer(xhr, out[0], out[1]);
        }, 5);
      };
      win.XMLHttpRequest = FakeXHR;
      win.fetch = function(url, opts) {
        const [path, query] = String(url).split('?');
        const body = opts && opts.body ? JSON.parse(opts.body) : null;
        fetches.push({ url: path, query: query || '', body });
        const route = fetchRoutes[path];
        let data = route ? route(body, query || '') : { active: false };
        if (data && typeof data.then === 'function') return data;
        // The progress poll says how this Generate stands on the server (#151).
        const run = path === '/api/progress' && new URLSearchParams(query || '').get('run');
        if (run && data && typeof data === 'object' && !('job' in data)) data = Object.assign({}, data, { job: jobState(run) });
        return Promise.resolve({ json: () => Promise.resolve(data) });
      };
    }
  });
  const win = dom.window;
  await until(() => win.document.readyState !== 'loading');
  await tick(100);
  // Answers the oldest held request, or ends the oldest held Generate job.
  function release(status, data) {
    const h = held.shift();
    if ('answer' in h && 'run' in h) endJob(h, [status, data]);
    else answer(h, status, data);
  }
  // Ends a Generate job, held or not (a reload loses the page's held list).
  function finish(run, status, data) {
    const i = held.indexOf(jobs[run]);
    if (i >= 0) held.splice(i, 1);
    endJob(jobs[run], [status, data]);
  }
  return { dom, win, doc: win.document, requests, fetches, fetchRoutes, held, release, finish, jobs, pageErrors, downloads, routes };
}

// Clicks OK on the page's own confirm dialogs until none is open.
async function acceptDialogs(p, ms) {
  const end = Date.now() + (ms || 300);
  while (Date.now() < end) {
    const modal = p.doc.getElementById('appConfirmModal');
    if (modal && modal.classList.contains('active')) { p.doc.getElementById('appConfirmOk').click(); await tick(20); continue; }
    await tick(20);
  }
}

function readBlob(win, blob) {
  return new Promise((resolve, reject) => {
    const r = new win.FileReader();
    r.onload = () => resolve(r.result);
    r.onerror = reject;
    r.readAsText(blob);
  });
}

function chooseFile(p, inputId, file) {
  const input = p.doc.getElementById(inputId);
  Object.defineProperty(input, 'files', { value: [file], configurable: true });
  input.dispatchEvent(new p.win.Event('change', { bubbles: true }));
}

// The game a score input or card belongs to, found the way the page finds it.
function gameOfInput(p, el) {
  const sched = p.win._testExports.getSched();
  const d = sched.gameDays[+el.dataset.day].divs.find((x) => x.name === el.dataset.div);
  const gk = el.dataset.gk;
  return gk && d.groups && d.groups[gk] ? d.groups[gk].games[+el.dataset.gi] : (d.games || [])[+el.dataset.gi];
}

// ── Page 0h ──────────────────────────────────────────────────────────────────
// The Capacity Check on Setup (#130), clicked as an organiser would. Each
// check answers "what could the user get wrong here?".
async function pageZeroH() {
  section('FLOW 0h — Capacity Check: do the teams fit? (#130)');
  const p = await openPage();
  await loadSample(p);
  await tick(200);
  const fn = p.win._testExports;
  const card = () => p.doc.getElementById('capacityCard');
  const text = () => p.doc.getElementById('capacityOut').textContent;
  const verdict = () => p.doc.getElementById('capVerdict').textContent;
  const row = (name) => p.doc.querySelector('#capDivs tr[data-div="' + name + '"]');
  const cells = (name) => Array.from(row(name).querySelectorAll('td')).map((td) => td.textContent.trim());
  const checkRow = (i) => Array.from(p.doc.querySelectorAll('#capChecks tr')[i].querySelectorAll('td')).map((td) => td.textContent.trim());
  async function edit(el, value, type) {
    el.value = value;
    el.dispatchEvent(new p.win.Event(type || 'input', { bubbles: true }));
    await tick(250);
  }

  // Where it is and what it says.
  const setup = p.doc.getElementById('page-setup');
  // Since the six-area Setup (#140): the last thing on Setup, after 6 Rules,
  // folded to its verdict until "Show the count".
  check('The card is the last thing on the Setup tab, after "6 Rules", folded', card() && setup.contains(card())
    && card() === setup.lastElementChild && card().previousElementSibling && card().previousElementSibling.id === 'area-rules'
    && card().classList.contains('cap-folded'));
  // 1. Reads "Fits" as a promise.
  check('It explains that "Doesn\'t fit" is certain and "Fits" means fits on paper',
    /“Doesn’t fit” is certain; “Fits” means fits on paper/.test(card().textContent));
  check('The sample is "Very tight": fits on paper, 18 spare of 200 (9%), rest times may push games out',
    /Very tight/.test(verdict()) && /fits on paper with 18 spare court slots out of 200 \(9%\)/.test(verdict())
    && /Rest times and venue rules may push some games out/.test(verdict()), verdict());
  check('Checks: group games 108 of 140, all games 182 of 200',
    checkRow(1).join('|') === 'Group games, Days 1–2|108|140|+32 spare' && checkRow(2).join('|') === 'All games, Days 1–3|182|200|+18 spare',
    checkRow(1).join('|') + ' / ' + checkRow(2).join('|'));
  // 5. Thinks the training games are free.
  check('Training games have their own column', /Training/.test(p.doc.querySelector('#capDivs tr').textContent));

  // 2. Types a "what if" number and thinks the team list changed.
  const sentBefore = canon(fn.buildSolverConfig());
  const savedBefore = canon(setupData(fn.buildSnapshot()));
  await edit(row('U14 BOYS').querySelector('.cap-teams'), '4', 'change');
  check('A "what if" of 4 teams in U14 BOYS: League of 4 + Final, 6 + 1 + 2 training = 9 court slots',
    cells('U14 BOYS').slice(2).join('|') === 'League of 4 + Final|6|1|2|9', cells('U14 BOYS').join('|'));
  check('…its row is highlighted and says what the team list has',
    row('U14 BOYS').classList.contains('cap-whatif') && row('U14 BOYS').querySelector('.cap-teams').title === 'Your team list has 16');
  check('…the card says the team list and Generate don\'t change, with "Reset to team list"',
    /Your team list and Generate don’t change/.test(text()) && p.doc.getElementById('capResetWhatIf'));
  check('…the training game counts in the court slots: all games now need 157', checkRow(2)[1] === '157', checkRow(2).join('|'));
  check('…what Generate sends is unchanged', canon(fn.buildSolverConfig()) === sentBefore);
  check('…what Save JSON keeps is unchanged', canon(setupData(fn.buildSnapshot())) === savedBefore,
    firstDiff(JSON.parse(savedBefore), JSON.parse(canon(setupData(fn.buildSnapshot())))));
  check('…the team list box still has 16 U14 BOYS teams',
    fn.buildSolverConfig().divisions.filter((d) => d.name === 'U14 BOYS')[0].teams.length === 16);

  // 3. Misses that Generate would stop for a division.
  await edit(row('U16 GIRLS').querySelector('.cap-teams'), '3', 'change');
  const stopText = row('U16 GIRLS').querySelector('.cap-stop').textContent;
  const genWords = fn.divisionSupportProblem({ name: 'U16 GIRLS', teams: ['a', 'b', 'c'], manualGroups: [['a', 'b', 'c']] }).reason;
  check('3 teams: the row says Generate would stop, in Generate\'s own words',
    stopText === '⛔ Generate would stop. ' + genWords, stopText);
  check('…and the verdict says "Generate would stop for 1 division" and names it',
    /^⛔ Generate would stop for 1 division\.U16 GIRLS: its row says why\./.test(verdict()), verdict());
  await edit(row('U14 GIRLS').querySelector('.cap-teams'), '9', 'change');
  check('9 teams: 3 groups of 3 has no playoff plan; 2 groups (5 + 4) would work',
    /Groups: 3 \+ 3 \+ 3\. The scheduler has no playoff plan for this split\. 2 groups \(5 \+ 4\) would work\./.test(row('U14 GIRLS').textContent),
    row('U14 GIRLS').textContent);
  await edit(p.doc.getElementById('maxGPD'), '1');
  check('Short of time and two divisions stopping: "Doesn\'t fit", and Generate would also stop for both',
    /^⛔ Doesn’t fit\./.test(verdict()) && /Generate would also stop for 2 divisions: U14 GIRLS, U16 GIRLS\./.test(verdict()), verdict());
  await edit(p.doc.getElementById('maxGPD'), '2');
  p.doc.getElementById('capResetWhatIf').click();
  await tick(50);
  check('"Reset to team list" puts every row back', !p.doc.querySelector('#capDivs tr.cap-whatif')
    && cells('U14 BOYS')[2] === '4 groups of 4 + playoffs' && /Very tight/.test(verdict()));

  // 4. Looks at numbers that no longer match Setup.
  const pineda = p.doc.querySelectorAll('#siteList .snum')[3];
  await edit(pineda, '3');
  check('Pineda 1 → 3 courts: 40 more court slots (240)', checkRow(2)[2] === '240', checkRow(2).join('|'));
  check('…and now it fits with room: "Fits on paper", 58 spare (24%)',
    /Fits on paper/.test(verdict()) && /58 spare court slots out of 240 \(24%\)/.test(verdict()), verdict());
  await edit(pineda, '1');
  await edit(p.doc.getElementById('lS'), '12:00', 'change');
  await edit(p.doc.getElementById('lE'), '14:00', 'change');
  check('Lunch 12:00–14:00: 6 slots on Days 1–2, 5 on Day 3 (170)', checkRow(2)[2] === '170', checkRow(2).join('|'));
  await edit(p.doc.getElementById('lS'), '13:30', 'change');
  await edit(p.doc.getElementById('lE'), '14:30', 'change');
  await edit(p.doc.getElementById('dayEnd_0'), '20:30', 'change');
  check('Day 1 open until 20:30: 10 more court slots (210)', checkRow(2)[2] === '210', checkRow(2).join('|'));
  await edit(p.doc.getElementById('dayEnd_0'), '19:00', 'change');
  p.doc.getElementById('addBlackoutBtn').click();
  await tick(50);
  await edit(p.doc.querySelector('#venueBlackoutList .vb-after'), '14:30', 'change');
  check('A venue restriction (Blanes, Day 1, from 14:30) takes 20 court slots away (180)',
    checkRow(2)[2] === '180', checkRow(2).join('|') + ' restriction: ' + JSON.stringify(fn.buildSolverConfig().venueBlackouts));
  check('…2 short: "less than one more day of all your venues"',
    /Short by 2 court slots, less than one more day of all your venues\./.test(verdict()), verdict());
  await edit(p.doc.getElementById('maxGPD'), '1');
  check('1 game a day: "Doesn\'t fit", groups of 4 need 3 days',
    /Doesn’t fit/.test(verdict()) && /U14 BOYS: each team has 3 group games, but can play only 1 a day over 2 group-game days/.test(verdict()), verdict());
  await edit(p.doc.getElementById('maxGPD'), '2');
  await edit(p.doc.getElementById('minGamesPerTeam'), '5');
  check('"At least" 5: training games appear (U18 GIRLS 2 groups of 4: 4)', cells('U18 GIRLS')[5] === '4', cells('U18 GIRLS').join('|'));
  await edit(p.doc.getElementById('minGamesPerTeam'), '4');
  const nDays = p.doc.getElementById('nDays');
  await edit(nDays, '2', 'change');
  check('2 days: group games only on Day 1, and it doesn\'t fit',
    checkRow(1)[0] === 'Group games, Day 1' && /Doesn’t fit/.test(verdict()), checkRow(1).join('|'));
  check('…the venue table has 2 day columns', p.doc.querySelectorAll('#capVenues tr')[0].querySelectorAll('th').length === 5);

  // A new team list starts the card from it.
  await edit(nDays, '3', 'change');
  await edit(row('U12 MIXED').querySelector('.cap-teams'), '6', 'change');
  p.doc.getElementById('parseBtn').click();
  await tick(300);
  check('Parse Teams again: the "what if" is gone', !p.doc.querySelector('#capDivs tr.cap-whatif'));
  check('No page errors', p.pageErrors.length === 0, p.pageErrors.join(' | '));
  p.win.close();
}

// ── Page 0g ──────────────────────────────────────────────────────────────────
async function pageZeroG() {
  section('FLOW 0g — Nothing hidden: what Generate will use, and the old entries it leaves out (#34)');
  const p = await openPage();
  await loadSample(p);
  await until(() => p.requests.some((r) => r.url === '/api/health'), 2000);
  await tick(50);
  const fn = p.win._testExports;
  const panel = () => p.doc.getElementById('setupUsePanel');
  const warn = () => panel().querySelector('.setup-use-warn');
  const asked = () => p.requests.filter((r) => r.url === '/api/setup-check');
  const groups = async () => { p.doc.getElementById('tab-setup').click(); p.doc.getElementById('tab-groups').click(); await tick(250); };

  check('The panel sits just above the Generate button',
    !!panel() && panel().nextElementSibling === p.doc.getElementById('genBtn'));

  // What Generate will use, in a few lines.
  await groups();
  const nTeams = config.divisions.reduce((n, d) => n + d.teams.length, 0);
  const txt = panel().textContent;
  check('It says what Generate will use', txt.indexOf(nTeams + ' in ' + config.divisions.length + ' divisions') !== -1
    && /\d+ venues · \d+ courts · \d+ days · lunch \d\d:\d\d–\d\d:\d\d/.test(txt), txt.slice(0, 220));
  check('With nothing left over, there is no warning', !warn());
  const req = asked().pop();
  check('The check is asked with the setup Generate sends', !!req && canon(req.body.config) === canon(plain(fn.buildSolverConfig())));

  // Old entries the server found: counted, grouped, and each one on request.
  const leftovers = [];
  for (let i = 1; i <= 12; i++) {
    leftovers.push({ kind: 'teamZone', text: 'Shuttle zone: "OLD CLUB ' + i + '" is not a team of U14 BOYS, so that zone setting does nothing.' });
  }
  leftovers.push({ kind: 'venueRule', text: 'Venue rule for division "U19 BOYS": there is no division of that name, so the rule does nothing.' });
  p.routes['/api/setup-check'] = () => [200, { leftovers }];
  await groups();
  check('Old entries are listed, and the panel says Generate won’t use them',
    !!warn() && /13 entries don’t match today’s setup\. Generate won’t use them/.test(warn().textContent),
    warn() ? warn().textContent.slice(0, 160) : 'no warning');
  check('Many of one kind are counted in one line',
    /12 shuttle zones for teams not in your team list/.test(warn().textContent) && !/OLD CLUB 1"/.test(warn().textContent));
  check('One of a kind is said in full', /Venue rule for division "U19 BOYS"/.test(warn().textContent));
  panel().querySelector('.setup-use-show').click();
  await tick(20);
  check('"show" lists each one', warn().querySelectorAll('ul ul li').length === 12);
  panel().querySelector('.setup-use-show').click();
  await tick(20);
  check('"hide" folds them again', warn().querySelectorAll('ul ul li').length === 0);

  p.routes['/api/setup-check'] = () => [200, { leftovers: [{ kind: 'teamZone', text: '<img src=x onerror="window.__hit=1">' }] }];
  await groups();
  check('A name from the setup is shown as text, never as page code',
    !panel().querySelector('img') && /<img/.test(warn().textContent) && !p.win.__hit);

  // When there is no answer, the panel says so: never an empty "all clear".
  p.routes['/api/setup-check'] = () => [500, { error: 'boom' }];
  await groups();
  check('When the server cannot check, the panel says so',
    /Old entries were not checked: the server could not check them/.test(panel().textContent) && !warn());
  fn.setServerAvailable(false);
  await groups();
  check('Without a server, the panel says the old entries were not checked',
    /Old entries were not checked: the scheduler server is not running/.test(panel().textContent));
  fn.setServerAvailable(true);
  p.routes['/api/setup-check'] = () => 'hold';
  await groups();
  check('While the server checks, the panel says it is checking', /Checking for old entries/.test(panel().textContent));
  p.routes['/api/setup-check'] = () => [200, { leftovers: [] }];
  await groups();
  p.release(200, { leftovers });
  await tick(30);
  check('An older answer does not replace a newer one', !warn() && !/Checking/.test(panel().textContent));

  // A rule's own box never shows another name than the one it holds. A saved
  // file brings old entries back, so the check loads one (a file needs a schedule).
  p.doc.getElementById('genBtn').click();
  await acceptDialogs(p, 400);
  await until(() => (fn.getSched() || {}).gameDays && fn.getSched().gameDays.length > 0, 3000);
  const snap = plain(fn.buildSnapshot());
  const realDiv = config.divisions[0].name;
  snap.venueRules = [{ divName: 'U19 BOYS', venues: ['Blanes', 'Nowhere Hall'], mode: 'mandatory' }];
  snap.teamVenueRules = [{ teams: [{ div: realDiv, team: 'OLD CLUB (ENG)' }], venues: ['Nowhere Hall'], mode: 'mandatory' }];
  snap.teamAvailability = [{ teams: [{ div: realDiv, team: 'OLD CLUB (ENG)' }], day: 0, notBefore: '16:00' }];
  snap.venueBlackouts = [{ venue: 'Nowhere Hall', day: 0, afterTime: '', beforeTime: '12:00' }];
  chooseFile(p, 'jsonImportInput', new p.win.File([JSON.stringify(snap)], 'old.json', { type: 'application/json' }));
  await acceptDialogs(p, 400);
  await until(() => { const el = p.doc.querySelector('.vr-cat'); return !!el && /U19/.test(el.selectedOptions[0].textContent); }, 2000);
  const vr = p.doc.querySelector('.vr-cat');
  check('A Venue Priority Rule whose division is gone shows that division, marked',
    !!vr && vr.selectedOptions[0].textContent === 'U19 BOYS (not in your teams)', vr ? vr.selectedOptions[0].textContent : 'no rule');
  const noteIn = (id) => ((p.doc.getElementById(id) || {}).textContent || '');
  check('Its gone venue is named under its venues',
    /Also in this rule, not in your venue list: Nowhere Hall\. Generate won’t use it\./.test(noteIn('venueRulesList')));
  check('A Team Venue Block names its gone team and venue',
    /not in your team list: OLD CLUB \(ENG\) \(/.test(noteIn('teamVenueRulesList')) && /not in your venue list: Nowhere Hall/.test(noteIn('teamVenueRulesList')));
  check('A late-arrival rule names its gone team', /not in your team list: OLD CLUB \(ENG\) \(/.test(noteIn('teamAvailabilityList')));
  const vb = p.doc.querySelector('.vb-venue');
  check('A venue restriction whose venue is gone shows that venue, marked, with a line under it',
    !!vb && vb.selectedOptions[0].textContent === 'Nowhere Hall (not in your venues)'
      && /“Nowhere Hall” is not in your venue list\. Generate won’t use this restriction\./.test(noteIn('venueBlackoutList')),
    vb ? vb.selectedOptions[0].textContent : 'no row');
  check('Nothing is deleted: the loaded file’s entries are all still there',
    canon(plain(fn.buildSolverConfig()).teamVenueRules) === canon(snap.teamVenueRules)
      && canon(plain(fn.buildSolverConfig()).venueBlackouts) === canon(snap.venueBlackouts));

  // Errors and warnings stay until closed; success and info still fade.
  const delays = [];
  const realSetTimeout = p.win.setTimeout;
  p.win.setTimeout = function(f, ms) { delays.push(ms); return realSetTimeout.apply(this, arguments); };
  fn.showToast('Test error', 'x', 'error');
  fn.showToast('Test warning', 'x', 'warn');
  const afterErrors = delays.indexOf(6000) === -1;
  fn.showToast('Test done', 'x', 'success');
  p.win.setTimeout = realSetTimeout;
  check('Errors and warnings stay until closed', afterErrors);
  check('Success messages still fade after 6 seconds', delays.indexOf(6000) !== -1);
  check('No script errors on page 0g', p.pageErrors.length === 0, p.pageErrors.join(' | '));
  p.win.close();
}

// ── Page 0 ───────────────────────────────────────────────────────────────────
async function pageZero() {
  section('FLOW 0 — Generate stops for divisions the scheduler has no logic for (#106)');
  const p = await openPage();
  p.doc.getElementById('pasteBox').value = blockedConfig.divisions.map((d) => d.name + ': ' + d.teams.join(', ')).join('\n');
  p.doc.getElementById('parseBtn').click();
  await tick(100);
  p.doc.getElementById('tab-groups').click();
  await tick(100);
  const notes = Array.from(p.doc.querySelectorAll('#groupsOut .div-blocked')).map((el) => el.textContent);
  check('The Groups tab marks the two divisions it cannot schedule', notes.length === 2 &&
    notes.every((t) => /Generate is blocked for this division/.test(t) && /no playoff plan for this split/.test(t)),
    notes.length + ' notes');
  await until(() => p.requests.some((r) => r.url === '/api/health'), 2000);
  await tick(50);
  p.doc.getElementById('genBtn').click();
  await tick(50);
  const modal = p.doc.getElementById('appConfirmModal');
  const title = p.doc.getElementById('appConfirmTitle').textContent;
  const body = p.doc.getElementById('appConfirmBody').textContent;
  check('Generate shows one message naming both divisions', modal.classList.contains('active') &&
    /2 divisions are not supported/.test(title) &&
    /U14 GIRLS: 9 teams in 3 groups \(3 \+ 3 \+ 3\)/.test(body) &&
    /U16 BOYS: 11 teams in 4 groups \(3 \+ 3 \+ 3 \+ 2\)/.test(body) && !/U12 MIXED/.test(body),
    title);
  check('The message only has OK', p.doc.getElementById('appConfirmCancel').style.display === 'none');
  p.doc.getElementById('appConfirmOk').click();
  await tick(100);
  check('OK closes it and nothing is sent to the server',
    !modal.classList.contains('active') && !p.requests.some((r) => r.url === '/api/generate'));
  check('No schedule is made', !p.win._testExports.getSched().gameDays);
  check('No script errors on page 0', p.pageErrors.length === 0, p.pageErrors.join(' | '));
  p.win.close();
}

// ── Page 0b ──────────────────────────────────────────────────────────────────
// Clicks OK on the dialogs before the solve (shuttle data, group sizes) and
// returns the first dialog whose title starts with "⛔", or null.
async function stopMessage(p, ms) {
  const end = Date.now() + (ms || 1500);
  while (Date.now() < end) {
    const modal = p.doc.getElementById('appConfirmModal');
    if (modal && modal.classList.contains('active')) {
      const title = p.doc.getElementById('appConfirmTitle').textContent;
      if (/^\u26D4/.test(title)) {
        return { title, body: p.doc.getElementById('appConfirmBody').textContent,
          okOnly: p.doc.getElementById('appConfirmCancel').style.display === 'none' };
      }
      p.doc.getElementById('appConfirmOk').click();
    }
    await tick(20);
  }
  return null;
}

async function loadSample(p) {
  p.doc.getElementById('pasteBox').value = config.divisions.map((d) => d.name + ': ' + d.teams.join(', ')).join('\n');
  p.doc.getElementById('parseBtn').click();
  await tick(100);
  config.divisions.forEach((d) => p.win._setManualGroups(d.name, d.manualGroups));
}

function madeBy(p) {
  const el = p.doc.querySelector('#schedOut .made-by');
  return el ? el.textContent : '';
}

async function pageZeroB() {
  section('FLOW 0b — Never silently replaced by the backup scheduler (#48)');
  const p = await openPage();
  await loadSample(p);
  await until(() => p.requests.some((r) => r.url === '/api/health'), 2000);
  await tick(50);
  p.doc.getElementById('genBtn').click();
  await acceptDialogs(p, 400);
  await until(() => p.win._testExports.getSched().gameDays);
  const first = p.win._testExports.getSched();
  check('A schedule from the server says so', madeBy(p) === 'Made by: full scheduler (all rules)', madeBy(p));

  // The settings don't fit: the server answers with no schedule.
  p.routes['/api/generate'] = () => [422, { error: 'RR phase INFEASIBLE. 412 RR games, 380 court-slots open to them (total capacity: 500).',
    status: 'INFEASIBLE', groupGames: 412, groupSlots: 380, unmatchedRules: [] }];
  const sent = p.requests.filter((r) => r.url === '/api/generate').length;
  p.doc.getElementById('genBtn').click();
  let msg = await stopMessage(p);
  check('When the settings don\u2019t fit, one message says so in plain words, with OK only', msg &&
    msg.title === '\u26D4 No schedule was made' &&
    msg.body.indexOf('These settings don\u2019t fit: the group games need 412 court slots, and the venues and days give 380.') >= 0 &&
    msg.body.indexOf('What you can do: add a day, a court or longer venue hours') >= 0 && msg.okOnly,
    msg ? msg.title + ' / ' + msg.body.slice(0, 100) : 'no message');
  check('It says the previous schedule is unchanged', msg && /Your previous schedule is unchanged\./.test(msg.body));
  p.doc.getElementById('appConfirmOk').click();
  await tick(100);
  check('The backup scheduler did not run: the previous schedule is still there',
    p.win._testExports.getSched() === first && madeBy(p) === 'Made by: full scheduler (all rules)' &&
    p.requests.filter((r) => r.url === '/api/generate').length === sent + 1);

  // Enough court slots, but the rules leave no way.
  p.routes['/api/generate'] = () => [422, { error: 'RR phase INFEASIBLE.', status: 'INFEASIBLE', groupGames: 300, groupSlots: 380 }];
  p.doc.getElementById('genBtn').click();
  msg = await stopMessage(p);
  check('With enough court slots, it names the rules instead', msg &&
    msg.body.indexOf('There are 380 court slots for the 300 group games, but the rules') >= 0, msg ? msg.body.slice(0, 120) : 'no message');
  p.doc.getElementById('appConfirmOk').click();
  await tick(50);

  // The solver ran out of time.
  p.routes['/api/generate'] = () => [422, { error: 'RR phase UNKNOWN.', status: 'UNKNOWN' }];
  p.doc.getElementById('genBtn').click();
  msg = await stopMessage(p);
  check('When the solver runs out of time, it says so', msg && msg.title === '\u26D4 No schedule was made: it took too long' &&
    /try again/.test(msg.body), msg ? msg.title : 'no message');
  p.doc.getElementById('appConfirmOk').click();
  await tick(50);

  // A server error with a technical message.
  p.routes['/api/generate'] = () => [500, { error: 'KeyError: <venue>' }];
  p.doc.getElementById('genBtn').click();
  msg = await stopMessage(p);
  check('A server error is shown, escaped, with what to do', msg && msg.title === '\u26D4 No schedule was made' &&
    msg.body.indexOf('The scheduler stopped with an error: KeyError: <venue>') >= 0 &&
    /tell the developer and give them this message/.test(msg.body), msg ? msg.body.slice(0, 100) : 'no message');
  p.doc.getElementById('appConfirmOk').click();
  await tick(50);

  // The connection drops.
  delete p.routes['/api/generate'];
  p.doc.getElementById('genBtn').click();
  msg = await stopMessage(p);
  check('When the server can\u2019t be reached, it says what to do', msg &&
    msg.title === '\u26D4 Can\u2019t reach the scheduler' &&
    msg.body.indexOf('The page could not reach the scheduler server to start Generate. It may have started there all the same.') === 0 &&
    /check the internet connection, then press Try again/.test(msg.body),
    msg ? msg.title + ' / ' + msg.body.slice(0, 120) : 'no message');
  await tick(20);
  check('… with "Try again" and "Close", and Enter tries again (#151)', msg && !msg.okOnly &&
    p.doc.getElementById('appConfirmOk').textContent === 'Try again' &&
    p.doc.getElementById('appConfirmCancel').textContent === 'Close' &&
    p.doc.activeElement === p.doc.getElementById('appConfirmOk'));
  check('Without browser storage it says not to reload the page, and promises nothing after a reload', msg &&
    /Don\u2019t reload this page: this browser could not remember the Generate, so a reload would not offer it again\./.test(msg.body) &&
    !/reloading the page offers/.test(msg.body), msg ? msg.body.slice(-160) : 'no message');
  p.doc.getElementById('appConfirmCancel').click();
  await tick(100);
  check('After every failed Generate the first schedule is still there',
    p.win._testExports.getSched() === first && madeBy(p) === 'Made by: full scheduler (all rules)');

  // Try again sends the same start: the server takes it as the same Generate.
  p.doc.getElementById('genBtn').click();
  msg = await stopMessage(p);
  const lost = p.requests.filter((r) => r.url === '/api/generate').pop();
  p.routes['/api/generate'] = () => [200, plain(savedResult)];
  p.doc.getElementById('appConfirmOk').click();
  await until(() => p.win._testExports.getSched() !== first, 3000);
  const again = p.requests.filter((r) => r.url === '/api/generate').pop();
  check('"Try again" starts the same Generate, and its schedule comes', !!msg && again !== lost &&
    again.query === lost.query && canon(again.body) === canon(lost.body) &&
    !!p.win._testExports.getSched().gameDays && !dialog(p), again ? again.query : 'no request');
  check('No script errors on page 0b', p.pageErrors.length === 0, p.pageErrors.join(' | '));
  p.win.close();

  // The server check at page load fails (a slow start), the server is there at Generate.
  section('FLOW 0c — A failed server check at page load is tried again (#48)');
  const q = await openPage();
  let healthCalls = 0;
  q.routes['/api/health'] = () => { healthCalls++; return [200, { status: 'ok' }]; };
  await loadSample(q);
  // As if the check at page load had failed (a slow start).
  q.win._testExports.setServerAvailable(false);
  q.doc.getElementById('genBtn').click();
  await acceptDialogs(q, 600);
  await until(() => q.win._testExports.getSched().gameDays);
  check('Generate asks the server again and uses the full scheduler',
    healthCalls === 1 && q.requests.some((r) => r.url === '/api/generate') &&
    madeBy(q) === 'Made by: full scheduler (all rules)', healthCalls + ' health checks; ' + madeBy(q));
  check('No script errors on page 0c', q.pageErrors.length === 0, q.pageErrors.join(' | '));
  q.win.close();
}

// ── Page 0d ──────────────────────────────────────────────────────────────────
// The organiser decides when a long solve stops (#47). The server's side is
// played by the test: the progress poll returns the state it sets.
function dialog(p) {
  const modal = p.doc.getElementById('appConfirmModal');
  if (!modal || !modal.classList.contains('active')) return null;
  return { title: p.doc.getElementById('appConfirmTitle').textContent,
    body: p.doc.getElementById('appConfirmBody').textContent,
    ok: p.doc.getElementById('appConfirmOk'), cancel: p.doc.getElementById('appConfirmCancel') };
}
function toastsSaying(p, re) {
  return Array.from(p.doc.querySelectorAll('#toast-stack .toast')).filter((t) => re.test(t.textContent)).length;
}

async function pageZeroD() {
  section('FLOW 0d — A long solve: the organiser decides when it stops (#47)');
  const p = await openPage();
  await loadSample(p);
  await until(() => p.requests.some((r) => r.url === '/api/health'), 2000);
  await tick(50);
  const base = { step: 'group', iteration: 1, elapsed: 30, stepElapsed: 30, found: true, lastBetterAt: 26,
    betterCount: 3, placed: null, total: 108, askAfter: 900, kept: false, keptAt: null, betterSinceKept: 3,
    question: null, withdrawn: 0, stopping: false, cancelled: false };
  let ctl = Object.assign({}, base, { found: false, lastBetterAt: null });
  let answerOk = true;
  const answers = [];
  p.fetchRoutes['/api/progress'] = () => ({ active: true, iteration: 1, max_iterations: 4, phase: 'Phase 1', control: ctl });
  p.fetchRoutes['/api/solve-control'] = (body) => { answers.push(body); return { ok: answerOk, control: ctl }; };
  p.routes['/api/generate'] = () => 'hold';
  p.doc.getElementById('genBtn').click();
  await acceptDialogs(p, 400);
  const gen = p.requests.filter((r) => r.url === '/api/generate').pop();
  const run = gen ? new URLSearchParams(gen.query).get('run') : '';
  check('Generate is waiting for the server', p.held.length === 1 && run.length > 6);
  const stepLine = () => { const el = p.doc.querySelector('#genBtn .solve-step-line'); return el ? el.textContent : ''; };
  await until(() => /no schedule yet/.test(stepLine()), 4000);
  const useBtn = p.doc.getElementById('_useBestBtn');
  check('Before any schedule: "no schedule yet", and no "Use the best so far"',
    stepLine() === 'Step 1 of 2: group games · no schedule yet' && useBtn && useBtn.style.display === 'none', stepLine());
  ctl = Object.assign({}, base);
  await until(() => /best so far/.test(stepLine()), 4000);
  check('The progress line says which step runs and when the best schedule was found',
    stepLine() === 'Step 1 of 2: group games \u00b7 best so far found at 26s', stepLine());
  check('The polls name this Generate', p.fetches.some((f) => f.url === '/api/progress' && f.query === 'run=' + run));
  check('"Use the best so far" is shown once there is a schedule', useBtn && useBtn.style.display !== 'none');

  // 15 quiet minutes: the question.
  ctl = Object.assign({}, base, { elapsed: 1900, lastBetterAt: 984, question: { id: 1, kind: 'quiet' } });
  await until(() => dialog(p), 4000);
  let d = dialog(p);
  check('After 15 quiet minutes the page asks', d && d.title === 'Group games: no better schedule for 15 minutes', d ? d.title : 'no dialog');
  check('It says how long it ran and when the best schedule came', d &&
    d.body.indexOf('Running for 32 minutes. The best schedule so far was found after 16 minutes. All 108 group games are placed.') === 0,
    d ? d.body.slice(0, 140) : '');
  check('It says what happens if nobody answers', d && /If you don\u2019t answer, it keeps going and ends this step by itself after 50 minutes\./.test(d.body));
  check('Its buttons: "Use it, go on to the playoffs" and "Keep improving 15 minutes"', d &&
    d.ok.textContent === 'Use it, go on to the playoffs' && d.cancel.textContent === 'Keep improving 15 minutes' &&
    d.cancel.style.display !== 'none');
  await tick(20);
  check('Enter keeps improving: the safe button has the focus', p.doc.activeElement === d.cancel);
  // The server takes a moment to take the answer: meanwhile a poll still shows the question.
  const quick = p.fetchRoutes['/api/solve-control'];
  p.fetchRoutes['/api/solve-control'] = (body) => {
    answers.push(body);
    return new Promise((res) => setTimeout(() => {
      ctl = Object.assign({}, ctl, { question: null, kept: true, keptAt: 1900, betterSinceKept: 0 });
      res({ json: () => Promise.resolve({ ok: true, control: ctl }) });
    }, 2600));
  };
  d.cancel.click();
  await until(() => answers.length === 1, 2000);
  check('"Keep improving" tells the server', answers[0] && answers[0].run === run && answers[0].action === 'keep' &&
    answers[0].question === 1, JSON.stringify(answers[0]));
  await tick(2300);
  check('The answered question does not come back while the server takes the answer', !dialog(p));
  await tick(500);
  p.fetchRoutes['/api/solve-control'] = quick;

  // 15 minutes later: asked again, and told what happened.
  ctl = Object.assign({}, ctl, { elapsed: 2800, question: { id: 2, kind: 'again' } });
  await until(() => dialog(p), 4000);
  d = dialog(p);
  check('15 minutes later it asks again and says nothing better came', d && d.title === 'Group games: no better schedule' &&
    d.body.indexOf('In the 15 minutes since you chose to keep improving, it found no better schedule.') === 0,
    d ? d.title + ' / ' + d.body.slice(0, 90) : 'no dialog');

  // A better schedule turns up while the question is open.
  ctl = Object.assign({}, ctl, { question: null, withdrawn: 1, betterSinceKept: 2, lastBetterAt: 2810 });
  await until(() => !dialog(p), 4000);
  check('A better schedule withdraws the question, and a note says why', !dialog(p) &&
    toastsSaying(p, /A better schedule turned up/) === 1);
  ctl = Object.assign({}, ctl, { elapsed: 3700, question: { id: 3, kind: 'again' } });
  await until(() => dialog(p), 4000);
  d = dialog(p);
  check('The next question says a better schedule was found', d && d.title === 'Group games: found a better schedule' &&
    /it found a better schedule 2 times\./.test(d.body), d ? d.title : 'no dialog');
  ctl = Object.assign({}, ctl, { question: null, stopping: true });
  d.ok.click();
  await until(() => answers.length === 2, 2000);
  check('"Use it" tells the server', answers[1].action === 'use' && answers[1].question === 3, JSON.stringify(answers[1]));
  await tick(2300);
  check('While it stops, the progress line says so and the button is hidden',
    /stopping/.test(stepLine()) && useBtn.style.display === 'none', stepLine());

  // The playoffs: the progress-bar button.
  ctl = Object.assign({}, base, { step: 'playoffs', elapsed: 3760, stepElapsed: 40, lastBetterAt: 3750, placed: 70, total: 74 });
  await until(() => /Step 2 of 2/.test(stepLine()), 4000);
  check('The progress line counts the playoff games placed',
    stepLine() === 'Step 2 of 2: playoffs \u00b7 70 of 74 placed, best so far found at 62m 30s', stepLine());
  useBtn.click();
  d = dialog(p);
  check('"Use the best so far" asks first, and Enter keeps improving', d && d.title === 'Use the best schedule so far?' &&
    /stops and shows the best schedule/.test(d.body));
  check('Before all playoff games are placed, it says how many would be left out',
    d && /Only 70 of 74 playoff games are placed so far\. The other 4 would be listed as not placed\./.test(d.body),
    d ? d.body : '');
  d.ok.click();
  await until(() => answers.length === 3, 2000);
  check('It tells the server, with no question', answers[2].action === 'use' && !('question' in answers[2]));

  // A playoff question, answered too late.
  ctl = Object.assign({}, ctl, { elapsed: 4700, question: { id: 4, kind: 'quiet' } });
  await until(() => dialog(p), 4000);
  d = dialog(p);
  check('The playoff question offers "Use this schedule" and counts the games',
    d && d.title === 'Playoffs: no better schedule for 15 minutes' && d.ok.textContent === 'Use this schedule' &&
    /70 of 74 playoff games are placed; the others would be listed as not placed\./.test(d.body), d ? d.title : '');
  answerOk = false;
  ctl = Object.assign({}, ctl, { question: null });
  d.ok.click();
  await until(() => toastsSaying(p, /The scheduler kept going/) === 1, 2000);
  check('An answer that came too late says the scheduler kept going', toastsSaying(p, /The scheduler kept going/) === 1);
  answerOk = true;

  // The schedule arrives while a question is open: the question goes.
  ctl = Object.assign({}, ctl, { elapsed: 5600, question: { id: 5, kind: 'quiet' } });
  await until(() => dialog(p), 4000);
  p.release(200, plain(savedResult));
  await until(() => p.win._testExports.getSched().gameDays);
  await tick(50);
  check('When the schedule arrives, the question closes and the buttons go',
    !dialog(p) && !p.doc.getElementById('_useBestBtn') && !p.doc.getElementById('_cancelGenBtn'));
  const first = p.win._testExports.getSched();

  // Cancel stops the server too. (A new Generate has no question yet: the
  // page polls at once, so the server's state is set first.)
  ctl = Object.assign({}, base);
  p.doc.getElementById('genBtn').click();
  await acceptDialogs(p, 400);
  const run2 = new URLSearchParams(p.requests.filter((r) => r.url === '/api/generate').pop().query).get('run');
  check('Each Generate has its own name', run2 && run2 !== run);
  p.doc.getElementById('_cancelGenBtn').click();
  d = dialog(p);
  d.ok.click();
  await until(() => answers.length === 5, 2000);
  check('Cancel tells the server to stop', answers[4] && answers[4].action === 'cancel' && answers[4].run === run2,
    JSON.stringify(answers[4]));
  check('After Cancel the schedule is unchanged', p.win._testExports.getSched() === first);
  p.held.length = 0;

  // Cancelled from somewhere else (another tab): plain words, not a server error.
  p.routes['/api/generate'] = () => [422, { error: 'Generate was cancelled.', status: 'CANCELLED', cancelled: true }];
  p.doc.getElementById('genBtn').click();
  const elsewhere = await stopMessage(p);
  check('A Generate cancelled elsewhere says so in plain words', elsewhere &&
    elsewhere.title === '⛔ No schedule was made: Generate was cancelled', elsewhere ? elsewhere.title : 'no message');
  p.doc.getElementById('appConfirmOk').click();
  await tick(50);

  // Stopped before any schedule was found.
  p.routes['/api/generate'] = () => [422, { error: 'RR phase UNKNOWN.', status: 'UNKNOWN', stoppedByUser: true,
    groupGames: 108, groupSlots: 120 }];
  p.doc.getElementById('genBtn').click();
  const msg = await stopMessage(p);
  check('Stopped before a schedule was found: it says so, with the numbers', msg &&
    msg.title === '\u26D4 No schedule was made: you stopped it' &&
    msg.body.indexOf('You stopped the scheduler before it found a schedule. There are 120 court slots open to the 108 group games.') >= 0 &&
    /Your previous schedule is unchanged\./.test(msg.body) && msg.okOnly, msg ? msg.body.slice(0, 140) : 'no message');
  p.doc.getElementById('appConfirmOk').click();
  await tick(50);

  // The tab sleeps in the background (its timers stop) while the server works on:
  // waking up is not a lost connection.
  p.win._testExports.setSolveSilenceMs(1500);
  p.routes['/api/generate'] = () => 'hold';
  p.fetchRoutes['/api/progress'] = () => ({ active: true, control: Object.assign({}, base) });
  p.doc.getElementById('genBtn').click();
  await acceptDialogs(p, 400);
  const realNow = p.win.Date.now.bind(p.win.Date);
  p.win.Date.now = () => realNow() + 10 * 60 * 1000;      // ten minutes asleep
  await tick(2500);
  check('A tab that slept in the background does not report a lost connection',
    !dialog(p) && p.held.length === 1 && !!p.doc.getElementById('_cancelGenBtn'));
  p.win.Date.now = realNow;
  p.release(200, plain(savedResult));
  await until(() => !p.doc.getElementById('_cancelGenBtn'), 5000);
  await tick(50);

  // The server goes silent.
  let silentServer = true;
  p.fetchRoutes['/api/progress'] = () => (silentServer ? new Promise(() => {}) : { active: true, control: Object.assign({}, base) });
  p.routes['/api/generate'] = () => 'hold';
  const beforeSilent = p.win._testExports.getSched();
  p.doc.getElementById('genBtn').click();
  const silent = await stopMessage(p, 5000);
  check('When the server stops answering, the page says so instead of waiting forever', silent &&
    silent.title === '\u26D4 Can\u2019t reach the scheduler' && /has not answered for 1 minute\./.test(silent.body),
    silent ? silent.body.slice(0, 100) : 'no message');
  await tick(20);
  check('… it says the Generate may still run there, and Enter tries again (#151)', silent &&
    /Your Generate may still be running there\./.test(silent.body) && !silent.okOnly &&
    p.doc.activeElement === p.doc.getElementById('appConfirmOk') && p.doc.getElementById('appConfirmOk').textContent === 'Try again');
  check('While the message is open the page waits for nothing', !p.doc.getElementById('_cancelGenBtn'));
  // The server answers again: Try again goes back to following the same Generate.
  silentServer = false;
  p.win._testExports.setSolveSilenceMs(3 * 60 * 1000);   // longer than a poll again
  const pollsBefore = p.fetches.filter((f) => f.url === '/api/progress').length;
  p.doc.getElementById('appConfirmOk').click();
  await until(() => p.fetches.filter((f) => f.url === '/api/progress').length > pollsBefore, 3000);
  const resumed = p.fetches.filter((f) => f.url === '/api/progress').pop();
  check('"Try again" follows the same Generate again (#151)', !!p.doc.getElementById('_cancelGenBtn') &&
    p.held.length === 1 && resumed.query === 'run=' + encodeURIComponent(p.held[0].run) && !dialog(p),
    resumed ? resumed.query : 'no poll');
  p.release(200, plain(savedResult));
  await until(() => !p.doc.getElementById('_cancelGenBtn'), 5000);
  await tick(50);
  check('… and its schedule comes as usual', !dialog(p) && p.win._testExports.getSched() !== beforeSilent &&
    !!p.win._testExports.getSched().gameDays);
  check('No script errors on page 0d', p.pageErrors.length === 0, p.pageErrors.join(' | '));
  p.win.close();
}

async function pageZeroE() {
  section('FLOW 0e — Progress you can see, on every tab and from another browser tab (#54)');
  const p = await openPage();
  // A browser that can show pop-up notifications; the organiser has not chosen yet.
  const popups = [];
  let permission = 'default', asked = 0;
  function FakeNotification(title, opts) { popups.push({ title, body: opts && opts.body }); this.close = function() {}; }
  Object.defineProperty(FakeNotification, 'permission', { get: () => permission });
  FakeNotification.requestPermission = () => { asked++; permission = 'granted'; return Promise.resolve('granted'); };
  p.win.Notification = FakeNotification;
  // Where the organiser is looking: this page, or another browser tab.
  let away = false;
  Object.defineProperty(p.doc, 'hidden', { configurable: true, get: () => away });
  p.doc.hasFocus = () => !away;
  const comeBack = () => { away = false; p.doc.dispatchEvent(new p.win.Event('visibilitychange')); };
  const NORMAL = 'Euro Youth Basketball Cup - Scheduler';
  const bar = p.doc.getElementById('solveBar');
  const barShown = () => !!bar && bar.style.display !== 'none';
  const barText = () => p.doc.getElementById('solveBarText').textContent;
  const genText = () => p.doc.getElementById('genBtn').textContent;
  const leaving = () => { const e = new p.win.Event('beforeunload', { cancelable: true }); p.win.dispatchEvent(e); return e.defaultPrevented; };

  await loadSample(p);
  await until(() => p.requests.some((r) => r.url === '/api/health'), 2000);
  await tick(50);
  check('Before Generate: no bar, the usual title, and closing the page asks nothing',
    !barShown() && p.doc.title === NORMAL && !leaving(), p.doc.title);
  const base = { step: 'group', iteration: 1, elapsed: 30, stepElapsed: 30, found: true, lastBetterAt: 26,
    betterCount: 3, placed: null, total: 108, askAfter: 900, kept: false, keptAt: null, betterSinceKept: 3,
    question: null, withdrawn: 0, stopping: false, cancelled: false };
  let ctl = Object.assign({}, base);
  const answers = [];
  p.fetchRoutes['/api/progress'] = () => ({ active: true, control: ctl });
  p.fetchRoutes['/api/solve-control'] = (body) => { answers.push(body); return { ok: true, control: ctl }; };
  p.routes['/api/generate'] = () => 'hold';
  p.doc.getElementById('genBtn').click();
  await acceptDialogs(p, 400);
  await until(() => /best so far found at 26s/.test(genText()), 4000);
  // The Generate button is on the Groups tab, so Setup shows the bar too (#151).
  check('On Setup the bar shows that Generate runs', barShown() && /OPTIMIZING SCHEDULE/.test(genText()));

  // 1. On every tab, the bar shows that Generate runs.
  const shownOn = ['setup', 'groups', 'schedule', 'standings', 'bracket'].filter((t) => {
    p.doc.getElementById('tab-' + t).click();
    return barShown();
  });
  check('Every tab shows the bar, Setup included', shownOn.length === 5, shownOn.join(', '));
  await tick(1100);
  check('It shows the same progress as the Generate button',
    /^⏳ Generating · \d+s · Step 1 of 2: group games · best so far found at 26s$/.test(barText()), barText());
  check('… with "Use the best so far" and "Cancel"', p.doc.getElementById('solveBarUse').style.display !== 'none' &&
    p.doc.getElementById('solveBarCancel').style.display !== 'none');
  // Between the solver's steps the Generate button shows only the phase: so does the bar.
  p.fetchRoutes['/api/progress'] = () => ({ active: true, iteration: 1, max_iterations: 4,
    phase: 'Phase 2: placing 74 PO games...', control: Object.assign({}, base, { step: null, found: false }) });
  await until(() => /Phase 2: placing 74 PO games/.test(barText()), 5000);
  check('Between steps the bar shows the phase, as the Generate button does',
    /^⏳ Generating · \d+s · Iteration 1\/4 • Phase 2: placing 74 PO games\.\.\.$/.test(barText()) &&
      /Phase 2: placing 74 PO games/.test(genText()), barText());
  p.fetchRoutes['/api/progress'] = () => ({ active: true, control: ctl });
  await until(() => /best so far found at 26s$/.test(barText()), 5000);
  p.doc.getElementById('tab-setup').click();
  check('Back on Setup the bar still shows', barShown());
  p.doc.getElementById('tab-schedule').click();
  // 2. Changes made now are not in this schedule.
  check('The bar says changes made now are not in this schedule, and to keep the page open',
    p.doc.querySelector('#solveBar .solve-bar-note').firstChild.textContent ===
      'Changes you make now are not in this schedule. Keep this page open.');
  check('The browser tab title says it runs', /^⏳ \d+s · EYBC Scheduler$/.test(p.doc.title), p.doc.title);
  // The bar's buttons ask the same questions as the Generate button's.
  p.doc.getElementById('solveBarUse').click();
  let d = dialog(p);
  check('The bar’s "Use the best so far" asks first, as the Generate button’s does',
    d && d.title === 'Use the best schedule so far?', d ? d.title : 'no dialog');
  d.cancel.click();
  p.doc.getElementById('solveBarCancel').click();
  d = dialog(p);
  check('The bar’s "Cancel" asks first too', d && d.title === 'Cancel generation?', d ? d.title : 'no dialog');
  d.cancel.click();
  await tick(20);
  check('Nothing was sent to the server for either', answers.length === 0, JSON.stringify(answers));

  // 3. "Notify me": the browser asks once; the page never asks by itself.
  const notify = p.doc.getElementById('solveBarNotify');
  check('The page has not asked for notifications by itself', asked === 0 && notify.textContent === '🔔 Notify me');
  notify.click();
  await tick(20);
  check('"Notify me" lets the browser ask, once', asked === 1 && /^🔔 Notifications on/.test(notify.textContent), notify.textContent);

  // 3. The organiser works in another browser tab; the question comes.
  away = true;
  ctl = Object.assign({}, base, { elapsed: 1900, lastBetterAt: 984, question: { id: 1, kind: 'quiet' } });
  await until(() => dialog(p), 4000);
  d = dialog(p);
  check('A waiting question shows in the browser tab title', p.doc.title === '❓ Your answer is needed · EYBC Scheduler', p.doc.title);
  check('… and as a pop-up', popups.length === 1 && popups[0].title === 'The scheduler is asking you a question' &&
    popups[0].body === (d && d.title), JSON.stringify(popups));
  ctl = Object.assign({}, ctl, { question: null, kept: true });
  d.cancel.click();
  await until(() => /^⏳/.test(p.doc.title), 3000);
  check('Once answered, the title shows the time again', /^⏳ \d+[sm] · EYBC Scheduler$/.test(p.doc.title), p.doc.title);

  // 4. Closing the page during Generate asks first.
  check('Closing or reloading the page during Generate asks first', leaving());

  // 5. The schedule arrives while the organiser is away.
  p.release(200, plain(savedResult));
  await until(() => p.win._testExports.getSched().gameDays);
  await tick(50);
  check('The schedule is ready: the title says so', p.doc.title === '✅ Schedule ready · EYBC Scheduler', p.doc.title);
  check('… and a pop-up says so', popups.length === 2 && popups[1].title === 'Schedule ready');
  check('The bar is gone and closing the page asks nothing', !barShown() && !leaving());
  comeBack();
  check('Coming back to the page puts the usual title back', p.doc.title === NORMAL, p.doc.title);

  // No schedule while away: the title says so too.
  p.routes['/api/generate'] = () => [422, { error: 'RR phase INFEASIBLE.', status: 'INFEASIBLE', groupGames: 108, groupSlots: 90 }];
  away = true;
  p.doc.getElementById('genBtn').click();
  const msg = await stopMessage(p);
  check('No schedule while away: the title and a pop-up say so', !!msg && p.doc.title === '⚠️ No schedule · EYBC Scheduler' &&
    popups.length === 3 && popups[2].title === 'No schedule was made', p.doc.title);
  p.doc.getElementById('appConfirmOk').click();
  comeBack();
  check('… until the organiser comes back', p.doc.title === NORMAL, p.doc.title);

  // An organiser who is looking gets no pop-up, and the title stays the usual one.
  p.routes['/api/generate'] = () => [200, plain(savedResult)];
  p.doc.getElementById('genBtn').click();
  await acceptDialogs(p, 400);
  await until(() => !p.doc.getElementById('_cancelGenBtn'), 3000);
  await tick(50);
  check('A schedule that arrives while the organiser looks: no pop-up, the usual title',
    popups.length === 3 && p.doc.title === NORMAL, p.doc.title);

  // Cancel: no outcome in the title.
  p.routes['/api/generate'] = () => 'hold';
  p.doc.getElementById('genBtn').click();
  await acceptDialogs(p, 400);
  away = true;
  p.doc.getElementById('tab-groups').click();
  p.doc.getElementById('solveBarCancel').click();
  d = dialog(p);
  d.ok.click();
  await tick(50);
  check('After Cancel: no bar, the usual title, no pop-up', !barShown() && p.doc.title === NORMAL && popups.length === 3, p.doc.title);
  p.held.length = 0;
  away = false;
  check('No script errors on page 0e', p.pageErrors.length === 0, p.pageErrors.join(' | '));
  p.win.close();
}

// ── Page 0i ──────────────────────────────────────────────────────────────────
// A Generate is never lost (#151). The server runs each Generate as a job;
// the page follows it and keeps it in the browser's storage until its answer
// is shown, so a reload (as Chrome does to a tab left in the background)
// offers it again. A reload is played by closing the page and opening a new
// one on the same storage and the same server.
const KEPT_KEY = 'ebs.activeRun';
function lastStart(p) {
  const r = p.requests.filter((x) => x.url === '/api/generate').pop();
  return r ? { run: new URLSearchParams(r.query).get('run'), query: r.query, body: plain(r.body) } : null;
}
// Clicks OK on the dialogs before the solve until one whose title matches re opens.
async function dialogTitled(p, re, ms) {
  const end = Date.now() + (ms || 3000);
  while (Date.now() < end) {
    const d = dialog(p);
    if (d && re.test(d.title)) return d;
    if (d) d.ok.click();
    await tick(20);
  }
  return null;
}
const ruleState = (p) => { const b = p.doc.getElementById('ruleCheckBox'); return b ? b.getAttribute('data-state') : 'no box'; };
const activeTab = (p) => { const el = p.doc.querySelector('.page.active'); return el ? el.id : ''; };
// A button turned red: it throws work away (#151).
const isRed = (btn) => !!btn && /c53030|197, 48, 48/.test(btn.style.background || btn.style.backgroundColor || '');
const startsOf = (p) => p.requests.filter((r) => r.url === '/api/generate').length;
// Clicks OK on every dialog for ms, and gives their titles.
async function acceptDialogTitles(p, ms) {
  const titles = [];
  const end = Date.now() + (ms || 300);
  while (Date.now() < end) {
    const d = dialog(p);
    if (d) { titles.push(d.title); d.ok.click(); }
    await tick(20);
  }
  return titles;
}

async function pageZeroI() {
  section('FLOW 0i — A Generate is never lost: dropped connection or page reload (#151)');
  const storage = memoryStorage();
  const jobs = {};
  const base = { step: 'group', iteration: 1, elapsed: 30, stepElapsed: 30, found: true, lastBetterAt: 26,
    betterCount: 3, placed: null, total: 108, askAfter: 900, kept: false, keptAt: null, betterSinceKept: 3,
    question: null, withdrawn: 0, stopping: false, cancelled: false };
  const answers = [];
  const pages = [];
  async function open(opts) {
    const p = await openPage(Object.assign({ storage, jobs }, opts || {}));
    pages.push(p);
    p.fetchRoutes['/api/progress'] = () => ({ active: true, control: Object.assign({}, base) });
    p.fetchRoutes['/api/solve-control'] = (body) => { answers.push(body); return { ok: true, control: base }; };
    return p;
  }
  // Generate, with the solve held on the server until the test ends it.
  async function startHeld(p) {
    p.routes['/api/generate'] = () => 'hold';
    p.doc.getElementById('genBtn').click();
    await acceptDialogs(p, 400);
    await until(() => !!p.doc.getElementById('_cancelGenBtn'), 2000);
    return lastStart(p);
  }
  async function reload(p) {
    p.win.close();
    return open();
  }
  let p = await open();
  const fn = () => p.win._testExports;
  await loadSample(p);
  await until(() => p.requests.some((r) => r.url === '/api/health'), 2000);
  await tick(50);
  check('"09:26" for a time today, with the day for another day',
    /^\d\d:\d\d$/.test(fn().clockTime(Date.now())) && /^\d\d:\d\d on \d{1,2} [A-Z][a-z]{2}$/.test(fn().clockTime(Date.now() - 3 * 86400000)),
    fn().clockTime(Date.now() - 3 * 86400000));

  // 1. Start, follow, done: the schedule arrives as before.
  let start = await startHeld(p);
  const firstStart = start;
  let kept = fn().keptRun();
  check('Generate starts a job on the server and follows it', !!start && /^run=r[0-9a-z]{6,}&job=1$/.test(start.query) &&
    !!jobs[start.run] && fn().followedRun() === start.run, start ? start.query : 'no start');
  const savedSetup = plain(fn().buildSnapshot());
  ['sched', 'unscheduledGames', 'ruleCheck', 'engine'].forEach((k) => { delete savedSetup[k]; });
  check('The run is kept in the browser with the setup Save JSON would keep, without the schedule', !!kept &&
    kept.run === start.run && kept.startedAt === jobs[start.run].startedAt && kept.acknowledged === true &&
    kept.checkedSetupKey === fn().setupKey() && canon(kept.snapshot) === canon(savedSetup),
    kept ? Object.keys(kept.snapshot).join(',') : 'nothing kept');
  p.finish(start.run, 200, plain(savedResult));
  await until(() => fn().getSched().gameDays, 5000);
  await tick(50);
  check('When the server says it is done, the page takes the schedule exactly as before',
    canon(plain(fn().getSched())) === canon(savedResult.sched) && madeBy(p) === 'Made by: full scheduler (all rules)' &&
    ruleState(p) === 'checked', ruleState(p));
  check('Once the schedule is shown, the run is no longer kept, and the page follows nothing',
    fn().keptRun() === null && storage.getItem(KEPT_KEY) === null && fn().followedRun() === null);
  // A page that already shows a schedule is not offered a kept Generate: following would replace it.
  jobs.rother02 = { run: 'rother02', startedAt: Date.now(), endedAt: null, answer: null };
  storage.setItem(KEPT_KEY, JSON.stringify(Object.assign({}, kept, { run: 'rother02' })));
  fn().offerKeptRun();
  await tick(300);
  check('A page that already shows a schedule is not offered a kept Generate', !dialog(p) &&
    !!fn().keptRun() && fn().keptRun().run === 'rother02' && !p.fetches.some((f) => f.query === 'run=rother02'));
  storage.removeItem(KEPT_KEY);

  // 2. A reload while it runs: "still running", Enter follows it.
  start = await startHeld(p);
  const doneBefore = fn().venueDefaultsDone();
  p = await reload(p);
  let d = await until(() => dialog(p), 3000) && dialog(p);
  check('After a reload the page says the Generate is still running', d &&
    d.title === 'A Generate you started at ' + fn().clockTime(jobs[start.run].startedAt) + ' is still running' &&
    d.body.indexOf('Following it brings back the setup it was started with, then shows its progress as before.') === 0,
    d ? d.title : 'no dialog');
  await tick(20);
  check('… with "Follow it" and "Stop it", and Enter follows it', d && d.ok.textContent === 'Follow it' &&
    d.cancel.textContent === 'Stop it' && d.cancel.style.display !== 'none' && p.doc.activeElement === d.ok);
  check('… where "Stop it" is red: it throws the work away', d && isRed(d.cancel) && !isRed(d.ok));
  check('The kept run keeps the divisions already given their default venue rule (#52)', doneBefore.length > 0 &&
    canon((fn().keptRun().venueDefaultsDone || []).slice().sort()) === canon(doneBefore), doneBefore.join(', '));
  p.doc.getElementById('maxGPD').value = '1';   // the reloaded page has a setup of its own
  check('The reloaded page has another setup', canon(setupData(fn().buildSolverConfig())) !== canon(setupData(start.body)));
  const tabBefore = activeTab(p);
  base.withdrawn = 1;   // a question was withdrawn before the reload
  d.ok.click();
  await tick(100);
  check('"Follow it" brings back the setup Generate was started with',
    canon(setupData(fn().buildSolverConfig())) === canon(setupData(start.body)),
    firstDiff(setupData(start.body), setupData(fn().buildSolverConfig())) || '');
  check('… on the tab the organiser is on, with no message about a loaded file', tabBefore === 'page-setup' &&
    activeTab(p) === tabBefore && toastsSaying(p, /loaded file|cleaned up/i) === 0 &&
    doneBefore.every((n) => fn().venueDefaultsDone().indexOf(n) >= 0), activeTab(p));
  check('… and no warning: the setup came back, with the Schedule tab empty until the schedule comes',
    toastsSaying(p, /could not be brought back/) === 0 &&
    /Set up your tournament and generate a schedule/.test(p.doc.getElementById('schedOut').textContent));
  check('… and follows that Generate, without starting another', fn().followedRun() === start.run &&
    !!p.doc.getElementById('_cancelGenBtn') && !p.requests.some((r) => r.url === '/api/generate') &&
    p.fetches.some((f) => f.url === '/api/progress' && f.query === 'run=' + start.run));
  await until(() => p.doc.getElementById('solveBar').style.display !== 'none', 2500);
  check('… and the progress bar shows it on Setup, where a reload opens the page',
    activeTab(p) === 'page-setup' && p.doc.getElementById('solveBar').style.display !== 'none');
  check('A question withdrawn before the reload is not announced again', toastsSaying(p, /A better schedule turned up/) === 0);
  base.withdrawn = 2;
  await until(() => toastsSaying(p, /A better schedule turned up/) === 1, 3000);
  check('… one withdrawn after it is', toastsSaying(p, /A better schedule turned up/) === 1);
  base.withdrawn = 0;
  p.finish(start.run, 200, plain(savedResult));
  await until(() => fn().getSched().gameDays, 5000);
  await tick(50);
  check('Its schedule comes, and the rule check says it matches the setup on screen',
    canon(plain(fn().getSched())) === canon(savedResult.sched) && ruleState(p) === 'checked' && fn().keptRun() === null,
    ruleState(p));

  // 3. It finished while the page was closed: Enter shows it.
  start = await startHeld(p);
  p.win.close();
  p.finish(start.run, 200, plain(savedResult));
  p = await open();
  d = await until(() => dialog(p), 3000) && dialog(p);
  check('After a reload, a Generate that finished meanwhile is offered', d &&
    d.title === 'A Generate you started at ' + fn().clockTime(jobs[start.run].startedAt) + ' has finished' &&
    d.body.indexOf('It finished while the page was closed. Showing it brings back the setup it was made with, and its schedule.') === 0,
    d ? d.title : 'no dialog');
  await tick(20);
  check('… with "Show the schedule" and "Discard it": Discard is red and never the default', d &&
    d.ok.textContent === 'Show the schedule' && d.cancel.textContent === 'Discard it' && p.doc.activeElement === d.ok &&
    isRed(d.cancel) && !isRed(d.ok));
  check('Nothing is taken before the organiser answers', !p.requests.some((r) => r.url === '/api/generate/result'));
  d.ok.click();
  await until(() => fn().getSched().gameDays, 3000);
  await tick(50);
  check('"Show the schedule" brings back its setup and its schedule',
    canon(setupData(fn().buildSolverConfig())) === canon(setupData(start.body)) &&
    canon(plain(fn().getSched())) === canon(savedResult.sched) && ruleState(p) === 'checked' && fn().keptRun() === null &&
    toastsSaying(p, /could not be brought back/) === 0, ruleState(p));

  // 4. Discard it: asked a second time, where Enter keeps it.
  start = await startHeld(p);
  p.win.close();
  p.finish(start.run, 200, plain(savedResult));
  p = await open();
  d = await until(() => dialog(p), 3000) && dialog(p);
  const finishedAt = fn().clockTime(jobs[start.run].startedAt);
  if (d) d.cancel.click();
  await tick(50);
  d = dialog(p);
  check('"Discard it" asks a second time, and says the schedule can\u2019t be brought back', d &&
    d.title === 'Discard the schedule of the Generate you started at ' + finishedAt + '?' &&
    d.body === 'That schedule is not shown, and it can\u2019t be brought back afterwards.' &&
    d.ok.textContent === 'Discard it' && d.cancel.textContent === 'Keep it' && isRed(d.ok), d ? d.title : 'no dialog');
  await tick(20);
  check('… where Enter keeps it', d && p.doc.activeElement === d.cancel && !!fn().keptRun());
  if (d) d.cancel.click();
  await tick(50);
  d = dialog(p);
  check('"Keep it" goes back to the first question, and keeps the run', d && / has finished$/.test(d.title) &&
    !!fn().keptRun(), d ? d.title : 'no dialog');
  if (d) d.cancel.click();
  await tick(50);
  d = dialog(p);
  if (d) d.ok.click();   // "Discard it", the second time
  await tick(100);
  check('Discarding it forgets the run and leaves the page as it is', !!d && !fn().getSched().gameDays &&
    fn().keptRun() === null && !p.requests.some((r) => r.url === '/api/generate/result') && !dialog(p));

  // 5. Stop it: asked a second time, where Enter keeps it running.
  await loadSample(p);
  start = await startHeld(p);
  p = await reload(p);
  d = await until(() => dialog(p), 3000) && dialog(p);
  const runningAt = fn().clockTime(jobs[start.run].startedAt);
  if (d) d.cancel.click();
  await tick(50);
  d = dialog(p);
  check('"Stop it" asks a second time, and says its work is lost', d &&
    d.title === 'Stop the Generate you started at ' + runningAt + '?' &&
    d.body === 'It stops, and no schedule is made from it. The work it has done so far is lost.' &&
    d.ok.textContent === 'Stop it' && d.cancel.textContent === 'Keep it running' && isRed(d.ok), d ? d.title : 'no dialog');
  await tick(20);
  check('… where Enter keeps it running', d && p.doc.activeElement === d.cancel && !answers.some((a) => a.run === start.run));
  if (d) d.cancel.click();
  await tick(50);
  d = dialog(p);
  check('"Keep it running" goes back to the first question', d && / is still running$/.test(d.title) && !fn().followedRun(),
    d ? d.title : 'no dialog');
  // The server can't be told: the run stays kept.
  p.fetchRoutes['/api/solve-control'] = () => Promise.reject(new Error('no answer'));
  if (d) d.cancel.click();
  await tick(50);
  if (dialog(p)) dialog(p).ok.click();
  await until(() => toastsSaying(p, /could not be stopped/) === 1, 2000);
  check('When the server can\u2019t be told to stop it, the run stays kept, and the page says so',
    toastsSaying(p, /could not be stopped: it may still be running\. Reloading the page, or pressing Generate, offers it again\./) === 1 &&
    !!fn().keptRun() && fn().keptRun().run === start.run);
  p = await reload(p);
  d = await until(() => dialog(p), 3000) && dialog(p);
  const setupBefore = plain(fn().buildSolverConfig());
  if (d) d.cancel.click();
  await tick(50);
  if (dialog(p)) dialog(p).ok.click();   // "Stop it", the second time
  await until(() => toastsSaying(p, /Generate stopped/) === 1, 2000);
  check('"Stop it" tells the server to stop that Generate', answers.some((a) => a.run === start.run && a.action === 'cancel'),
    JSON.stringify(answers[answers.length - 1]));
  check('… forgets it, leaves the page as it is, and says so', fn().keptRun() === null && !fn().followedRun() &&
    canon(plain(fn().buildSolverConfig())) === canon(setupBefore) &&
    toastsSaying(p, /was stopped\. No schedule was made from it\./) === 1);

  // 6. The server restarted (a new release) while the page was closed.
  await loadSample(p);
  start = await startHeld(p);
  const lostAt = jobs[start.run].startedAt;
  p.win.close();
  delete jobs[start.run];
  p = await open();
  let msg = await stopMessage(p, 3000);
  check('After a reload, a Generate the server no longer knows: one plain message, OK only', msg &&
    msg.title === '\u26D4 The Generate was lost' && msg.okOnly &&
    msg.body.indexOf('The scheduler has no record of the Generate started at ' + fn().clockTime(lostAt) + '.') === 0 &&
    /restarted since \(after a new release, for example\)/.test(msg.body) &&
    /or it ended more than a day ago: the scheduler keeps an answer for a day, and only the 5 newest\./.test(msg.body),
    msg ? msg.title + ' / ' + msg.body.slice(0, 90) : 'no message');
  check('… and the run is forgotten', fn().keptRun() === null);
  if (msg) p.doc.getElementById('appConfirmOk').click();
  await tick(50);

  // 6b. It ended with no schedule while the page was closed: "has ended", Enter says why.
  await loadSample(p);
  start = await startHeld(p);
  p.win.close();
  p.finish(start.run, 422, { error: 'RR phase INFEASIBLE.', status: 'INFEASIBLE', groupGames: 300, groupSlots: 380 });
  p = await open();
  d = await until(() => dialog(p), 3000) && dialog(p);
  check('After a reload, a Generate that ended with no schedule "has ended"', d &&
    d.title === 'A Generate you started at ' + fn().clockTime(jobs[start.run].startedAt) + ' has ended' &&
    d.body.indexOf('It ended while the page was closed, and no schedule was made.') === 0, d ? d.title : 'no dialog');
  await tick(20);
  check('… with "Show the result" and "Close", and Enter shows the result', d && d.ok.textContent === 'Show the result' &&
    d.cancel.textContent === 'Close' && p.doc.activeElement === d.ok && !isRed(d.cancel));
  if (d) d.ok.click();
  msg = await stopMessage(p, 3000);
  check('"Show the result" says why, with the setup it was started with', msg && msg.title === '\u26D4 No schedule was made' &&
    /There are 380 court slots for the 300 group games/.test(msg.body) && fn().keptRun() === null &&
    canon(setupData(fn().buildSolverConfig())) === canon(setupData(start.body)), msg ? msg.title : 'no message');
  if (msg) p.doc.getElementById('appConfirmOk').click();
  await tick(50);

  // 7. The server restarts while the page follows: the same message, at once.
  await loadSample(p);
  start = await startHeld(p);
  delete jobs[start.run];
  msg = await stopMessage(p, 4000);
  check('While following, a Generate the server no longer knows gives the same message', msg &&
    msg.title === '\u26D4 The Generate was lost' && msg.okOnly && fn().keptRun() === null &&
    !p.doc.getElementById('_cancelGenBtn'), msg ? msg.title : 'no message');
  if (msg) p.doc.getElementById('appConfirmOk').click();
  await tick(50);

  // 8. The connection is lost; Close keeps the run, and Generate again offers it first.
  fn().setSolveSilenceMs(1500);
  let silent = true;
  p.fetchRoutes['/api/progress'] = () => (silent ? new Promise(() => {}) : { active: true, control: Object.assign({}, base) });
  start = await startHeld(p);
  msg = await stopMessage(p, 5000);
  check('A silent server: "Can’t reach the scheduler", and a reload would offer the Generate again', msg &&
    msg.title === '\u26D4 Can\u2019t reach the scheduler' &&
    /If you close this message, reloading the page offers this Generate again\./.test(msg.body) &&
    p.doc.getElementById('appConfirmCancel').textContent === 'Close', msg ? msg.body.slice(0, 120) : 'no message');
  if (msg) p.doc.getElementById('appConfirmCancel').click();   // "Close"
  await tick(50);
  check('Closing it keeps the run', !!fn().keptRun() && fn().keptRun().run === start.run && !fn().followedRun());
  silent = false;
  let starts = startsOf(p);
  p.doc.getElementById('genBtn').click();
  d = await dialogTitled(p, /is still running$/, 3000);
  check('Generate again offers it first: "still running", and yours starts only after "Stop it"', d &&
    d.title === 'A Generate you started at ' + fn().clockTime(jobs[start.run].startedAt) + ' is still running' &&
    /; then yours starts\.$/.test(d.body) && d.ok.textContent === 'Follow it' && isRed(d.cancel), d ? d.body : 'no dialog');
  if (d) d.ok.click();
  await tick(100);
  check('… "Follow it" follows it, and starts nothing new', fn().followedRun() === start.run && startsOf(p) === starts);
  p.finish(start.run, 200, plain(savedResult));
  await until(() => fn().getSched().gameDays, 5000);
  await tick(50);
  check('… and its schedule comes', canon(plain(fn().getSched())) === canon(savedResult.sched) && fn().keptRun() === null);

  // 9. A second browser tab offers the same Generate; both get its schedule.
  start = await startHeld(p);
  const first = p;
  const second = await open();
  d = await until(() => dialog(second), 3000) && dialog(second);
  check('A second tab offers to follow the same Generate', d && / is still running$/.test(d.title));
  if (d) d.ok.click();
  await tick(100);
  check('… and follows it', second.win._testExports.followedRun() === start.run && first.win._testExports.followedRun() === start.run);
  const firstSched = first.win._testExports.getSched();
  first.finish(start.run, 200, plain(savedResult));
  await until(() => first.win._testExports.getSched() !== firstSched && second.win._testExports.getSched().gameDays, 5000);
  await tick(50);
  check('Both tabs get the same schedule, and the run is no longer kept',
    canon(plain(first.win._testExports.getSched())) === canon(savedResult.sched) &&
    canon(plain(second.win._testExports.getSched())) === canon(savedResult.sched) && storage.getItem(KEPT_KEY) === null &&
    !dialog(first) && !dialog(second));
  second.win.close();

  // 10. The answer can't be fetched (a gateway's page): Try again takes it.
  start = await startHeld(p);
  const schedNow = fn().getSched();
  p.routes['/api/generate/result'] = () => [502, '<html><body>Bad gateway</body></html>'];
  p.finish(start.run, 200, plain(savedResult));
  msg = await stopMessage(p, 5000);
  check('An answer the page can’t fetch: "Can’t reach the scheduler", which keeps it', msg &&
    msg.title === '\u26D4 Can\u2019t reach the scheduler' &&
    msg.body.indexOf('The page could not get the schedule from the scheduler server, which keeps it.') === 0 &&
    !!fn().keptRun() && fn().getSched() === schedNow, msg ? msg.body.slice(0, 100) : 'no message');
  delete p.routes['/api/generate/result'];
  if (msg) p.doc.getElementById('appConfirmOk').click();   // "Try again"
  await until(() => fn().getSched() !== schedNow, 5000);
  await tick(50);
  check('"Try again" takes it', canon(plain(fn().getSched())) === canon(savedResult.sched) && fn().keptRun() === null && !dialog(p));

  // 11. Cancel forgets the run.
  start = await startHeld(p);
  p.doc.getElementById('_cancelGenBtn').click();
  d = dialog(p);
  if (d) d.ok.click();
  await tick(50);
  check('Cancel forgets the run', !!d && fn().keptRun() === null && answers.some((a) => a.run === start.run && a.action === 'cancel'));

  // 12. One Generate at a time.
  const other = { run: 'rother01', startedAt: Date.now() - 5 * 60 * 1000, canStop: true };
  p.routes['/api/generate'] = (args) => (args.get('replace') === '1' ? [200, plain(savedResult)] : { start: [409, { busy: other }] });
  const schedBusy = fn().getSched();
  p.doc.getElementById('genBtn').click();
  d = await dialogTitled(p, /is still running$/, 3000);
  check('A second Generate gets "A Generate started at … is still running"', d &&
    d.title === 'A Generate started at ' + fn().clockTime(other.startedAt) + ' is still running' &&
    /makes one schedule at a time/.test(d.body), d ? d.title : 'no dialog');
  await tick(20);
  check('… with "Stop it and start mine" and "Keep it running", and Enter keeps it running', d &&
    d.ok.textContent === 'Stop it and start mine' && d.cancel.textContent === 'Keep it running' && p.doc.activeElement === d.cancel);
  starts = startsOf(p);
  if (d) d.cancel.click();
  await tick(100);
  check('"Keep it running" starts nothing and keeps nothing', fn().getSched() === schedBusy && fn().keptRun() === null &&
    !fn().followedRun() && startsOf(p) === starts);
  p.doc.getElementById('genBtn').click();
  d = await dialogTitled(p, /is still running$/, 3000);
  const refused = lastStart(p);
  if (d) d.ok.click();
  await until(() => fn().getSched() !== schedBusy, 4000);
  await tick(50);
  const replaced = lastStart(p);
  check('"Stop it and start mine" asks the server to stop the other one and start this one, under the same name',
    !!d && replaced.query === 'run=' + refused.run + '&job=1&replace=1' && jobs[refused.run] && jobs[refused.run].replace === true,
    replaced ? replaced.query : 'no request');
  check('… and its schedule comes', canon(plain(fn().getSched())) === canon(savedResult.sched) && fn().keptRun() === null);

  // 12b. A Generate a tool started on the server can't be stopped from the page.
  const tool = { run: '', startedAt: Date.now() - 2 * 60 * 1000, canStop: false };
  p.routes['/api/generate'] = () => ({ start: [409, { busy: tool }] });
  const schedTool = fn().getSched();
  starts = startsOf(p);
  p.doc.getElementById('genBtn').click();
  d = await dialogTitled(p, /is still running$/, 3000);
  check('A Generate a tool started: one message, OK only, as it can\u2019t be stopped from the page', d &&
    d.title === 'A Generate started at ' + fn().clockTime(tool.startedAt) + ' is still running' &&
    /A tool started it on the scheduler server, and it can\u2019t be stopped from this page\./.test(d.body) &&
    /wait until that one has ended, then press Generate again\./.test(d.body) &&
    d.cancel.style.display === 'none' && d.ok.textContent === 'OK', d ? d.body.slice(0, 90) : 'no dialog');
  if (d) d.ok.click();
  await tick(100);
  check('… and nothing starts or is kept', fn().getSched() === schedTool && fn().keptRun() === null && !fn().followedRun() &&
    startsOf(p) === starts + 1 && !dialog(p));

  // 12c. The Generate running is this browser's own (another tab started it meanwhile): Keep it running follows it.
  const mine = { run: 'rmine0001', startedAt: Date.now() - 60 * 1000, canStop: true };
  p.routes['/api/generate'] = () => ({ start: [409, { busy: mine }] });
  const schedMine = fn().getSched();
  p.doc.getElementById('genBtn').click();
  await until(() => dialog(p), 2000);   // a question before the solve (shuttle data): meanwhile the other tab starts
  jobs[mine.run] = { run: mine.run, startedAt: mine.startedAt, endedAt: null, answer: null };
  storage.setItem(KEPT_KEY, JSON.stringify(Object.assign({}, kept, { run: mine.run, startedAt: mine.startedAt, acknowledged: true })));
  d = await dialogTitled(p, /is still running$/, 3000);
  check('When the Generate running is this browser\u2019s own, the page says so', d &&
    d.title === 'A Generate you started at ' + fn().clockTime(mine.startedAt) + ' is still running' &&
    /Keep it running: the page follows it, and brings back the setup it was started with\./.test(d.body), d ? d.title : 'no dialog');
  await tick(20);
  check('… and Enter keeps it running', d && p.doc.activeElement === d.cancel);
  if (d) d.cancel.click();
  await tick(100);
  check('… which follows it, with the setup it was started with', fn().followedRun() === mine.run &&
    !!p.doc.getElementById('_cancelGenBtn') && fn().keptRun() && fn().keptRun().run === mine.run &&
    canon(setupData(fn().buildSolverConfig())) === canon(setupData(firstStart.body)),
    firstDiff(setupData(firstStart.body), setupData(fn().buildSolverConfig())) || '');
  p.finish(mine.run, 200, plain(savedResult));
  await until(() => fn().getSched() !== schedMine && fn().getSched().gameDays, 5000);   // its setup came with no schedule
  await tick(50);
  check('… and its schedule comes', canon(plain(fn().getSched())) === canon(savedResult.sched) && fn().keptRun() === null);

  // 13. Generate again, with a kept Generate that finished and was never shown.
  const keepAs = (run) => storage.setItem(KEPT_KEY, JSON.stringify(Object.assign({}, kept,
    { run, startedAt: jobs[run].startedAt, acknowledged: true })));
  const endedJob = (run, answer) => {
    jobs[run] = { run, startedAt: Date.now() - 3 * 60 * 1000, endedAt: Date.now(), answer };
    keepAs(run);
  };
  endedJob('rdone0001', [200, plain(savedResult)]);
  p.routes['/api/generate'] = () => 'hold';
  starts = startsOf(p);
  const schedDone = fn().getSched();
  p.doc.getElementById('genBtn').click();
  d = await dialogTitled(p, /has finished$/, 3000);
  check('Generate again offers a kept Generate that finished, first', d &&
    d.title === 'A Generate you started at ' + fn().clockTime(jobs.rdone0001.startedAt) + ' has finished' &&
    d.body.indexOf('Its schedule has not been shown yet. Showing it brings back the setup it was made with, and its schedule.') === 0 &&
    /Discard it: that schedule is not shown, and yours starts\./.test(d.body) && isRed(d.cancel), d ? d.body.slice(0, 90) : 'no dialog');
  if (d) d.ok.click();
  await until(() => fn().getSched() !== schedDone && fn().getSched().gameDays, 3000);
  await tick(50);
  check('… "Show the schedule" shows it, and starts nothing new', canon(plain(fn().getSched())) === canon(savedResult.sched) &&
    fn().keptRun() === null && startsOf(p) === starts && !fn().followedRun());
  endedJob('rdone0002', [200, plain(savedResult)]);
  p.doc.getElementById('genBtn').click();
  d = await dialogTitled(p, /has finished$/, 3000);
  if (d) d.cancel.click();
  await tick(50);
  d = dialog(p);
  if (d && /^Discard the schedule/.test(d.title)) d.ok.click();   // "Discard it", the second time
  await acceptDialogs(p, 400);
  await until(() => !!p.doc.getElementById('_cancelGenBtn'), 2000);
  start = lastStart(p);
  check('… "Discard it" forgets it, then yours starts and is kept', !!d && startsOf(p) === starts + 1 &&
    start.run !== 'rdone0002' && fn().followedRun() === start.run && fn().keptRun() && fn().keptRun().run === start.run);
  p.finish(start.run, 200, plain(savedResult));
  await until(() => fn().keptRun() === null && !fn().followedRun(), 5000);
  endedJob('rfail0003', [422, { error: 'RR phase INFEASIBLE.', status: 'INFEASIBLE' }]);
  starts = startsOf(p);
  p.doc.getElementById('genBtn').click();
  const titles = await acceptDialogTitles(p, 400);
  await until(() => !!p.doc.getElementById('_cancelGenBtn'), 2000);
  start = lastStart(p);
  check('… one that ended with no schedule is forgotten, and yours starts at once',
    !titles.some((x) => /you started at/.test(x)) && startsOf(p) === starts + 1 && start.run !== 'rfail0003' &&
    fn().keptRun() && fn().keptRun().run === start.run, titles.join(' | '));
  p.finish(start.run, 200, plain(savedResult));
  await until(() => fn().keptRun() === null && !fn().followedRun(), 5000);

  // 14. Two tabs: one stops the other's Generate and starts its own.
  const tabB = await open();   // open before the other tab's Generate: nothing to offer
  await loadSample(tabB);
  await tick(50);
  const x = await startHeld(p);
  tabB.routes['/api/generate'] = () => 'hold';
  tabB.doc.getElementById('genBtn').click();
  d = await dialogTitled(tabB, /is still running$/, 3000);
  check('Tab B: Generate offers the Generate tab A started, and says what "Stop it" does', d &&
    d.title === 'A Generate you started at ' + fn().clockTime(jobs[x.run].startedAt) + ' is still running' &&
    /; then yours starts\.$/.test(d.body), d ? d.body : 'no dialog');
  if (d) d.cancel.click();      // "Stop it"
  await tick(50);
  d = dialog(tabB);
  if (d) d.ok.click();          // "Stop it", the second time
  await until(() => toastsSaying(tabB, /Generate stopped/) === 1, 2000);
  await acceptDialogs(tabB, 400);
  await until(() => !!tabB.doc.getElementById('_cancelGenBtn'), 2000);
  const y = lastStart(tabB);
  const keptNow = () => JSON.parse(storage.getItem(KEPT_KEY) || 'null');
  check('… "Stop it" stops tab A\u2019s Generate, then tab B\u2019s starts and is kept',
    answers.some((a) => a.run === x.run && a.action === 'cancel') && !!y && y.run !== x.run &&
    tabB.win._testExports.followedRun() === y.run && !!keptNow() && keptNow().run === y.run, y ? y.query : 'no start');
  const schedA = fn().getSched();
  p.finish(x.run, 422, { error: 'Generate was cancelled.', status: 'CANCELLED', cancelled: true });   // as the server ends it
  msg = await stopMessage(p, 4000);
  check('Tab A says its Generate was stopped, and leaves tab B\u2019s kept', msg &&
    msg.title === '\u26D4 No schedule was made: Generate was cancelled' && fn().getSched() === schedA &&
    !!keptNow() && keptNow().run === y.run, msg ? msg.title : 'no message');
  if (msg) p.doc.getElementById('appConfirmOk').click();
  tabB.finish(y.run, 200, plain(savedResult));
  await until(() => tabB.win._testExports.getSched().gameDays && keptNow() === null, 5000);
  check('Tab B gets its schedule, and nothing is kept', canon(plain(tabB.win._testExports.getSched())) === canon(savedResult.sched) &&
    keptNow() === null);
  tabB.win.close();

  // 15. A reload before the server's first answer: the run was kept before the start was sent.
  p.routes['/api/generate'] = () => ({ start: 'hold' });   // the start's answer never comes
  starts = startsOf(p);
  p.doc.getElementById('genBtn').click();
  await acceptDialogs(p, 400);
  await until(() => startsOf(p) > starts, 2000);
  start = lastStart(p);
  kept = fn().keptRun();
  check('The run is kept before the server answers the start', !!kept && kept.run === start.run && kept.acknowledged === false);
  jobs[start.run] = { run: start.run, startedAt: Date.now(), endedAt: null, answer: null };   // the server did start it
  p = await reload(p);
  d = await until(() => dialog(p), 3000) && dialog(p);
  check('After a reload before that answer, a Generate the server started is offered', d && / is still running$/.test(d.title) &&
    fn().keptRun().acknowledged === true, d ? d.title : 'no dialog');
  if (d) d.ok.click();
  await tick(100);
  p.finish(start.run, 200, plain(savedResult));
  await until(() => fn().getSched().gameDays, 5000);
  await tick(50);
  check('… and its schedule comes', canon(plain(fn().getSched())) === canon(savedResult.sched) && fn().keptRun() === null);
  p.routes['/api/generate'] = () => ({ start: 'hold' });
  starts = startsOf(p);
  p.doc.getElementById('genBtn').click();
  await acceptDialogs(p, 400);
  await until(() => startsOf(p) > starts, 2000);
  p = await reload(p);   // the start never reached the server
  await tick(300);
  check('A start that never reached the server is forgotten after a reload, without a message', !dialog(p) && fn().keptRun() === null);

  // 16. The server check at page load fails; a later check finds the server and offers the kept Generate.
  await loadSample(p);
  start = await startHeld(p);
  p.win.close();
  let healthDown = true;
  const flakyHealth = { '/api/health': () => (healthDown ? null : [200, { status: 'ok' }]) };
  p = await open({ routes: flakyHealth });
  await tick(200);
  check('With no answer to the first server check, nothing is offered yet', !dialog(p) && fn().serverSeen() === false &&
    !!fn().keptRun());
  healthDown = false;
  d = await until(() => dialog(p), 4000) && dialog(p);
  check('The check is tried again: once the server answers, the Generate is offered', d && / is still running$/.test(d.title) &&
    fn().serverSeen() === true, d ? d.title : 'no dialog');
  if (d) d.ok.click();
  await tick(100);
  p.finish(start.run, 200, plain(savedResult));
  await until(() => fn().getSched().gameDays, 5000);
  await tick(50);
  check('… and its schedule comes', canon(plain(fn().getSched())) === canon(savedResult.sched) && fn().keptRun() === null);
  start = await startHeld(p);
  p.win.close();
  p.finish(start.run, 200, plain(savedResult));
  healthDown = true;
  p = await open({ routes: flakyHealth });
  await tick(50);
  healthDown = false;
  await loadSample(p);
  const healthBefore = p.requests.filter((r) => r.url === '/api/health').length;
  starts = startsOf(p);
  p.doc.getElementById('genBtn').click();
  d = await dialogTitled(p, /has finished$/, 3000);
  check('When the server is first seen at Generate, the kept Generate is offered there', d &&
    d.body.indexOf('Its schedule has not been shown yet.') === 0, d ? d.title : 'no dialog');
  if (d) d.ok.click();
  await until(() => fn().getSched().gameDays, 3000);
  await tick(1700);   // past the next check at page load
  check('… once: the checks at page load stop when the server has answered', !dialog(p) && healthBefore === 1 &&
    p.requests.filter((r) => r.url === '/api/health').length === healthBefore + 1 && startsOf(p) === starts &&
    canon(plain(fn().getSched())) === canon(savedResult.sched) && fn().keptRun() === null,
    p.requests.filter((r) => r.url === '/api/health').length + ' server checks');
  p.win.close();

  // 17. A browser storage that is full: everything works but the recovery.
  const q = await open({ storage: memoryStorage(true) });
  await loadSample(q);
  await until(() => q.requests.some((r) => r.url === '/api/health'), 2000);
  await tick(50);
  q.doc.getElementById('genBtn').click();
  await acceptDialogs(q, 400);
  await until(() => q.win._testExports.getSched().gameDays, 3000);
  check('With a full browser storage Generate still works, and nothing is kept',
    canon(plain(q.win._testExports.getSched())) === canon(savedResult.sched) && q.win._testExports.keptRun() === null);
  q.win.close();
  const errors = [].concat(...pages.map((pg) => pg.pageErrors));
  check('No script errors on page 0i', errors.length === 0, errors.join(' | '));
}

async function pageZeroF() {
  section('FLOW 0f — The opponent picker greys out a team that already plays "At most" (#113)');
  const p = await openPage();
  await loadSample(p);
  await until(() => p.requests.some((r) => r.url === '/api/health'), 2000);
  await tick(50);
  p.doc.getElementById('genBtn').click();
  await acceptDialogs(p, 400);
  await until(() => (p.win._testExports.getSched().gameDays || []).length > 0, 3000);
  const fn = p.win._testExports;
  const div = fn.buildSolverConfig().divisions.slice().sort((a, b) => b.teams.length - a.teams.length)[0];
  const host = div.teams[0];
  // A training game whose opponent is still open ("TBD").
  const sched = fn.getSched();
  sched.trainingGames = (sched.trainingGames || []).concat([{ day: 0, time: '09:00', court: 'Court 99', loc: 'Blanes',
    divName: div.name, t1: host, t2: 'TBD', isTraining: true }]);
  fn.renderSched();
  const tgIdx = sched.trainingGames.length - 1;
  // The test server's count: `full` already plays "At most", `over` one more,
  // `free` one fewer. "At most" is what the page sent.
  const asked = () => p.requests.filter((r) => r.url === '/api/games-per-team');
  function answer(body) {
    const max = Number(body.config.setupFields.maxGamesPerTeam);
    return { min: 4, max, teams: div.teams.map((t) => ({ div: div.name, team: t, fewest: 4,
      most: t === full ? 5 : t === over ? 6 : 4 })) };
  }
  p.routes['/api/games-per-team'] = () => 'hold';
  const open = async () => {
    p.doc.querySelector('#schedOut .tg-tbd-btn[data-tg-idx="' + tgIdx + '"]').click();
    await tick(20);
  };
  const rows = () => [...p.doc.querySelectorAll('#tbdPickerList .tbd-pick-row')];
  const row = (t) => rows().find((b) => b.dataset.team === t);
  const reason = (t) => row(t).lastElementChild.textContent;
  const note = () => (p.doc.querySelector('#tbdPickerSub .tbd-gpt-note') || {}).textContent || '';
  const close = () => p.doc.getElementById('tbdPickerCancel').click();
  // Three teams the other rules (daily limit, rest, venue) let play this game.
  fn.setServerAvailable(false);
  let allowed = [];
  for (let d = 0; d < sched.gameDays.length && allowed.length < 3; d++) {
    sched.trainingGames[tgIdx].day = d;
    fn.renderSched();
    await open();
    allowed = rows().filter((b) => !b.disabled).map((b) => b.dataset.team);
    close();
  }
  const [full, over, free] = allowed;
  fn.setServerAvailable(true);
  check('Test setup: three teams the other rules allow', !!(full && over && free), [full, over, free].join(', '));

  await open();
  const req = asked()[0];
  check('The picker asks the server for each team’s games, with the schedule on screen and Setup’s "At most"',
    asked().length === 1 && req.body.sched.trainingGames.some((t) => t.t1 === host && t.t2 === 'TBD') &&
      Number(req.body.config.setupFields.maxGamesPerTeam) === 5);
  // 2. Clicking before the count arrives.
  check('Until the server answers, no team can be picked', rows().length > 0 && rows().every((b) => b.disabled) &&
    /Checking each team/.test(note()), note());
  row(free).click();
  check('… a click on a team does nothing', p.doc.getElementById('tbdPickerModal').classList.contains('active') &&
    fn.getSched().trainingGames[tgIdx].t2 === 'TBD');
  p.release(200, answer(req.body));
  await tick(20);
  // 1. A team already at "At most".
  check('A team that already plays "At most" is greyed out, with the reason', row(full).disabled &&
    reason(full) === 'already plays 5 games, the most allowed (Setup → At most)', reason(full));
  check('A team above it says so', row(over).disabled && reason(over) === 'already plays 6 games, above At most (5)', reason(over));
  check('A team below it can be picked', !row(free).disabled);
  check('The picker says which teams are disabled', note() === 'Teams that already play 5 games (Setup → At most) are disabled.', note());
  check('Greyed-out teams are listed after the ones that can be picked',
    rows().indexOf(row(full)) > rows().indexOf(row(free)) && rows().indexOf(row(over)) > rows().indexOf(row(free)));
  row(full).click();
  check('Clicking a greyed-out team does nothing', fn.getSched().trainingGames[tgIdx].t2 === 'TBD');
  close();

  // An answer for a picker that was closed is not used by the next one.
  await open();
  close();
  await open();
  p.release(200, { min: 4, max: 5, teams: div.teams.map((t) => ({ div: div.name, team: t, fewest: 4, most: 5 })) });
  await tick(20);
  check('An answer for a closed picker is ignored', /Checking each team/.test(note()) && rows().every((b) => b.disabled), note());
  p.release(200, answer(asked()[asked().length - 1].body));
  await tick(20);
  check('… the open picker uses its own answer', !row(free).disabled && row(full).disabled);
  close();

  // 4. Raising "At most" in Setup makes the team pickable.
  p.doc.getElementById('maxGamesPerTeam').value = '6';
  await open();
  check('The picker sends the new "At most"', Number(asked()[asked().length - 1].body.config.setupFields.maxGamesPerTeam) === 6);
  p.release(200, answer(asked()[asked().length - 1].body));
  await tick(20);
  check('With "At most" raised to 6, the team with 5 games can be picked; the one with 6 cannot',
    !row(full).disabled && row(over).disabled && reason(over) === 'already plays 6 games, the most allowed (Setup → At most)',
    reason(over));
  row(full).click();
  await tick(20);
  check('Picking it sets the opponent', fn.getSched().trainingGames[tgIdx].t2 === full);
  p.doc.getElementById('maxGamesPerTeam').value = '5';
  fn.getSched().trainingGames[tgIdx].t2 = 'TBD';
  fn.renderSched();

  // 3. No server: the picker says games per team were not checked.
  const before = asked().length;
  p.routes['/api/games-per-team'] = () => [500, { error: 'boom' }];
  await open();
  await tick(20);
  check('A server error: the picker says games per team were not checked, and teams can be picked',
    /^Games per team were not checked \(the server could not count them\)/.test(note()) && !row(full).disabled, note());
  close();
  fn.setServerAvailable(false);
  await open();
  check('No server: it says so at once, asks nothing, and teams can be picked',
    /^Games per team were not checked \(no server\)/.test(note()) && asked().length === before + 1 && !row(full).disabled, note());
  close();
  fn.setServerAvailable(true);
  p.doc.getElementById('maxGamesPerTeam').value = '';
  await open();
  check('"At most" not filled in: not checked, and it says to fix Setup first',
    /first fix “Games per team” in Setup/.test(note()) && asked().length === before + 1, note());
  close();
  p.doc.getElementById('maxGamesPerTeam').value = '5';

  // #128: "Add Training Game" — the first team follows "At most" too.
  section('FLOW 0f — Add Training Game: the first team follows "At most" too (#128)');
  const slot = { dayIdx: sched.trainingGames[tgIdx].day, time: '09:00', court: 'Court 98', loc: 'Blanes' };
  const atg = p.doc.getElementById('addTrainingGameModal');
  const hostSel = p.doc.getElementById('atgTournamentTeam');
  const opt = (t) => [...hostSel.options].find((o) => o.value === div.name + '\x00' + t);
  const atgNote = () => p.doc.getElementById('atgGptNote').textContent;
  const closeAtg = () => p.doc.getElementById('atgCancel').click();
  p.routes['/api/games-per-team'] = () => 'hold';
  const n0 = asked().length;
  fn.openAddTrainingGame(slot);
  await tick(20);
  check('Opening it asks the server for each team’s games', asked().length === n0 + 1);
  check('Until the answer comes, no team can be chosen', hostSel.disabled && /Checking each team/.test(atgNote()), atgNote());
  p.release(200, answer(asked()[asked().length - 1].body));
  await tick(20);
  check('A team that already plays "At most" can’t be chosen, with the reason', opt(full).disabled &&
    / — already plays 5 games, the most allowed \(Setup → At most\)$/.test(opt(full).textContent), opt(full).textContent);
  check('A team above it says so', opt(over).disabled && / — already plays 6 games, above At most \(5\)$/.test(opt(over).textContent),
    opt(over).textContent);
  check('A team below it can be chosen, and its name is unchanged',
    !hostSel.disabled && !opt(free).disabled && opt(free).textContent === '[' + div.name + ']  ' + free);
  check('The window says which teams can’t be chosen', atgNote() === 'Teams that already play 5 games (Setup → At most) can’t be chosen.', atgNote());
  // Even if a full team ends up chosen, Next refuses it.
  hostSel.value = div.name + '\x00' + full;
  const shown = toastsSaying(p, /Pick another team/);
  p.doc.getElementById('atgNext').click();
  await tick(20);
  check('"Pick opponent" refuses a team already at "At most"', toastsSaying(p, /Pick another team/) === shown + 1 &&
    atg.classList.contains('active') && !p.doc.getElementById('tbdPickerModal').classList.contains('active'));
  hostSel.value = div.name + '\x00' + free;
  p.doc.getElementById('atgNext').click();
  await tick(20);
  check('With a team below it, the opponent picker opens', !atg.classList.contains('active') &&
    p.doc.getElementById('tbdPickerModal').classList.contains('active'));
  p.release(200, answer(asked()[asked().length - 1].body));
  await tick(20);
  close();
  // An answer that comes after the window was closed is not used.
  fn.openAddTrainingGame(slot);
  await tick(20);
  closeAtg();
  fn.openAddTrainingGame(slot);
  await tick(20);
  p.release(200, { min: 4, max: 5, teams: [] });
  await tick(20);
  check('An answer for a closed window is ignored', hostSel.disabled && /Checking each team/.test(atgNote()), atgNote());
  p.release(200, answer(asked()[asked().length - 1].body));
  await tick(20);
  closeAtg();
  fn.setServerAvailable(false);
  const n1 = asked().length;
  fn.openAddTrainingGame(slot);
  check('No server: it says games per team were not checked, and every team can be chosen',
    /^Games per team were not checked \(no server\)/.test(atgNote()) && !hostSel.disabled && !opt(full).disabled &&
      asked().length === n1, atgNote());
  closeAtg();
  fn.setServerAvailable(true);
  check('No script errors on page 0f', p.pageErrors.length === 0, p.pageErrors.join(' | '));
  p.win.close();
}

// ── Page 1 ───────────────────────────────────────────────────────────────────
async function pageOne() {
  section('FLOW 1 — Generate: the page receives a real solver result');
  const p = await openPage();
  check('Excel library in the tests is the version the page loads',
    html.includes('xlsx-js-style@' + XLSX_PKG.version + '/'), 'xlsx-js-style ' + XLSX_PKG.version);
  p.doc.getElementById('pasteBox').value = config.divisions.map((d) => d.name + ': ' + d.teams.join(', ')).join('\n');
  p.doc.getElementById('parseBtn').click();
  await tick(100);
  // The saved setup's groups, as if arranged by hand on the Groups tab
  // (the page's Auto mixes this sample's teams differently).
  config.divisions.forEach((d) => p.win._setManualGroups(d.name, d.manualGroups));
  p.doc.getElementById('tab-groups').click();
  await tick(100);
  p.doc.getElementById('genBtn').click();
  await acceptDialogs(p, 400);
  const arrived = await until(() => p.win._schedResult && p.win._testExports.getSched().gameDays);
  check('Generate sends the setup to the server and shows the result', arrived);
  const gen = p.requests.find((r) => r.url === '/api/generate');
  const sentSetup = gen ? plain(gen.body) : {};
  check('The page sends exactly the saved setup', gen && canon(withoutEventSettings(sentSetup)) === canon(config),
    gen ? firstDiff(config, withoutEventSettings(sentSetup)) || '' : 'no request');
  check('It also sends the four event settings of #58, each at its default', gen && hasDefaultEventSettings(sentSetup),
    JSON.stringify(eventSettingsOf(sentSetup)));
  check('The request carries no time limit: the server sets it (#47)', gen && !('solverTimeLimit' in gen.body));
  check('The request names this Generate, so the page can answer its questions (#47), and runs it as a job (#151)',
    gen && /^run=r[0-9a-z]{6,}&job=1$/.test(gen.query), gen ? gen.query : '');
  const took = p.requests.filter((r) => r.url === '/api/generate/result');
  check('The page took the schedule from the server once, by that name (#151)',
    took.length === 1 && took[0].query === gen.query.replace('&job=1', ''), took.map((r) => r.query).join(' | '));
  check('No show-court warning: the U18 Finals are on the show courts (#107)',
    !p.doc.querySelector('.show-court-note') &&
    !Array.from(p.doc.querySelectorAll('#toast-stack .toast')).some((t) => /Show courts/.test(t.textContent)));
  const gpt = p.win._testExports.getGamesPerTeamCheck();
  check('The server\'s rule check is kept, and every team plays 4 to 5 games: no note (#108)',
    !!gpt && gpt.breaks.length === 0 && gpt.more === 0 && !p.doc.querySelector('.games-per-team-note'));
  const ruleBox = () => p.doc.getElementById('ruleCheckBox');
  const ruleBoxText = () => ruleBox() ? ruleBox().textContent.replace(/\s+/g, ' ').trim() : '';
  check('The Schedule tab says every rule was kept, from the server’s check (#49)',
    !!ruleBox() && ruleBox().getAttribute('data-state') === 'checked' &&
    ruleBoxText().indexOf('✅ All 22 rules kept · checked when the schedule was made') === 0, ruleBoxText().slice(0, 80));
  const sched = p.win._testExports.getSched();
  check('The page holds the solver result unchanged', canon(plain(sched)) === canon(savedResult.sched));
  const cards = p.doc.querySelectorAll('#schedOut .gc').length;
  const games = gamesOf(sched).length + (sched.trainingGames || []).length;
  check('Every game is shown on the Schedule tab', cards === games, cards + ' cards, ' + games + ' games');

  section('FLOW 2 — Scores: typed into the Schedule tab and locked with Enter');
  const entered = {};
  const rrTotal = gamesOf(sched).filter((x) => !x.g.lbl).length;
  for (let i = 0; i < rrTotal + 5; i++) {
    const in1 = Array.from(p.doc.querySelectorAll('#schedOut .score-in.score1'))
      .find((el) => { const g = gameOfInput(p, el); return g && !g.lbl && !g.locked; });
    if (!in1) break;
    const sel = '[data-day="' + in1.dataset.day + '"][data-div="' + in1.dataset.div + '"][data-gi="' + in1.dataset.gi + '"][data-gk="' + in1.dataset.gk + '"]';
    const in2 = p.doc.querySelector('#schedOut .score-in.score2' + sel);
    const g = gameOfInput(p, in1);
    const [s1, s2] = scoreFor(g.t1, g.t2);
    in1.value = String(s1); in1.dispatchEvent(new p.win.Event('input', { bubbles: true }));
    in2.value = String(s2); in2.dispatchEvent(new p.win.Event('input', { bubbles: true }));
    in2.dispatchEvent(new p.win.KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    entered[g.t1 + '|' + g.t2] = [s1, s2];
    await tick(5);
  }
  const rr = gamesOf(p.win._testExports.getSched()).filter((x) => !x.g.lbl);
  check('Every group game got a score', Object.keys(entered).length === rrTotal, Object.keys(entered).length + ' of ' + rrTotal);
  check('Scores are stored on the right game and locked',
    rr.every((x) => { const e = entered[x.g.t1 + '|' + x.g.t2]; return e && x.g.score1 === e[0] && x.g.score2 === e[1] && x.g.locked; }));
  check('Locked games show the score instead of inputs',
    p.doc.querySelectorAll('#schedOut .score-display').length === rrTotal);
  check('The page counts the group stage as complete', p.win._testExports.isRoundRobinComplete() === true);

  section('FLOW 3 — Standings: the table the Standings tab shows');
  const expected = {};   // "DIV Group X" -> [{team, W, L, PF, PA}] in the expected order
  config.divisions.forEach((d) => d.manualGroups.forEach((members, gi) => {
    const lbl = d.name + ' Group ' + String.fromCharCode(65 + gi);
    const row = {};
    members.forEach((t) => { row[t] = { team: t, W: 0, L: 0, PF: 0, PA: 0 }; });
    rr.filter((x) => x.div === d.name && x.gk === lbl).forEach((x) => {
      const [a, b] = entered[x.g.t1 + '|' + x.g.t2];
      row[x.g.t1].PF += a; row[x.g.t1].PA += b; row[x.g.t2].PF += b; row[x.g.t2].PA += a;
      if (a > b) { row[x.g.t1].W++; row[x.g.t2].L++; } else { row[x.g.t2].W++; row[x.g.t1].L++; }
    });
    expected[lbl] = members.map((t) => row[t]).sort((A, B) =>
      (B.W - A.W) || ((B.PF - B.PA) - (A.PF - A.PA)) || (B.PF - A.PF));
  }));
  const shown = {};
  p.doc.querySelectorAll('#standingsOut .day-hdr').forEach((hdr) => {
    const table = hdr.nextElementSibling;
    shown[hdr.textContent.trim()] = Array.from(table.querySelectorAll('tbody tr')).map((tr) => {
      const c = Array.from(tr.children).map((td) => td.textContent.trim());
      return { team: c[0], W: +c[1], L: +c[2], PF: +c[3], PA: +c[4] };
    });
  });
  check('One standings table per group', canon(Object.keys(shown).sort()) === canon(Object.keys(expected).sort()),
    Object.keys(shown).length + ' tables');
  const wrong = Object.keys(expected).filter((lbl) => canon(shown[lbl]) !== canon(expected[lbl]));
  check('Every standings table shows the right W/L/PF/PA in the right order', wrong.length === 0,
    wrong.length ? 'wrong: ' + wrong.join(', ') : Object.keys(expected).length + ' groups');

  section('FLOW 4 — Seeding: group places become team names in the playoffs');
  const re = /^(\d+)(?:st|nd|rd|th) Group ([A-Z])$/;
  function seeded(div, placeholder) {
    const m = (placeholder || '').match(re);
    if (!m) return null;
    const table = expected[div + ' Group ' + m[2]];
    const r = table && table[+m[1] - 1];
    return r ? r.team : undefined;
  }
  const nowSched = p.win._testExports.getSched();
  let resolved = 0, wrongSeeds = [], ghost = [];
  savedResult.sched.bracketDays.forEach((day, bi) => day.divs.forEach((d, di) => d.games.forEach((g0, gi) => {
    const g = nowSched.bracketDays[bi].divs[di].games[gi];
    ['t1', 't2'].forEach((side) => {
      const want = seeded(d.name, g0[side]);
      if (want === null) return;
      if (want === undefined) { ghost.push(d.name + ' ' + g0.lbl + ': ' + g0[side]); if (g[side] !== g0[side]) wrongSeeds.push(g0[side] + ' -> ' + g[side]); return; }
      if (g[side] === want) resolved++; else wrongSeeds.push(d.name + ' ' + g0.lbl + ' ' + g0[side] + ': ' + g[side] + ' (want ' + want + ')');
    });
  })));
  check('Every group place in the playoffs gets the right team', resolved > 0 && wrongSeeds.length === 0,
    resolved + ' slots seeded' + (wrongSeeds.length ? '; wrong: ' + wrongSeeds.join('; ') : ''));
  check('No playoff slot waits for a group place that does not exist (#51)', ghost.length === 0, ghost.join('; '));
  const tgWrong = [];
  (savedResult.sched.trainingGames || []).forEach((tg0, i) => ['t1', 't2'].forEach((side) => {
    const want = seeded(tg0.divName, tg0[side]);
    if (want) { if (nowSched.trainingGames[i][side] !== want) tgWrong.push(tg0[side]); }
  }));
  check('Training games that wait for a group place get the right team', tgWrong.length === 0, tgWrong.join('; '));
  const drift = gamesOf(nowSched).filter((x) => x.g.lbl && re.test(x.g.t1 || '') && seeded(x.div, x.g.t1));
  known('The Schedule tab keeps showing group places after seeding (playoffs are stored twice)', drift.length > 0,
    'story 5.2, #69', drift.length + ' playoff games on the Schedule tab not seeded');

  section('FLOW 5 — Schedule Audit');
  p.doc.getElementById('auditBtn').click();
  await until(() => p.requests.some((r) => r.url === '/api/health-report'), 2000);
  const auditOpen = p.doc.getElementById('auditModal').classList.contains('active');
  check('Audit Schedule opens its report', auditOpen);
  const auditText = p.doc.getElementById('auditContent').textContent;
  check('The report lists its checks', /pass/i.test(auditText) && auditText.length > 200, auditText.length + ' characters');
  // The Audit counts rest as the solver does (#46), so the solver's own
  // schedule passes it: no false alarms.
  const restRows = p.win._testExports.runScheduleAudit().checks.filter((c) => /^(Team rest|Venue-change rest|Final and later)/.test(c.label));
  check('On the solver\'s schedule the rest and semi-final rows pass', restRows.length === 3 && restRows.every((c) => c.pass && !c.soft),
    restRows.map((c) => c.label.slice(0, 24) + ': ' + c.count + (c.violations[0] ? ' (' + c.violations[0] + ')' : '')).join(' | '));
  const hr = (p.requests.find((r) => r.url === '/api/health-report') || {}).body;
  check('The audit asks the server for the health report with every game',
    hr && canon(setupData(withoutEventSettings(hr.config))) === canon(setupData(config)) && hasDefaultEventSettings(hr.config) &&
      hr.games.length === gamesOf(nowSched).length,
    hr ? hr.games.length + ' games' : 'no request');
  p.doc.getElementById('auditCloseBtn').click();

  section('FLOW 6 — Save JSON');
  const beforeSave = plain(p.win._testExports.buildSnapshot());
  p.doc.getElementById('jsonExportBtn').click();
  await tick(20);
  check('Save JSON makes one file', p.downloads.blobs.length === 1);
  const savedText = p.downloads.blobs.length ? await readBlob(p.win, p.downloads.blobs[0]) : '{}';
  check('The saved file holds the page state', canon(JSON.parse(savedText)) === canon(beforeSave));

  section('FLOW 7 — Edit Mode: move one group game to a free slot');
  p.doc.getElementById('editModeBtn').click();
  await tick(20);
  const before = gamesOf(p.win._testExports.getSched()).map((x) => ({ ref: x.g, key: slotKey(x) }));
  // In a full schedule a game may have no free slot without a warning, so
  // try day-1 group games until one has.
  const groupCards = Array.from(p.doc.querySelectorAll('#schedOut .gc')).filter((gc) => {
    const ref = gc.querySelector('[data-day][data-gi]');
    return ref && ref.dataset.day === '0' && !gameOfInput(p, ref).lbl;
  });
  let moving = null, from = null, target = null, opened = false, tried = 0;
  for (const card of groupCards) {
    const g = gameOfInput(p, card.querySelector('[data-day][data-gi]'));
    card.click();
    tried++;
    opened = opened || p.doc.getElementById('moveGameModal').classList.contains('active');
    for (const slot of Array.from(p.doc.querySelectorAll('#mgSlotGrid .mg-slot.mg-free'))) {
      if (slot.classList.contains('mg-current')) continue;
      slot.click();
      if (!p.doc.getElementById('mgMove').disabled) { target = slot.dataset; break; }
    }
    if (target) { moving = g; from = { time: g.time, court: g.court }; break; }
    p.doc.getElementById('mgClose').click();
  }
  check('Clicking a game in Edit Mode opens the move window', opened);
  check('A free slot without warnings is offered', !!target,
    (target ? 'Day ' + (+target.day + 1) + ' ' + target.time + ' ' + target.court + ', ' : '') + tried + ' game(s) tried');
  if (target) {
    p.doc.getElementById('mgMove').click();
    await tick(20);
    const after = gamesOf(p.win._testExports.getSched());
    const moved = after.find((x) => x.g === moving);
    check('The game is at its new slot', moved && moved.day === +target.day && moving.time === target.time && moving.court === target.court,
      from.time + ' ' + from.court + ' -> ' + moving.time + ' ' + moving.court);
    const untouched = before.filter((b) => b.ref !== moving);
    const changed = untouched.filter((b) => !after.some((x) => x.g === b.ref && slotKey(x) === b.key));
    check('Every other game stays where it was', after.length === before.length && changed.length === 0,
      after.length + ' games, ' + changed.length + ' changed');
    const clash = after.filter((x) => x.g !== moving && x.day === moved.day && x.g.time === moving.time &&
      ([x.g.t1, x.g.t2].includes(moving.t1) || [x.g.t1, x.g.t2].includes(moving.t2) || x.g.court === moving.court));
    check('The move does not double-book a team or a court', clash.length === 0);
    const box = p.doc.getElementById('ruleCheckBox');
    const first = box ? Array.from(box.querySelectorAll('.rule-check-first')).map((e) => e.textContent) : [];
    check('After the move, the rule check says it may be out of date (#49)',
      !!box && box.getAttribute('data-state') === 'checked moved' && first.length === 1 &&
      first[0] === '⚠️ You moved games after this check, so it may be out of date. Press 🔍 Audit Schedule to check the schedule as it is now.',
      first.join(' | '));
  }
  check('No script errors on page 1', p.pageErrors.length === 0, p.pageErrors.join(' | '));
  p.win.close();
  return { savedText, beforeSave };
}

// ── Page 2 ───────────────────────────────────────────────────────────────────
async function pageTwo(savedText, beforeSave) {
  section('FLOW 8 — Load JSON in a fresh page');
  const p = await openPage();
  chooseFile(p, 'jsonImportInput', new p.win.File([savedText], 'saved.json', { type: 'application/json' }));
  const loaded = await until(() => { const s = p.win._testExports.getSched(); return s && s.gameDays; });
  await acceptDialogs(p, 200);
  check('The saved file loads', loaded);
  const afterLoad = plain(p.win._testExports.buildSnapshot());
  const diff = Object.keys(beforeSave).filter((k) => canon(setupData(beforeSave)[k]) !== canon(setupData(afterLoad)[k]));
  check('Save then Load gives the same data', diff.length === 0,
    diff.length ? diff.map((k) => firstDiff(setupData(beforeSave)[k], setupData(afterLoad)[k], k)).join('; ')
                : 'all ' + Object.keys(beforeSave).length + ' parts (team order aside)');
  const loadedSetup = plain(p.win._testExports.buildSolverConfig());
  const box = p.doc.getElementById('ruleCheckBox');
  check('The rule check comes back with the file, still about this setup (#49)',
    !!box && box.getAttribute('data-state') === (JSON.parse(savedText).sched.editedByHand ? 'checked moved' : 'checked'),
    box ? box.getAttribute('data-state') : 'no box');
  check('The loaded page sends the same setup to the server',
    canon(setupData(withoutEventSettings(loadedSetup))) === canon(setupData(config)) && hasDefaultEventSettings(loadedSetup),
    firstDiff(setupData(config), setupData(withoutEventSettings(loadedSetup))) || JSON.stringify(eventSettingsOf(loadedSetup)));

  section('FLOW 9 — Excel export: every game has a row');
  p.doc.getElementById('exportXLSXBtn').click();
  await tick(20);
  check('Excel export makes one workbook', p.downloads.workbooks.length === 1);
  const wb = p.downloads.workbooks[0].wb;
  const sched = p.win._testExports.getSched();
  const daySheets = wb.SheetNames.filter((n) => n !== 'Group Stage');
  check('One sheet per day', daySheets.length === sched.gameDays.length, daySheets.join(', '));
  const perDay = daySheets.map((name, di) => {
    const rows = p.win.XLSX.utils.sheet_to_json(wb.Sheets[name], { header: 1, defval: '' }).slice(3);
    const gameRows = rows.filter((r) => r[1] !== '' && r[1] !== 'LUNCH TIME' || r[2] === 'TRAINING').length;
    const want = gamesOf(sched).filter((x) => x.day === di).length + (sched.trainingGames || []).filter((t) => t.day === di).length;
    return { name, gameRows, want };
  });
  const short = perDay.filter((d) => d.gameRows !== d.want);
  check('Each day sheet has one row per game', short.length === 0,
    perDay.map((d) => d.name + ' ' + d.gameRows + '/' + d.want).join(', '));

  section('FLOW 10 — Validate Edited Excel on the unchanged file');
  const bytes = p.win.XLSX.write(wb, { type: 'array', bookType: 'xlsx' });
  chooseFile(p, 'xlsxValidateInput', new p.win.File([new Uint8Array(bytes)], 'edited.xlsx'));
  const sent = await until(() => p.requests.some((r) => r.url === '/api/validate'));
  check('The page sends the Excel schedule to the validator', sent);
  const req = (p.requests.find((r) => r.url === '/api/validate') || {}).body || { games: [], originalGames: [] };
  const extra = multisetDiff(req.games, req.originalGames), missing = multisetDiff(req.originalGames, req.games);
  check('An unchanged Excel file gives exactly the original games', extra.length === 0 && missing.length === 0 && req.games.length > 0,
    req.games.length + ' games; ' + extra.length + ' new, ' + missing.length + ' lost');
  check('The validate request carries the same setup',
    canon(setupData(withoutEventSettings(req.config))) === canon(setupData(config)) && hasDefaultEventSettings(req.config),
    firstDiff(setupData(config), setupData(withoutEventSettings(req.config))) || JSON.stringify(eventSettingsOf(req.config)));
  await until(() => p.doc.getElementById('auditModal').classList.contains('active'), 2000);
  check('The validator report is shown', p.doc.getElementById('auditModal').classList.contains('active'));
  const vbox = p.doc.getElementById('ruleCheckBox');
  check('The schedule from the Excel file is no longer the one the rule check saw, and the box says so (#49)',
    !!vbox && vbox.getAttribute('data-state') === 'checked moved', vbox ? vbox.getAttribute('data-state') : 'no box');
  // The server tests (story 2.8) post this exact request to the real /api/validate.
  const canonReq = JSON.stringify(req, null, 1) + '\n';
  if (UPDATE || !fs.existsSync(VALIDATE_REQUEST)) {
    fs.writeFileSync(VALIDATE_REQUEST, canonReq);
    console.log('  WROTE ' + path.relative(ROOT, VALIDATE_REQUEST));
  }
  check('The validate request matches the saved one the server tests use',
    canon(readJson(VALIDATE_REQUEST)) === canon(req),
    'if the page changed it on purpose: node flow-tests.js --update');
  check('No script errors on page 2', p.pageErrors.length === 0, p.pageErrors.join(' | '));
  p.win.close();
}

(async function main() {
  console.log('Whole-flow page tests on the saved solver result for ' + SETUP);
  const flows = [['0', pageZero], ['0b', pageZeroB], ['0d', pageZeroD], ['0e', pageZeroE], ['0i', pageZeroI],
    ['0f', pageZeroF], ['0g', pageZeroG], ['0h', pageZeroH],
    ['1', async () => { const { savedText, beforeSave } = await pageOne(); await pageTwo(savedText, beforeSave); }]];
  const chosen = flows.filter(([id]) => (!ONLY || id === ONLY) && id !== SKIP);
  if (!chosen.length || (SKIP && chosen.length === flows.length)) {
    console.error('No flow named ' + (ONLY || SKIP) + '. Flows: ' + flows.map(([id]) => id).join(', '));
    process.exit(2);
  }
  for (const [, flow] of chosen) await flow();
  console.log('\n' + passed + ' passed, ' + failed + ' failed, ' + knownCount + ' known issues');
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
