'use strict';
/* The experiment protocol in the dashboard: the set-up fields before a session, the live
   control card during it, and the settings editor in Setup.
   Loaded between app.js and session.js. Nothing here runs at load time: session.js calls in,
   so the session.js helpers used below (ic, setText, sact, ask, ...) exist by then. */

// ---------- shared ----------
const XP = {
  on: store.get('misty-experiment') !== '0', // the "Run the experiment protocol" switch
  condition: null,                           // 'A' or 'B'; chosen afresh for every participant, never remembered
  idle: 'sleeping',
  order: null,                               // task ids in the order they will be asked
  settings: null,                            // { config, problems } from the server
};
const XP_KEYS = { t: 'start_task_timer', y: 'task_success', x: 'task_reject' };
// [command, label, hotkey]: every researcher command the live card can show.
const XP_COMMANDS = [['start', 'Start experiment'], ['start_task_timer', 'Start task timer', 't'],
  ['task_success', 'Task successful', 'y'], ['task_reject', 'Reject', 'x'], ['resume', 'Resume'], ['mark_arrived', 'Mark arrived'],
  ['set_home_here', 'Set home here'], ['go_home', 'Go home now'], ['no_name', 'No name given'], ['trigger_now', 'Next interaction now'], ['start_now', 'Start now']];
const taskLabel = id => (XP.settings && XP.settings.config.tasks[id] ? XP.settings.config.tasks[id].label : id);
const group = (label, ...kids) => h('div', { class: 'fld' }, h('span', {}, label), ...kids);

async function loadExperimentSettings() {
  try { XP.settings = await api('/api/experiment/config'); } catch (e) { return fail(e); }
  renderPre();
  renderExperimentEditor();
}

// ---------- before the session: condition, idle animation, task order ----------
let XS = null;

function buildExperimentSetup() {
  const condition = (value, label) => h('button', { type: 'button', role: 'radio', 'aria-checked': 'false', onclick: () => { XP.condition = value; renderPre(); } }, label);
  XS = {
    on: h('input', { type: 'checkbox', checked: XP.on }),
    condA: condition('A', 'A · Non-personalised'),
    condB: condition('B', 'B · Personalised'),
    presets: h('div', { class: 'row xp-wrap' }),
    order: h('ol', { class: 'xp-order' }),
    summary: h('p', { class: 'xp-summary', 'aria-live': 'polite' }),
  };
  XS.on.addEventListener('change', () => { XP.on = XS.on.checked; store.set('misty-experiment', XP.on ? '1' : '0'); renderPre(); });
  XS.fields = h('div', { class: 'xp-fields' },
    group('Condition', h('div', { class: 'choice', role: 'radiogroup', 'aria-label': 'Condition' }, XS.condA, XS.condB)),
    group('Task order', XS.presets, XS.order),
    XS.summary);
  return h('div', { class: 'togg' }, h('label', { class: 'check' }, XS.on, 'Run the experiment protocol'), XS.fields);
}

function renderExperimentSetup() {
  if (!XS) return;
  XS.fields.hidden = !XP.on;
  setAttr(XS.condA, 'aria-checked', XP.condition === 'A');
  setAttr(XS.condB, 'aria-checked', XP.condition === 'B');

  const presets = XP.settings ? XP.settings.config.orders : [];
  XS.presets.replaceChildren(...presets.map((order, i) => h('button', {
    type: 'button', class: 'sm', 'aria-pressed': String(same(order, XP.order)),
    onclick: () => { XP.order = [...order]; renderPre(); },
  }, `Order ${i + 1}`)));

  const move = (i, by) => () => { const o = XP.order; [o[i], o[i + by]] = [o[i + by], o[i]]; renderPre(); };
  XS.order.replaceChildren(...(XP.order || []).map((id, i) => h('li', {},
    h('span', { class: 'mono mut' }, String(i + 1)), h('span', { class: 'grow' }, taskLabel(id)),
    h('button', { type: 'button', class: 'icon-btn', 'aria-label': `Move ${taskLabel(id)} earlier`, disabled: i === 0, onclick: move(i, -1), innerHTML: icon('up') }),
    h('button', { type: 'button', class: 'icon-btn', 'aria-label': `Move ${taskLabel(id)} later`, disabled: i === XP.order.length - 1, onclick: move(i, 1), innerHTML: icon('down') }))));

  const problem = experimentProblem();
  XS.summary.dataset.ok = problem ? 0 : 1;
  setText(XS.summary, problem || `Condition ${XP.condition} (${XP.condition === 'B' ? 'personalised' : 'non-personalised'}) · ${XP.order.map(taskLabel).join(' → ')} · Idle: ${XP.idle}`);
}

