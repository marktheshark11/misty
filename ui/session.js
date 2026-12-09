'use strict';
/* Session mode (pre-flight, live run, summary), laptop recording, and the Setup extras
   (timeline editor, study settings). Loaded after app.js and shares its globals. */

// ---------- small helpers ----------
const ic = n => h('span', { class: 'i', innerHTML: icon(n) });
const sleep = ms => new Promise(r => setTimeout(r, ms));
const mmss = (s, sign) => {
  if (!Number.isFinite(s)) return '--:--';
  const t = Math.floor(Math.abs(s)), neg = s < 0 && t > 0, m = Math.floor(t / 60); // no "-00:00" for a hair before start
  return (neg ? '-' : sign ? '+' : '') + String(m).padStart(2, '0') + ':' + String(t % 60).padStart(2, '0');
};
const dur = s => (s < 60 ? `${s.toFixed(s < 10 ? 1 : 0)} s` : mmss(s));
const setText = (el, t) => { if (el.textContent !== t) el.textContent = t; };
const setAttr = (el, k, v) => { if (el.getAttribute(k) !== String(v)) el.setAttribute(k, v); };
const setHtmlOnce = (el, key, build) => { if (el._k !== key) { el._k = key; el.replaceChildren(...build()); } };
const NAME_RE = /^[A-Za-z0-9_-]{1,40}$/, PID_RE = /^[A-Za-z0-9_-]{1,32}$/;
const TYPE_LABEL = { say: 'Say', eyes: 'Eyes', led: 'LED', arms: 'Arms', head: 'Head', drive: 'Drive', audio: 'Audio', wait: 'Wait' };

// Modal for the few things that need a decision or a reason.
function ask({ title, body = '', ok = 'OK', input = false, label = 'Reason', required = false, danger = false }) {
  return new Promise(res => {
    const d = $('#ask'), inp = $('#ask-input'), err = $('#ask-err');
    $('#ask-title').textContent = title; $('#ask-body').textContent = body; $('#ask-body').hidden = !body;
    $('#ask-field').hidden = !input; $('#ask-label').textContent = label; inp.value = ''; err.hidden = true;
    const okb = $('#ask-ok'); okb.textContent = ok; okb.className = danger ? 'danger' : 'primary';
    let done = false; const fin = v => { if (done) return; done = true; res(v); };
    $('#ask-form').onsubmit = e => {
      e.preventDefault();
      const v = inp.value.trim();
      if (input && required && !v) { err.textContent = `${label} is required.`; err.hidden = false; inp.focus(); return; }
      d.close(); fin(input ? v : true);
    };
    $('#ask-cancel').onclick = () => { d.close(); fin(null); };
    d.onclose = () => fin(null);
    d.showModal();
    (input ? inp : danger ? $('#ask-cancel') : okb).focus();
  });
}

function parseCsv(text) {
  const rows = []; let row = [], f = '', q = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (q) { if (c === '"') { if (text[i + 1] === '"') { f += '"'; i++; } else q = false; } else f += c; }
    else if (c === '"') q = true;
    else if (c === ',') { row.push(f); f = ''; }
    else if (c === '\n') { row.push(f); rows.push(row); row = []; f = ''; }
    else if (c !== '\r') f += c;
  }
  if (f || row.length) { row.push(f); rows.push(row); }
  const head = rows.shift() || [];
  return rows.map(r => Object.fromEntries(head.map((k, i) => [k, r[i] ?? ''])));
}

// ---------- state ----------
const SS = {
  st: null, at: 0, busy: false, again: false, timer: 0, fails: 0, view: 'pre', first: true, prevSid: null,
  ev: new Map(), idx: { fire: {}, ms: {}, notes: [], pause: null, lastEnd: null, firedAt: {}, ends: {} }, sid: null,
  mark: null, openEntry: null, userScrollAt: 0, pausedSince: 0, lastFire: {}, summary: null, lastLive: null,
  acc: { sid: null, map: new Map(), ver: 0, sorted: null }, lv: { sid: null, pts: [], last: -1 }, timelines: [], recent: [], pvOn: true, pvFail: 0, pvMode: '', still: { url: '', t: 0, busy: false },
};
const PF = { items: null, ran: false, running: false, at: 0, override: '', recM: true, recO: true, recL: false, personal: store.get('misty-personal') === '1', timeline: '' };
let L = null; // live view refs
let PRE = null;

// ---------- polling ----------
async function pollStudy() {
  if (SS.busy) { SS.again = true; return; }
  SS.busy = true;
  try {
    const r = await fetch('/api/study' + (SS.lv.sid && SS.lv.last >= 0 ? '?levels_since=' + SS.lv.last : ''), { cache: 'no-store', signal: AbortSignal.timeout(2500) });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const st = await r.json();
    SS.fails = 0; ingest(st);
  } catch { SS.fails++; renderConn(); }
  finally {
    SS.busy = false;
    if (SS.again) { SS.again = false; pollStudy(); } else scheduleStudy();
  }
}
function scheduleStudy() { clearTimeout(SS.timer); if (!document.hidden) SS.timer = setTimeout(pollStudy, MODE === 'session' ? 500 : 1000); }
const kick = () => { clearTimeout(SS.timer); pollStudy(); };

function ingest(st) {
  const prev = SS.st; SS.st = st; SS.at = performance.now();
  studySettings = { ...studySettings, ...st.settings };
  const sid = st.session ? st.session.id : null;
  if (sid !== SS.sid) { SS.ev = new Map(); SS.idx = { fire: {}, ms: {}, notes: [], pause: null, lastEnd: null, firedAt: {}, ends: {} }; SS.mark = null; SS.openEntry = null; SS.sid = sid;
    SS.acc = { sid, map: new Map(), ver: 0, sorted: null }; SS.lv = { sid, pts: [], last: -1 }; if (sid) { accSeed(sid); lvSeed(sid); } }
  lvAdd(st.audio_levels);
  if (sid) { accAdd(st.events); accAdd(st.sensor_events); }
  for (const e of st.events || []) if (!SS.ev.has(e.seq)) { SS.ev.set(e.seq, e); index(e); }
  if (prev && prev.session && !st.session) onEnded(prev);
  if (st.session) { SS.view = 'live'; SS.summary = null; SS.lastLive = st; }
  else if (SS.view === 'live') SS.view = SS.summary ? 'summary' : 'pre';
  if (SS.first) { SS.first = false; if ((st.session || st.resumable) && MODE !== 'session') setMode('session', false); }
  lap.sync(st);
  if (!PRE) buildPre();
  renderHeader();
  syncAudio();
  renderSetupSettings();
  if (MODE === 'session') renderAll();
}
function index(e) {
  const I = SS.idx;
  if (e.type === 'cue_fire') { I.fire[e.fire_id] = e; if (e.entry_id) I.firedAt[e.entry_id] = e.t_puzzle; }
  else if (e.type === 'milestone') { const m = I.ms[e.label] || (I.ms[e.label] = { n: 0 }); m.n++; m.t = e.t_puzzle; m.s = e.t_session; }
  else if (e.type === 'note') { I.notes.push(e); if (I.notes.length > 3) I.notes.shift(); }
  else if (e.type === 'timeline' && e.action === 'pause') I.pause = e;
  else if (e.type === 'cue_end') { I.ends[e.fire_id] = e.status; if (e.status === 'interrupted' || e.status === 'stopped') I.lastEnd = e; }
}
const cueOf = fid => (SS.idx.fire[fid] || {}).cue_id;
const elapsed = () => (performance.now() - SS.at) / 1000;
const tSession = () => (SS.st && SS.st.session ? SS.st.session.t_session + elapsed() : 0);
const tPuzzle = () => (SS.st && SS.st.session && SS.st.session.t_puzzle != null ? SS.st.session.t_puzzle + (SS.st.session.puzzle_paused || SS.st.session.puzzle_ended ? 0 : elapsed()) : null);
const pausedNow = () => !!(SS.st && SS.st.timeline && SS.st.timeline.state === 'paused');

// ---------- header pills and clock ----------
function renderHeader() {
  const st = SS.st; if (!st) return;
  chip('events', st.events_connected ? 'ok' : 'bad', "Server link to Misty's event stream (speech end, bump, distance)", st.events_connected ? 'Events' : 'Events · offline');
  const m = st.recording.misty, want = !!(st.session && st.session.record_misty);
  let s = 'off', w = 'Rec Misty · off', tip = 'Misty audio and video recording';
  if (m.state === 'recording') { s = 'rec'; w = `REC Misty · ${mmss(m.seconds || 0)}`; }
  else if (m.state === 'starting') { s = 'warn'; w = 'Rec Misty · starting'; }
  else if (m.state === 'error') { s = 'bad'; w = 'Rec Misty · error'; tip = m.detail || tip; }
  else if (m.state === 'unavailable') { s = want ? 'bad' : 'off'; w = 'Rec Misty · unavailable'; }
  else if (want) { s = 'bad'; w = 'Rec Misty · stopped'; }
  chip('recm', s, tip, w);
  renderLapPill();
  renderMic();
  renderClock();
}
// Mic pill: level bar (-60..0 dBFS) with a peak-hold tick. Zone is told by colour, marker shape and the word.
const MIC = { hold: -60, at: 0, last: 0 };
const dbc = v => (Number.isFinite(v) ? Math.max(-60, Math.min(0, v)) : -60);
function renderMic() {
  const st = SS.st, a = st.audio, c = $('#chip-mic'), on = !!(a && st.recording.misty.state === 'recording');
  let s = 'off', w = 'Mic · off', vt = 'Mic off', lv = -60, pk = -60;
  if (on) {
    lv = dbc(a.level_db); pk = Math.max(lv, dbc(a.peak_db));
    const n = a.dropouts || 0, z = lv < -40 ? 'quiet' : lv > -6 || pk > -1 ? 'loud' : 'ok';
    s = z === 'quiet' ? 'warn' : z === 'loud' ? 'bad' : n ? 'warn' : 'ok';
    w = `Mic · ${z}${n ? ` · ${n} drop${n === 1 ? '' : 's'}` : ''}`;
    vt = `${String(Math.round(lv)).replace('-', '\u2212')} dB, ${z}${n ? `, ${n} dropout${n === 1 ? '' : 's'}` : ''}`;
  }
  const now = performance.now();
  if (pk >= MIC.hold) { MIC.hold = pk; MIC.at = now; }
  else if (now - MIC.at > 1000) MIC.hold = Math.max(pk, MIC.hold - (now - MIC.last) * 0.06); // holds 1 s, then falls
  MIC.last = now;
  chip('mic', s, on ? 'Misty microphone level from the recording. Zones: quiet below -40 dB, loud above -6 dB.' : 'Misty microphone level. Shows while Misty is recording.', w);
  setAttr(c, 'aria-valuenow', Math.round(lv)); setAttr(c, 'aria-valuetext', vt);
  $('.mm-f', c).style.width = (lv + 60) / 60 * 100 + '%'; $('.mm-p', c).style.left = (MIC.hold + 60) / 60 * 100 + '%';
}
function renderLapPill() {
  const st = SS.st, want = !!(st && st.session && lap.wanted);
  let s = 'off', w = 'Rec Laptop · off', tip = 'Laptop camera and microphone recording';
  if (lap.active) {
    const q = lap.q.length;
    s = lap.err ? 'bad' : q ? 'warn' : 'rec';
    w = `REC Laptop · ${mmss((performance.now() - lap.started) / 1000)}${q ? ` · ${q} queued` : ''}`;
    tip = lap.err || (q ? `${q} chunk(s) waiting to upload; none are dropped` : tip);
  } else if (want) { s = 'bad'; w = lap.q.length ? `Rec Laptop · stopped · ${lap.q.length} queued` : 'Rec Laptop · stopped'; tip = lap.err || 'Laptop recording is not running'; }
  else if (lap.q.length) { s = 'warn'; w = `Rec Laptop · ${lap.q.length} queued`; }
  chip('recl', s, tip, w);
}
function renderClock() {
  const t = tPuzzle(), c = $('#clock');
  setAttr(c, 'data-on', t != null ? 1 : 0);
  setText($('#clock-t'), SS.st && SS.st.session ? (t != null ? mmss(t) : 'not started') : '--:--');
}
function puzzleAction(action) { return sact(() => api('/api/study/puzzle', 'POST', { action }), action === 'end' ? 'Puzzle ended' : action === 'pause' ? 'Puzzle timer paused' : 'Puzzle timer resumed'); }
function renderConn() {
  if (!L) return;
  const lost = SS.fails >= 3;
  const w = $('#s-warn'); w.hidden = !lost;
  if (lost) w.querySelector('.m').textContent = `Lost contact with the control server ${Math.round((performance.now() - SS.at) / 1000)} s ago. Clicks and keys will not reach the robot until it is back. The session log on disk is intact.`;
}

// ---------- actions ----------
async function sact(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(okMsg); kick(); return r; } catch (e) { fail(e); kick(); return null; }
}
const tlAct = (action, extra = {}) => sact(() => api('/api/study/timeline', 'POST', { action, ...extra }));
function fireCue(id, mode = 'queue') {
  const t = performance.now(); if (t - (SS.lastFire[id] || 0) < 400) return; SS.lastFire[id] = t; // a held key or double click never fires twice
  return sact(() => api('/api/study/cue', 'POST', { id, mode }));
}
async function doMark(code) {
  const r = await sact(() => api('/api/study/mark', 'POST', { code }));
  if (r) { SS.mark = { code: String(code), label: r.label, lat: r.latency_s, seq: r.seq, at: performance.now() }; if (L) renderResp(); }
}
async function undoMark() {
  const m = SS.mark; if (!m) return;
  SS.mark = null; renderResp();
  await sact(() => api('/api/study/mark/undo', 'POST', { seq: m.seq }), `Mark "${m.label}" undone (kept in the log)`);
}
const resume = mode => tlAct('resume', { mode });
const requeueAll = () => sact(() => api('/api/study/cue/requeue', 'POST', { all: true }), 'Held cues re-queued');
const nextEntry = () => { const tl = SS.st && SS.st.timeline; return tl ? tl.entries.find(e => e.status === 'pending') : null; };
function togglePause() {
  const tl = SS.st && SS.st.timeline; if (!tl) return;
  if (tl.state === 'running') tlAct('pause'); else if (tl.state === 'paused') resume('continue');
}
const reentryVisible = () => !!(SS.st && SS.st.session && (pausedNow() || SS.st.held.length));

hooks.key = e => {
  if (SS.view !== 'live' || !SS.st || !SS.st.session || document.querySelector('dialog[open]') || typing(e.target)) return false;
  let act = null;
  const dg = /^(?:Digit|Numpad)([1-9])$/.exec(e.code), k = e.key.toLowerCase();
  if (dg) act = SS.st.experiment ? () => {} : () => doMark(dg[1]); // response codes are hidden in experiment sessions
  else if (experimentKeyAction(k)) act = experimentKeyAction(k);
  else if (reentryVisible() && 'crkq'.includes(k) && k.length === 1) {
    const btn = L.re[k]; if (btn && !btn.disabled) act = () => btn.click();
    else act = () => {}; // key is claimed by the re-entry block even when its button is off
  }
  else if (k === 'p') act = togglePause;
  else if (k === 'n') act = () => { if (nextEntry()) tlAct('fire_next'); };
  else if (k.length === 1) {
    const m = macros().find(x => x.hotkey && x.hotkey === k);
    if (m) act = () => cueCardClick(m, e.shiftKey ? 'interrupt' : 'queue');
  }
  if (!act) return false;
  if (!e.repeat) act();
  return true;
};
hooks.stop = final => {
  if (!(SS.st && SS.st.session)) return;
  if (!final) setTimeout(kick, 120); else kick();
};
hooks.visible = () => { if (document.hidden) clearTimeout(SS.timer); else kick(); };
hooks.sayContext = () => {
  const ses = SS.st && SS.st.session;
  if (ses) return { name: ses.participant_name || '', personal: !!ses.personal };
  if (PRE) return { name: PRE.name.value.trim(), personal: !!PF.personal };
  return { name: '', personal: false };
};
hooks.mode = m => { kick(); if (m === 'session') { loadTimelines(); renderAll(); } else stopStill(); };
hooks.cfg = () => { if (L) { buildCueBoard(); renderCues(); } teCueOptions(); };

// ---------- session shell ----------
function buildShell() {
  const root = $('#view-session');
  root.append(
    h('div', { id: 's-warn', class: 'warnbar', role: 'alert', hidden: true }, ic('alert'), h('span', { class: 'm' })),
    h('div', { id: 's-pre' }), h('div', { id: 's-live', hidden: true }), h('div', { id: 's-sum', hidden: true }));
}
function renderAll() {
  const v = SS.view;
  $('#s-pre').hidden = v !== 'pre'; $('#s-live').hidden = v !== 'live'; $('#s-sum').hidden = v !== 'summary';
  if (v === 'live') { if (!L) buildLive(); renderLive(); }
  else if (v === 'pre') renderPre();
  else renderSummary();
  renderConn();
}

