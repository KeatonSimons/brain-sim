/* brain-sim page: draws the brain, maps events to regions, replays the last hour.
 * Inputs (all local, nothing is fetched from the internet):
 *   window.BRAIN_REGIONS  regions.js     the region map (source: brainsim/regions.json)
 *   window.BRAIN_MESH     brain-mesh.js  the packed anatomical mesh (CC BY-SA 3.0, see NOTICE)
 *   window.BRAIN_DATA     data.js        events from an adapter (optional)
 *   window.BRAIN_DEMO     demo-data.js   synthetic demo events (used when there is no data.js, or with ?demo)
 * The page only ever shows numbers, times and words from its own templates. Event documents carry no free text,
 * and a dropped JSON file is stripped to the same schema before use (normalizeDoc below). */
(function () {
'use strict';
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
function warn(msg) { const w = $('warn'); w.hidden = false; w.textContent = msg; }

/* the layout class and hint are set before anything can stop the page, so even a failure screen fits a phone */
(function early() {
  const w = window.innerWidth, h = window.innerHeight, compact = w < 760 || w / h < 0.9;
  document.body.classList.toggle('compact', compact);
  const hn = document.getElementById('hint');
  if (hn && compact) hn.textContent = 'Tap a region · drag the timeline to replay';
})();
const R = window.BRAIN_REGIONS, M = window.BRAIN_MESH, T = window.THREE;
if (!R) { warn('The region map is missing (web/regions.js). Run: python3 -m brainsim demo'); $('loading').textContent = 'Nothing to draw'; return; }

/* ---------------------------------------------------------------- data */
const KINDS = ['prompt', 'reply', 'plan', 'act', 'read', 'search', 'recall', 'remember', 'flag', 'link', 'hook', 'block', 'error', 'correct', 'delegate', 'report', 'compact', 'schedule', 'surprise'];
const TOOLS = new Set(['Bash', 'Edit', 'Write', 'MultiEdit', 'NotebookEdit', 'Read', 'Grep', 'Glob', 'LS', 'WebFetch', 'WebSearch', 'TodoWrite', 'Task', 'Agent', 'ToolSearch', 'Skill', 'BashOutput', 'KillShell', 'ExitPlanMode', 'EnterPlanMode', 'TaskCreate', 'TaskUpdate', 'TaskList', 'TaskGet', 'TaskStop', 'NotebookRead', 'outside', 'other']);
const HOOKS = new Set(['SessionStart', 'SessionEnd', 'UserPromptSubmit', 'PreToolUse', 'PostToolUse', 'PostToolUseFailure', 'Stop', 'SubagentStart', 'SubagentStop', 'Notification', 'PreCompact', 'PostCompact', 'PermissionRequest', 'other']);
const SETUP_KEYS = ['memoryNotes', 'importantNotes', 'linkedNotes', 'hooks', 'guards', 'schedules', 'agents', 'skills', 'predictions'];
const num = (v) => typeof v === 'number' && isFinite(v);
/* Time rules, identical to brainsim/format.py to_unix(): unix seconds or milliseconds, or ISO 8601 with any number of
 * fraction digits and Z / +hh:mm / +hhmm (no zone = UTC, a date alone = UTC midnight); only years 2000-2100. */
const ISO = /^([0-9]{4})-([0-9]{2})-([0-9]{2})(?:[Tt ]([0-9]{2}):([0-9]{2})(?::([0-9]{2})(?:[.,]([0-9]+))?)?)?[ \t]*([Zz]|[+-][0-9]{2}(?::?[0-9]{2})?)?$/;
function toUnix(v) {
  let f;
  if (typeof v === 'number') { if (!isFinite(v)) return null; f = v > 1e11 ? v / 1000 : v; }
  else if (typeof v === 'string') {
    const m = ISO.exec(v.replace(/^[ \t\r\n]+|[ \t\r\n]+$/g, '')); if (!m) return null;
    const y = +m[1], mo = +m[2], d = +m[3], h = +(m[4] || 0), mi = +(m[5] || 0), s = +(m[6] || 0);
    const base = Date.UTC(y, mo - 1, d, h, mi, s), c = new Date(base);
    if (c.getUTCFullYear() !== y || c.getUTCMonth() !== mo - 1 || c.getUTCDate() !== d || h > 23 || mi > 59 || s > 59) return null;
    f = base / 1000 + (m[7] ? parseFloat('0.' + m[7]) : 0);
    const tz = m[8];
    if (tz && tz !== 'Z' && tz !== 'z') { const dg = tz.slice(1).replace(':', ''); f += (tz[0] === '+' ? -1 : 1) * (+dg.slice(0, 2) * 3600 + +(dg.slice(2, 4) || 0) * 60); }
  } else return null;
  return f >= 946684800 && f <= 4102444800 ? f : null;
}
const r2 = (x) => Math.round(x * 100) / 100, r3 = (x) => Math.round(x * 1000) / 1000;

/* Mirror of brainsim/format.py normalize(): keeps schema fields only, never free text. tests/normalizer_cases.json
 * runs the same documents through both and fails on any difference. */
function normalizeDoc(doc) {
  if (!doc || typeof doc !== 'object' || Array.isArray(doc)) throw new Error('not a JSON object');
  if ('format' in doc && doc.format !== 'brain-sim/1') throw new Error('unknown format');
  if ('events' in doc && !Array.isArray(doc.events)) throw new Error('events must be a list');
  const generated = 'generated' in doc ? toUnix(doc.generated) : Date.now() / 1000;
  if (generated === null) throw new Error('bad "generated" time');
  const window_ = num(doc.window) ? Math.max(60, Math.min(7 * 86400, Math.trunc(doc.window))) : 3600;
  const sessions = new Map(); const events = [];
  for (const e of doc.events || []) {
    if (!e || typeof e !== 'object' || Array.isArray(e) || KINDS.indexOf(e.kind) < 0) continue;
    const t = toUnix(e.t); if (t === null || t > generated + 1 || t < generated - window_) continue;
    const key = typeof e.session === 'string' ? 'string:' + e.session : num(e.session) ? 'number:' + e.session : 'number:1';   // 2 and 2.0 are one session, 1 and "1" two
    if (!sessions.has(key)) sessions.set(key, Math.min(sessions.size + 1, 99));
    const ev = { t: r2(t), kind: e.kind, session: sessions.get(key), agent: num(e.agent) ? Math.max(0, Math.min(99, Math.trunc(e.agent))) : 0 };
    if ('tool' in e) ev.tool = TOOLS.has(e.tool) ? e.tool : (typeof e.tool === 'string' && e.tool.indexOf('mcp__') === 0 ? 'outside' : 'other');
    if ('hook' in e) ev.hook = HOOKS.has(e.hook) ? e.hook : 'other';
    if (typeof e.ok === 'boolean') ev.ok = e.ok;
    events.push(ev);
  }
  events.sort((a, b) => a.t - b.t);
  const counts = {}; for (const e of events) counts[e.kind] = (counts[e.kind] || 0) + 1;   // true totals, before any thinning
  const c0 = doc.counts && typeof doc.counts === 'object' && !Array.isArray(doc.counts) ? doc.counts : {};
  for (const k of KINDS) if (num(c0[k]) && c0[k] > (counts[k] || 0)) counts[k] = Math.min(1e9, Math.trunc(c0[k]));   // a document already thinned by Python keeps its totals
  const setup = {}; const s0 = doc.setup && typeof doc.setup === 'object' && !Array.isArray(doc.setup) ? doc.setup : {};
  for (const k of SETUP_KEYS) { const v = s0[k]; if (typeof v === 'boolean') setup[k] = +v; else if (num(v)) setup[k] = Math.max(0, Math.min(1e9, Math.trunc(v))); }
  const baseline = {}; const b0 = doc.baseline && typeof doc.baseline === 'object' && !Array.isArray(doc.baseline) ? doc.baseline : {};
  for (const k of KINDS) if (num(b0[k]) && b0[k] >= 0) baseline[k] = r3(Math.min(b0[k], 1e9));
  const source = ['demo', 'claude-code', 'json'].indexOf(doc.source) >= 0 ? doc.source : 'json';
  let kept = events;
  if (events.length > 6000) { const step = events.length / 6000; kept = []; for (let i = 0; i < 6000; i++) kept.push(events[Math.floor(i * step)]); }   // thin evenly, as in Python
  return { format: 'brain-sim/1', source, generated: r2(generated), window: window_, setup, baseline, sessions: Math.min(Math.max(sessions.size, num(doc.sessions) ? Math.trunc(doc.sessions) : 0), 99), counts, events: kept };
}

const params = new URLSearchParams(location.search);
let D; let isDemo = false;
try {
  if (window.BRAIN_DATA && !params.has('demo')) D = normalizeDoc(window.BRAIN_DATA);
  else if (window.BRAIN_DEMO) { D = normalizeDoc(window.BRAIN_DEMO); isDemo = true; }
} catch (err) { warn('The data file could not be read (' + err.message + '). Showing nothing.'); }
if (!D) { if (!$('warn').textContent) warn('No data to show. Run: python3 -m brainsim demo'); $('loading').textContent = 'Nothing to draw'; return; }
function anchorDemo(doc) {          // the demo always plays as "the hour ending now"
  const shift = Date.now() / 1000 - doc.generated;
  doc.events.forEach((e) => { e.t += shift; }); doc.generated += shift; return doc;
}
if (isDemo) anchorDemo(D);

/* ---------------------------------------------------------------- regions, levels, states */
const REG = R.regions, RID = Object.create(null); REG.forEach((r, i) => { RID[r.id] = i; });
const KIND_REGION = {}; REG.forEach((r) => (r.kinds || []).forEach((k) => { KIND_REGION[k] = r.id; }));
const TOOLISH = new Set(['act', 'read', 'search']);
const NEEDS = {   // capability -> is it present in this setup?
  memory: (s) => (s.memoryNotes || 0) > 0, links: (s) => (s.linkedNotes || 0) > 0, hooks: (s) => (s.hooks || 0) > 0,
  guards: (s) => (s.guards || 0) > 0, schedules: (s) => (s.schedules || 0) > 0, predictions: (s) => (s.predictions || 0) > 0,
};
const NOUN = { prompt: ['message', 'messages'], reply: ['answer', 'answers'], plan: ['plan update', 'plan updates'], act: ['action', 'actions'],
  read: ['read', 'reads'], search: ['search', 'searches'], recall: ['note recalled', 'notes recalled'], remember: ['note saved', 'notes saved'],
  flag: ['important rule pulled in', 'important rules pulled in'], link: ['linked recall', 'linked recalls'], hook: ['hook run', 'hook runs'],
  block: ['action stopped', 'actions stopped'], error: ['failure', 'failures'], correct: ['fix after an error', 'fixes after an error'],
  delegate: ['hand-off', 'hand-offs'], report: ['report back', 'reports back'], compact: ['summary', 'summaries'],
  schedule: ['scheduled wake-up', 'scheduled wake-ups'], surprise: ['surprise', 'surprises'], choose: ['choice', 'choices'] };
let ST;   // derived state for the current document
function derive(doc) {
  const counts = Object.assign({}, doc.counts || {}), last = {}, seen = {};
  for (const e of doc.events) { seen[e.kind] = (seen[e.kind] || 0) + 1; last[e.kind] = e.t; }
  for (const k in seen) if (!(counts[k] >= seen[k])) counts[k] = seen[k];      // exact totals; never fewer than the replay holds
  const choose = (counts.act || 0) + (counts.read || 0) + (counts.search || 0);
  const regions = {};
  const ns = [];
  for (const r of REG) {
    const kinds = r.id === 'choose' ? ['act', 'read', 'search'] : (r.kinds || []);
    const n = r.id === 'choose' ? choose : kinds.reduce((a, k) => a + (counts[k] || 0), 0);
    const usual = r.id === 'choose' ? ['act', 'read', 'search'].reduce((a, k) => a + (doc.baseline[k] || 0), 0) : kinds.reduce((a, k) => a + (doc.baseline[k] || 0), 0);
    const lastT = Math.max(-1, ...kinds.map((k) => last[k] || -1));
    const has = !r.needs || !NEEDS[r.needs] || NEEDS[r.needs](doc.setup);
    regions[r.id] = { n, usual, lastT, gap: !has && n === 0, level: 0, kinds };
    if (n > 0) ns.push(n);
  }
  const perHour = 3600 / doc.window;                 // the baseline is per hour; the window may be longer or shorter
  ns.sort((a, b) => a - b); const med = ns.length ? ns[ns.length >> 1] * perHour : 1;
  for (const id in regions) { const g = regions[id]; g.rate = g.n * perHour; const u = g.usual > 0 ? g.usual : med; g.level = g.rate / (g.rate + u); }
  const sessions = new Set(doc.events.map((e) => e.session));
  return { regions, sessions: [...sessions].sort((a, b) => a - b), counts };
}
ST = derive(D);

/* ---------------------------------------------------------------- words */
/* the replayed window in words: "hour", "6 hours", "2 days" */
function span() {
  const w = D.window;
  if (Math.abs(w - 3600) <= 30) return 'hour';
  if (w < 5400) { const m = Math.max(1, Math.round(w / 60)); return m === 1 ? 'minute' : `${m} minutes`; }   // up to 90 minutes, said in minutes
  const h = Math.round(w / 1800) / 2;                 // then to the half hour: 1.5 hours, 6 hours
  return h < 48 ? `${h} hours` : `${Math.round(h / 24)} days`;
}
const spanThis = () => (/^(hour|minute)$/.test(span()) ? 'this ' + span() : 'these ' + span());
const spanLast = () => 'the last ' + span();
const clockFmt = (t) => {             // a window of most of a day or more names the day too: "Tue 5:07 PM"
  const d = new Date(t * 1000), time = d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  return D && D.window >= 72000 ? d.toLocaleDateString([], { month: 'short', day: 'numeric' }) + ', ' + time : time;
};
function ago(sec) { const m = Math.round(sec / 60); if (m < 1) return 'just now'; if (m < 60) return m + ' min ago'; const h = Math.round(m / 60); return h < 36 ? h + (h === 1 ? ' hour ago' : ' hours ago') : Math.round(h / 24) + ' days ago'; }
const who = (e) => e.agent ? `A helper in session ${e.session}` : `Session ${e.session}`;
const HOOKWORD = { SessionStart: 'start-of-session', SessionEnd: 'end-of-session', UserPromptSubmit: 'new-message', PreToolUse: 'before-tool', PostToolUse: 'after-tool',
  PostToolUseFailure: 'tool-failed', Stop: 'end-of-turn', SubagentStart: 'helper-start', SubagentStop: 'helper-finished', Notification: 'notification',
  PreCompact: 'before-summary', PostCompact: 'after-summary', PermissionRequest: 'permission' };
function act(tool) { return ({ Bash: 'ran a command', Edit: 'edited a file', MultiEdit: 'edited a file', Write: 'wrote a file', NotebookEdit: 'edited a notebook',
  outside: 'used an outside tool', Skill: 'used a skill', KillShell: 'stopped a background command' })[tool] || 'took an action'; }
function read(tool) { return ({ Read: 'read a file', WebFetch: 'opened a web page', NotebookRead: 'read a notebook', BashOutput: 'checked a running command', outside: 'looked something up with an outside tool' })[tool] || 'read something'; }
function search(tool) { return ({ Grep: 'searched the code', Glob: 'looked for files', LS: 'listed a folder', WebSearch: 'searched the web', ToolSearch: 'looked for a tool' })[tool] || 'searched'; }
function sentence(e) {
  const s = who(e);
  switch (e.kind) {
    case 'prompt': return `A person sent session ${e.session} a message`;
    case 'reply': return `${s} answered`;
    case 'plan': return `${s} updated its plan`;
    case 'act': return e.ok === false ? `${s} tried an action that failed` : `${s} ${act(e.tool)}`;
    case 'read': return `${s} ${read(e.tool)}`;
    case 'search': return `${s} ${search(e.tool)}`;
    case 'recall': return `${s} recalled a memory note`;
    case 'remember': return `${s} saved a new memory note`;
    case 'flag': return `${s} pulled in a rule marked important`;
    case 'link': return `${s} followed a link to related notes`;
    case 'hook': return HOOKWORD[e.hook] ? `${/^[aeiou]/.test(HOOKWORD[e.hook]) ? 'An' : 'A'} ${HOOKWORD[e.hook]} hook ran in session ${e.session}` : `A hook ran in session ${e.session}`;
    case 'block': return `A guard stopped an action in session ${e.session}`;
    case 'error': return e.tool === 'Bash' ? `A command failed in session ${e.session}` : `Something failed in session ${e.session}`;
    case 'correct': return `${s} tried again and got it right`;
    case 'delegate': return `Session ${e.session} handed work to a helper`;
    case 'report': return `A helper reported back to session ${e.session}`;
    case 'compact': return `${s} summarized its own context to keep going`;
    case 'schedule': return `A scheduled job woke up as session ${e.session}`;
    case 'surprise': return `${s} got a result it did not expect`;
  }
  return `${s} did something`;
}
const NOTABLE = new Set(['prompt', 'reply', 'plan', 'remember', 'flag', 'link', 'block', 'error', 'correct', 'delegate', 'report', 'compact', 'schedule', 'surprise']);
function nowLine(r, g) {
  const kinds = r.id === 'choose' ? ['choose'] : r.kinds;
  if (g.n === 0) return `Nothing in ${spanThis()}${g.usual > 0 ? `, against about ${fmtN(g.usual)} in a usual hour` : ''}.`;
  const parts = kinds.map((k) => { const c = k === 'choose' ? g.n : (ST.counts[k] || 0); const w = NOUN[k] || ['event', 'events']; return c ? `${fmtN(c)} ${c === 1 ? w[0] : w[1]}` : ''; }).filter(Boolean);
  let cmp = '';
  if (g.usual > 0) {
    const q = g.rate / g.usual, one = span() === 'hour';
    cmp = q > 1.8 ? `, about ${Math.round(q)} times ${one ? 'a usual hour' : 'the usual rate'}` : q > 1.2 ? (one ? ', more than a usual hour' : ', above the usual rate')
      : q < 0.55 ? (one ? ', fewer than a usual hour' : ', below the usual rate') : (one ? ', about a usual hour' : ', about the usual rate');
  }
  return `${parts.join(' and ')} in ${spanThis()}${cmp}.`;
}
function fmtN(n) { n = Math.round(n); return n >= 10000 ? (n / 1000).toFixed(0) + 'k' : n >= 1000 ? (n / 1000).toFixed(1) + 'k' : String(n); }
function setupLine(r) {
  const s = D.setup;
  const v = (k) => (s[k] === undefined ? null : s[k]);
  switch (r.needs) {
    case 'memory': return v('memoryNotes') === null ? '' : `${fmtN(s.memoryNotes)} notes in long-term memory${v('importantNotes') ? `, ${fmtN(s.importantNotes)} marked important` : ''}.`;
    case 'links': return v('linkedNotes') === null ? '' : `${fmtN(s.linkedNotes)} notes link to other notes.`;
    case 'hooks': return v('hooks') === null ? '' : `${fmtN(s.hooks)} hook${s.hooks === 1 ? '' : 's'} installed.`;
    case 'guards': return v('guards') === null ? '' : `${fmtN(s.guards)} guard${s.guards === 1 ? '' : 's'} in place.`;
    case 'schedules': return v('schedules') === null ? '' : `${fmtN(s.schedules)} scheduled job${s.schedules === 1 ? '' : 's'}.`;
  }
  return '';
}
const GRADE = { ESTABLISHED: 'Well established', SUPPORTED: 'Supported', CONTESTED: 'Debated' };
function cardHTML(id) {
  if (id === 'about') return aboutHTML();
  const r = REG[RID[id]], g = ST.regions[id];
  const head = `<span class="k"><span class="dot" style="background:${g.gap ? '#4d5296' : r.color}"></span>${esc(r.anat)}</span>
    <div class="nm">${esc(r.name)}</div><p class="wh">${esc(r.what)}</p>`;
  const sl = setupLine(r);
  let body;
  if (g.gap) body = `<div class="row dark"><b>Dark: not in this setup</b><span>${esc(r.light || 'This setup has nothing doing this job yet.')}</span></div>${sl ? `<div class="row"><b>Your setup</b><span>${esc(sl)}</span></div>` : ''}`;
  else body = `<div class="row"><b>In the replayed ${span()}</b><span>${esc(nowLine(r, g))}</span></div>`
    + `<div class="row"><b>Latest in ${spanThis()}</b><span>${g.lastT > 0 ? esc(clockFmt(g.lastT)) : `Nothing in ${spanThis()}.`}</span></div>`
    + (sl ? `<div class="row"><b>Your setup</b><span>${esc(sl)}</span></div>` : '');
  return head + body + `<div class="ft">The science: ${esc(r.science)} <span class="grade-${esc(r.grade)}">${esc(GRADE[r.grade] || '')}.</span> The mapping is an analogy.</div>`;
}
function aboutHTML() {
  const credit = 'Brain mesh: "Brain for Blender" by Anderson M. Winkler (brainder.org), simplified for the web.';
  return `<span class="k">About this picture</span><div class="nm">A map by analogy</div>
    <p class="wh">Each region is a real part of the brain, lit by the part of an agent setup that does a similar job. Brightness is activity per hour against a usual hour. Moving lights are one step setting off the next inside the same session. Dark regions are jobs this setup does not do yet.</p>
    <div class="row"><b>The data</b><span>${isDemo ? 'Synthetic demo data. No real person, machine or session is shown.' : esc(`${fmtN(Object.values(D.counts || {}).reduce((a, b) => a + b, 0) || D.events.length)} events from ${D.sessions} session${D.sessions === 1 ? '' : 's'}, read by the ${D.source === 'claude-code' ? 'Claude Code' : 'JSON'} adapter. Only kinds, times and counts are kept.`)}</span></div>
    <div class="keys"><kbd>← →</kbd><span>step through regions</span><kbd>Esc</kbd><span>back to the whole brain</span><kbd>Space</kbd><span>pause or play the replay</span><kbd>Drop</kbd><span>a brain-sim JSON file to view it</span></div>
    <div class="row"><b>Honest limits</b><span>An agent setup does not work like a brain. Only well-evidenced mechanisms were borrowed, and debated ones say so.</span></div>
    <div class="ft">${esc(credit)} Mesh licence: <a href="https://creativecommons.org/licenses/by-sa/3.0/" target="_blank" rel="noopener">CC BY-SA 3.0</a>. Renderer: three.js (MIT). Type: IBM Plex Sans (SIL OFL 1.1).</div>`;
}

/* ---------------------------------------------------------------- top chrome */
function chrome() {
  const pill = $('pill');
  if (isDemo) { pill.hidden = false; pill.textContent = W && W < 400 ? 'Demo data' : 'Demo · synthetic data'; } else pill.hidden = true;
  $('timeline').setAttribute('aria-label', 'Replay position in ' + spanLast());
  const age = Date.now() / 1000 - D.generated;
  $('tl-a').textContent = clockFmt(D.generated - D.window);
  $('tl-b').textContent = clockFmt(D.generated);
  const mode = $('mode');
  if (!isDemo && age < -300) mode.innerHTML = `<span class="amber">This data is dated ${esc(ago(-age).replace(' ago', ''))} ahead of this clock</span>`;
  else if (isDemo || age < 1800) mode.innerHTML = paused ? 'Replay paused' : narrow() ? `Replaying ${spanLast()}` : `Replaying ${spanLast()} <span style="color:var(--faint)">·</span> ${Math.round(LOOP / 60)} min loop`;
  else mode.innerHTML = `<span class="amber">Replaying the ${esc(span())} before ${esc(clockFmt(D.generated))}, ${esc(ago(age))}</span>`;
  const box = $('sessions'); box.innerHTML = '';
  ST.sessions.slice(0, 12).forEach((s) => { const d = document.createElement('span'); d.className = 'sess'; d.id = 'sess' + s; d.innerHTML = `<i></i>S${s}`; box.appendChild(d); });
  if (ST.sessions.length > 12) { const d = document.createElement('span'); d.className = 'sess'; d.textContent = `+${ST.sessions.length - 12}`; box.appendChild(d); }
}

/* ---------------------------------------------------------------- three.js scene */
if (!M) { warn('The brain mesh is missing (web/brain-mesh.js).'); $('loading').textContent = 'The brain shape is missing'; return; }
if (!T || !T.WebGLRenderer) { warn('A page file is missing (web/vendor/three.cjs).'); $('loading').textContent = 'A page file is missing'; return; }
const canvas = $('gl');
let renderer = null;    // without WebGL the brain is not drawn, but cards, captions and the timeline still work
try { renderer = new T.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance' }); }
catch (err) { warn('This screen cannot draw 3D (WebGL is off or unavailable). The cards and the replay still work: use the arrow keys.'); }
if (renderer) {
  canvas.addEventListener('webglcontextlost', (e) => { e.preventDefault(); warn('The graphics card reset. Reload the page to bring the brain back.'); });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.autoClear = false;
}
const scene = new T.Scene();
const camera = new T.PerspectiveCamera(26, 1, 10, 3000);
const brain = new T.Group(); scene.add(brain);

function b64(s, Type) { const bin = atob(s); const u8 = new Uint8Array(bin.length); for (let i = 0; i < bin.length; i++) u8[i] = bin.charCodeAt(i); return new Type(u8.buffer); }
const P16 = b64(M.pos, Int16Array), N8 = b64(M.nrm, Int8Array);
const NV = P16.length / 3, pos = new Float32Array(NV * 3), nrm = new Float32Array(NV * 3);
for (let i = 0; i < NV; i++) {   // FreeSurfer RAS (x right, y anterior, z up) -> three.js (x right, y up, z toward the viewer)
  pos[i * 3] = P16[i * 3] * M.meta.scale; pos[i * 3 + 1] = P16[i * 3 + 2] * M.meta.scale; pos[i * 3 + 2] = -P16[i * 3 + 1] * M.meta.scale;
  nrm[i * 3] = N8[i * 3] / 127; nrm[i * 3 + 1] = N8[i * 3 + 2] / 127; nrm[i * 3 + 2] = -N8[i * 3 + 1] / 127;
}
const aPos = new T.BufferAttribute(pos, 3), aNrm = new T.BufferAttribute(nrm, 3);
const MESHRX = REG.map((r) => (r.mesh || []).map((p) => new RegExp(p)));
function regionOfGroup(name) { for (let i = 0; i < REG.length; i++) for (const rx of MESHRX[i]) if (rx.test(name)) return REG[i].id; return null; }

const VS = `varying vec3 vN; varying vec3 vV;
  void main(){ vec4 mv = modelViewMatrix * vec4(position, 1.0); vV = -mv.xyz; vN = normalize(normalMatrix * normal); gl_Position = projectionMatrix * mv; }`;
const FS = `uniform vec3 uColor; uniform float uLevel, uPulse, uDim, uGap, uTime, uBase, uSel, uGain, uCam, uHover;
  varying vec3 vN; varying vec3 vV;
  void main(){
    vec3 n = vN; float nl = length(n); n = nl > 1e-4 ? n / nl : vec3(0.0, 0.0, 1.0); vec3 v = normalize(vV);
    float ndv = clamp(abs(dot(n, v)), 0.0, 1.0); float rim = pow(max(1.0 - ndv, 0.0), 2.3);
    vec3 L = normalize(vec3(-0.35, 0.75, 0.55));
    float dif = max(dot(n, L), 0.0); float fill = max(dot(n, normalize(vec3(0.6, -0.2, 0.7))), 0.0);
    float spec = pow(max(dot(n, normalize(L + v)), 0.0), 48.0);
    vec3 glass = mix(vec3(0.40, 0.60, 0.88), vec3(0.62, 0.56, 0.96), rim);
    vec3 col = glass * uBase * (0.02 + 0.42 * rim + 0.07 * dif + 0.02 * fill) + vec3(0.75, 0.85, 1.0) * uBase * spec * 0.10;
    float breathe = 0.9 + 0.1 * sin(uTime * 0.7);
    vec3 lit = uColor * uGain * uLevel * breathe * (0.07 + 0.82 * rim + 0.13 * dif);
    lit += uColor * uGain * uPulse * (0.25 + 0.95 * rim);
    lit += uColor * uGap * (0.5 + 0.5 * uGain) * (0.02 + 0.40 * rim) * (0.7 + 0.3 * sin(uTime * 0.45));
    lit += uColor * (uSel * (1.0 - 0.75 * uGap) + 0.5 * uHover) * (0.10 + 0.6 * rim);
    float far = smoothstep(-30.0, 70.0, length(vV) - uCam);
    col *= mix(1.0, 0.36, far); lit *= mix(1.0, 0.6, far);
    col = col * (1.0 - 0.45 * uDim) + lit * (1.0 - 0.85 * uDim);
    col = clamp(col, 0.0, 8.0); if (col.r != col.r || col.g != col.g || col.b != col.b) col = vec3(0.0);
    gl_FragColor = vec4(col, 1.0);
  }`;
const mats = {};
function mat(region, outer) {
  const key = (region || 'base') + (outer ? ':o' : ':i'); if (mats[key]) return mats[key];
  const r = region ? REG[RID[region]] : null;
  const m = new T.ShaderMaterial({ vertexShader: VS, fragmentShader: FS, transparent: true, blending: T.AdditiveBlending, depthWrite: false,
    depthTest: outer, depthFunc: T.LessEqualDepth,
    uniforms: { uColor: { value: new T.Color(r ? r.color : '#9fb3c8') }, uLevel: { value: 0 }, uPulse: { value: 0 }, uDim: { value: 0 }, uSel: { value: 0 }, uHover: { value: 0 },
      uGap: { value: 0 }, uTime: { value: 0 }, uBase: { value: outer ? 0.92 : 0.12 }, uGain: { value: outer ? 1.0 : 0.22 }, uCam: { value: 470 } } });
  m.userData = { region, outer }; return (mats[key] = m);
}
const gapColor = new T.Color('#6f78ff');
const depthMat = new T.MeshBasicMaterial({ colorWrite: false });
const pickables = []; const regionVerts = {};
for (const g of M.groups) {
  const idx = b64(g.idx, Uint32Array);
  const geo = new T.BufferGeometry(); geo.setAttribute('position', aPos); geo.setAttribute('normal', aNrm); geo.setIndex(new T.BufferAttribute(idx, 1));
  geo.computeBoundingSphere();
  const region = regionOfGroup(g.id), outer = !!g.outer;
  if (outer) { const d = new T.Mesh(geo, depthMat); d.renderOrder = 0; brain.add(d); }
  const mesh = new T.Mesh(geo, mat(region, outer)); mesh.renderOrder = outer ? 1 : 2; mesh.userData = { region, outer }; brain.add(mesh);
  if (region) { pickables.push(mesh); const h = g.hemi === 'rh' ? 'rh' : 'lh'; (regionVerts[region] = regionVerts[region] || { lh: [], rh: [] })[h].push(idx); }
}
function applyStates() {
  for (const k in mats) { const m = mats[k], r = m.userData.region; if (!r) continue; const g = ST.regions[r];
    m.uniforms.uGap.value = g && g.gap ? 1 : 0; m.uniforms.uColor.value.set(g && g.gap ? gapColor : new T.Color(REG[RID[r]].color)); }
}
applyStates();
const anchors = {};
for (const r in regionVerts) {
  anchors[r] = {};
  for (const h of ['lh', 'rh']) {
    const lists = regionVerts[r][h].length ? regionVerts[r][h] : regionVerts[r][h === 'lh' ? 'rh' : 'lh'];
    let x = 0, y = 0, z = 0, n = 0; const seen = new Set();
    for (const idx of lists) for (let i = 0; i < idx.length; i++) { const v = idx[i]; if (seen.has(v)) continue; seen.add(v); x += pos[v * 3]; y += pos[v * 3 + 1]; z += pos[v * 3 + 2]; n++; }
    anchors[r][h] = new T.Vector3(x / n, y / n, z / n);
  }
}
const missing = REG.filter((r) => !anchors[r.id]).map((r) => r.id);
if (missing.length) warn('Some regions match no part of the mesh: ' + missing.join(', ') + '. Check their mesh patterns in regions.json.');

/* ---------------------------------------------------------------- signals along real pathways */
const ADJ = {}; (R.paths || []).forEach(([a, b]) => { (ADJ[a] = ADJ[a] || []).push(b); (ADJ[b] = ADJ[b] || []).push(a); });
function route(a, b) {      // shortest path over named pathways; a dark region is never passed through
  if (a === b) return [a];
  const prev = { [a]: null }, q = [a];
  while (q.length) {
    const x = q.shift();
    for (const y of ADJ[x] || []) {
      if (y in prev || (ST.regions[y] && ST.regions[y].gap && y !== b)) continue;
      prev[y] = x;
      if (y === b) { const p = [b]; let k = b; while (prev[k] !== null) { k = prev[k]; p.unshift(k); } return p; }
      q.push(y);
    }
  }
  return [a, b];
}
const MAXP = 80, TRAIL = 16;
const sigGeo = new T.BufferGeometry();
const sPos = new Float32Array(MAXP * TRAIL * 3), sCol = new Float32Array(MAXP * TRAIL * 3), sA = new Float32Array(MAXP * TRAIL);
sigGeo.setAttribute('position', new T.BufferAttribute(sPos, 3)); sigGeo.setAttribute('color', new T.BufferAttribute(sCol, 3)); sigGeo.setAttribute('alpha', new T.BufferAttribute(sA, 1));
const sigMat = new T.ShaderMaterial({ transparent: true, depthTest: false, depthWrite: false, blending: T.AdditiveBlending, vertexColors: true, uniforms: { uScale: { value: 1 } },
  vertexShader: `attribute float alpha; varying vec3 vC; varying float vA; uniform float uScale;
    void main(){ vC = color; vA = alpha; vec4 mv = modelViewMatrix * vec4(position, 1.0); gl_PointSize = uScale * (5.0 + 17.0 * alpha) * (900.0 / -mv.z); gl_Position = projectionMatrix * mv; }`,
  fragmentShader: `varying vec3 vC; varying float vA; void main(){ vec2 p = gl_PointCoord - 0.5; float d = dot(p, p); float a = exp(-d * 14.0) * vA; gl_FragColor = vec4((vC * 0.8 + 0.2) * a * 1.35, 1.0); }` });
const sigPts = new T.Points(sigGeo, sigMat); sigPts.frustumCulled = false; sigPts.renderOrder = 4; brain.add(sigPts);
const signals = [], tracts = [], pulses = {};
const CENTER = new T.Vector3(0, 4, 0);
function curveFor(path, h) {
  const pts = [];
  path.forEach((id, i) => { const a = anchors[id]; if (!a) return; const p = a[h].clone();
    if (pts.length) { const pr = pts[pts.length - 1]; pts.push(pr.clone().add(p).multiplyScalar(0.5).lerp(CENTER, 0.22)); }
    pts.push(p); });
  return pts.length > 1 ? new T.CatmullRomCurve3(pts, false, 'centripetal') : null;
}
function pulse(id, amt) { pulses[id] = Math.min(1.2, (pulses[id] || 0) + amt); }
function fire(from, to, h) {
  pulse(to, 0.9);
  if (!from || from === to || !anchors[from] || !anchors[to]) return;
  const curve = curveFor(route(from, to), h); if (!curve) return;
  const col = new T.Color(REG[RID[from]].color);
  signals.push({ curve, t: 0, dur: Math.min(4.2, 1.4 + curve.getLength() / 90), col, to, arrived: false });
  pulse(from, 0.4);
  const lm = new T.LineBasicMaterial({ color: col, transparent: true, opacity: 0, blending: T.AdditiveBlending, depthTest: false, depthWrite: false });
  const line = new T.Line(new T.BufferGeometry().setFromPoints(curve.getPoints(80)), lm); line.renderOrder = 3; brain.add(line); tracts.push({ line, age: 0 });
  if (tracts.length > 60) { const old = tracts.shift(); brain.remove(old.line); old.line.geometry.dispose(); old.line.material.dispose(); }
}

/* ---------------------------------------------------------------- bloom + background (three core only) */
const quadCam = new T.OrthographicCamera(-1, 1, 1, -1, 0, 1);
const quad = new T.Mesh(new T.PlaneGeometry(2, 2)); const quadScene = new T.Scene(); quadScene.add(quad);
const rtOpt = { type: T.HalfFloatType, depthBuffer: true };
let rtMain, rtA, rtB, rtC, rtD;
const fsq = `varying vec2 vUv; void main(){ vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }`;
const brightMat = new T.ShaderMaterial({ vertexShader: fsq, uniforms: { t: { value: null } },
  fragmentShader: `uniform sampler2D t; varying vec2 vUv; void main(){ vec3 c = texture2D(t, vUv).rgb; if (c.r != c.r || c.g != c.g || c.b != c.b) c = vec3(0.0); c = clamp(c, 0.0, 8.0); float l = max(c.r, max(c.g, c.b)); gl_FragColor = vec4(min(c, vec3(1.2)) * smoothstep(0.16, 0.7, l), 1.0); }` });
const blurMat = new T.ShaderMaterial({ vertexShader: fsq, uniforms: { t: { value: null }, d: { value: new T.Vector2() } },
  fragmentShader: `uniform sampler2D t; uniform vec2 d; varying vec2 vUv;
    void main(){ vec3 c = texture2D(t, vUv).rgb * 0.227; c += (texture2D(t, vUv + d * 1.38).rgb + texture2D(t, vUv - d * 1.38).rgb) * 0.316; c += (texture2D(t, vUv + d * 3.23).rgb + texture2D(t, vUv - d * 3.23).rgb) * 0.070; gl_FragColor = vec4(c, 1.0); }` });
const compMat = new T.ShaderMaterial({ vertexShader: fsq, uniforms: { s: { value: null }, b1: { value: null }, b2: { value: null }, k: { value: 0.55 }, aspect: { value: 1.7 }, shift: { value: 0 } },
  fragmentShader: `uniform sampler2D s, b1, b2; uniform float k, aspect, shift; varying vec2 vUv;
    vec3 aces(vec3 x){ return clamp((x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14), 0.0, 1.0); }
    float hash(vec2 p){ return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
    void main(){
      vec3 c0 = texture2D(s, vUv).rgb; if (c0.r != c0.r || c0.g != c0.g || c0.b != c0.b) c0 = vec3(0.0);
      vec3 c = clamp(c0, 0.0, 8.0) + k * (0.9 * texture2D(b1, vUv).rgb + 1.1 * texture2D(b2, vUv).rgb);
      vec2 q = (vUv - vec2(0.5 + shift, 0.52)) * vec2(aspect, 1.0);
      float r = length(q);
      vec3 bg = mix(vec3(0.030, 0.050, 0.090), vec3(0.004, 0.006, 0.012), smoothstep(0.0, 0.95, r));
      c = pow(aces(c * 1.15), vec3(1.0 / 2.2));
      vec3 outc = bg + c * (1.0 - 0.25 * smoothstep(0.6, 1.4, r));
      outc += (hash(gl_FragCoord.xy) - 0.5) / 255.0;
      gl_FragColor = vec4(outc, 1.0); }` });
function pass(m, target) { quad.material = m; renderer.setRenderTarget(target); renderer.render(quadScene, quadCam); }

let W = 0, H = 0;
const narrow = () => W < 760 || W / H < 0.9;     // compact layout (bottom-sheet cards): phones and tablets held upright
function resize() {
  W = window.innerWidth; H = window.innerHeight; if (renderer) renderer.setSize(W, H, true);   // CSS size = drawn size (phones: 100vh is not the visible height)
  document.body.classList.toggle('compact', narrow());
  document.body.classList.toggle('short', H < 560);   // short screens (phones held sideways): the chrome steps aside while a card is open
  camera.aspect = W / H;
  const fit = narrow() ? 94 : 96;     // half-height of the view that the brain must fit in (mm)
  camera.position.set(0, 0, Math.max(470, fit / (Math.tan(13 * Math.PI / 180) * Math.min(1, camera.aspect))));
  camera.lookAt(0, 0, 0); camera.updateProjectionMatrix();
  const pr = renderer ? renderer.getPixelRatio() : 1, w = Math.floor(W * pr), h = Math.floor(H * pr);
  [rtMain, rtA, rtB, rtC, rtD].forEach((r) => r && r.dispose());
  rtMain = new T.WebGLRenderTarget(w, h, { ...rtOpt, samples: 4 });
  rtA = new T.WebGLRenderTarget(w >> 1, h >> 1, rtOpt); rtB = new T.WebGLRenderTarget(w >> 1, h >> 1, rtOpt);
  rtC = new T.WebGLRenderTarget(w >> 3, h >> 3, rtOpt); rtD = new T.WebGLRenderTarget(w >> 3, h >> 3, rtOpt);
  sigMat.uniforms.uScale.value = (H / 1440) * pr * (narrow() ? 1.15 : 1);
  compMat.uniforms.aspect.value = camera.aspect;
  for (const k in mats) mats[k].uniforms.uCam.value = camera.position.z;
  drawTimeline();
}

/* ---------------------------------------------------------------- the replay */
const LOOP = 240;                     // seconds of screen time for the replayed window
let replayT = 0, lastEv = -1, paused = false, capShown = -99;
function nowAt(rt) { return D.generated - D.window + (Math.min(rt, LOOP) / LOOP) * D.window; }
const stream = {};                    // "session:agent" -> { region, t }
let capTimer = 0;
function setCaption(e) {
  const c = $('caption'); c.style.opacity = 0; clearTimeout(capTimer);
  capTimer = setTimeout(() => { c.innerHTML = `<span class="t">${esc(clockFmt(e.t))}</span>${esc(sentence(e))}`; c.style.opacity = 1; }, 420);
}
function clearCaption() { clearTimeout(capTimer); const c = $('caption'); c.textContent = ''; c.style.opacity = 0; capShown = -99; }
const sessLit = {};
function onEvent(e, t) {
  const to = KIND_REGION[e.kind]; if (!to) return;
  const key = e.session + ':' + e.agent, h = e.session % 2 ? 'lh' : 'rh';
  const prev = stream[key];
  const from = prev && e.t - prev.t < 600 ? prev.region : null;
  if (TOOLISH.has(e.kind) && RID.choose !== undefined) { fire(from, 'choose', h); fire('choose', to, h); }
  else fire(from, to, h);
  stream[key] = { region: to, t: e.t };
  sessLit[e.session] = t;
  if ((NOTABLE.has(e.kind) && t - capShown > 3.2) || t - capShown > 7) { setCaption(e); capShown = t; }
}
function seek(frac) {
  replayT = Math.max(0, Math.min(1, frac)) * LOOP; lastEv = -1;
  const now = nowAt(replayT); while (lastEv + 1 < D.events.length && D.events[lastEv + 1].t <= now - 12) lastEv++;
  for (const k in stream) delete stream[k];
}

/* timeline: one bar per minute, height = events in that minute */
function drawTimeline() {
  const cv = $('tl'), pr = Math.min(window.devicePixelRatio || 1, 2);
  const w = cv.clientWidth, h = cv.clientHeight; if (!w || !h) return;
  cv.width = Math.round(w * pr); cv.height = Math.round(h * pr);
  const g = cv.getContext('2d'); g.scale(pr, pr); g.clearRect(0, 0, w, h);
  const bins = 60, counts = new Array(bins).fill(0), notable = new Array(bins).fill(0);
  const t0 = D.generated - D.window;
  for (const e of D.events) { const b = Math.min(bins - 1, Math.max(0, Math.floor((e.t - t0) / D.window * bins))); counts[b]++; if (e.kind === 'error' || e.kind === 'block') notable[b]++; }
  const mx = Math.max(4, ...counts), bw = w / bins;
  g.fillStyle = 'rgba(160,190,215,.16)'; g.fillRect(0, h - 1, w, 1);
  for (let i = 0; i < bins; i++) {
    if (!counts[i]) continue;
    const bh = Math.max(2, (h - 3) * Math.sqrt(counts[i] / mx));
    g.fillStyle = notable[i] ? 'rgba(255,140,160,.55)' : 'rgba(120,200,230,.42)';
    g.fillRect(i * bw + bw * 0.18, h - 1 - bh, bw * 0.64, bh);
  }
}
function timelineFrac(ev) { const r = $('timeline').getBoundingClientRect(); return (ev.clientX - r.left) / r.width; }
let dragging = false;
$('timeline').addEventListener('pointerdown', (ev) => { dragging = true; $('timeline').setPointerCapture(ev.pointerId); seek(timelineFrac(ev)); });
$('timeline').addEventListener('pointermove', (ev) => { if (dragging) seek(timelineFrac(ev)); });
$('timeline').addEventListener('pointerup', () => { dragging = false; });
$('timeline').addEventListener('keydown', (ev) => {
  if (ev.key === 'ArrowLeft' || ev.key === 'ArrowRight') { seek(replayT / LOOP + (ev.key === 'ArrowRight' ? 0.05 : -0.05)); ev.preventDefault(); ev.stopPropagation(); }
});

/* ---------------------------------------------------------------- focus, cards, hover */
const order = () => REG.filter((r) => !ST.regions[r.id].gap).map((r) => r.id).concat(REG.filter((r) => ST.regions[r.id].gap).map((r) => r.id)).concat(['about']);
let ORDER = order();
let focus = null, focusIdx = -1, yaw = -0.9, targetYaw = null, hover = null, spin = (2 * Math.PI) / 110;
const tilt = 0.16;
function show(id) {
  focus = id; focusIdx = ORDER.indexOf(id);
  const card = $('card'); card.innerHTML = '<button class="x" type="button" aria-label="Close">×</button>' + cardHTML(id); card.classList.add('on');
  card.querySelector('.x').addEventListener('click', hide); card.scrollTop = 0; document.body.classList.add('carded'); placeCache = null;
  crowd();
  const a = anchors[id];
  if (a) { const p = Math.abs(a.lh.x - a.rh.x) < 4 ? a.lh : (a.lh.x < 0 ? a.lh : a.rh); targetYaw = Math.atan2(-p.x, p.z) + 0.35; } else targetYaw = null;
  if (location.hash !== '#' + id) { try { history.replaceState(null, '', '#' + id); } catch (err) { /* Safari rate-limits this; the hash is only a convenience */ } }
}
function hide() { focus = null; focusIdx = -1; targetYaw = null; $('card').classList.remove('on'); document.body.classList.remove('carded', 'crowded'); if (location.hash) { try { history.replaceState(null, '', location.pathname + location.search); } catch (err) { /* rate-limited */ } } }
window.addEventListener('keydown', (e) => {
  if (e.target && e.target.id === 'timeline') return;
  if (e.key === 'ArrowRight' || e.key === 'ArrowDown') { show(ORDER[(focusIdx + 1) % ORDER.length]); e.preventDefault(); }
  else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') { show(ORDER[(focusIdx - 1 + ORDER.length) % ORDER.length]); e.preventDefault(); }
  else if (e.key === 'Escape') hide();
  else if (e.key === ' ') { paused = !paused; chrome(); e.preventDefault(); }
});
const ray = new T.Raycaster(), mouse = new T.Vector2();
function pick(cx, cy) {
  mouse.set((cx / W) * 2 - 1, -(cy / H) * 2 + 1); ray.setFromCamera(mouse, camera);
  const hits = ray.intersectObjects(pickables, false);
  const inner = hits.find((h) => !h.object.userData.outer);    // deep structures show through the glass, so they win
  const h = inner || hits[0]; return h ? h.object.userData.region : null;
}
let downAt = null;
canvas.addEventListener('pointerdown', (e) => { downAt = [e.clientX, e.clientY]; });
canvas.addEventListener('pointerup', (e) => {
  if (!downAt || Math.hypot(e.clientX - downAt[0], e.clientY - downAt[1]) > 6) return;
  const id = pick(e.clientX, e.clientY); if (id) show(id); else hide();
});
let hoverAt = 0;
canvas.addEventListener('pointermove', (e) => {
  if (e.pointerType !== 'mouse' || performance.now() - hoverAt < 70) return; hoverAt = performance.now();
  const id = pick(e.clientX, e.clientY); hover = id;
  const tip = $('tip');
  if (!id) { tip.hidden = true; canvas.style.cursor = ''; return; }
  const r = REG[RID[id]], g = ST.regions[id];
  tip.innerHTML = `<i style="background:${g.gap ? '#4d5296' : r.color}"></i>${esc(r.name)}${g.gap ? ' <span style="color:var(--faint)">· dark</span>' : ''}`;
  tip.style.left = Math.min(e.clientX, W - 260) + 'px'; tip.style.top = e.clientY + 'px'; tip.hidden = false; canvas.style.cursor = 'pointer';
});
canvas.addEventListener('pointerleave', () => { $('tip').hidden = true; hover = null; });

/* drop a JSON file to view it (stays in this browser tab; nothing is uploaded) */
let dragDepth = 0;
window.addEventListener('dragenter', (e) => { e.preventDefault(); dragDepth++; $('drop').hidden = false; });
window.addEventListener('dragleave', () => { if (--dragDepth <= 0) { dragDepth = 0; $('drop').hidden = true; } });
window.addEventListener('dragover', (e) => e.preventDefault());
window.addEventListener('drop', (e) => {
  e.preventDefault(); dragDepth = 0; $('drop').hidden = true;
  const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]; if (!f) return;
  f.text().then((txt) => {
    let doc; try { doc = JSON.parse(txt.replace(/^\ufeff/, '')); } catch (err) { throw new Error('it is not valid JSON'); }
    load(normalizeDoc(doc), false);
  }).catch((err) => warn('That file could not be shown: ' + (/^(it is not valid JSON|not a JSON object|unknown format|bad "generated" time)$/.test(err.message) ? err.message : 'it could not be read') + '.'));
});
function load(doc, demo, keep) {
  D = doc; isDemo = demo; ST = derive(D); applyStates(); ORDER = order();
  clearCaption();                     // the old caption described the old data: never leave it over the new
  for (const k in stream) delete stream[k];
  if (keep) {                         // a live refresh: keep the open card and the replay position
    seek(replayT / LOOP);
    if (focus) { const f = focus; show(f); }
  } else { seek(0); hide(); $('warn').hidden = true; }
  chrome(); drawTimeline(); idle();
}
/* when an open card would cover the status corner or the timeline (laptop screens), hide those while it is open */
function crowd() {
  document.body.classList.remove('crowded');
  if (!focus || narrow()) return;
  const c = $('card').getBoundingClientRect(), hit = (el) => { const r = el.getBoundingClientRect(); return r.width && !(r.right < c.left || r.left > c.right || r.bottom < c.top - 12 || r.top > c.bottom + 12); };
  if (hit($('status')) || hit($('timeline')) || hit($('caption'))) document.body.classList.add('crowded');
}

/* where the brain sits: centred in the screen space a card leaves free, and smaller when that space is small */
let placeCache = null;
function placement() {
  if (placeCache && placeCache.focus === focus && placeCache.W === W && placeCache.H === H && performance.now() - placeCache.at < 250) return placeCache.v;
  const hh = camera.position.z * Math.tan(13 * Math.PI / 180), hw = hh * camera.aspect;   // half the view, in mm at the centre
  let v = { x: 0, y: narrow() ? 14 : (H < 560 ? 12 : 4), s: !narrow() && H < 560 ? 0.8 : 1 };   // short screens: clear of the timeline
  const card = $('card');
  if (focus && card.classList.contains('on')) {
    const r = card.getBoundingClientRect(), top = narrow() ? 16 : 0;   // on phones the header steps aside while a card is open   // (the card's own slide-in offset is ignored: offsetTop below)
    if (narrow()) {        // card is a bottom sheet: use the band between the header and the sheet
      const free = Math.max(40, card.offsetTop - top), cy = top + free / 2;
      v = { x: 0, y: (1 - 2 * cy / H) * hh, s: Math.max(0.42, Math.min(1, free / (0.78 * H))) };
    } else {               // card on the right: use the band to its left
      const free = Math.max(40, r.left), cx = free / 2;
      v = { x: (2 * cx / W - 1) * hw, y: 4, s: Math.max(0.5, Math.min(1, free / (0.66 * W))) };
    }
  }
  placeCache = { focus, W, H, v, at: performance.now() };   // re-measured 4 times a second, so a card that is still settling is followed
  return v;
}

/* ---------------------------------------------------------------- frame loop */
const clock = new T.Clock(); let fpsN = 0, fpsT = 0;
window.__brain = { ready: false, fps: 0 };
function frame() {
  const dt = Math.min(0.05, clock.getDelta()), t = clock.elapsedTime;
  fpsN++; fpsT += dt; if (fpsT > 1) { window.__brain.fps = fpsN / fpsT; fpsN = 0; fpsT = 0; }
  if (targetYaw === null) yaw += spin * dt; else { let d = targetYaw - yaw; d = Math.atan2(Math.sin(d), Math.cos(d)); yaw += d * Math.min(1, dt * 1.8); }
  brain.rotation.set(tilt, yaw, 0);
  const fit = placement();
  brain.position.x += (fit.x - brain.position.x) * Math.min(1, dt * 2.2);
  brain.position.y += (fit.y - brain.position.y) * Math.min(1, dt * 2.2);
  const sc = brain.scale.x + (fit.s - brain.scale.x) * Math.min(1, dt * 2.2); brain.scale.set(sc, sc, sc);
  compMat.uniforms.shift.value = brain.position.x / (2 * camera.position.z * Math.tan(13 * Math.PI / 180) * camera.aspect);   // the background glow follows the brain
  if (!paused) { replayT += dt; if (replayT > LOOP + 3) { replayT = 0; lastEv = -1; for (const k in stream) delete stream[k]; } }
  const now = nowAt(replayT);
  while (lastEv + 1 < D.events.length && D.events[lastEv + 1].t <= now) { lastEv++; onEvent(D.events[lastEv], t); }
  $('clock').textContent = clockFmt(now);
  const frac = Math.min(replayT, LOOP) / LOOP; $('playhead').style.left = (frac * 100).toFixed(2) + '%';
  $('timeline').setAttribute('aria-valuenow', Math.round(frac * 100));
  for (const s of ST.sessions) { const el = document.getElementById('sess' + s); if (el) el.classList.toggle('on', t - (sessLit[s] || -9) < 0.35); }
  for (const k in mats) {
    const m = mats[k], r = m.userData.region, g = r ? ST.regions[r] : null, u = m.uniforms;
    u.uTime.value = t;
    u.uLevel.value += ((g && !g.gap ? (m.userData.outer ? 0.025 + 0.2 * g.level : 0.2 + 0.8 * g.level) : 0) - u.uLevel.value) * Math.min(1, dt * 2);
    u.uPulse.value = r ? Math.max(0, pulses[r] || 0) : 0;
    const dim = focus && focus !== 'about' ? (r === focus ? 0 : 1) : 0;
    u.uDim.value += (dim - u.uDim.value) * Math.min(1, dt * 3);
    u.uSel.value += ((focus === r && r ? 1 : 0) - u.uSel.value) * Math.min(1, dt * 3);
    u.uHover.value += ((hover === r && r && !focus ? 1 : 0) - u.uHover.value) * Math.min(1, dt * 6);
  }
  for (const r in pulses) pulses[r] = Math.max(0, pulses[r] - dt * 0.9);
  for (let i = signals.length - 1; i >= 0; i--) { const s = signals[i]; s.t += dt / s.dur; if (s.t >= 1 && !s.arrived) { s.arrived = true; pulse(s.to, 0.5); } if (s.t > 1.35) signals.splice(i, 1); }
  let k = 0;
  for (const s of signals.slice(-MAXP)) for (let j = 0; j < TRAIL; j++) {
    const u = s.t - j * 0.022, a = (u < 0 || u > 1) ? 0 : (1 - j / TRAIL) * (j === 0 ? 1 : 0.6);
    const p = s.curve.getPointAt(Math.min(1, Math.max(0, u)));
    sPos[k * 3] = p.x; sPos[k * 3 + 1] = p.y; sPos[k * 3 + 2] = p.z; sCol[k * 3] = s.col.r; sCol[k * 3 + 1] = s.col.g; sCol[k * 3 + 2] = s.col.b; sA[k] = a * (focus ? 0.35 : 1); k++;
  }
  for (; k < MAXP * TRAIL; k++) sA[k] = 0;
  sigGeo.attributes.position.needsUpdate = sigGeo.attributes.color.needsUpdate = sigGeo.attributes.alpha.needsUpdate = true;
  for (let i = tracts.length - 1; i >= 0; i--) {
    const tr = tracts[i]; tr.age += dt;
    tr.line.material.opacity = (tr.age < 0.5 ? tr.age / 0.5 : Math.max(0, 1 - (tr.age - 0.5) / 2.6)) * 0.55 * (focus ? 0.3 : 1);
    if (tr.age > 3.1) { brain.remove(tr.line); tr.line.geometry.dispose(); tr.line.material.dispose(); tracts.splice(i, 1); }
  }
  if (renderer) render();
  requestAnimationFrame(frame);
}
function render() {
  renderer.setRenderTarget(rtMain); renderer.setClearColor(0x000000, 1); renderer.clear(); renderer.render(scene, camera);
  brightMat.uniforms.t.value = rtMain.texture; pass(brightMat, rtA);
  blurMat.uniforms.t.value = rtA.texture; blurMat.uniforms.d.value.set(1 / rtA.width, 0); pass(blurMat, rtB);
  blurMat.uniforms.t.value = rtB.texture; blurMat.uniforms.d.value.set(0, 1 / rtA.height); pass(blurMat, rtA);
  blurMat.uniforms.t.value = rtA.texture; blurMat.uniforms.d.value.set(1 / rtC.width, 0); pass(blurMat, rtC);
  blurMat.uniforms.t.value = rtC.texture; blurMat.uniforms.d.value.set(0, 1 / rtC.height); pass(blurMat, rtD);
  blurMat.uniforms.t.value = rtD.texture; blurMat.uniforms.d.value.set(2 / rtC.width, 0); pass(blurMat, rtC);
  blurMat.uniforms.t.value = rtC.texture; blurMat.uniforms.d.value.set(0, 2 / rtC.height); pass(blurMat, rtD);
  compMat.uniforms.s.value = rtMain.texture; compMat.uniforms.b1.value = rtA.texture; compMat.uniforms.b2.value = rtD.texture;
  pass(compMat, null);
}

function hint() { $('hint').innerHTML = narrow() ? 'Tap a region <span class="sep">·</span> drag the timeline to replay' : 'Click a region or use the arrow keys <span class="sep">·</span> Space pauses <span class="sep">·</span> Drop a JSON file to view it'; }
window.addEventListener('resize', () => { resize(); chrome(); hint(); crowd(); });
resize(); chrome(); hint();
seek(0.0);
function idle() {     // a quiet window is said out loud, never shown as a dead page
  if (D.events.length) return;
  const c = $('caption'); c.style.opacity = 1;
  c.textContent = `Nothing happened in ${spanLast()}.` + (isDemo || D.window >= 7 * 86400 ? '' : ' A longer window may show more.');
}
idle();
const hm = location.hash.match(/^#([a-z]+)$/);
if (hm && (Object.prototype.hasOwnProperty.call(RID, hm[1]) || hm[1] === 'about')) show(hm[1]);
$('about').addEventListener('click', () => (focus === 'about' ? hide() : show('about')));
if (!params.has('demo') && (!isDemo || /^(127\.0\.0\.1|localhost)$/.test(location.hostname))) setInterval(() => {   // pick up a (re)built data.js from serve --live, even if the page opened on the demo
  const s = document.createElement('script'); s.src = 'data.js?' + Date.now();
  const before = window.BRAIN_DATA && window.BRAIN_DATA.generated;
  s.onload = () => { if (window.BRAIN_DATA && window.BRAIN_DATA.generated !== before) { try { load(normalizeDoc(window.BRAIN_DATA), false, !isDemo); } catch (err) { warn('The new data could not be read.'); } } s.remove(); };   // leaves the demo, or refreshes in place
  s.onerror = () => s.remove(); document.body.appendChild(s);
}, 60000);
setInterval(chrome, 30000);
$('loading').remove();
$('about').hidden = false; $('hint').hidden = false;    // only once the page works: a failure screen offers nothing that does nothing
window.__brain.ready = true;
window.__brain.seek = (frac) => seek(frac);
window.__brain.yaw = (v) => { yaw = v; spin = 0; };
window.__brain.state = () => ({ demo: isDemo, events: D.events.length, sessions: D.sessions, regions: Object.fromEntries(Object.entries(ST.regions).map(([k, g]) => [k, { n: g.n, gap: g.gap, level: +g.level.toFixed(3) }])), missing });
window.__brain.show = show;
window.__brain.normalize = normalizeDoc;
window.__brain.load = load;
requestAnimationFrame(frame);
})();