// Why an experiment session cannot be started yet, or null when it can (or the protocol is switched off).
function experimentProblem() {
  if (!XP.on) return null;
  if (!XP.settings) return 'Loading the experiment settings';
  if (XP.settings.problems.length) return `Experiment settings: ${XP.settings.problems[0]}`;
  if (!XP.condition) return 'Choose condition A or B';
  if (!XP.order) return 'Choose a task order';
  return null;
}

// What an experiment session adds to the session-start request.
function experimentSessionFields(name) {
  if (!XP.on) return {};
  const personal = XP.condition === 'B';
  return { protocol: 'experiment', personal, condition: XP.condition, participant_name: personal ? name : '', idle_variant: XP.idle,
    task_order: XP.order, timeline: null, record_misty: false, record_onboard: false };
}

// The next participant gets a fresh choice of condition and order.
function clearExperimentChoices() { XP.condition = null; XP.order = null; }

// ---------- during the session: the control card ----------
let XL = null;
const experimentNow = () => (SS.st && SS.st.session ? SS.st.experiment : null);
const experimentCommand = (command, extra = {}) => sact(() => api('/api/experiment/command', 'POST', { command, ...extra }));

function buildExperimentCard() {
  XL = { buttons: {}, nameFocused: false, complimentTouched: false, editName: false, stepSig: '' };
  const button = (command, label, key) => {
    const b = h('button', { type: 'button', onclick: async () => {
      if (command === 'trigger_now') return triggerNow();
      if (command === 'go_home') return goHome();
      if (command === 'no_name') return noName();
      if (command === 'start' && XL.draft && (await saveName()) === null) return; // typed but not saved: save it first
      experimentCommand(command);
    } }, label, key ? h('kbd', { class: 'k' }, key.toUpperCase()) : null);
    XL.buttons[command] = b;
    return b;
  };
  for (const [command, label, key] of XP_COMMANDS) button(command, label, key);
  const triggerNow = async () => {
    if (XL.triggered) return;
    XL.triggered = true; renderExperimentCard(); // one click only: stays off until she leaves IDLE
    const sure = await ask({ title: 'Start the next interaction now?', body: 'This skips the rest of the interval. It is written to the log as a manual trigger.', ok: 'Start now' });
    if (!sure || (await experimentCommand('trigger_now')) === null) { XL.triggered = false; renderExperimentCard(); }
  };
  const noName = async () => {
    const sure = await ask({ title: 'Continue without a name?', body: 'Misty answers without a name or compliment and stays non-personalised for the rest of the session. The condition stays B; the refusal is logged.', ok: 'No name given' });
    if (sure) { XL.editName = false; XL.draft = false; experimentCommand('no_name'); }
  };
  const goHome = async () => {
    const sure = await ask({ title: 'Send Misty home now?', body: 'She stops what she is doing and drives back to her spot. An unfinished task is logged as aborted.', ok: 'Go home' });
    if (sure) experimentCommand('go_home');
  };
  XL.title = h('div', { class: 'ttl', 'aria-live': 'polite' });
  XL.sub = h('div', { class: 'sub' });
  XL.bar = h('div', { class: 'xp-bar', hidden: true }, h('i'));
  XL.tasks = h('ol', { class: 'xp-steps', 'aria-label': 'Tasks' });

  XL.name = h('input', { type: 'text', maxlength: 60, autocomplete: 'off', placeholder: 'Name, as Misty should say it', 'aria-label': 'Participant name' });
  XL.compliment = h('input', { type: 'text', maxlength: 60, autocomplete: 'off', placeholder: 'Compliment, e.g. blue shirt', 'aria-label': 'What Misty compliments' });
  XL.confirm = h('button', { type: 'submit', class: 'primary' }, 'Confirm');
  XL.preview = h('p', { class: 'hint' });
  XL.nameForm = h('form', { class: 'xp-name', hidden: true }, h('div', { class: 'row' }, XL.name, XL.compliment, XL.confirm, XL.buttons.no_name), XL.preview);
  const saveName = () => {
    XL.editName = false; XL.draft = false;
    return experimentCommand('confirm_name', { name: XL.name.value.trim(), ...(XL.compliment.hidden ? {} : { compliment: XL.compliment.value.trim() }) });
  };
  XL.nameForm.addEventListener('submit', e => { e.preventDefault(); saveName(); });
  const typed = () => { XL.draft = true; renderExperimentCard(); }; // unsaved typing is never overwritten by the server's copy
  XL.name.addEventListener('input', typed);
  XL.compliment.addEventListener('input', () => { XL.complimentTouched = true; typed(); });
  XL.editBtn = h('button', { type: 'button', class: 'sm ghost', onclick: () => { XL.editName = !XL.editName; renderExperimentCard(); if (XL.editName) XL.name.focus(); } }, 'Edit name');

  XL.sayBtn = h('button', { type: 'button', class: 'sm ghost', onclick: () => experimentCommand('say_again') }, 'Say again');
  XL.lines = h('div', { class: 'xp-lines' });
  XL.linesBox = h('details', { class: 'xp-said', hidden: true }, h('summary', {}, 'Everything she said'), XL.lines);
  XL.doneTime = h('p', { class: 'xp-done-time mono' });
  XL.doneStop = h('button', { type: 'button', class: 'danger big xp-done-stop', disabled: true, onclick: async () => {
    XL.doneDialog.close();
    await endSession({ confirm: false });
  } }, 'Stop experiment at 20:00');
  XL.doneDialog = h('dialog', { class: 'xp-done', 'aria-labelledby': 'xp-done-title' },
    h('div', { class: 'xp-done-body' }, h('h2', { id: 'xp-done-title' }, 'All tasks are finished'),
      h('p', {}, 'Keep the experiment running until the session timer reaches 20 minutes.'), XL.doneTime,
      h('div', { class: 'xp-done-actions' }, XL.doneStop,
        h('button', { type: 'button', class: 'sm ghost', onclick: () => XL.doneDialog.close() }, 'Keep waiting'))));
  document.body.append(XL.doneDialog);
  XL.next = h('div', { class: 'xp-next' });      // the one thing to do now
  XL.idle = h('p', { class: 'xp-wait' });        // shown instead when there is nothing to do
  XL.more = h('div', { class: 'xp-more' });      // the few other things that are possible now
  XL.card = h('section', { class: 'card xp', hidden: true, 'aria-label': 'Experiment' },
    h('div', { class: 'hd' }, h('h2', {}, 'Experiment'), XL.tasks), XL.title, XL.sub, XL.bar, XL.nameForm, XL.next, XL.idle, XL.more, XL.linesBox);
  return XL.card;
}