// ---------- live view ----------
function buildLive() {
  L = { cueEls: {}, rows: new Map(), rowIds: '', resp: null, respSig: '', msSig: '', re: {} };
  const root = $('#s-live');
  const banner = h('section', { class: 'banner' }, h('span', { class: 'ico' }),
    h('div', {}, h('div', { class: 'st' }), h('div', { class: 'ttl' }), h('div', { class: 'sub' }), h('div', { class: 'ticks' })));
  L.banner = banner; L.bIco = banner.firstChild; L.bSt = $('.st', banner); L.bSt.setAttribute('aria-live', 'polite'); L.bTtl = $('.ttl', banner); L.bSub = $('.sub', banner); L.bTicks = $('.ticks', banner);

  const re = h('section', { class: 'reentry', hidden: true, 'aria-label': 'Re-entry after override' },
    h('h3', {}, 'Override: choose how to continue'),
    h('dl', {}, h('dt', {}, 'Interrupted'), h('dd', { id: 're-int' }), h('dt', {}, 'Held'), h('dd', { id: 're-held' }), h('dt', {}, 'Next up'), h('dd', { id: 're-next' })),
    h('div', { class: 'btns' }), h('p', { class: 'foot' }));
  L.reEl = re; L.reInt = $('#re-int', re); L.reHeld = $('#re-held', re); L.reNext = $('#re-next', re); L.reFoot = $('.foot', re);
  const mkRe = (key, label, cls, fn) => { const b = h('button', { type: 'button', class: cls, onclick: fn }, label, h('kbd', { class: 'k' }, key.toUpperCase())); L.re[key] = b; return b; };
  $('.btns', re).append(
    mkRe('c', 'Continue', 'primary', () => resume('continue')),
    mkRe('r', 'Re-run interrupted', '', () => resume('rerun')),
    mkRe('k', 'Skip it', '', () => resume('skip')),
    mkRe('q', 'Re-queue held', '', requeueAll));

  L.respFor = h('p', { class: 'resp-for' });
  L.respBox = h('div', { class: 'resp', role: 'group', 'aria-label': 'Response codes' });
  L.markInfo = h('div', { class: 'markinfo', 'aria-live': 'polite' });
  const respCard = L.respCard = h('section', { class: 'card' }, h('div', { class: 'hd' }, h('h2', {}, 'Response')), L.respFor, L.respBox, L.markInfo);

  L.msBox = h('div', { class: 'ms-row' });
  L.note = h('textarea', { placeholder: 'Write any observations about this puzzle', rows: 3, 'aria-label': 'Puzzle notes', id: 'note-in' });
  L.notes = h('ul', { class: 'notes' });
  const sendNote = () => { const t = L.note.value.trim(); if (!t) return; L.note.value = ''; sact(() => api('/api/study/note', 'POST', { text: t }), 'Note logged'); };
  L.note.addEventListener('keydown', e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); sendNote(); } });
  const msCard = L.msCard = h('section', { class: 'card' }, h('h2', {}, 'Milestones'), L.msBox);
  L.notesCard = h('section', { class: 'card' }, h('h2', {}, 'Puzzle notes'),
    h('div', { class: 'note-row' }, L.note, h('button', { type: 'button', class: 'sm', onclick: sendNote }, 'Save note')), h('p', { class: 'hint' }, 'Notes are free text, timestamped, and included in the experiment CSV. Use Ctrl+Enter to save.'), L.notes);
  L.puzzleCard = h('section', { class: 'card' }, h('h2', {}, 'Puzzle timer'), h('p', { class: 'puzzle-time mono' }), h('div', { class: 'note-row' },
    h('button', { type: 'button', class: 'sm', onclick: () => puzzleAction(SS.st.session.puzzle_paused ? 'resume' : 'pause') }),
    h('button', { type: 'button', class: 'danger sm', onclick: () => puzzleAction('end') }, 'End puzzle')));
  L.puzzleTime = $('.puzzle-time', L.puzzleCard); L.puzzleToggle = L.puzzleCard.querySelector('button');

  L.tlCtrl = h('div', { class: 'tl-ctrl' });
  L.pauseBtn = h('button', { type: 'button', onclick: togglePause });
  L.dly10 = h('button', { type: 'button', onclick: () => tlAct('delay', { seconds: 10 }) }, 'Push back +10 s');
  L.dly30 = h('button', { type: 'button', onclick: () => tlAct('delay', { seconds: 30 }) }, '+30 s');
  L.skipBtn = h('button', { type: 'button', onclick: () => tlAct('skip') }, ic('skip'), 'Skip next');
  L.fireBtn = h('button', { type: 'button', onclick: () => tlAct('fire_next') }, ic('fwd'), 'Fire next now', h('kbd', { class: 'k' }, 'N'));
  L.tlCtrl.append(L.pauseBtn, L.dly10, L.dly30, L.skipBtn, L.fireBtn);
  L.tlList = h('ol', { class: 'tl-list', 'aria-label': 'Timeline entries' });
  for (const ev of ['wheel', 'touchmove', 'pointerdown']) L.tlList.addEventListener(ev, () => { SS.userScrollAt = performance.now(); }, { passive: true });
  L.tlEmpty = h('p', { class: 'emptyline' }, 'No timeline in this session. Pick one in the pre-flight form next time, or fire cues by hand from the board.');
  L.tlHead = h('span', { class: 'mut' });
  const tlCard = h('section', { class: 'card tl-wrap' }, h('div', { class: 'hd' }, h('h2', {}, 'Timeline'), L.tlHead), L.tlCtrl, L.tlList, L.tlEmpty);

  L.cueBox = h('p', { class: 'mut' }, 'No cue has run yet.');
  L.repeatCueLabel = h('span', {}, 'Repeat last');
  L.repeatCue = h('button', { type: 'button', class: 'sm', onclick: repeatLast }, ic('undo'), L.repeatCueLabel);
  L.sayInput = h('textarea', { rows: 3, maxlength: 2000, placeholder: 'Type anything for Misty to say', 'aria-label': 'Text for Misty to say' });
  const sayText = async () => {
    const text = L.sayInput.value.trim(); if (!text) return;
    const result = await sact(() => api('/api/study/say', 'POST', { text }), 'Misty is speaking');
    if (result) L.sayInput.value = '';
  };
  L.sayInput.addEventListener('keydown', e => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); sayText(); } });
  const cueCard = h('section', { class: 'card' }, h('h2', {}, 'Cues'), L.cueBox, L.repeatCue,
    h('h3', {}, 'Say something'), L.sayInput, h('button', { type: 'button', class: 'primary', onclick: sayText }, 'Speak'));
  L.pvImg = h('img', { alt: 'Misty camera preview', draggable: false });
  L.pvImg.addEventListener('error', () => { if (L.pvImg.dataset.mode === 'stream') { SS.pvFail = performance.now(); L.pvImg.removeAttribute('src'); L.pvImg.dataset.mode = ''; } });
  L.pvTag = h('span', { class: 'tg' }, 'Still'); L.pvOv = h('div', { class: 'ov' }, 'Waiting for the first frame');
  L.pvBtn = h('button', { type: 'button', class: 'sm', 'aria-pressed': 'true', onclick: () => { SS.pvOn = !SS.pvOn; renderPreview(); } });
  L.pv = h('div', { class: 'pv' }, L.pvImg, L.pvTag, L.pvOv);
  L.mini = h('dl', { class: 'mini' });
  const robotCard = h('section', { class: 'card' }, h('div', { class: 'hd' }, h('h2', {}, 'Robot'), L.pvBtn), L.pv, L.mini);

  L.foot = h('footer', { class: 'sfoot' });
  L.fP = h('span', {}); L.fM = h('span', {}); L.fC = h('span', {}); L.fT = h('span', {}); L.fS = h('span', { class: 'mono' });
  L.meter = h('span', { class: 'meter', hidden: true, title: 'Laptop microphone level (visual only)' }, h('i'));
  L.lapBtn = h('button', { type: 'button', class: 'sm', hidden: true, onclick: () => lap.restart() }, ic('mic'), 'Restart laptop recording');
  L.endBtn = h('button', { type: 'button', class: 'danger', onclick: endSession }, 'End session');
  L.foot.append(L.fP, L.fM, L.fC, L.fT, h('span', {}, 'Session ', L.fS), L.meter, L.lapBtn, h('span', { class: 'grow' }), L.endBtn);

  L.nowCol = h('div', { class: 'col', 'aria-label': 'Now' }, buildExperimentCard(), h('div', { id: 's-drive' }), banner, re, L.puzzleCard, L.notesCard, respCard, msCard);
  L.tlCol = h('div', { class: 'col', 'aria-label': 'Timeline' }, tlCard);
  L.grid = h('div', { class: 'live' }, L.nowCol, L.tlCol, h('div', { class: 'col rail', 'aria-label': 'Cues and robot' }, cueCard, robotCard));
  root.append(h('div', { class: 'sgrow' }, L.grid, buildEvCard()), L.foot);
  placeDrive();
  buildCueBoard();
}

function describeStep(s) {
  if (!s) return '';
  const ses = SS.st && SS.st.session;
  switch (s.type) {
    case 'say': return `Saying: ${formatSay(s.text || '', ses && ses.participant_name, ses && ses.personal)}`;
    case 'eyes': return `Eyes: ${s.name || ''}`;
    case 'led': return `LED ${s.color || ''}`;
    case 'arms': return `Arms L ${s.left} R ${s.right}`;
    case 'head': return `Head pitch ${s.pitch} yaw ${s.yaw} roll ${s.roll}`;
    case 'drive': return `Driving ${s.linear}% / ${s.angular}% for ${s.ms} ms`;
    case 'audio': return `Audio: ${s.name || ''}`;
    case 'wait': return `Waiting ${s.seconds} s`;
    default: return s.type || '';
  }
}
const macroById = id => macros().find(m => m.id === id);

function renderLive() {
  const st = SS.st, tl = st.timeline, run = st.cue.running, paused = pausedNow(), ses = st.session, xp = !!st.experiment;
  L.banner.hidden = L.tlCol.hidden = L.respCard.hidden = L.msCard.hidden = xp; setAttr(L.grid, 'data-xp', xp ? 1 : 0);
  renderExperimentCard();
  const ps = ses.puzzle_paused, pe = ses.puzzle_ended;
  setText(L.puzzleTime, tPuzzle() == null ? '—' : mmss(tPuzzle()));
  setHtmlOnce(L.puzzleToggle, ps ? 'resume' : 'pause', () => [ic(ps ? 'play' : 'pause'), ps ? 'Resume' : 'Pause puzzle']);
  L.puzzleToggle.disabled = pe;
  L.puzzleCard.querySelector('.danger').disabled = pe;
  if (pe) { L.puzzleCard.dataset.ended = '1'; } else delete L.puzzleCard.dataset.ended;
  // banner
  let state, ttl, sub = '', ticks = null, tag = false;
  if (run) {
    state = 'running'; ttl = run.name;
    const m = macroById(cueOf(run.fire_id)) || macros().find(x => x.name === run.name);
    sub = m && run.step_i != null ? describeStep(m.steps[run.step_i]) : 'Starting';
    ticks = [run.steps, run.step_i == null ? -1 : run.step_i]; tag = paused;
  } else if (paused) {
    state = 'paused'; ttl = 'Paused';
    const p = SS.idx.pause, nx = p && SS.ev.get(p.seq + 1), why = nx && nx.type === 'stop' ? 'by STOP' : nx && nx.type === 'safety' ? `by safety stop (${nx.reason})` : 'by you';
    sub = `Paused ${why} at ${p ? mmss(p.t_puzzle != null ? p.t_puzzle : p.t_session) : '--:--'}`;
  } else if (tl && tl.state === 'idle') {
    state = 'waiting'; ttl = 'Puzzle timer running'; sub = 'Mark the first milestone when the participant begins to start the timeline.';
  } else {
    state = 'idle'; ttl = tl && tl.state === 'done' ? 'Timeline finished' : 'Idle';
  }
  setAttr(L.banner, 'data-s', state);
  setHtmlOnce(L.bIco, state, () => [ic({ running: 'play', paused: 'pause', waiting: 'flag', idle: 'idle' }[state])]);
  setText(L.bSt, { running: 'RUNNING', paused: 'PAUSED', waiting: 'WAITING', idle: 'IDLE' }[state]);
  setText(L.bTtl, ttl);
  if (state !== 'idle' && state !== 'paused') setText(L.bSub, sub);
  L.bSub._base = sub; L.bTtl.title = ttl;
  const tk = ticks ? ticks.join() : '';
  if (L.bTicks._k !== tk) { L.bTicks._k = tk; L.bTicks.replaceChildren(...(ticks ? Array.from({ length: ticks[0] }, (_, i) => h('i', { 'data-d': i < ticks[1] ? 1 : i === ticks[1] ? 2 : 0 })) : [])); }
  L.bPaused = tag;
  const pt = $('.pausedtag', L.bTtl);
  if (tag && !pt) L.bTtl.append(h('span', { class: 'pausedtag' }, ic('pause'), 'timeline paused')); else if (!tag && pt) pt.remove();

  // re-entry
  const showRe = reentryVisible(); L.reEl.hidden = !showRe;
  if (showRe) {
    const intr = tl && tl.interrupted ? tl.entries.find(e => e.id === tl.interrupted) : null;
    const le = SS.idx.lastEnd, lf = le && SS.idx.fire[le.fire_id], pz = SS.idx.pause;
    const recent = le && (!pz || le.seq >= pz.seq - 3);
    setText(L.reInt, intr ? `${intr.name} (entry at ${mmss(intr.at + tl.shift)}), back in the timeline as pending` : recent && lf ? `${lf.name} (manual, not in the timeline)` : 'Nothing was running');
    setText(L.reHeld, st.held.length ? st.held.map(x => x.name).join(', ') : 'No held cues');
    const nx = nextEntry(); setText(L.reNext, nx ? `${nx.name} at ${mmss(nx.at + tl.shift)}${nx.due_in != null && nx.due_in <= 0 ? ' (overdue, fires first, one at a time)' : ''}` : 'Nothing pending');
    L.re.c.disabled = !paused; L.re.r.disabled = !(paused && tl.interrupted); L.re.k.disabled = !(paused && tl.interrupted); L.re.q.disabled = !st.held.length;
    L.reEl.querySelector('h3').textContent = paused ? 'Paused: choose how to continue' : 'Held cues are waiting';
  }
  renderResp(); renderMilestones(); renderTimeline(); renderCues(); renderPreview(); renderMini(); renderEvCard();
  setText(L.fP, ''); L.fP.replaceChildren(h('b', {}, ses.participant), ses.participant_name ? ` (${ses.participant_name})` : '');
  setText(L.fM, xp ? '' : ses.personal ? 'Mode: Personal' : 'Mode: Not personal');
  setText(L.fC, ses.condition ? `Condition ${ses.condition}` : 'No condition');
  setText(L.fT, xp ? `Idle: ${ses.idle_variant}` : ses.timeline ? `Timeline ${ses.timeline}` : 'No timeline');
  setText(L.endBtn, xp ? 'End experiment' : 'End session');
  const wantRestart = lap.wanted && !lap.active;
  L.lapBtn.hidden = !wantRestart; L.meter.hidden = !lap.active;
  tick();
}

// -- response strip
function renderResp() {
  const st = SS.st, codes = st.settings.response_codes || [];
  const sig = JSON.stringify(codes);
  if (L.respSig !== sig) {
    L.respSig = sig;
    L.respBox.replaceChildren(...codes.map(c => h('button', { type: 'button', 'data-k': c.key, 'aria-pressed': 'false', onclick: () => doMark(c.key), title: `Mark "${c.label}" (key ${c.key})` },
      h('span', { class: 'n' }, c.key), h('span', { class: 'l' }, c.label))));
  }
  const m = SS.mark && performance.now() - SS.mark.at < 5000 ? SS.mark : (SS.mark = null);
  for (const b of L.respBox.children) setAttr(b, 'aria-pressed', !!m && b.dataset.k === m.code);
  setAttr(L.respBox, 'data-during', st.cue.running ? 1 : 0);
  if (!L.markInfo._m || L.markInfo._m !== m) {
    L.markInfo._m = m;
    L.markInfo.replaceChildren(...(m ? [ic('check'), h('span', {}, 'Marked ', h('b', {}, m.label), m.lat != null ? ` · ${m.lat.toFixed(1)} s after the cue` : ' · during the cue'),
      h('button', { type: 'button', class: 'sm', id: 'undo', onclick: undoMark }, ic('undo'), 'Undo ', h('span', { class: 'mono', id: 'undo-s' }))] : []));
  }
}
function respFor() {
  const st = SS.st;
  if (st.cue.running) return ['During cue: ', st.cue.running.name, ' · running now'];
  if (st.last_cue) { const cut = ['stopped', 'interrupted'].includes(SS.idx.ends[st.last_cue.fire_id]); return ['Responding to: ', st.last_cue.name, ` · ${cut ? 'cut short' : 'ended'} ${(st.last_cue.ended_ago + elapsed()).toFixed(1)} s ago`]; }
  return ['No cue yet', '', ' · marks are logged without a cue'];
}