// The next step for the state she is in: [primary command or null, other commands worth offering].
function nextStep(x, allowed) {
  const has = c => allowed.has(c);
  switch (x.state) {
    case 'READY': return ['start', []];
    case 'WAITING': return ['start_now', []];
    case 'IDLE': return has('start_task_timer') ? ['start_task_timer', ['trigger_now']] : [null, ['trigger_now']];
    case 'TASK_RESPONSE': return [null, ['task_success', 'task_reject']];
    case 'TASK_ACTIVE': return ['task_success', ['task_reject']];
    case 'PAUSED': return has('resume') ? ['resume', ['mark_arrived', 'set_home_here']] : ['set_home_here', ['mark_arrived']];
    default: return [null, []];
  }
}

// [headline, detail] for the state the experiment is in.
function describeExperiment(x) {
  const [title, detail] = describeState(x);
  return [title, x.name_refused && x.state !== 'ENDED' ? [detail, 'No name given · non-personalised'].filter(Boolean).join(' · ') : detail];
}
function describeState(x) {
  const task = x.tasks[x.task_index], left = !!task;
  const which = task ? `Task ${x.task_index + 1} of ${x.tasks.length} · ${task.label}` : '';
  switch (x.state) {
    case 'READY':
      if (x.starting) return ['Starting', 'Bringing up the camera stream and sensors. This can take a minute.'];
      return ['Ready', x.error || 'Put Misty on her spot, facing the participant.'];
    case 'WAITING': return ['Waiting before approach', 'The puzzle and experiment timers are running. Misty will wait two minutes before approaching, or you can start now.'];
    case 'FINDING': return ['Looking for the participant', ''];
    case 'APPROACHING': return ['Approaching the participant', which];
    case 'GREETING': return ['Greeting', x.last_line];
    case 'AWAITING_NAME': return ['Misty asked for the name', 'Type the name, check the compliment, then confirm.'];
    case 'RETURNING': return ['Returning to her spot', ''];
    case 'IDLE':
      if (!left) return ['All tasks done', 'End the experiment when you are ready.'];
      if (!x.timer_started) return ['Waiting for the puzzle', 'Start the task timer when the participant begins.'];
      return ['Working at her spot', `Next: ${task.label}`];
    case 'TASK_ASK': return [which, 'Asking'];
    case 'TASK_RESPONSE': return [which, 'Waiting for a response'];
    case 'TASK_ACTIVE': return [which, x.leading ? 'Leading the participant to her spot' : `In progress${x.at_home ? ', at her spot' : ''} (no time limit)`];
    case 'TASK_THANKS': return [which, 'Saying thank you'];
    case 'PAUSED': return ['Paused', `${x.paused || ''} · timers are frozen`];
    default: return ['Ended', ''];
  }
}