// -- milestones
function renderMilestones() {
  const ms = SS.st.settings.milestones || [], sig = ms.join('\u0001');
  if (L.msSig !== sig) {
    L.msSig = sig;
    L.msBox.replaceChildren(...ms.map((label, i) => h('button', { type: 'button', 'data-l': label, onclick: () => sact(() => api('/api/study/milestone', 'POST', { label })) }, h('span', {}, label), h('small', {}))));
  }
  const first = ms[0];
  for (const b of L.msBox.children) {
    const x = SS.idx.ms[b.dataset.l], isFirst = b.dataset.l === first;
    b.className = isFirst && !x ? 'primary' : '';
    setText(b.lastChild, x ? `${x.n > 1 ? `×${x.n} · ` : ''}${mmss(x.t != null ? x.t : x.s)}` : '');
    b.lastChild.hidden = !x;
  }
  const notes = SS.idx.notes, ns = notes.map(n => n.seq).join();
  if (L.notes._k !== ns) { L.notes._k = ns; L.notes.replaceChildren(...notes.map(n => h('li', { title: n.text }, h('span', { class: 't' }, mmss(n.t_puzzle != null ? n.t_puzzle : n.t_session)), n.text))); }
}

// -- timeline
function entryState(e, next, runEntry, queued) {
  if (e.status === 'skipped') return 'skipped';
  if (e.status === 'fired') return runEntry === e.id ? 'running' : queued.has(e.id) ? 'queued' : 'done';
  return e.interrupted_count && !next ? 'interrupted' : next ? 'next' : 'pending';
}
function renderTimeline() {
  const st = SS.st, tl = st.timeline;
  L.tlEmpty.hidden = !!tl; L.tlList.hidden = !tl; L.tlCtrl.hidden = !tl;
  if (!tl) { setText(L.tlHead, ''); return; }
  const ids = tl.entries.map(e => e.id).join();
  if (L.rowIds !== ids) {
    L.rowIds = ids; L.rows = new Map();
    L.tlList.replaceChildren(...tl.entries.map(e => {
      const t = h('span', { class: 't' }), nm = h('span', { class: 'nm' }), chipW = h('span', {});
      const btn = h('button', { type: 'button', class: 'tl-row', 'aria-expanded': 'false', 'data-id': e.id, onclick: () => { SS.openEntry = SS.openEntry === e.id ? null : e.id; renderTimeline(); } }, t, nm, chipW);
      const extra = h('div', { class: 'tl-extra', hidden: true });
      const li = h('li', { class: 'tl-item' }, btn, extra);
      const r = { li, btn, t, nm, chipW, extra, e };
      L.rows.set(e.id, r); return li;
    }));
  }
  const next = nextEntry(), run = st.cue.running, runEntry = run && SS.idx.fire[run.fire_id] ? SS.idx.fire[run.fire_id].entry_id : null;
  const queued = new Set(st.cue.queue.map(q => (SS.idx.fire[q.fire_id] || {}).entry_id).filter(Boolean));
  setText(L.tlHead, `${tl.name} · ${{ idle: 'not started', running: 'running', paused: 'paused', done: 'done', ended: 'ended' }[tl.state] || tl.state}${tl.shift ? ` · shifted ${mmss(tl.shift, true)}` : ''}`);
  const running = tl.state === 'running', pausedT = tl.state === 'paused';
  setHtmlOnce(L.pauseBtn, pausedT ? 'r' : 'p', () => [ic(pausedT ? 'play' : 'pause'), pausedT ? 'Resume' : 'Pause', h('kbd', { class: 'k' }, 'P')]);
  L.pauseBtn.disabled = !(running || pausedT);
  L.dly10.disabled = L.dly30.disabled = !(running || pausedT);
  L.skipBtn.disabled = L.fireBtn.disabled = !next;
  let nextEl = null;
  for (const e of tl.entries) {
    const r = L.rows.get(e.id); if (!r) continue;
    const isNext = !!next && next.id === e.id, s = entryState(e, isNext, runEntry, queued);
    r.e = e;
    setAttr(r.btn, 'data-st', s === 'next' ? 'pending' : s);
    setAttr(r.btn, 'data-next', isNext ? 1 : 0);
    const fa = SS.idx.firedAt[e.id]; // fired entries show when they actually fired, pending ones the shifted due time
    setText(r.t, e.status === 'skipped' ? mmss(e.at) : e.status === 'fired' && fa != null ? mmss(fa) : mmss(e.at + tl.shift)); setText(r.nm, e.name);
    const key = `${s}|${e.interrupted_count}|${isNext && e.due_in == null ? 'x' : ''}`;
    if (r.chipW._k !== key) {
      r.chipW._k = key; const kids = [];
      if (e.interrupted_count && e.status === 'pending') kids.push(chipEl('interrupted', `interrupted ×${e.interrupted_count}`, 'alert'), ' ');
      if (s === 'next') kids.push(h('span', { class: 'cd mono' }), ' ', chipEl('next', 'next'));
      else if (s === 'running') kids.push(chipEl('running', 'running', 'play'));
      else if (s === 'queued') kids.push(chipEl('queued', 'queued', 'wait'));
      else if (s === 'done') kids.push(chipEl('done', 'done', 'check'));
      else if (s === 'skipped') kids.push(chipEl('skipped', 'skipped', 'skip'));
      else if (s !== 'interrupted') kids.push(chipEl('pending', 'pending'));
      r.chipW.replaceChildren(...kids);
    }
    if (isNext) nextEl = r;
    const open = SS.openEntry === e.id;
    setAttr(r.btn, 'aria-expanded', open); r.extra.hidden = !open;
    if (open && r.extra._k !== e.status + e.id + (isNext ? 1 : 0)) {
      r.extra._k = e.status + e.id + (isNext ? 1 : 0);
      const jump = e.status === 'pending' && !isNext ? h('button', { type: 'button', class: 'sm', onclick: () => jumpTo(e) }, ic('fwd'), 'Jump here') : null;
      r.extra.replaceChildren(h('span', {}, e.note ? e.note : 'No note on this entry.'), jump);
    } else if (!open) r.extra._k = null;
  }
  L.nextRow = nextEl;
  const nid = next ? next.id : '';
  if (L.lastNext !== nid) { L.lastNext = nid; if (nextEl && performance.now() - SS.userScrollAt > 10000) keepInView(nextEl.li); }
}
function keepInView(el) { // scroll only the list, never the page
  const lr = L.tlList.getBoundingClientRect(), er = el.getBoundingClientRect();
  if (er.top < lr.top) L.tlList.scrollTop += er.top - lr.top - 8; else if (er.bottom > lr.bottom) L.tlList.scrollTop += er.bottom - lr.bottom + 8;
}
function chipEl(k, text, icon_) { return h('span', { class: 'st-chip', 'data-k': k }, icon_ ? ic(icon_) : null, text); }
async function jumpTo(e) {
  const tl = SS.st.timeline, n = tl.entries.slice(0, tl.entries.indexOf(tl.entries.find(x => x.id === e.id))).filter(x => x.status === 'pending').length;
  if (n) { const ok = await ask({ title: 'Jump here?', body: `${n} earlier pending ${n === 1 ? 'entry becomes' : 'entries become'} skipped and ${n === 1 ? 'is' : 'are'} logged as skipped.`, ok: 'Jump and skip' }); if (!ok) return; }
  tlAct('jump', { entry_id: e.id });
}

// -- cue board
const CUE_KEYS = [];
function buildCueBoard() {
  L.cueEls = {};
}
function cueCardClick(m, mode) {
  const c = L.cueEls[m.id];
  if (c && c.b.getAttribute('aria-disabled') === 'true') return toast(c.reason, true);
  fireCue(m.id, mode);
}
function renderCues() {
  const st = SS.st, run = st.cue.running, runId = run ? cueOf(run.fire_id) : null;
  const last = st.last_cue;
  const canRepeatSpeech = !!(st.experiment && (st.experiment.allowed || []).includes('say_again'));
  setText(L.cueBox, canRepeatSpeech ? `Last spoken: ${st.experiment.last_line}` : last ? `Last cue: ${last.name}` : 'No cue has run yet.');
  const repeatText = canRepeatSpeech && st.experiment.repeat_text;
  setText(L.repeatCueLabel, repeatText ? `Repeat: “${repeatText}”` : 'Repeat last');
  L.repeatCue.title = repeatText ? `Misty will say: ${repeatText}` : 'Repeat the last cue or spoken line';
  L.repeatCue.disabled = !canRepeatSpeech && (!last || !last.cue_id);
  const q = {}; st.cue.queue.forEach((x, i) => { const id = cueOf(x.fire_id); if (id) (q[id] = q[id] || []).push(i + 1); });
  for (const [id, c] of Object.entries(L.cueEls)) {
    const motion = (c.m.steps || []).some(s => MOTION.includes(s.type));
    let s = 'idle', txt = '', reason = '';
    if (motion && S.behaviour) { s = 'locked'; reason = `${c.m.name} is locked: ${behLabel(S.behaviour)} is running. Stop it first.`; txt = `Locked: ${behLabel(S.behaviour)} running`; }
    if (run && runId === id) { s = 'running'; txt = `Running · step ${(run.step_i ?? -1) + 1}/${run.steps}`; }
    else if (q[id]) { s = 'queued'; txt = `Queued #${q[id].join(', #')}`; }
    if (c.s !== s || c.t !== txt) {
      c.s = s; c.t = txt; c.reason = reason;
      setAttr(c.b, 'data-st', s); setAttr(c.b, 'aria-disabled', s === 'locked');
      c.stt.replaceChildren(...(s === 'locked' ? [ic('lock')] : s === 'running' ? [ic('play')] : []), txt);
    }
  }
}
function repeatLast() {
  const exp = SS.st && SS.st.experiment;
  if (exp && (exp.allowed || []).includes('say_again')) return experimentCommand('say_again');
  return sact(() => api('/api/study/cue/repeat', 'POST', {}), 'Repeated last cue');
}

// -- preview + mini sensors
function stopStill() { clearTimeout(SS.still.t); SS.still.t = 0; SS.pvMode = ''; }
async function stillLoop() {
  SS.still.t = 0;
  if (MODE !== 'session' || SS.view !== 'live' || document.hidden || !SS.pvOn || SS.pvMode !== 'still' || SS.still.busy) { if (SS.pvMode === 'still') SS.pvMode = ''; return; }
  SS.still.busy = true;
  try {
    const r = await fetch(`/misty/cameras/rgb?base64=false&width=320&height=240&_=${Date.now()}`, { signal: AbortSignal.timeout(4000) });
    const b = await r.blob(); if (!r.ok || !b.type.startsWith('image')) throw new Error('no image');
    const u = URL.createObjectURL(b), old = SS.still.url; L.pvImg.src = u; SS.still.url = u; if (old) URL.revokeObjectURL(old);
    L.pvOv.textContent = '';
  } catch { L.pvOv.textContent = 'Camera preview unavailable'; }
  finally { SS.still.busy = false; if (SS.pvMode === 'still') SS.still.t = setTimeout(stillLoop, 1500); }
}
function renderPreview() {
  const rec = SS.st.recording.misty.state === 'recording', tracking = !!SS.st.experiment;
  setHtmlOnce(L.pvBtn, SS.pvOn ? 'on' : 'off', () => [ic(SS.pvOn ? 'pause' : 'play'), SS.pvOn ? 'Hide preview' : 'Show preview']);
  setAttr(L.pvBtn, 'aria-pressed', SS.pvOn); L.pvBtn.hidden = tracking;
  let mode = !SS.pvOn || tracking ? 'off' : rec && performance.now() - SS.pvFail > 5000 ? 'stream' : 'still';
  if (mode !== SS.pvMode) {
    SS.pvMode = mode; clearTimeout(SS.still.t);
    if (mode === 'stream') { L.pvImg.dataset.mode = 'stream'; L.pvImg.src = '/api/study/preview.mjpg?_=' + Date.now(); L.pvOv.textContent = ''; }
    else { L.pvImg.dataset.mode = ''; L.pvImg.removeAttribute('src'); L.pvOv.textContent = mode === 'off' ? 'Preview hidden' : 'Waiting for the first frame'; if (mode === 'still') stillLoop(); }
  }
  L.pv.hidden = tracking; // the camera is busy with face tracking
  setText(L.pvTag, mode === 'stream' ? 'Live · from recording' : mode === 'still' ? 'Still, 1.5 s refresh' : 'Hidden');
}
function renderMini() {
  const rows = [], on = sens.open;
  const f = k => (on && typeof sens.tof[k] === 'number' ? sens.tof[k].toFixed(2) + ' m' : '-');
  const near = on && ['l', 'c', 'r'].some(k => typeof sens.tof[k] === 'number' && sens.tof[k] < 0.3);
  const bump = on && Object.values(sens.bump).some(live), touch = on && Object.values(sens.touch).some(live);
  const key = [on, f('l'), f('c'), f('r'), near, bump, touch, S.behaviour].join('|');
  if (L.mini._k === key) return; L.mini._k = key;
  rows.push(h('dt', {}, 'Front ToF'), h('dd', { 'data-hot': near ? 1 : 0 }, on ? `L ${f('l')} C ${f('c')} R ${f('r')}${near ? ' NEAR' : ''}` : 'sensors offline'));
  rows.push(h('dt', {}, 'Bump'), h('dd', { 'data-hot': bump ? 1 : 0 }, on ? (bump ? 'CONTACT' : 'none') : '-'));
  rows.push(h('dt', {}, 'Touch'), h('dd', {}, on ? (touch ? 'touched' : 'none') : '-'));
  rows.push(h('dt', {}, 'Behaviour'), h('dd', {}, S.behaviour ? behLabel(S.behaviour) + ' running' : 'none'));
  L.mini.replaceChildren(...rows);
}

// -- per-250 ms tick: countdowns and clocks without a re-render
function tick() {
  if (SS.st) { renderClock(); renderLapPill(); }
  if (MODE !== 'session' || !L || SS.view !== 'live' || !SS.st) return;
  const st = SS.st, tl = st.timeline, ses = st.session;
  tickExperiment();
  if (L.nextRow) {
    const cd = $('.cd', L.nextRow.chipW), e = L.nextRow.e;
    if (cd) {
      let t = null, extra = '';
      if (e.due_in != null) { t = tl.state === 'paused' ? e.due_in : e.due_in - elapsed(); }
      setText(cd, tl.state === 'paused' ? 'paused' : t == null ? '' : t > 0 ? `in ${mmss(Math.ceil(t))}` : 'due now');
    }
  }
  const state = L.banner.dataset.s;
  if (state === 'idle') setText(L.bSub, st.last_cue ? `Last cue "${st.last_cue.name}" ended ${dur(st.last_cue.ended_ago + elapsed())} ago` : 'No cue has run yet');
  if (state === 'paused') {
    const p = SS.idx.pause; if (!SS.pausedSince) SS.pausedSince = performance.now();
    const secs = p ? tSession() - p.t_session : (performance.now() - SS.pausedSince) / 1000;
    L.reFoot.textContent = `Paused ${mmss(secs)} · later cues shift by the paused time`;
    setText(L.bSub, L.bSub._base);
  } else SS.pausedSince = 0;
  const rf = respFor();
  const rs = rf.join('|');
  if (L.respFor._k !== rs) { L.respFor._k = rs; L.respFor.replaceChildren(rf[0], h('b', {}, rf[1]), rf[2]); }
  if (SS.mark) {
    const left = 5 - (performance.now() - SS.mark.at) / 1000;
    if (left <= 0) { SS.mark = null; renderResp(); } else { const u = $('#undo-s'); if (u) setText(u, Math.ceil(left) + ' s'); }
  }
  setText(L.fS, mmss(tSession()));
  renderConn();
}
setInterval(tick, 250);

// ---------- Misty events: track, foot diagram, recent list ----------
const FEET = ['front_left', 'front_right', 'back_left', 'back_right'];
const TOUCH_LBL = { head_front: 'Head (front)', head_back: 'Head (back)', head_left: 'Head (left)', head_right: 'Head (right)', chin: 'Chin', scruff: 'Scruff' };
const titleCase = s => String(s || '').replace(/_/g, ' ').replace(/^./, c => c.toUpperCase());
const partWords = p => String(p || '').replace(/_/g, '-').replace('center', 'centre').toLowerCase();
const partLabel = (sensor, part) => sensor === 'bump' ? titleCase(part).replace(' ', '-') + ' foot'
  : sensor === 'touch' ? TOUCH_LBL[part] || titleCase(part) : sensor === 'face' ? 'Face' : sensor === 'obstacle' ? 'Obstacle ' + partWords(part) : titleCase(sensor);
// Icons: Lucide (ISC), lucide.dev. Inner SVG of the 24x24 icons, drawn with stroke only.
const LUCIDE = {
  'message-square-text': '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/><path d="M13 8H7"/><path d="M17 12H7"/>',
  'tag': '<path d="M12.586 2.586A2 2 0 0 0 11.172 2H4a2 2 0 0 0-2 2v7.172a2 2 0 0 0 .586 1.414l8.704 8.704a2.426 2.426 0 0 0 3.42 0l6.58-6.58a2.426 2.426 0 0 0 0-3.42z"/><circle cx="7.5" cy="7.5" r=".5" fill="currentColor"/>',
  'footprints': '<path d="M4 16v-2.38C4 11.5 2.97 10.5 3 8c.03-2.72 1.49-6 4.5-6C9.37 2 10 3.8 10 5.5c0 3.11-2 5.66-2 8.68V16a2 2 0 1 1-4 0Z"/><path d="M20 20v-2.38c0-2.12 1.03-3.12 1-5.62-.03-2.72-1.49-6-4.5-6C14.63 6 14 7.8 14 9.5c0 3.11 2 5.66 2 8.68V20a2 2 0 1 0 4 0Z"/><path d="M16 17h4"/><path d="M4 13h4"/>',
  'hand': '<path d="M18 11V6a2 2 0 0 0-2-2a2 2 0 0 0-2 2"/><path d="M14 10V4a2 2 0 0 0-2-2a2 2 0 0 0-2 2v2"/><path d="M10 10.5V6a2 2 0 0 0-2-2a2 2 0 0 0-2 2v8"/><path d="M18 8a2 2 0 1 1 4 0v6a8 8 0 0 1-8 8h-2c-2.8 0-4.5-.86-5.99-2.34l-3.6-3.6a2 2 0 0 1 2.83-2.82L7 15"/>',
  'scan-face': '<path d="M3 7V5a2 2 0 0 1 2-2h2"/><path d="M17 3h2a2 2 0 0 1 2 2v2"/><path d="M21 17v2a2 2 0 0 1-2 2h-2"/><path d="M7 21H5a2 2 0 0 1-2-2v-2"/><path d="M8 14s1.5 2 4 2 4-2 4-2"/><path d="M9 9h.01"/><path d="M15 9h.01"/>',
  'triangle-alert': '<path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3"/><path d="M12 9v4"/><path d="M12 17h.01"/>',
  'wifi': '<path d="M12 20h.01"/><path d="M2 8.82a15 15 0 0 1 20 0"/><path d="M5 12.859a10 10 0 0 1 14 0"/><path d="M8.5 16.429a5 5 0 0 1 7 0"/>',
  'wifi-off': '<path d="M12 20h.01"/><path d="M8.5 16.429a5 5 0 0 1 7 0"/><path d="M5 12.859a10 10 0 0 1 5.17-2.69"/><path d="M19 12.859a10 10 0 0 0-2.007-1.523"/><path d="M2 8.82a15 15 0 0 1 4.177-2.643"/><path d="M22 8.82a15 15 0 0 0-11.288-3.764"/><path d="m2 2 20 20"/>',
  'battery-low': '<rect width="16" height="10" x="2" y="7" rx="2" ry="2"/><line x1="22" x2="22" y1="11" y2="13"/><line x1="6" x2="6" y1="11" y2="13"/>',
  'battery-charging': '<path d="M15 7h1a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2h-2"/><path d="M6 7H4a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2h1"/><path d="m11 7-3 5h4l-3 5"/><line x1="22" x2="22" y1="11" y2="13"/>',
  'plug-zap': '<path d="M6.3 20.3a2.4 2.4 0 0 0 3.4 0L12 18l-6-6-2.3 2.3a2.4 2.4 0 0 0 0 3.4Z"/><path d="m2 22 3-3"/><path d="M7.5 13.5 10 11"/><path d="M10.5 16.5 13 14"/><path d="m18 3-4 4h6l-4 4"/>',
  'play': '<polygon points="6 3 20 12 6 21 6 3"/>',
  'square': '<rect width="18" height="18" x="3" y="3" rx="2"/>',
  'octagon-x': '<path d="m15 9-6 6"/><path d="M2.586 16.726A2 2 0 0 1 2 15.312V8.688a2 2 0 0 1 .586-1.414l4.688-4.688A2 2 0 0 1 8.688 2h6.624a2 2 0 0 1 1.414.586l4.688 4.688A2 2 0 0 1 22 8.688v6.624a2 2 0 0 1-.586 1.414l-4.688 4.688a2 2 0 0 1-1.414.586H8.688a2 2 0 0 1-1.414-.586z"/><path d="m9 9 6 6"/>',
  'shield-alert': '<path d="M20 13c0 5-3.5 7.5-7.66 8.95a1 1 0 0 1-.67-.01C7.5 20.5 4 18 4 13V6a1 1 0 0 1 1-1c2 0 4.5-1.2 6.24-2.72a1.17 1.17 0 0 1 1.52 0C14.51 3.81 17 5 19 5a1 1 0 0 1 1 1z"/><path d="M12 8v4"/><path d="M12 16h.01"/>',
  'flag': '<path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z"/><line x1="4" x2="4" y1="22" y2="15"/>',
  'sticky-note': '<path d="M16 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V8Z"/><path d="M15 3v4a2 2 0 0 0 2 2h4"/>',
  'clock': '<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>',
  'circle-check': '<circle cx="12" cy="12" r="10"/><path d="m9 12 2 2 4-4"/>',
  'audio-lines': '<path d="M2 10v3"/><path d="M6 6v11"/><path d="M10 3v18"/><path d="M14 8v7"/><path d="M18 5v13"/><path d="M22 10v3"/>',
  'mic-off': '<line x1="2" x2="22" y1="2" y2="22"/><path d="M18.89 13.23A7.12 7.12 0 0 0 19 12v-2"/><path d="M5 10v2a7 7 0 0 0 12 5"/><path d="M15 9.34V5a3 3 0 0 0-5.68-1.33"/><path d="M9 9v3a3 3 0 0 0 5.12 2.12"/><line x1="12" x2="12" y1="19" y2="22"/>',
  'scissors': '<circle cx="6" cy="6" r="3"/><path d="M8.12 8.12 12 12"/><path d="M20 4 8.12 15.88"/><circle cx="6" cy="18" r="3"/><path d="M14.8 14.8 20 20"/>',
};
// [id, header word, lane height, icon]
const LANES = [['puzzle', 'Puzzle', 24, 'clock'], ['notes', 'Notes', 24, 'flag'], ['cues', 'Cues', 26, 'message-square-text'], ['marks', 'Marks', 24, 'tag'], ['feet', 'Feet', 24, 'footprints'], ['touch', 'Touch', 24, 'hand'], ['face', 'Face', 24, 'scan-face'], ['obstacle', 'Obstacle', 24, 'triangle-alert'], ['status', 'Status', 24, 'wifi'], ['sound', 'Sound', 36, 'audio-lines']];
const MINW = { feet: 40, cues: 24 }; // narrowest a bar is drawn; shorter episodes still get a readable pill
const FOOT_TAG = { front_left: 'FL', front_right: 'FR', back_left: 'BL', back_right: 'BR' };
const SV = 'http://www.w3.org/2000/svg';
function sv(tag, attrs, ...kids) {
  const el = document.createElementNS(SV, tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v != null && v !== false) el.setAttribute(k, v);
  el.append(...kids.flat().filter(k => k != null && k !== false));
  return el;
}
function lucide(k, attrs) { const s = sv('svg', { viewBox: '0 0 24 24', class: 'ic', 'aria-hidden': 'true', ...attrs }); s.innerHTML = LUCIDE[k] || ''; return s; }
function lucideAt(k, x, y, s) { const g = sv('g', { class: 'ic', transform: `translate(${x} ${y}) scale(${s / 24})` }); g.innerHTML = LUCIDE[k] || ''; return g; }
const fmtDist = d => (d && typeof d === 'object' && Number.isFinite(d.distance_m) ? `${d.distance_m.toFixed(2)} m` : typeof d === 'string' ? d : '');
const CUE_END = { done: ['circle-check', 'Cue done'], error: ['triangle-alert', 'Cue failed'] };
const cueEnd = st => st === 'running' || !st ? null : CUE_END[st] || ['scissors', 'Cue cut short'];

// Events -> lane items. Time is t_session minus `off` (puzzle clock once the puzzle has started); open bars run to `now`.
// Icon, tone and inline label candidates (longest first) for a sensor episode.
function look(s, part, d) {
  if (s === 'bump') return { icon: 'footprints', word: 'Foot press', tone: 'neutral', lbl: [`${FOOT_TAG[part] || ''} ${d}`.trim(), FOOT_TAG[part] || d] };
  if (s === 'touch') return { icon: 'hand', word: 'Touch', tone: 'neutral', lbl: [`${partLabel(s, part)} ${d}`, d] };
  if (s === 'face') return { icon: 'scan-face', word: 'Face seen', tone: 'accent', lbl: [`Seen ${d}`, d] };
  return { icon: 'triangle-alert', word: 'Obstacle near', tone: 'held', lbl: [`${partWords(part)} ${d}`, d] };
}
function deriveItems(evs, off, now) {
  const lanes = Object.fromEntries([...LANES.map(l => [l[0], []]), ['parts', []]]), fires = {}, open = {};
  const undone = new Set(evs.filter(e => e.type === 'mark_undo').map(e => e.mark_seq));
  const bar = (lane, key, t0, t1, o, text, extra = {}) => lanes[lane].push({ id: `${lane}${key}`, lane, t0, t1: t1 == null ? now : t1, open: t1 == null, text, ...extra, ...o });
  const tick = (lane, key, t, text, o) => lanes[lane].push({ id: `${lane}${key}`, lane, t0: t, t1: t, tick: true, text, ...o });
  for (const e of evs) {
    if (e.t_session == null) continue;
    const t = e.t_session - off, k = e.seq != null ? e.seq : e.t_wall, tm = mmss(t);
    switch (e.type) {
      case 'puzzle': {
        const label = { start: 'Puzzle started', pause: 'Puzzle paused', resume: 'Puzzle resumed', end: 'Puzzle ended' }[e.action] || `Puzzle ${e.action}`;
        tick('puzzle', k, t, label, { icon: 'clock', word: label, tone: e.action === 'end' ? 'neutral' : 'accent', tip: `${tm} · ${label}` });
        break;
      }
      case 'cue_fire': fires[e.fire_id] = { name: e.name, k }; break;
      case 'cue_start': if (fires[e.fire_id]) fires[e.fire_id].t0 = t; break;
      case 'cue_end': { const f = fires[e.fire_id]; if (f && f.t0 != null) { bar('cues', f.k, f.t0, t, { status: e.status }, f.name, { icon: 'message-square-text', word: 'Cue', tone: e.status === 'done' ? 'accent' : e.status === 'error' ? 'err' : 'held', lbl: [f.name], tip: `${mmss(f.t0)} · Cue ${f.name} · ${e.status} · ${dur(t - f.t0)}` }); f.done = true; } break; }
      case 'milestone': tick('notes', k, t, e.label, { icon: 'flag', word: 'Milestone', tone: 'accent', ms: true, tip: `${tm} · Milestone ${e.label}` }); break;
      case 'note': tick('notes', k, t, e.text, { icon: 'sticky-note', word: 'Note', tone: 'neutral', tip: `${tm} · Note: ${e.text || ''}` }); break;
      case 'researcher_say': tick('cues', k, t, e.text, { icon: 'message-square-text', word: 'Spoken text', tone: 'neutral', tip: `${tm} · Misty said: ${e.text || ''}` }); break;
      case 'mark': if (!undone.has(e.seq)) tick('marks', k, t, e.code, { icon: 'tag', word: 'Mark', tone: 'neutral', tip: `${tm} · Mark ${e.code} ${e.label || ''}`.trim() }); break;
      case 'recording':
        if (e.source === 'misty' && e.action === 'dropout') tick('sound', k, t, 'dropout', { icon: 'mic-off', word: 'Audio dropout', tone: 'err', tip: `${tm} · Audio dropout${e.gap_s != null ? ` · ${(+e.gap_s).toFixed(2)} s gap` : ''}` });
        else if (e.source === 'onboard' && e.action === 'start') lanes.parts.push(t);
        break;
      case 'stop': tick('status', k, t, 'stop', { icon: 'octagon-x', word: 'STOP', tone: 'err', tip: `${tm} · STOP` }); break;
      case 'safety': tick('status', k, t, 'safety', { icon: 'shield-alert', word: 'Safety stop', tone: 'err', tip: `${tm} · Safety stop${e.reason ? ': ' + e.reason : ''}` }); break;
      case 'behaviour': case 'behaviour_start': case 'behaviour_stop': tick('status', k, t, 'behaviour', { icon: /stop/.test(e.action || e.type) ? 'square' : 'play', word: 'Behaviour', tone: 'accent', tip: `${tm} · Behaviour ${e.name || ''} ${e.action || e.type.replace('behaviour_', '')}`.replace(/ +/g, ' ') }); break;
      case 'sensor': {
        const { sensor: s, part = '', action: a } = e, ck = s + '|' + part, lbl = partLabel(s, part), extra = { sensor: s, part };
        if (a === 'press' || a === 'seen' || a === 'near') open[ck] = t;
        else if (a === 'release' || a === 'lost' || a === 'clear') {
          const t0 = open[ck] != null ? open[ck] : e.duration_s != null ? t - e.duration_s : null; delete open[ck];
          if (t0 == null) break;
          const lane = s === 'bump' ? 'feet' : s, d = e.duration_s != null ? e.duration_s : t - t0;
          bar(lane, ck + k, t0, t, extra, lbl, { ...look(s, part, `${d.toFixed(1)} s`), tip: `${mmss(t0)} · ${lbl} · ${a === 'release' ? '' : a === 'lost' ? 'seen ' : 'near '}${d.toFixed(1)} s`.replace('  ', ' ') });
        } else if (s === 'link' || s === 'battery') tick('status', k, t, s, { ...(s === 'link' ? (a === 'online' ? { icon: 'wifi', word: 'Link restored', tone: 'ok' } : { icon: 'wifi-off', word: 'Link lost', tone: 'err' }) : a === 'low' ? { icon: 'battery-low', word: 'Battery low', tone: 'held' } : a === 'charging' ? { icon: 'battery-charging', word: 'Charging', tone: 'ok' } : { icon: 'plug-zap', word: 'Unplugged', tone: 'neutral' }), tip: `${tm} · ${sensorWords(e)}` });
        break;
      }
    }
  }
  for (const [ck, t0] of Object.entries(open)) {
    const [s, part] = ck.split('|'), lane = s === 'bump' ? 'feet' : s;
    if (!lanes[lane]) continue; const lbl = partLabel(s, part);
    bar(lane, ck + 'open', t0, null, { sensor: s, part }, lbl, { ...look(s, part, s === 'bump' ? 'held' : 'now'), tip: `${mmss(t0)} · ${lbl} · ${s === 'face' ? 'seen' : s === 'obstacle' ? 'near' : 'held'} for ${(now - t0).toFixed(1)} s so far` });
  }
  for (const f of Object.values(fires)) if (f.t0 != null && !f.done) bar('cues', f.k, f.t0, null, { status: 'running' }, f.name, { icon: 'message-square-text', word: 'Cue', tone: 'accent', lbl: [f.name], tip: `${mmss(f.t0)} · Cue ${f.name} · running` });
  return lanes;
}
function sensorWords(e) {
  const p = partLabel(e.sensor, e.part), d = e.duration_s != null ? ` · ${e.duration_s.toFixed(1)} s` : '';
  switch (e.sensor + ':' + e.action) {
    case 'bump:press': case 'touch:press': return `${p} pressed`;
    case 'bump:release': case 'touch:release': return `${p} released${d}`;
    case 'face:seen': return 'Face seen';
    case 'face:lost': return 'Face lost';
    case 'obstacle:near': { const x = fmtDist(e.detail); return `Obstacle near ${partWords(e.part)}${x ? ` (${x})` : ''}`; }
    case 'obstacle:clear': return `Obstacle clear ${partWords(e.part)}`;
    case 'link:offline': return 'Event link offline';
    case 'link:online': return 'Event link online';
    case 'battery:charging': return 'Battery charging';
    case 'battery:unplugged': return 'Battery unplugged';
    case 'battery:low': return 'Battery low' + (typeof e.detail === 'string' && e.detail ? ` (${e.detail})` : '');
    default: return `${titleCase(e.sensor)} ${e.action}`;
  }
}