function renderExperimentCard() {
  const x = experimentNow();
  XL.card.hidden = !x;
  if (!x) { XL.nameFocused = XL.complimentTouched = false; XL.name.value = XL.compliment.value = ''; return; }
  const [title] = describeExperiment(x), allowed = new Set(x.allowed);
  setText(XL.title, title);
  setAttr(XL.card, 'data-s', x.state === 'PAUSED' ? 'paused' : x.state === 'READY' || x.state === 'IDLE' ? 'idle' : 'running');

  XL.tasks.replaceChildren(...x.tasks.map((t, i) => {
    const kind = t.outcome === 'success' ? 'done' : t.outcome ? 'held' : x.on_task && i === x.task_index ? 'running' : 'pending';
    return h('li', { 'data-k': kind, title: t.outcome || (kind === 'running' ? 'now' : 'to do') },
      t.outcome === 'success' ? ic('check') : null, t.label, t.outcome && t.outcome !== 'success' ? ` · ${t.outcome}` : '');
  }));

  let [primary, others] = nextStep(x, allowed);
  if (primary && !allowed.has(primary)) primary = null;
  others = others.filter(c => allowed.has(c));
  if (allowed.has('go_home') && !others.includes('go_home')) others.push('go_home');
  const sig = `${primary}|${others}`;
  if (XL.stepSig !== sig) {
    XL.stepSig = sig;
    for (const [command, b] of Object.entries(XL.buttons)) b.className = command === primary ? 'primary big' : 'sm ghost';
    XL.next.replaceChildren(...(primary ? [XL.buttons[primary]] : []));
    XL.more.replaceChildren(...others.map(c => XL.buttons[c]));
  }
  if (x.state !== 'IDLE') XL.triggered = false;
  for (const [command, b] of Object.entries(XL.buttons)) b.disabled = !allowed.has(command) || (command === 'trigger_now' && XL.triggered);
  const canEdit = allowed.has('confirm_name') && x.state !== 'AWAITING_NAME' && x.state !== 'READY';
  if (!canEdit) XL.editName = false;
  const canRepeat = allowed.has('say_again');
  for (const [b, show] of [[XL.sayBtn, canRepeat], [XL.editBtn, canEdit]]) {
    if (show && b.parentNode !== XL.more) XL.more.append(b);
    else if (!show && b.parentNode) b.remove();
  }
  const repeatText = x.repeat_text || x.last_line;
  setText(XL.sayBtn, repeatText ? `Repeat: “${repeatText}”` : 'Repeat last');
  XL.sayBtn.title = repeatText ? `Misty will say: ${repeatText}` : '';
  const said = x.said || [];
  XL.linesBox.hidden = !said.length;
  if (XL.lines._k !== said.join('\n')) {
    XL.lines._k = said.join('\n');
    XL.lines.replaceChildren(...said.map((text, i) => h('button', { type: 'button', class: 'sm ghost', title: 'Say this again', onclick: () => experimentCommand('say_again', { index: i }) }, text)).reverse());
  }
  for (const b of XL.lines.children) b.disabled = !canRepeat;
  setText(XL.editBtn, XL.editName ? 'Cancel' : 'Edit name');
  XL.next.hidden = !primary;
  XL.more.hidden = !XL.more.children.length;
  const moving = !primary && x.state !== 'AWAITING_NAME' && x.state !== 'ENDED' && !(x.state === 'IDLE');
  XL.idle.hidden = !moving;
  setText(XL.idle, x.state === 'WAITING' ? 'Misty is waiting for the two minute delay to finish.' : 'Nothing to do. Press Space to stop her.');

  const asking = x.state === 'AWAITING_NAME';
  XL.nameForm.hidden = !(asking || (allowed.has('confirm_name') && (XL.editName || x.state === 'READY')));
  XL.nameForm.dataset.asking = asking ? 1 : 0;
  XL.buttons.no_name.hidden = !allowed.has('no_name');
  if (XL.nameForm.hidden) XL.draft = false;
  const before = x.state === 'READY';
  XL.compliment.hidden = !(asking || before);
  setText(XL.confirm, asking ? 'Confirm' : before ? 'Save' : 'Save name');
  if (!asking) XL.complimentTouched = false;
  if (!XL.draft && document.activeElement !== XL.name && !asking) XL.name.value = x.participant_name;
  if (before && !XL.draft) XL.compliment.value = x.compliment || '';
  if (asking && !XL.complimentTouched) XL.compliment.value = x.compliment || x.compliment_suggestion || ''; // what you typed before the start wins over what the camera saw
  if (asking && !XL.nameFocused) { XL.nameFocused = true; XL.name.value = x.participant_name; XL.name.focus(); }
  const lines = XP.settings ? XP.settings.config.lines : null, name = XL.name.value.trim(), detail = XL.compliment.value.trim();
  XL.preview.hidden = !((asking || before) && lines);
  if ((asking || before) && lines) {
    const compliment = detail ? ' ' + lines.compliment.replace('{detail}', detail) : ' (no compliment: the field is empty)';
    setText(XL.preview, `Misty will say: "${formatSay(lines.greeting_b_ack, name, true)}${compliment}"`);
  }
  maybeShowAllTasksDone(x);
  tickExperiment();
}