// Loudness envelope for the Sound lane: filled rms_db, thin peak_db line, -60..0 dB over the lane height. Columns are 2 px wide, so any length draws the same few hundred points.
function envelope({ pts, base }, x, x0, x1, y, hgt) {
  const bot = y + hgt - 3, hh = hgt - 6, yy = db => bot - (dbc(db) + 60) / 60 * hh;
  // merge samples into 2 px columns; a new shape starts only at a real time gap (dropout), never because samples are far apart in pixels
  const cols = []; let lastT = null;
  for (const [t, rms, pk] of pts) {
    const px = x(t + base); if (px < x0 || px > x1) continue;
    const c = Math.round(px / 2) * 2, o = cols[cols.length - 1], gap = lastT != null && t - lastT > 0.75;
    if (o && o.c === c && !gap) { o.r = Math.max(o.r, dbc(rms)); o.p = Math.max(o.p, dbc(pk)); }
    else cols.push({ c, r: dbc(rms), p: dbc(pk), gap });
    lastT = t;
  }
  let area = '', line = '', run = [];
  const flush = () => {
    if (run.length === 1) run.push({ ...run[0], c: run[0].c + 2 }); // a lone sample still shows as a 2 px sliver
    if (run.length) { area += `M${run[0].c} ${bot}` + run.map(r => `L${r.c} ${yy(r.r)}`).join('') + `L${run[run.length - 1].c} ${bot}Z`; line += 'M' + run.map(r => `${r.c} ${yy(r.p)}`).join('L'); }
    run = [];
  };
  for (const o of cols) { if (o.gap) flush(); run.push(o); }
  flush();
  return sv('g', { class: 'tk-env' }, sv('path', { class: 'env-a', d: area }), sv('path', { class: 'env-p', d: line }));
}
// The track component. update(lanes, t0, t1, opts) redraws; roving focus keeps one stop in the tab order.
function makeTrack() {
  const T = { el: h('div', { class: 'tk', role: 'group', 'aria-label': 'Misty events timeline. Arrow keys move between events.' }), legend: h('p', { class: 'tk-legend', 'aria-label': 'Legend' }), focusId: null, last: null, w: 0 };
  const items = () => [...T.el.querySelectorAll('.it')];
  T.el.addEventListener('focusin', e => { const g = e.target.closest && e.target.closest('.it'); if (g) { T.focusId = g.dataset.id; items().forEach(x => x.setAttribute('tabindex', x === g ? 0 : -1)); } });
  T.el.addEventListener('focusout', e => { if (!T.el.contains(e.relatedTarget)) T.focusId = null; });
  T.el.addEventListener('keydown', e => {
    const list = items(), i = list.indexOf(document.activeElement); if (i < 0) return;
    const j = { ArrowRight: i + 1, ArrowDown: i + 1, ArrowLeft: i - 1, ArrowUp: i - 1, Home: 0, End: list.length - 1 }[e.key];
    if (j == null) return; e.preventDefault(); const g = list[Math.max(0, Math.min(list.length - 1, j))]; if (g) g.focus();
  });
  T.busy = () => T.el.matches(':hover') || T.el.contains(document.activeElement); // never redraw under the pointer or focus
  new ResizeObserver(() => { const w = Math.round(T.el.clientWidth); if (T.last && w && w !== T.w) T.update(...T.last); }).observe(T.el);
  const fit = (list, avail) => { // longest label candidate that fits ~6 px per character, else the first one cut with an ellipsis
    const n = Math.floor(avail / 6), c = list.filter(Boolean);
    return n < 2 ? '' : c.find(t => t.length <= n) || c[0].slice(0, n - 1) + '…';
  };
  T.update = (lanes, t0, t1, opts = {}) => {
    T.last = [lanes, t0, t1, opts];
    const W = T.w = Math.round(T.el.clientWidth) || 440, LW = 84, PR = 12, span = Math.max(1, t1 - t0), pw = W - LW - PR;
    const show = LANES.filter(l => !opts.hide || !opts.hide.has(l[0])), x = t => LW + (t - t0) / span * pw;
    const H = show.reduce((a, l) => a + l[2], 0) + 22;
    const svg = sv('svg', { class: 'tk-svg', viewBox: `0 0 ${W} ${H}`, width: W, height: H, 'aria-hidden': null });
    const step = [5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600].find(s => s / span * pw >= 64) || 7200;
    const grid = sv('g', { class: 'tk-grid' }), axis = sv('g', { class: 'tk-axis' }), guides = sv('g', { class: 'tk-guides' }), body = sv('g'), focusable = [], legend = new Map();
    let crowd = false;
    for (let g = Math.ceil(t0 / step) * step; g <= t1 + 1e-6; g += step) {
      if (g < (opts.min != null ? opts.min : -Infinity)) continue;
      grid.append(sv('line', { x1: x(g), x2: x(g), y1: 0, y2: H - 22 }));
      const tx = x(g); if (opts.now && tx > W - PR - 44) continue; axis.append(sv('text', { x: tx, y: H - 7, 'text-anchor': tx > W - 24 ? 'end' : tx < LW + 14 ? 'start' : 'middle' }, mmss(g)));
    }
    let y = 0;
    show.forEach(([id, label, hgt, lic], li) => {
      svg.append(sv('rect', { class: 'tk-band', x: 0, y, width: W, height: hgt, 'data-odd': li % 2 }), lucideAt(lic, 6, y + (hgt - 16) / 2, 16), sv('text', { class: 'tk-lbl', x: 28, y: y + hgt / 2 + 4.5 }, label));
      const cy = y + (id === 'sound' ? 12 : hgt / 2), laid = [];
      if (id === 'sound') {
        for (const pt of lanes.parts || []) if (pt >= t0 && pt <= t1) svg.append(sv('line', { class: 'tk-part', x1: x(pt), x2: x(pt), y1: y + 2, y2: y + hgt - 2 }));
        if (opts.levels) svg.append(envelope(opts.levels, x, LW, W - PR, y, hgt));
      }
      for (const it of lanes[id] || []) {
        if (it.t1 < t0 || it.t0 > t1) continue;
        let l, w, fx;
        if (it.tick) { w = id === 'marks' ? Math.max(24, 12 + it.text.length * 7) : 20; fx = true; l = Math.max(LW, Math.min(W - 2 - w, x(it.t0) - w / 2)); }
        else { const mw = MINW[id] || 22, rw = x(Math.min(it.t1, t1)) - Math.max(LW, x(it.t0)); fx = rw < mw; w = Math.max(mw, rw); l = Math.min(Math.max(LW, x(it.t0)), W - 2 - w); }
        laid.push({ it, l, r: l + w, fx });
      }
      laid.sort((a, b) => a.l - b.l);
      const groups = [];
      for (const n of laid) { const c = groups[groups.length - 1]; if (c && n.l < c.r + (c.fx && n.fx ? 3 : -1)) { c.m.push(n.it); c.fx = c.fx && n.fx; c.r = Math.max(c.r, n.r); } else groups.push({ l: n.l, r: n.r, fx: n.fx, m: [n.it] }); }
      groups.forEach((G, gi) => {
        const one = G.m.length === 1, it = G.m[0], same = k => G.m.every(m => m[k] === it[k]);
        const icon = same('icon') ? it.icon : lic, tone = same('tone') ? it.tone : 'neutral', w = one ? G.r - G.l : Math.max(38, G.r - G.l);
        const tip = one ? it.tip : `${G.m.length} events from ${mmss(it.t0)}: ${G.m.map(m => m.tip).join('; ')}`;
        const isMark = one && id === 'marks', badge = one && it.tick && !isMark;
        const bar = one && !it.tick, endI = bar && id === 'cues' ? cueEnd(it.status) : null;
        const g = sv('g', { class: 'it', 'data-id': one ? it.id : `${it.id}+${G.m.length}`, 'data-tone': tone, 'data-dash': bar && (it.open || (id === 'cues' && it.status !== 'done')) ? 1 : null, tabindex: -1, role: 'img', 'aria-label': tip },
          sv('title', {}, tip), sv('rect', { class: 'hit', x: G.l - 2, y: y + 1, width: w + 4, height: hgt - 2, rx: 4 }),
          sv('rect', { class: 'pl', x: G.l, y: cy - 9, width: w, height: 18, rx: badge || w <= 24 ? 9 : 7 }));
        if (isMark) g.append(sv('text', { class: 'tk-code', x: G.l + w / 2, y: cy + 4, 'text-anchor': 'middle' }, it.text));
        else {
          g.append(lucideAt(icon, G.l + (badge || w < 26 ? (w - 12) / 2 : 5), cy - 6, 12));
          if (!one) g.append(sv('text', { class: 'tk-bt', x: G.l + 20, y: cy + 4 }, `×${G.m.length}`));
          else if (bar) {
            if (endI && w >= 64) g.append(lucideAt(endI[0], G.l + w - 17, cy - 6, 12));
            const t = fit(it.lbl, w - 24 - (endI && w >= 64 ? 14 : 2)); if (t) g.append(sv('text', { class: 'tk-bt', x: G.l + 20, y: cy + 4 }, t));
          } else if (it.ms) { // milestone: its name runs on to the next item in this lane
            const nx = groups[gi + 1], pv = groups[gi - 1], right = (nx ? nx.l - 4 : W - PR) - G.r - 8, left = G.l - 4 - (pv ? pv.r : LW) - 6;
            const tr = fit([it.text], right), tl = fit([it.text], left), full = it.text.length * 6 <= right; // right of the flag if the whole name fits, else left, else the longer cut
            const onLeft = !full && (it.text.length * 6 <= left || (left > right && tl)), t = onLeft ? tl : tr;
            if (t && onLeft) { g.append(sv('text', { class: 'tk-ms', x: G.l - 5, y: cy + 4, 'text-anchor': 'end' }, t)); g.firstChild.nextSibling.setAttribute('x', G.l - 7 - t.length * 6.5); g.firstChild.nextSibling.setAttribute('width', w + 8 + t.length * 6.5); }
            else if (t) { g.append(sv('text', { class: 'tk-ms', x: G.r + 5, y: cy + 4 }, t)); g.firstChild.nextSibling.setAttribute('width', w + 8 + t.length * 6.5); }
          }
        }
        body.append(g); focusable.push([G.l, g]);
        for (const m of G.m) { legend.set(m.word, m.icon); const e = id === 'cues' && !m.tick && cueEnd(m.status); if (e) legend.set(e[1], e[0]); }
        if (!one) crowd = true;
        if (id === 'notes' && it.ms && one && !opts.hide?.has('notes')) guides.append(sv('line', { x1: x(it.t0), x2: x(it.t0), y1: y + hgt, y2: H - 22 }));
      });
      y += hgt;
    });
    svg.append(grid, guides, body, axis);
    if (opts.now) svg.append(sv('line', { class: 'tk-now', x1: W - PR, x2: W - PR, y1: 0, y2: H - 22 }), sv('rect', { class: 'tk-nowp', x: W - PR - 15, y: H - 19, width: 30, height: 16, rx: 8 }), sv('text', { class: 'tk-nowl', x: W - PR, y: H - 7, 'text-anchor': 'middle' }, 'now'));
    const cur = focusable.sort((a, b) => a[0] - b[0]).map(f => f[1]), keep = cur.find(g => g.dataset.id === T.focusId) || cur[0];
    if (keep) keep.setAttribute('tabindex', 0);
    T.el.replaceChildren(svg);
    if (T.focusId && keep && keep.dataset.id === T.focusId) keep.focus({ preventScroll: true });
    svg.setAttribute('data-empty', cur.length ? 0 : 1);
    const lg = [...legend].map(([word, k]) => h('span', { class: 'lg' }, lucide(k, { width: 14, height: 14 }), word));
    if (crowd) lg.push(h('span', { class: 'lg' }, h('b', { class: 'mono' }, '×3'), 'several close together'));
    T.legend.replaceChildren(...lg); T.legend.hidden = !lg.length;
  };
  return T;
}

// -- live accumulator: the poll carries only the last 40 / 50 events, so keep everything for this session
function accAdd(list) {
  const A = SS.acc; let n = 0;
  for (const e of list || []) { const k = e.seq != null ? 's' + e.seq : 'w' + e.t_wall + e.sensor + e.part + e.action; if (!A.map.has(k)) { A.map.set(k, e); n++; } }
  if (n) { A.ver++; A.sorted = null; }
}
function accList() { const A = SS.acc; return A.sorted || (A.sorted = [...A.map.values()].sort((a, b) => (a.t_session ?? 1e9) - (b.t_session ?? 1e9) || (a.seq ?? 1e9) - (b.seq ?? 1e9))); }
async function accSeed(sid) {
  try { const r = await fetch(`/api/study/sessions/${sid}/events.json`, { cache: 'no-store' }); if (r.ok && SS.acc.sid === sid) accAdd(await r.json()); } catch { /* the poll still fills the window going forward */ }
}

// -- audio levels buffer: [t_s, rms_db, peak_db] on the Misty recording clock; the poll sends only what is new
function lvAdd(rows) {
  const b = SS.lv;
  for (const r of rows || []) if (r[0] > b.last) { b.pts.push(r); b.last = r[0]; }
}
async function lvSeed(sid) {
  try {
    const r = await fetch(`/api/study/sessions/${sid}/audio_levels.json`, { cache: 'no-store' }); if (!r.ok || SS.lv.sid !== sid) return;
    const all = [...await r.json(), ...SS.lv.pts].sort((a, b) => a[0] - b[0]);
    SS.lv.pts = all.filter((r, i) => !i || r[0] > all[i - 1][0]); SS.lv.last = all.length ? all[all.length - 1][0] : -1;
  } catch { /* the poll fills it going forward */ }
}

// -- live card
function buildEvCard() {
  L.evTrack = makeTrack();
  L.evFeet = sv('svg', { class: 'feet-svg', viewBox: '0 0 76 92', width: 76, height: 92, role: 'img' });
  L.evFeetEls = Object.fromEntries(FEET.map((p, i) => [p, sv('rect', { class: 'foot', x: i % 2 ? 56 : 8, y: i < 2 ? 22 : 56, width: 12, height: 18, rx: 4 }, sv('title', {}, partLabel('bump', p)))]));
  L.evFeet.append(sv('rect', { class: 'body', x: 22, y: 16, width: 32, height: 58, rx: 14 }), sv('path', { class: 'nose', d: 'M33 12L38 5L43 12Z' }), ...Object.values(L.evFeetEls));
  L.evHeld = h('p', { class: 'feet-now', 'aria-live': 'polite' });
  L.evList = h('ul', { class: 'mev-list', 'aria-label': 'Recent Misty events, newest first' });
  L.evSeen = null; L.evAt = 0; L.evVer = -1;
  L.evCard = h('section', { class: 'card mev', 'aria-label': 'Misty events' },
    h('div', { class: 'hd' }, h('h2', {}, 'Misty events'), h('span', { class: 'mut' }, 'Last 5 min')),
    h('div', { class: 'mev-live' }, h('div', { class: 'mev-main' }, L.evTrack.el, L.evTrack.legend),
      h('div', { class: 'mev-bot' }, h('div', { class: 'feet' }, L.evFeet, L.evHeld), L.evList)));
  return L.evCard;
}
function renderEvCard() {
  const st = SS.st, A = SS.acc, ses = st.session; if (!ses || !L.evCard) return;
  const held = (st.held_sensors || []).filter(x => x.sensor === 'bump'), touch = (st.held_sensors || []).filter(x => x.sensor === 'touch');
  for (const p of FEET) setAttr(L.evFeetEls[p], 'data-on', held.some(x => x.part === p) ? 1 : 0);
  const names = held.map(x => partLabel('bump', x.part)), tn = touch.map(x => partLabel('touch', x.part));
  setText(L.evHeld, [names.length ? `Pressed now: ${names.join(', ')}` : 'No foot pressed', tn.length ? `Touched: ${tn.join(', ')}` : ''].filter(Boolean).join('. '));
  setAttr(L.evFeet, 'aria-label', 'Top view of Misty, front at the top. ' + (names.length ? `Pressed: ${names.join(', ')}` : 'No foot pressed'));
  const now = performance.now();
  if (now - L.evAt >= 480 && !L.evTrack.busy()) {
    L.evAt = now;
    const off = ses.t_puzzle != null ? ses.t_session - ses.t_puzzle : 0, t1 = tSession() - off;
    const a0 = Math.min(Math.max(t1 - 300, -off), t1 - 30); // fits the elapsed time, rolls at 5 min, never under 30 s
    const lv = SS.lv.pts.length && ses.misty_start ? { pts: SS.lv.pts, base: ses.misty_start.t_session - off } : null;
    L.evTrack.update(deriveItems(accList(), off, t1), a0, t1, { now: true, min: -off, levels: lv, hide: lv ? null : new Set(['sound']) });
  }
  if (L.evVer !== A.ver) { // list: only rows that were not there before fade in
    L.evVer = A.ver;
    const off = ses.t_puzzle != null ? ses.t_session - ses.t_puzzle : 0;
    const rows = accList().filter(e => e.type === 'sensor' && e.t_session != null).slice(-8).reverse(), prev = L.evSeen, seen = new Set();
    L.evList.replaceChildren(...(rows.length ? rows.map(e => {
      const k = e.seq != null ? e.seq : e.t_wall; seen.add(k);
      return h('li', { class: prev && !prev.has(k) ? 'new' : '' }, h('span', { class: 't mono' }, mmss(e.t_session - off)), sensorWords(e));
    }) : [h('li', { class: 'emptyline' }, 'Nothing yet. Presses, touches, faces and obstacles appear here.')]));
    L.evSeen = seen;
  }
}

// -- summary track with lane toggles
function buildSumTrack(s) {
  const tr = makeTrack(), hide = new Set(s.levels ? [] : ['sound']), evs = s.evs, lanes = LANES.filter(l => l[0] !== 'sound' || s.levels);
  const off = (() => { const e = evs.find(x => x.t_puzzle != null && x.t_session != null); return e ? e.t_session - e.t_puzzle : 0; })();
  const end = Math.max(1, ...evs.map(e => e.t_session || 0)) - off, t0 = -off;
  const redraw = () => tr.update(deriveItems(evs, off, end), t0, end, { hide, min: t0, levels: s.levels && s.mstart != null ? { pts: s.levels, base: s.mstart - off } : null });
  const chips = h('div', { class: 'tk-tog', role: 'group', 'aria-label': 'Lanes to show' }, ...lanes.map(([id, label, , lic]) => h('label', { class: 'check chipc' },
    h('input', { type: 'checkbox', checked: true, onchange: e => { e.target.checked ? hide.delete(id) : hide.add(id); redraw(); } }), lucide(lic, { width: 14, height: 14 }), label)));
  const card = h('section', { class: 'card span mev' }, h('div', { class: 'hd' }, h('h2', {}, 'Misty events'), h('span', { class: 'mut' }, `Whole session · ${mmss(end)}`)), chips, tr.el, tr.legend);
  requestAnimationFrame(redraw);
  return card;
}

// ---------- ending a session ----------
async function endSession(options = {}) {
  const xp = !!(SS.st && SS.st.experiment);
  const ok = options.confirm === false || await ask(xp
      ? { title: 'End the experiment?', body: 'Misty stops where she is and goes off duty. The recordings stop and one experiment CSV is written. The session cannot be re-opened afterwards.', ok: 'End experiment', danger: true }
    : { title: 'End this session?', body: 'This stops the Misty and laptop recordings and writes one experiment CSV. The session cannot be re-opened afterwards.', ok: 'End session', danger: true });
  if (!ok) return;
  L.endBtn.disabled = true;
  try {
    if (lap.active) {
      await lap.stop();
      if (!(await lap.flush(15000))) {
        const go = await ask({ title: 'Laptop video not fully uploaded', body: `${lap.q.length} chunk(s) could not be sent to the server. End anyway? They stay in this tab until it is closed.`, ok: 'End anyway', danger: true });
        if (!go) { L.endBtn.disabled = false; return; }
      }
    }
    lap.wanted = false;
    SS.ending = api('/api/study/session/end', 'POST', {});
    await SS.ending;
    kick();
  } catch (e) { fail(e); } finally { L.endBtn.disabled = false; }
}
async function onEnded(prev) {
  lap.wanted = false;
  const ses = prev.session, rec = prev.recording;
  SS.summary = { id: ses.id, loading: true };
  SS.view = 'summary'; renderSummary();
  try { await SS.ending; } catch { /* endSession reports it */ } // exports are written before the end call returns; read them after
  await fillSummary({ id: ses.id, participant: ses.participant, condition: ses.condition, timeline: ses.timeline, misty: rec.misty, laptop: rec.laptop, files: [] }, rec);
}
// A past session from the Recent list: same summary, built from its exported files.
async function openPast(s) {
  SS.summary = { id: s.id, loading: true, past: true };
  SS.view = 'summary'; renderAll();
  await fillSummary({ id: s.id, participant: s.participant, condition: s.condition, past: true, files: [] }, null);
}
async function fillSummary(sum, rec) {
  try {
    const get = async f => { const r = await fetch(`/api/study/sessions/${sum.id}/${f}`, { cache: 'no-store' }); if (!r.ok) throw new Error(f + ': HTTP ' + r.status); return r.text(); };
    const [evT, meta, evJ, lvJ] = await Promise.all([get('experiment.csv'), get('meta.json'), get('events.json').catch(() => null), get('audio_levels.json').catch(() => null)]);
    const rows = parseCsv(evT), det = r => { try { return r.detail ? JSON.parse(r.detail) : {}; } catch { return {}; } };
    const taskRows = rows.filter(r => r.type === 'task_summary').map(r => { const task = det(r); task.position = String(task.position); return task; });
    sum.tasks = taskRows.length ? taskRows : null;
    const undone = new Set(rows.filter(r => r.type === 'mark_undo').map(r => String(det(r).mark_seq)));
    sum.duration = Math.max(0, ...rows.map(r => +r.t_session || 0));
    const M = JSON.parse(meta);
    Object.assign(sum, M.counts || {}); // counted by the server from cue_end statuses
    sum.mstart = M.misty_start ? M.misty_start.t_session : null;
    try { const l = lvJ ? JSON.parse(lvJ) : null; sum.levels = l && l.length ? l : null; } catch { sum.levels = null; }
    const c0 = SS.st && SS.st.clean; sum.cleanSeen = c0 && c0.id === sum.id ? c0.state : null;
    await loadAudioFiles(sum);
    sum.marks = {};
    for (const r of rows) if (r.type === 'mark' && !undone.has(r.seq)) sum.marks[`${r.code} ${r.label}`] = (sum.marks[`${r.code} ${r.label}`] || 0) + 1;
    sum.undone = undone.size;
    try { sum.evs = evJ ? JSON.parse(evJ) : null; } catch { sum.evs = null; }
    const fl = (name, bytes, note) => sum.files.push({ name, bytes, note });
    fl('experiment.csv', new Blob([evT]).size, 'all timestamped events, puzzle notes, task phases, and sensor events');
    fl('meta.json', new Blob([meta]).size);
    fl('events.jsonl', null, 'append-only log, never rewritten');
    if (rec && rec.misty.file && rec.misty.file.includes(sum.id)) sum.dir = rec.misty.file.replace(/[\\/][^\\/]*$/, ''); // misty.mp4 itself is in the Audio card
    for (const f of (M && M.files) || []) if (/^laptop(-\d+)?\.webm$/.test(f.name)) fl(f.name, f.size, 'laptop camera and microphone'); // sizes from disk, not the last poll
  } catch (e) { sum.error = e.message; }
  if (SS.summary && SS.summary.id === sum.id) { SS.summary = sum; if (SS.view === 'summary') renderSummary(); }
}
const fmtBytes = b => (b == null ? '' : b < 1024 ? b + ' B' : b < 1048576 ? (b / 1024).toFixed(0) + ' KB' : (b / 1048576).toFixed(1) + ' MB');
// -- audio files and the Clean up job
const AUDIO_NOTE = [
  [/^misty\.mp4$/, () => 'Original recording as Misty sent it: video plus raw audio, never changed.'],
  [/^misty_voice\.m4a$/, () => 'Audio from the live stream, made louder and cleaner while recording.'],
  [/^misty_onboard_(\d+)\.wav$/, n => `Copy recorded on Misty herself (part ${n}). It never crossed Wi-Fi, so it has no dropouts.`],
  [/^misty_clean\.mp4$/, () => 'Video with the best audio, cleaned and levelled. Made by Clean up audio.'],
];
const audioRank = n => AUDIO_NOTE.findIndex(([re]) => re.test(n));
async function loadAudioFiles(s) {
  try { const m = (await api('/api/study/sessions')).find(x => x.id === s.id); s.afiles = m && m.files || []; } catch { s.afiles = s.afiles || []; }
}
function fillAudio(s) {
  const card = s.audioCard, st = SS.st, c = st && st.clean && st.clean.id === s.id ? st.clean : null, other = st && st.clean && st.clean.state === 'running' && st.clean.id !== s.id;
  const files = (s.afiles || []).filter(f => audioRank(f.name) >= 0).sort((a, b) => audioRank(a.name) - audioRank(b.name) || a.name.localeCompare(b.name));
  const key = JSON.stringify([files, c, other]); if (card._k === key) return; card._k = key;
  const busy = !!(c && c.state === 'running'), raw = files.some(f => f.name === 'misty.mp4'), clean = files.some(f => f.name === 'misty_clean.mp4');
  card.replaceChildren(...[h('h2', {}, 'Audio'),
    h('ul', { class: 'files audio-files' }, ...files.map(f => {
      const [, note] = AUDIO_NOTE[audioRank(f.name)], m = AUDIO_NOTE[audioRank(f.name)][0].exec(f.name);
      return h('li', {}, h('span', { class: 'mono' }, f.name), h('span', { class: 'sz' }, fmtBytes(f.size)), h('span', { class: 'mut' }, note(m && m[1])),
        h('a', { class: 'btn sm', href: `/api/study/sessions/${s.id}/${f.name}`, download: `${s.id}-${f.name}`, 'aria-label': `Download ${f.name}` }, ic('download'), 'Download'));
    })),
    raw ? h('div', { class: 'pre-actions' },
      h('button', { type: 'button', disabled: busy || other, title: other ? `Another clean-up is running (${st.clean.id})` : null,
        onclick: e => act(e.currentTarget, async () => { await api(`/api/study/sessions/${s.id}/clean`, 'POST', {}); s.cleanSeen = null; kick(); }) }, ic('audio'), busy ? 'Cleaning' : clean ? 'Clean up again' : 'Clean up audio'),
      busy ? h('progress', { max: 100, value: c.percent || 0, 'aria-label': 'Clean-up progress' }) : null,
      busy ? h('span', { class: 'mut', role: 'status' }, `${Math.round(c.percent || 0)} % · ${c.detail || 'working'}`) : null) : null,
    c && c.state === 'error' ? h('p', { class: 'err', role: 'alert' }, `Clean-up failed: ${c.detail || 'unknown error'}. The original files are untouched.`) : null,
    raw && !c ? h('p', { class: 'hint' }, 'Clean up audio writes misty_clean.mp4 (high-pass, noise reduction, levelled to -16 LUFS). The other files are not changed.') : null].filter(Boolean));
}
function syncAudio() { // runs on every poll: refreshes the Audio card and picks up the finished file
  const s = SS.summary, c = SS.st.clean; if (!s || s.loading) return;
  if (c && c.id === s.id && c.state === 'done' && s.cleanSeen !== 'done') { s.cleanSeen = 'done'; loadAudioFiles(s).then(() => { if (SS.summary === s && SS.view === 'summary') renderSummary(); }); }
  if (s.audioCard) fillAudio(s);
}
function renderSummary() {
  const s = SS.summary, box = $('#s-sum'); if (!s) return;
  const link = f => h('a', { class: 'btn', href: `/api/study/sessions/${s.id}/${f}`, download: `${s.id}-${f}` }, ic('download'), f);
  const path = s.dir || `<data folder>/sessions/${s.id}`;
  box.replaceChildren(h('div', { class: 'pre' },
    h('section', { class: 'card span' }, h('div', { class: 'hd' }, h('h2', { class: 'big' }, s.past ? `Session ${s.id}` : `Session ended: ${s.id}`),
      h('button', { type: 'button', class: 'primary', onclick: () => { SS.summary = null; SS.view = SS.st && SS.st.session ? 'live' : 'pre'; if (!s.past) { PF.items = null; PF.ran = false; } renderAll(); } }, s.past ? 'Back' : 'New session')),
      s.loading ? h('p', { class: 'mut' }, 'Reading the exported log') : null,
      s.error ? h('p', { class: 'err' }, 'Could not read the exports: ' + s.error) : null,
      !s.loading && !s.error ? h('dl', { class: 'stat-grid' },
        ...[['Duration', mmss(s.duration)], ['Cues fired', s.fired], ['Completed', s.done], ['Interrupted', s.interrupted], ['Skipped', s.skipped]].map(([k, v]) => h('div', {}, h('dt', {}, k), h('dd', {}, v == null ? '–' : String(v))))) : null), // sessions from before counts existed
    !s.loading && !s.error ? h('section', { class: 'card' }, h('h2', {}, 'Response marks'),
      Object.keys(s.marks).length ? h('ul', { class: 'files' }, ...Object.entries(s.marks).map(([k, n]) => h('li', {}, h('span', {}, k), h('b', { class: 'mono' }, '× ' + n)))) : h('p', { class: 'mut' }, 'No marks were logged.'),
      s.undone ? h('p', { class: 'hint' }, `${s.undone} undone mark${s.undone > 1 ? 's' : ''} excluded here, kept in the log.`) : null) : null,
    !s.loading && !s.error && s.tasks ? experimentSummaryCard(s.tasks) : null,
    !s.loading && !s.error && s.evs ? (s.trackCard || (s.trackCard = buildSumTrack(s))) : null,
    !s.loading && !s.error && (s.afiles || []).some(f => audioRank(f.name) >= 0) ? (s.audioCard || (s.audioCard = h('section', { class: 'card' }), fillAudio(s), s.audioCard)) : null,
    h('section', { class: 'card' }, h('h2', {}, 'Files'),
      h('ul', { class: 'files' }, ...(s.files || []).map(f => h('li', {}, h('span', { class: 'mono' }, f.name), h('span', { class: 'sz' }, fmtBytes(f.bytes)), h('span', { class: 'mut' }, f.note || '')))),
      h('div', { class: 'pre-actions' }, link('experiment.csv')),
      h('div', { class: 'pathbox' }, h('code', {}, path), h('button', { type: 'button', class: 'sm', onclick: () => navigator.clipboard.writeText(path).then(() => toast('Path copied'), () => toast('Copy failed: select the path and copy it', true)) }, ic('copy'), 'Copy')),
      s.dir ? null : h('p', { class: 'hint' }, 'The data folder is where the server was started (MISTY_UI_DATA_DIR or the project folder).'))));
}

// ---------- pre-flight ----------
const ITEMS = [['robot', 'Robot'], ['battery', 'Battery'], ['volume', 'Volume'], ['events', 'Event stream'], ['sensors', 'Sensors'], ['disk', 'Disk space'], ['misty_recording', 'Misty recording'], ['misty_mic', 'Misty mic'], ['onboard_audio', 'On-robot audio'], ['laptop_recording', 'Laptop recording'],
  ['experiment', 'Experiment settings'], ['odometry', 'Odometry'], ['vision_model', 'Vision model']];