function maybeShowAllTasksDone(x) {
  const sessionId = SS.st && SS.st.session && SS.st.session.id;
  if (!sessionId || x.state !== 'IDLE' || x.task_index < x.tasks.length || XL.doneFor === sessionId) return;
  XL.doneFor = sessionId;
  const update = () => {
    const elapsedS = tSession();
    const remaining = Math.max(0, 1200 - elapsedS);
    setText(XL.doneTime, remaining ? `Session time ${mmss(elapsedS)} · Stop available in ${mmss(remaining)}` : `Session time ${mmss(elapsedS)} · 20 minutes reached`);
    XL.doneStop.disabled = remaining > 0;
  };
  update();
  XL.doneDialog.showModal();
  XL.doneTick = setInterval(update, 500);
  XL.doneDialog.addEventListener('close', () => { clearInterval(XL.doneTick); XL.doneTick = 0; }, { once: true });
}

// Runs four times a second: the countdown between polls.
function tickExperiment() {
  const x = experimentNow();
  if (!XL || !x) return;
  const timer = x.timer, sub = describeExperiment(x)[1];
  XL.bar.hidden = !timer;
  if (!timer) return setText(XL.sub, sub);
  const left = Math.max(0, timer.remaining_s - (timer.running ? elapsed() : 0));
  XL.bar.firstChild.style.width = (100 * left / timer.total_s) + '%';
  XL.bar.dataset.frozen = timer.running ? 0 : 1;
  const what = timer.kind === 'interval' ? 'next task in' : timer.kind === 'approach_delay' ? 'Misty approaches in' : 'time left';
  setText(XL.sub, `${sub ? sub + ' · ' : ''}${what} ${mmss(Math.ceil(left))}${timer.running ? '' : ' (frozen)'}`);
}

// A key press in a live experiment session. Returns the action to run, or null when the key is not ours.
function experimentKeyAction(key) {
  const x = experimentNow(), command = XP_KEYS[key];
  if (!x || !command) return null;
  return () => { if (x.allowed.includes(command)) experimentCommand(command); };
}

// ---------- Setup: the settings editor ----------
const XE = { form: null, dirty: false };
const XE_LINES = [
  ['greeting_a', 'Greeting, condition A'], ['greeting_b_open', 'Greeting, condition B: asks the name'],
  ['greeting_b_ack', 'After the name (B)'], ['compliment', 'Compliment (B); {detail} is what the researcher confirms'],
  ['ask_foot_button', 'Task: foot button'], ['ask_head_pat', 'Task: head pat'], ['repeat_head_pat', 'Repeat head pat'],
  ['ask_letter', 'Task: letter'], ['ask_queen', 'Task: Queen of hearts'], ['repeat_queen', 'Repeat Queen of hearts'],
  ['follow_me', 'When she starts leading'], ['thanks', 'Thanks after a completed task'],
];
const XE_NUMBERS = [
  ['timings', 'task_interval_s', 'Interval between tasks (s)'], ['timings', 'response_window_s', 'Response window (s)'],
  ['timings', 'find_timeout_s', 'Give up finding the participant after (s)'],
  ['approach', 'stop_distance_m', 'Stop this far from the face (m)'], ['approach', 'backup_distance_m', 'Back off if closer than (m)'],
  ['nav', 'drive_speed', 'Drive speed home (%)'], ['nav', 'turn_speed', 'Turn speed (%)'], ['nav', 'lead_speed_scale', 'Speed when leading (× drive speed)'],
  ['idle', 'sound_volume', 'Idle sound volume'],
];
const XE_LISTS = [['sleeping_sounds', 'Sleeping: snore sounds']];

function renderExperimentEditor() {
  const root = $('#xp-set');
  if (!root || !XP.settings || XE.dirty) return lockExperimentEditor();
  const c = structuredClone(XP.settings.config), touch = () => { XE.dirty = true; lockExperimentEditor(); };
  XE.form = c;
  const text = (obj, key, label, placeholder) => h('label', { class: 'fld' }, label, h('input', { type: 'text', value: obj[key], placeholder, oninput: e => { obj[key] = e.target.value; touch(); renderLinePreviews(); } }), h('small', { 'data-line': key }));
  const number = (obj, key, label) => h('label', { class: 'fld' }, label, h('input', { type: 'number', step: 'any', value: obj[key], oninput: e => { obj[key] = e.target.valueAsNumber; touch(); } }));
  const list = (obj, key, label) => h('label', { class: 'fld' }, label, h('input', { type: 'text', value: obj[key].join(', '), placeholder: 'File names, separated by commas', oninput: e => { obj[key] = e.target.value.split(',').map(s => s.trim()).filter(Boolean); touch(); } }));
  const timings = (interval, window_) => () => { c.timings.task_interval_s = interval; c.timings.response_window_s = window_; XE.dirty = true; renderExperimentEditorForm(); };
  XE.build = () => [
    h('h3', {}, 'Lines'), h('p', { class: 'hint' }, '{name} is the participant\'s name: spoken in condition B, left out in A.'),
    h('div', { class: 'xp-grid' }, ...XE_LINES.map(([key, label]) => text(c.lines, key, label))),
    h('h3', {}, 'Timings and driving'),
    h('div', { class: 'row xp-wrap' }, h('button', { type: 'button', class: 'sm', onclick: timings(180, 30) }, 'Standard: 180 s and 30 s'), h('button', { type: 'button', class: 'sm', onclick: timings(20, 10) }, 'Rehearsal: 20 s and 10 s')),
    h('div', { class: 'xp-grid narrow' }, ...XE_NUMBERS.map(([section, key, label]) => number(c[section], key, label)),
      h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: c.nav.reverse !== false, onchange: e => { c.nav.reverse = e.target.checked; touch(); } }), 'Reverse straight home (no 180° turns)')),
    h('h3', {}, 'Sleep behavior'),
    h('div', { class: 'xp-grid' },
      ...XE_LISTS.map(([key, label]) => list(c.idle, key, label)), text(c.idle, 'sleeping_eyes', 'Sleeping: eye image'), text(c, 'off_duty_eyes', 'Eyes after End experiment'),
      h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: c.greeting_wave, onchange: e => { c.greeting_wave = e.target.checked; touch(); } }), 'Wave when greeting')),
    h('p', { class: 'hint' }, 'Tasks and the four preset orders are edited in var/ui_config.json under "experiment".'),
  ];
  renderExperimentEditorForm();
}