const EXPERIMENT_ITEMS = ['experiment', 'odometry', 'vision_model'];
function buildPre() {
  PF.recM = store.get('misty-rec-m') !== '0'; PF.recO = store.get('misty-rec-o') !== '0'; PF.recL = store.get('misty-rec-l') === '1';
  const f = {};
  const fld = (label, el, hint) => h('label', { class: 'fld' }, label, el, hint || null);
  f.pid = h('input', { type: 'text', id: 'pf-pid', maxlength: 32, autocomplete: 'off', placeholder: 'e.g. P07', 'aria-describedby': 'pf-pid-h' });
  f.pidErr = h('small', { id: 'pf-pid-h', class: 'err', hidden: true }, 'Use 1 to 32 letters, digits, - or _. It becomes part of a folder name.');
  f.name = h('input', { type: 'text', id: 'pf-name', maxlength: 60, autocomplete: 'off', placeholder: 'e.g. Alex' });
  const setPersonal = p => { PF.personal = p; store.set('misty-personal', p ? '1' : '0'); renderPre(); };
  f.modePers = h('button', { type: 'button', role: 'radio', 'aria-checked': String(PF.personal), onclick: () => setPersonal(true) }, 'Personal');
  f.modeNon = h('button', { type: 'button', role: 'radio', 'aria-checked': String(!PF.personal), onclick: () => setPersonal(false) }, 'Not personal');
  f.modeSeg = h('div', { class: 'seg seg-mode', role: 'radiogroup', 'aria-label': 'Misty mode', 'data-val': PF.personal ? 'personal' : 'not_personal' },
    h('span', { class: 'glide', 'aria-hidden': 'true' }), f.modePers, f.modeNon);
  f.modeHint = h('small', {});
  f.cond = h('input', { type: 'text', id: 'pf-cond', maxlength: 60, autocomplete: 'off', list: 'dl-cond', placeholder: 'e.g. verbal-demand' });
  f.tl = h('select', { id: 'pf-tl' }); f.notes = h('textarea', { id: 'pf-notes', rows: 3, placeholder: 'Anything to remember about this run' });
  f.recM = h('input', { type: 'checkbox', checked: PF.recM, 'aria-label': 'Record Misty (video and audio)' }); f.recO = h('input', { type: 'checkbox', checked: PF.recO, disabled: !PF.recM, id: 'pf-reco' });
  f.mini = h('span', { class: 'meter', title: 'Misty microphone level (visual only, nothing is played)' }, h('i')); f.recL = h('input', { type: 'checkbox', checked: PF.recL, 'aria-label': 'Record laptop (camera and microphone)' });
  f.cam = h('select', { 'aria-label': 'Laptop camera' }); f.mic = h('select', { 'aria-label': 'Laptop microphone' });
  f.meter = h('span', { class: 'meter', title: 'Laptop microphone level (visual only, nothing is played)' }, h('i'));
  f.devs = h('div', { class: 'twocol' }, fld('Camera', f.cam), fld('Microphone', h('div', { class: 'row' }, f.mic, f.meter)));
  f.devs.hidden = !PF.recL;
  f.list = h('ul', { class: 'check-list' }); f.summary = h('p', { class: 'resp-for', 'aria-live': 'polite' });
  f.run = h('button', { type: 'button', onclick: runChecks }, ic('check'), 'Run checks');
  f.start = h('button', { type: 'button', class: 'primary big', onclick: startSession }, ic('play'), 'Start session');
  f.resume = h('div', { class: 'banner-resume span', hidden: true });
  f.recent = h('ul', { class: 'recent' });
  PRE = f;
  f.recL.addEventListener('change', async () => {
    PF.recL = f.recL.checked; store.set('misty-rec-l', PF.recL ? '1' : '0'); f.devs.hidden = !PF.recL;
    if (PF.recL) { try { const s = await lap.acquire(); await lap.devices(); s.getTracks().forEach(t => t.stop()); } catch (e) { fail(new Error('Laptop camera or microphone: ' + (e.message || e.name))); } }
    renderPre();
  });
  f.recM.addEventListener('change', () => { PF.recM = f.recM.checked; store.set('misty-rec-m', PF.recM ? '1' : '0'); renderPre(); });
  f.recO.addEventListener('change', () => { PF.recO = f.recO.checked; store.set('misty-rec-o', PF.recO ? '1' : '0'); renderPre(); });
  f.cam.addEventListener('change', () => store.set('misty-cam', f.cam.value)); f.mic.addEventListener('change', () => store.set('misty-mic', f.mic.value));
  f.pid.addEventListener('input', () => renderPre()); f.name.addEventListener('input', () => renderPre()); f.tl.addEventListener('change', () => { PF.timeline = f.tl.value; });
  f.nameFld = fld('Name', f.name, h('small', {}, 'Optional: Misty asks for it, and you can type it during the greeting.'));
  f.modeFld = fld('Misty mode', f.modeSeg, f.modeHint); f.condFld = fld('Condition', f.cond); f.tlFld = fld('Timeline', f.tl);
  f.recMLbl = h('label', { class: 'check' }, f.recM, 'Record Misty (video and audio)'); f.recOLbl = h('label', { class: 'check sub' }, f.recO, 'Also record audio on Misty (no Wi-Fi dropouts)');
  f.recNote = h('p', { class: 'hint', hidden: true }, "Misty's camera is not recorded in an experiment session: face tracking needs the stream.");
  const form = h('section', { class: 'card' }, h('h2', {}, 'Session'), fld('Participant ID', f.pid, f.pidErr), buildExperimentSetup(),
    f.nameFld, f.modeFld, f.condFld, h('datalist', { id: 'dl-cond' }), f.tlFld, fld('Notes', f.notes),
    h('div', { class: 'togg' }, f.recMLbl, f.recOLbl, f.recNote, h('label', { class: 'check' }, f.recL, 'Record laptop (camera and microphone)'), f.devs));
  const chk = h('section', { class: 'card' }, h('div', { class: 'hd' }, h('h2', {}, 'Pre-flight checks'), f.run), f.list, f.summary,
    h('div', { class: 'pre-actions' }, f.start));
  $('#s-pre').append(h('div', { class: 'pre' }, f.resume, form, chk, h('section', { class: 'card span' }, h('h2', {}, 'Recent sessions'), f.recent)));
  loadTimelines(); loadRecent();
  if (PF.recL && navigator.mediaDevices) lap.devices().catch(() => {});
}
async function loadTimelines() {
  try { SS.timelines = await api('/api/study/timelines'); } catch (e) { return fail(e); }
  if (PRE) {
    const cur = PRE.tl.value || PF.timeline;
    PRE.tl.replaceChildren(h('option', { value: '' }, SS.timelines.length ? 'No timeline (fire cues by hand)' : 'No timelines yet. Create one in Setup.'), ...SS.timelines.map(t => h('option', { value: t.name }, `${t.name} (${t.entries} entries)`)));
    PRE.tl.value = SS.timelines.some(t => t.name === cur) ? cur : ''; PF.timeline = PRE.tl.value;
  }
  teFillPick();
}
async function loadRecent() {
  try { SS.recent = await api('/api/study/sessions'); } catch { return; }
  const conds = [...new Set(SS.recent.map(s => s.condition).filter(Boolean))];
  const dl = $('#dl-cond'); if (dl) dl.replaceChildren(...conds.map(c => h('option', { value: c })));
  if (PRE) PRE.recent.replaceChildren(...(SS.recent.length ? SS.recent.slice(0, 6).map(s => h('li', {}, h('b', {}, s.id), h('span', { class: 'mut' }, `${s.condition || 'no condition'} · ${s.ended ? 'ended' : 'not ended'} · ${s.events} events`),
    ...(s.ended ? [h('button', { type: 'button', class: 'sm', onclick: () => openPast(s) }, 'Overview'), h('a', { href: `/api/study/sessions/${s.id}/experiment.csv`, download: `${s.id}-experiment.csv` }, 'experiment.csv')] : []))) : [h('li', { class: 'mut' }, 'No sessions yet.')]));
}
const pidOk = () => PID_RE.test(PRE.pid.value.trim());
function itemsView() {
  const out = {}, recM = PF.recM && !XP.on; // an experiment session never records Misty's camera
  for (const [k] of ITEMS) {
    let it = PF.items && PF.items[k];
    if (k === 'misty_recording' && !recM) it = { off: 1, detail: 'Recording is switched off, so this is not required' };
    if (k === 'misty_mic' && !recM) it = { off: 1, detail: 'Misty recording is switched off, so this is not required' };
    if (k === 'onboard_audio' && !(recM && PF.recO)) it = { off: 1, detail: 'On-robot recording is switched off, so this is not required' };
    if (EXPERIMENT_ITEMS.includes(k) && !XP.on) it = { off: 1, detail: 'Only for experiment sessions' };
    if (k === 'vision_model' && XP.on && XP.condition !== 'B') it = { off: 1, detail: 'Only condition B gets a compliment' };
    if (k === 'laptop_recording' && !PF.recL) it = { off: 1, detail: 'Recording is switched off, so this is not required' };
    out[k] = it ? (it.off ? { s: 'off', d: it.detail } : { s: it.ok ? 'ok' : 'fail', d: it.detail, path: it.path }) : { s: PF.running ? 'run' : 'idle', d: PF.running ? 'Checking' : 'Not checked yet' };
  }
  return out;
}
function renderPre() {
  if (!PRE || SS.view !== 'pre') return;
  const f = PRE, st = SS.st, iv = itemsView();
  // resume banner
  const r = st && st.resumable;
  if (f.resume._k !== (r ? r.id : '')) {
    f.resume._k = r ? r.id : ''; f.resume.hidden = !r;
    if (r) f.resume.replaceChildren(ic('alert'), h('div', { class: 'grow' }, h('b', {}, `Session ${r.id} was not ended`), h('div', { class: 'mut' }, `Participant ${r.participant}. The server restarted or the page closed. The timeline comes back paused so you can choose how to continue.`)),
      h('button', { type: 'button', class: 'primary', onclick: e => act(e.currentTarget, resumeSession) }, ic('play'), 'Resume session'));
  }
  const key = JSON.stringify(iv) + PF.running + !!(st && st.audio);
  if (f.list._k !== key) {
    f.list._k = key;
    f.list.replaceChildren(...ITEMS.map(([k, label]) => {
      const x = iv[k], word = { ok: 'ok', fail: 'failed', run: 'checking', off: 'off', idle: 'not run' }[x.s];
      const mic = k === 'misty_mic', speak = mic && x.s === 'run', m = mic && x.s === 'fail' ? /^(.*) \(((?:peak|level).*)\)$/.exec(x.d) : null;
      const li = h('li', { 'data-s': x.s }, ic(x.s === 'ok' ? 'check' : x.s === 'fail' ? 'alert' : 'idle'), h('span', {}, label),
        h('span', { class: speak ? 'd speak' : 'd', title: x.path || null }, speak ? 'Speak now for 5 s' : m ? m[2] : x.d, speak && st && st.audio ? f.mini : null), h('span', { class: 'w' }, word));
      if (mic && x.s === 'fail') li.append(h('p', { class: 'advice', role: 'alert' }, m ? m[1] : x.d));
      if (k === 'volume' && x.s !== 'run') li.append(volumeControl());
      return li;
    }));
  }
  if (st && st.audio) f.mini.firstChild.style.width = (dbc(st.audio.level_db) + 60) / 60 * 100 + '%';
  f.recO.disabled = !PF.recM;
  renderExperimentSetup();
  f.modeFld.hidden = f.condFld.hidden = f.tlFld.hidden = f.recMLbl.hidden = f.recOLbl.hidden = XP.on; f.recNote.hidden = !XP.on;
  f.nameFld.hidden = XP.on && XP.condition !== 'B'; f.nameFld.lastChild.hidden = !XP.on;
  f.modeSeg.dataset.val = PF.personal ? 'personal' : 'not_personal';
  f.modePers.setAttribute('aria-checked', String(PF.personal));
  f.modeNon.setAttribute('aria-checked', String(!PF.personal));
  const pname = f.name.value.trim(), ex = formatSay('{name}, can you help me?', pname, PF.personal);
  setText(f.modeHint, PF.personal && !pname ? `Ask for help: "${ex}" (enter a Name above to include it)` : `Ask for help: "${ex}"`);
  const required = ITEMS.map(([k]) => iv[k]).filter(x => x.s !== 'off'), ran = PF.ran;
  const allOk = ran && required.every(x => x.s === 'ok'), bad = required.filter(x => x.s === 'fail').length;
  setText(f.summary, PF.running ? 'Running checks. The Misty recording test takes a few seconds.' : !ran ? 'Optional: run the checks before starting.' : allOk ? `All checks passed ${mmss((performance.now() - PF.at) / 1000)} ago.` : `${bad} check${bad === 1 ? '' : 's'} failed. You can still start.`);
  const okId = pidOk(), xpProblem = experimentProblem();
  f.pidErr.hidden = okId || !f.pid.value.trim(); f.pid.setAttribute('aria-invalid', !f.pidErr.hidden);
  f.run.disabled = PF.running; f.start.disabled = !okId || PF.running || !!xpProblem;
  f.start.title = !okId ? 'Enter a participant ID' : xpProblem || '';
  f.run.setAttribute('aria-busy', PF.running);
}
function volumeControl() {
  const cur = $('#vol') ? +$('#vol').value : 50;
  const out = h('output', { class: 'mono' }, String(cur));
  const r = h('input', { type: 'range', min: 0, max: 100, step: 1, value: cur, 'aria-label': 'Misty volume', oninput: () => { out.textContent = r.value; } });
  const set = h('button', { type: 'button', class: 'sm', onclick: e => act(e.currentTarget, async () => {
    await post('audio/volume', { Volume: +r.value });
    if ($('#vol')) { $('#vol').value = r.value; $('#vol-out').textContent = r.value; }
    if (PF.items) PF.items = { ...PF.items, volume: { ok: true, detail: `set to ${r.value}` } };
    toast(`Volume set to ${r.value}`); renderPre();
  }) }, 'Set volume');
  return h('div', { class: 'vol-in' }, r, out, set);
}
async function runChecks() {
  if (PF.running) return;
  PF.running = true; PF.items = null; PF.ran = false; renderPre();
  try {
    const [srv, lp] = await Promise.all([api('/api/study/preflight', 'POST', XP.on ? { protocol: 'experiment' } : {}, 40000), PF.recL ? lap.test(3000) : null]);
    PF.items = { ...srv.items }; if (lp) PF.items.laptop_recording = lp;
    PF.at = performance.now(); PF.ran = true;
  } catch (e) { fail(e); }
  PF.running = false; renderPre();
}
async function startSession() {
  const f = PRE;
  if (!pidOk()) return;
  f.start.disabled = true;
  let stream = null;
  try {
    if (PF.recL) stream = await lap.acquire();
    const body = { participant: f.pid.value.trim(), participant_name: f.name.value.trim(), personal: !!PF.personal,
      condition: f.cond.value.trim(), timeline: f.tl.value || null, notes: f.notes.value.trim(), record_misty: PF.recM, record_onboard: PF.recM && PF.recO,
      preflight: { items: PF.items || {}, override_reason: null }, ...experimentSessionFields(f.name.value.trim()) };
    await api('/api/study/session/start', 'POST', body);
    if (stream) lap.begin(stream, 0);
    PF.items = null; PF.ran = false; clearExperimentChoices(); kick(); loadRecent();
  } catch (e) {
    if (stream) stream.getTracks().forEach(t => t.stop());
    fail(new Error((PF.recL && !stream ? 'Laptop camera or microphone: ' : '') + e.message + (PF.recL && !stream ? '. Switch off "Record laptop" to start without it.' : '')));
  }
  renderPre();
}
async function resumeSession() {
  let stream = null;
  if (PF.recL) { try { stream = await lap.acquire(); } catch (e) { return fail(new Error('Laptop camera or microphone: ' + (e.message || e.name))); } }
  try { await api('/api/study/session/resume', 'POST', { id: SS.st.resumable.id }); if (stream) lap.begin(stream, 0); kick(); }
  catch (e) { if (stream) stream.getTracks().forEach(t => t.stop()); fail(e); }
}

// ---------- laptop recording ----------
const lap = {
  stream: null, recId: '', rec: null, active: false, wanted: false, seq: 0, q: [], sending: false, fails: 0, started: 0, err: '', mime: '',
  ctx: null, an: null, buf: null, level: 0, meterT: 0, stopP: null,
  pickMime() { return ['video/webm;codecs=vp9,opus', 'video/webm;codecs=vp8,opus', 'video/webm'].find(m => window.MediaRecorder && MediaRecorder.isTypeSupported(m)) || ''; },
  async acquire() {
    if (!navigator.mediaDevices || !window.MediaRecorder) throw new Error('this browser cannot record (needs MediaRecorder and getUserMedia, on localhost or https)');
    if (!lap.pickMime()) throw new Error('no supported WebM recording format');
    const cam = store.get('misty-cam'), mic = store.get('misty-mic');
    const c = (cam, mic) => ({ video: { ...(cam ? { deviceId: { exact: cam } } : {}), width: { ideal: 1280 }, height: { ideal: 720 } }, audio: mic ? { deviceId: { exact: mic } } : true });
    try { return await navigator.mediaDevices.getUserMedia(c(cam, mic)); }
    catch (e) { if ((cam || mic) && ['OverconstrainedError', 'NotFoundError'].includes(e.name)) return navigator.mediaDevices.getUserMedia(c(null, null)); throw e; }
  },
  async devices() {
    const list = await navigator.mediaDevices.enumerateDevices(), f = PRE; if (!f) return;
    const fill = (sel, kind, key, label) => {
      const items = list.filter(d => d.kind === kind), saved = store.get(key);
      sel.replaceChildren(...items.map((d, i) => h('option', { value: d.deviceId }, d.label || `${label} ${i + 1}`)));
      if (saved && items.some(d => d.deviceId === saved)) sel.value = saved;
    };
    fill(f.cam, 'videoinput', 'misty-cam', 'Camera'); fill(f.mic, 'audioinput', 'misty-mic', 'Microphone');
  },
  meter(stream, el) {
    lap.unmeter();
    try {
      const AC = window.AudioContext || window.webkitAudioContext; lap.ctx = new AC();
      const src = lap.ctx.createMediaStreamSource(stream); lap.an = lap.ctx.createAnalyser(); lap.an.fftSize = 512; src.connect(lap.an); // never connected to destination: the panel stays silent
      lap.buf = new Uint8Array(lap.an.fftSize); lap.ctx.resume().catch(() => {});
      lap.meterT = setInterval(() => {
        if (document.hidden || !lap.an) return;
        lap.an.getByteTimeDomainData(lap.buf);
        let s = 0; for (const v of lap.buf) s += ((v - 128) / 128) ** 2;
        const w = Math.min(100, Math.round(Math.sqrt(s / lap.buf.length) * 400)) + '%';
        for (const m of $$('.meter i')) if (m.style.width !== w) m.style.width = w;
      }, 100);
    } catch { /* meter is optional */ }
  },
  unmeter() { clearInterval(lap.meterT); lap.an = null; if (lap.ctx) lap.ctx.close().catch(() => {}); lap.ctx = null; for (const m of $$('.meter i')) m.style.width = '0'; },
  async test(ms) {
    let stream;
    try { stream = await lap.acquire(); } catch (e) { return { ok: false, detail: e.message || e.name }; }
    try {
      await lap.devices(); lap.meter(stream);
      const mime = lap.pickMime(), parts = [], rec = new MediaRecorder(stream, { mimeType: mime });
      rec.ondataavailable = e => { if (e.data && e.data.size) parts.push(e.data); };
      const done = new Promise(r => { rec.onstop = r; });
      rec.start(); await sleep(ms); rec.stop(); await done;
      const bytes = parts.reduce((a, b) => a + b.size, 0), v = stream.getVideoTracks().length, a = stream.getAudioTracks().length;
      return { ok: bytes > 0 && v > 0 && a > 0, detail: bytes > 0 ? `${fmtBytes(bytes)} in ${ms / 1000} s, ${v ? 'video' : 'no video'} + ${a ? 'audio' : 'no audio'}, ${mime.split(';')[0]}` : 'recorded 0 bytes' };
    } catch (e) { return { ok: false, detail: e.message || e.name }; }
    finally { lap.unmeter(); stream.getTracks().forEach(t => t.stop()); }
  },
  begin(stream, seq0) {
    lap.stream = stream; lap.recId = String(Date.now()); lap.seq = 0; // each recording is a new stream, so a new file on the server
    lap.err = ''; lap.wanted = true; lap.mime = lap.pickMime();
    const id = lap.recId, rec = lap.rec = new MediaRecorder(stream, { mimeType: lap.mime, videoBitsPerSecond: 1500000, audioBitsPerSecond: 96000 });
    rec.ondataavailable = e => { if (e.data && e.data.size) { lap.q.push({ rec: id, seq: lap.seq++, blob: e.data }); lap.pump(); } };
    rec.onerror = e => { lap.err = (e.error && e.error.message) || 'recorder error'; fail(new Error('Laptop recording error: ' + lap.err)); };
    rec.onstop = () => { lap.active = false; stream.getTracks().forEach(t => t.stop()); lap.unmeter(); renderLapPill(); if (lap.stopP) { lap.stopP(); lap.stopP = null; } };
    lap.started = performance.now(); lap.active = true; rec.start(5000);
    lap.meter(stream);
  },
  stop() { return new Promise(res => { if (!lap.rec || lap.rec.state === 'inactive') return res(); lap.stopP = res; lap.rec.stop(); }); },
  async restart() {
    try { lap.begin(await lap.acquire(), SS.st ? SS.st.recording.laptop.chunks : 0); toast('Laptop recording restarted (saved as a new file)'); }
    catch (e) { fail(new Error('Laptop camera or microphone: ' + (e.message || e.name))); }
  },
  // Chunks upload strictly in order. A chunk leaves the queue only when the server has it.
  async pump() {
    if (lap.sending) return; lap.sending = true;
    try {
      while (lap.q.length) {
        const c = lap.q[0]; let r = null;
        try { r = await fetch(`/api/study/laptop/chunk?rec=${c.rec}&seq=${c.seq}`, { method: 'POST', body: c.blob, headers: { 'content-type': 'application/octet-stream' } }); } catch { r = null; }
        if (r && r.ok) { lap.q.shift(); lap.fails = 0; lap.err = ''; continue; }
        let j = {}; if (r) { try { j = await r.json(); } catch { /* no body */ } }
        if (r && r.status === 409 && typeof j.expected === 'number' && j.expected > c.seq) { lap.q.shift(); continue; } // the server already has this one
        lap.err = r ? (j.error || 'HTTP ' + r.status) : 'server unreachable';
        lap.fails++; await sleep(Math.min(10000, 1000 * 2 ** Math.min(lap.fails - 1, 4)));
      }
    } finally { lap.sending = false; renderLapPill(); }
  },
  async flush(ms) { const end = performance.now() + ms; lap.pump(); while (lap.q.length && performance.now() < end) await sleep(150); return !lap.q.length; },
  sync(st) {
    if (!st.session && !lap.active) lap.wanted = false;
    else if (st.session && st.recording.laptop.state === 'recording' && !lap.active && !lap.rec) lap.wanted = true; // page was reloaded mid-session
  },
};
addEventListener('beforeunload', e => { if (lap.active || lap.q.length) { e.preventDefault(); e.returnValue = ''; } });

// ---------- Setup: timeline editor ----------
const TE = { name: '', entries: [], orig: '', isNew: false, list: [] };
const parseAt = t => {
  t = String(t).trim(); let m;
  if ((m = /^(\d{1,3}):([0-5]?\d)(?:\.(\d+))?$/.exec(t))) return +m[1] * 60 + +m[2] + (m[3] ? +('0.' + m[3]) : 0);
  if (/^\d+(\.\d+)?$/.test(t)) return +t;
  return null;
};
const teSnap = () => JSON.stringify(TE.entries.map(e => [e.id, e.at, e.cue, e.note]));
const teDirty = () => TE.isNew || teSnap() !== TE.orig;
function teCueOptions() { for (const sel of $$('#tle-rows select')) teFillCue(sel, sel.value); }
function teFillCue(sel, val) {
  sel.replaceChildren(h('option', { value: '' }, 'Choose a cue'), ...macros().map(m => h('option', { value: m.id }, m.name)), ...(val && !macroById(val) ? [h('option', { value: val }, `(missing cue ${val})`)] : []));
  sel.value = val || '';
}
async function teFillPick() {
  const sel = $('#tle-pick'); if (!sel) return;
  const cur = TE.name;
  sel.replaceChildren(h('option', { value: '' }, SS.timelines.length || TE.isNew ? 'Choose a timeline' : 'No timelines yet. Use New.'), ...SS.timelines.map(t => h('option', { value: t.name }, `${t.name} (${t.entries})`)),
    ...(TE.isNew ? [h('option', { value: TE.name }, `${TE.name} (new, unsaved)`)] : []));
  sel.value = cur;
}
function teRenderRows() {
  const box = $('#tle-rows');
  box.replaceChildren(...TE.entries.map((e, i) => {
    const at = h('input', { type: 'text', value: e.atText, inputmode: 'text', placeholder: 'mm:ss', 'aria-label': `Entry ${i + 1} time`, oninput: ev => { e.atText = ev.target.value; const v = parseAt(e.atText); e.at = v; ev.target.dataset.bad = v == null ? 1 : 0; teTouch(); } });
    const cue = h('select', { 'aria-label': `Entry ${i + 1} cue`, onchange: ev => { e.cue = ev.target.value; ev.target.dataset.bad = macroById(e.cue) ? 0 : 1; teTouch(); } });
    teFillCue(cue, e.cue); cue.dataset.bad = macroById(e.cue) ? 0 : 1; at.dataset.bad = e.at == null ? 1 : 0;
    const note = h('input', { type: 'text', value: e.note, maxlength: 120, placeholder: 'Note (optional)', 'aria-label': `Entry ${i + 1} note`, oninput: ev => { e.note = ev.target.value; teTouch(); } });
    const rm = h('button', { type: 'button', class: 'icon-btn', 'aria-label': `Remove entry ${i + 1}`, title: 'Remove', onclick: () => { TE.entries.splice(i, 1); teRenderRows(); teTouch(); } }); rm.innerHTML = icon('x');
    return h('li', { class: 'tle-row' }, at, cue, note, rm);
  }));
  teTouch();
}
function teProblem() {
  if (!TE.name) return 'Choose or create a timeline first.';
  for (const [i, e] of TE.entries.entries()) {
    if (e.at == null) return `Entry ${i + 1}: time must look like 02:30 (minutes:seconds) or plain seconds.`;
    if (!e.cue) return `Entry ${i + 1}: choose a cue.`;
    if (!macroById(e.cue)) return `Entry ${i + 1}: the cue no longer exists. Choose another.`;
  }
  return '';
}
function teTouch() {
  const p = TE.name ? teProblem() : '', d = teDirty();
  const err = $('#tle-err'); err.hidden = !(p && TE.name && d); err.textContent = p;
  $('#tle-save').disabled = !d || !!p; $('#tle-revert').disabled = !d;
  $('#tle-state').textContent = TE.name ? `${TE.entries.length} entries${d ? ' · unsaved changes' : ''}` : '';
}
async function teLoad(name) {
  const j = await api('/api/study/timelines/' + encodeURIComponent(name));
  TE.name = name; TE.isNew = false;
  TE.entries = (j.entries || []).map(e => ({ id: e.id, at: e.at, atText: mmss(e.at), cue: e.cue, note: e.note || '' }));
  TE.orig = teSnap(); teRenderRows(); teFillPick();
}
function bindTimelineEditor() {
  const pick = $('#tle-pick');
  pick.addEventListener('change', async () => {
    const to = pick.value;
    if (to === TE.name) return;
    if (teDirty() && TE.name && !(await ask({ title: 'Discard unsaved changes?', body: `Timeline "${TE.name}" has changes that were not saved.`, ok: 'Discard', danger: true }))) { pick.value = TE.name; return; }
    TE.isNew = false;
    if (!to) { TE.name = ''; TE.entries = []; TE.orig = ''; teRenderRows(); return teFillPick(); }
    try { await teLoad(to); } catch (e) { fail(e); }
  });
  $('#tle-new').addEventListener('click', () => { $('#tle-namebar').hidden = false; $('#tle-name').focus(); });
  $('#tle-cancelnew').addEventListener('click', () => { $('#tle-namebar').hidden = true; });
  const create = () => {
    const n = $('#tle-name').value.trim();
    if (!NAME_RE.test(n)) return toast('Name: 1 to 40 letters, digits, - or _', true);
    if (SS.timelines.some(t => t.name === n)) return toast(`A timeline named "${n}" already exists`, true);
    TE.name = n; TE.isNew = true; TE.entries = []; TE.orig = teSnap(); $('#tle-namebar').hidden = true; $('#tle-name').value = '';
    teRenderRows(); teFillPick();
  };
  $('#tle-create').addEventListener('click', create);
  $('#tle-name').addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); create(); } });
  $('#tle-add').addEventListener('click', () => {
    if (!TE.name) return toast('Choose or create a timeline first', true);
    const last = TE.entries.reduce((a, e) => Math.max(a, e.at || 0), 0), at = TE.entries.length ? last + 30 : 60;
    TE.entries.push({ id: 'e' + uid(), at, atText: mmss(at), cue: '', note: '' }); teRenderRows();
    const rows = $$('#tle-rows .tle-row'); rows[rows.length - 1].querySelector('select').focus();
  });
  $('#tle-sort').addEventListener('click', () => { TE.entries.sort((a, b) => (a.at ?? 1e9) - (b.at ?? 1e9)); teRenderRows(); });
  $('#tle-revert').addEventListener('click', async () => { if (TE.isNew) { TE.name = ''; TE.isNew = false; TE.entries = []; TE.orig = ''; teRenderRows(); teFillPick(); } else try { await teLoad(TE.name); } catch (e) { fail(e); } });
  $('#tle-save').addEventListener('click', e => act(e.currentTarget, async () => {
    if (teProblem()) return;
    TE.entries.sort((a, b) => a.at - b.at);
    await api('/api/study/timelines/' + encodeURIComponent(TE.name), 'PUT', { name: TE.name, entries: TE.entries.map(x => ({ id: x.id, at: x.at, cue: x.cue, note: x.note })) });
    toast(`Timeline "${TE.name}" saved`);
    TE.isNew = false; await loadTimelines(); await teLoad(TE.name);
  }));
  teRenderRows();
}

// ---------- Setup: study settings ----------
const SSET = { codes: [], ms: [], batt: 30, cap: 20, loaded: '', dirty: false };
function renderSetupSettings() {
  const s = SS.st && SS.st.settings; if (!s) return;
  if (SSET.dirty) return lockSettings();
  lockSettings();
  const sig = JSON.stringify(s); if (SSET.loaded === sig) return;
  SSET.loaded = sig; SSET.codes = (s.response_codes || []).map(c => ({ ...c })); SSET.ms = [...(s.milestones || [])]; SSET.batt = s.battery_min; SSET.cap = s.drive_cap;
  ssRender();
}
function lockSettings() {
  const live = !!(SS.st && SS.st.session), b = $('#ss-save');
  lockExperimentEditor();
  if (b && b.disabled !== live) { b.disabled = live; b.title = live ? 'Not while a session is active: the log refers to these codes and milestones' : ''; }
}
function ssRender() {
  const touch = () => { SSET.dirty = true; };
  $('#rc-rows').replaceChildren(...SSET.codes.map((c, i) => {
    const rm = h('button', { type: 'button', class: 'icon-btn', 'aria-label': `Remove code ${c.key}`, onclick: () => { SSET.codes.splice(i, 1); touch(); ssRender(); } }); rm.innerHTML = icon('x');
    return h('li', { class: 'rc-row' }, h('input', { type: 'text', value: c.key, maxlength: 1, 'aria-label': `Code ${i + 1} key`, oninput: e => { c.key = e.target.value.trim(); touch(); } }),
      h('input', { type: 'text', value: c.label, maxlength: 24, 'aria-label': `Code ${i + 1} label`, oninput: e => { c.label = e.target.value; touch(); } }), rm);
  }));
  $('#ms-rows').replaceChildren(...SSET.ms.map((m, i) => {
    const rm = h('button', { type: 'button', class: 'icon-btn', 'aria-label': `Remove milestone ${i + 1}`, disabled: SSET.ms.length <= 1 || i === 0, onclick: () => { SSET.ms.splice(i, 1); touch(); ssRender(); } }); rm.innerHTML = icon('x');
    return h('li', { class: 'rc-row' }, h('span', { class: 'mut mono' }, i === 0 ? 'start' : String(i + 1)), h('input', { type: 'text', value: m, maxlength: 30, 'aria-label': `Milestone ${i + 1}`, oninput: e => { SSET.ms[i] = e.target.value; touch(); } }), rm);
  }));
  $('#ss-batt').value = SSET.batt; $('#ss-cap').value = SSET.cap; lockSettings();
}
function bindSettings() {
  $('#rc-add').addEventListener('click', () => {
    if (SSET.codes.length >= 9) return toast('At most 9 response codes', true);
    const used = new Set(SSET.codes.map(c => c.key)), key = '123456789'.split('').find(k => !used.has(k));
    SSET.codes.push({ key, label: '' }); SSET.dirty = true; ssRender(); $$('#rc-rows input').slice(-1)[0].focus();
  });
  $('#ms-add').addEventListener('click', () => { if (SSET.ms.length >= 6) return toast('At most 6 milestones', true); SSET.ms.push(''); SSET.dirty = true; ssRender(); $$('#ms-rows input').slice(-1)[0].focus(); });
  $('#ss-batt').addEventListener('input', e => { SSET.batt = e.target.valueAsNumber; SSET.dirty = true; });
  $('#ss-cap').addEventListener('input', e => { SSET.cap = e.target.valueAsNumber; SSET.dirty = true; });
  $('#ss-save').addEventListener('click', e => act(e.currentTarget, async () => {
    const err = $('#ss-err'), bad = m => { err.textContent = m; err.hidden = false; };
    const keys = SSET.codes.map(c => c.key), labels = SSET.codes.map(c => c.label.trim()), ms = SSET.ms.map(m => m.trim());
    if (SSET.codes.length < 2 || SSET.codes.length > 9) return bad('Use 2 to 9 response codes.');
    if (keys.some(k => !/^[1-9]$/.test(k))) return bad('Each code key must be a single digit from 1 to 9.');
    if (new Set(keys).size !== keys.length) return bad('Two codes share the same key.');
    if (labels.some(l => !l)) return bad('Every code needs a label.');
    if (!ms.length || ms.some(m => !m) || new Set(ms).size !== ms.length) return bad('Milestones need unique, non-empty names.');
    if (!(SSET.batt >= 0 && SSET.batt <= 100)) return bad('Battery minimum is 0 to 100 %.');
    if (!(SSET.cap >= 1 && SSET.cap <= 100)) return bad('Drive cap is 1 to 100 %.');
    err.hidden = true;
    cfg.study = { ...(cfg.study || {}), response_codes: SSET.codes.map((c, i) => ({ key: c.key, label: labels[i] })), milestones: ms, battery_min: SSET.batt, drive_cap: SSET.cap };
    await putCfg(); SSET.dirty = false; SSET.loaded = ''; toast('Study settings saved'); kick();
  }));
}

// ---------- boot ----------
buildShell();
bindTimelineEditor(); bindSettings(); bindExperimentEditor();
loadExperimentSettings();
$$('[data-ic]').forEach(e => { if (!e.innerHTML) e.innerHTML = icon(e.dataset.ic); });
if (MODE === 'session') renderAll();
pollStudy();