function renderExperimentEditorForm() {
  $('#xp-set').replaceChildren(...XE.build());
  renderLinePreviews();
  lockExperimentEditor();
}

// Under each line: how it is spoken in A and in B.
function renderLinePreviews() {
  for (const el of $$('#xp-set [data-line]')) {
    const line = XE.form.lines[el.dataset.line];
    if (typeof line !== 'string' || !line.includes('{name}')) { el.textContent = ''; continue; }
    el.textContent = `A: ${formatSay(line, '', false)}   B: ${formatSay(line, 'Alex', true)}`;
  }
}

function lockExperimentEditor() {
  const live = !!(SS.st && SS.st.session), save = $('#xp-save'), state = $('#xp-set-state'), err = $('#xp-err');
  if (!save || !XP.settings) return;
  save.disabled = live || !XE.dirty;
  save.title = live ? 'Not while a session is active: a session keeps the settings it started with' : '';
  const problems = XP.settings.problems;
  err.hidden = !problems.length; err.textContent = problems.join(' · ');
  state.textContent = XE.dirty ? 'unsaved changes' : problems.length ? 'has problems: the defaults are used' : 'saved';
}

async function saveExperimentSettings() {
  const { timings, nav, idle, lines, greeting_wave, off_duty_eyes } = XE.form;
  cfg.experiment = { ...(cfg.experiment || {}), timings, nav, idle, lines, greeting_wave, off_duty_eyes };
  await putCfg();
  XE.dirty = false;
  await loadExperimentSettings();
  toast(XP.settings.problems.length ? 'Saved, but the settings have problems' : 'Experiment settings saved', XP.settings.problems.length > 0);
}

function bindExperimentEditor() {
  $('#xp-save').addEventListener('click', e => act(e.currentTarget, saveExperimentSettings));
  $('#xp-revert').addEventListener('click', () => { XE.dirty = false; renderExperimentEditor(); });
}

// ---------- after the session: the tasks table in the summary ----------
function experimentSummaryCard(rows) {
  const seconds = v => (v === '' || v == null ? '–' : `${(+v).toFixed(1)} s`);
  const cell = (tag, text) => h(tag, {}, text);
  return h('section', { class: 'card' }, h('h2', {}, 'Tasks'),
    h('table', { class: 'xp-table' },
      h('thead', {}, h('tr', {}, ...['#', 'Task', 'Outcome', 'Completed by', 'Response', 'Paused'].map(t => cell('th', t)))),
      h('tbody', {}, ...rows.filter(r => r.position !== '0').map(r => h('tr', {},
        cell('td', r.position), cell('td', taskLabel(r.task)), cell('td', r.outcome || 'not finished'),
        cell('td', r.completion_source.replace('sensor:', '').replace(/:/g, ' ') || '–'), cell('td', seconds(r.response_latency_s)), cell('td', seconds(r.paused_s)))))),
    h('p', { class: 'hint' }, 'Task start is recorded automatically when Misty finishes the prompt. Task phases are included in experiment.csv.'));
}
