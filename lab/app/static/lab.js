// SPDX-License-Identifier: AGPL-3.0-or-later
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
//
//   lab.js
//
//   Version:   1.0.0
//   Author:    Joshua Miller
//   Created:   2026-12-26
//   Updated:   2026-12-27
//
//   Purpose:   The page itself: tabs, checks, jobs, Home and the network map.
//
//   CHANGELOG
//   | Version | Date       | Author        | Description                     |
//   |---------|------------|---------------|---------------------------------|
//   | 1.0.0   | 2026-12-26 | Joshua Miller | First version.                  |
//
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
'use strict';
const $ = id => document.getElementById(id);
const csrf = document.querySelector('meta[name="csrf"]').content;
const dialog = $('dialog');
let state = null,
  watching = 0;

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------ //
// | el | //
// ------ //
// Builds an element from text, so nothing a device is named can become code.
function el(tag, props, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  for (const c of children.flat()) if (c !== null && c !== undefined && c !== '') node.append(c);
  return node;
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// -------- //
// | icon | //
// -------- //
// One picture from icons.svg, or from your own local/icons.svg when its name
// starts with local/.
function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'),
    use = document.createElementNS(svg.namespaceURI, 'use');
  svg.setAttribute('class', 'icon');
  svg.setAttribute('aria-hidden', 'true');
  use.setAttribute(
    'href',
    name.startsWith('local/') ? '/local/icons.svg#' + name.slice(6) : '/static/icons.svg#' + name
  );
  svg.append(use);
  return svg;
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------- //
// | api | //
// ------- //
// Asks the server. Throws its message when it says no, and goes back to the
// sign-in page when the session is over.
async function api(path, body) {
  const r = await fetch(
    path,
    body === undefined
      ? {}
      : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Csrf': csrf }, body: JSON.stringify(body) }
  );
  if (r.status === 401) {
    location.reload();
    throw new Error('Sign in again');
  }
  const out = await r.json();
  if (!r.ok) throw new Error(out.error || 'That did not work');
  return out;
}

// A family login: the server sends less, and has a smaller page.
const FAMILY = !!document.querySelector('meta[name=kind]');

const pause = ms => new Promise(ok => setTimeout(ok, ms));
const time = t =>
  t
    ? new Date(t * 1000).toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
    : 'never';
const LOOK = {
  pass: ['ok', 'pass'],
  fail: ['bad', 'fail'],
  unknown: ['warn', 'not checked'],
  done: ['ok', 'done'],
  failed: ['bad', 'failed'],
  running: ['warn', 'running'],
  waiting: ['dim', 'waiting'],
  undone: ['dim', 'undone'],
  undoing: ['warn', 'undoing'],
  'undo failed': ['bad', 'undo failed'],
  interrupted: ['bad', 'interrupted'],
  'dealt with': ['dim', 'dealt with']
};
const pill = s => el('span', { className: 'pill ' + (LOOK[s] || ['dim'])[0] }, (LOOK[s] || [0, s])[1]);
const checkRow = r => el('li', {}, pill(r.outcome), el('span', {}, el('b', {}, r.name), r.detail));

// Each tab is a view. A link to any section opens the tab that holds it; #guides/something opens one thing in a tab.
// Network is many sections, so nothing has that name. The others are gone when their module is off.
const VIEWS = ['network', ...['dashboards', 'roadmap', 'guides', 'code'].filter($)];

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | showView | //
// ------------ //
// Each tab is a view. A link to any section opens the tab that holds it;
// #guides/something opens one thing in a tab.
function showView() {
  const first = location.hash.slice(1).split('/')[0],
    target = $(first),
    view =
      (!FAMILY && VIEWS.find(v => first === v)) ||
      ((target && target.closest('[data-view]')) || { dataset: {} }).dataset.view ||
      'home';
  document.body.dataset.view = view;
  for (const x of document.querySelectorAll('main > [data-view], .index [data-view]'))
    x.hidden = x.dataset.view !== view;
  for (const a of document.querySelectorAll('.tabs a')) a.toggleAttribute('aria-current', a.hash === '#' + view);
  // The network is a lot, so it shows one section at a time.
  const parts = [...document.querySelectorAll('main > [data-view="network"]')],
    part = parts.find(x => target && x.contains(target)) || parts[0];
  if (view === 'network') for (const x of parts) x.hidden = x !== part;
  for (const a of document.querySelectorAll('.index a')) a.toggleAttribute('aria-current', a.hash === '#' + part.id);
  if (target && !target.dataset.view) target.scrollIntoView();
  else scrollTo(0, 0);
}

const FIX = { code: 'match-all', certificates: 'use-wildcard' }; // checks that one job can put right

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ---------- //
// | byHand | //
// ---------- //
// One change made outside the code, with a choice. Something new can only be
// kept here, because putting it back would mean deleting it.
function byHand(x) {
  const start = (id, label) => {
    const job = state.jobs.find(j => j.id === id);
    return el(
      'button',
      {
        type: 'button',
        className: 'quiet',
        ariaLabel: `${label}: ${x.text}`,
        onclick: () => openJob(job, { change: x.key }, '', true)
      },
      label
    );
  };
  const fresh = x.key.split('|')[1].startsWith('+');
  return el(
    'div',
    { className: 'by-hand' },
    el('span', {}, `${x.text} (${x.how})`),
    start('keep-change', 'Keep it'),
    fresh ? null : start('undo-change', 'Put it back')
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ----------- //
// | problem | //
// ----------- //
// One check that did not pass, with a button when a job can put it right.
function problem(r) {
  const changes = (r.id === 'code' && r.outcome === 'fail' && state.status.byhand) || [];
  const job =
    r.outcome === 'fail' &&
    state.jobs.find(
      j =>
        j.id === FIX[r.id] && !j.unavailable && (r.id !== 'certificates' || r.detail.startsWith('not on the wildcard'))
    );
  return el(
    'li',
    {},
    pill(r.outcome),
    changes.length
      ? el('span', {}, el('b', {}, r.name), 'Changed by hand. Is it right?', changes.map(byHand))
      : el('span', {}, el('b', {}, r.name), r.detail.replaceAll('.' + state.domain, '')),
    job && !changes.length
      ? el('button', { type: 'button', className: 'quiet', onclick: () => openJob(job) }, job.title)
      : null
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// -------------- //
// | showStatus | //
// -------------- //
// The verdict at the top, and the checks behind it.
function showStatus() {
  const s = state.status,
    bad = s.results.filter(r => r.outcome === 'fail'),
    unsure = s.results.filter(r => r.outcome === 'unknown'),
    good = s.results.filter(r => r.outcome === 'pass');
  const stale = state.now - s.at > 26 * 3600,
    out = [];
  $('checked').textContent = state.checking
    ? 'Checking now…'
    : s.at
      ? `${good.length} of ${s.results.length} checks pass. Last checked ${time(s.at)}.`
      : '';
  $('check').disabled = state.checking;
  const count = (n, one, many) => (n === 1 ? one : `${n} ${many}`);
  $('verdict').textContent = !s.results.length
    ? 'The checks have not run yet'
    : stale
      ? 'The checks have not run for more than a day'
      : bad.length
        ? count(bad.length, 'One thing to fix', 'things to fix')
        : unsure.length
          ? count(unsure.length, 'One check could not run', 'checks could not run')
          : 'Everything is as it should be';
  $('verdict').className = stale || bad.length || unsure.length ? 'look' : '';
  if (bad.length + unsure.length) out.push(el('ul', { className: 'checks' }, [...bad, ...unsure].map(problem)));
  if (good.length)
    out.push(
      el(
        'details',
        { className: 'notes' },
        el('summary', {}, `What was checked`),
        el('ul', { className: 'checks' }, good.map(checkRow)),
        el('p', { id: 'version' })
      )
    );
  $('results').replaceChildren(...out);
  showOpen();
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | showOpen | //
// ------------ //
// A job that is still going, or did not finish.
function showOpen() {
  const open = state.runs.find(r => ['failed', 'undo failed', 'interrupted', 'running', 'undoing'].includes(r.state));
  $('open-run').replaceChildren(
    ...(open
      ? [
          el(
            'div',
            { className: 'callout ' + (['running', 'undoing'].includes(open.state) ? 'warn' : 'bad') },
            el(
              'b',
              {},
              ['running', 'undoing'].includes(open.state)
                ? `${open.title}: ${open.state} now`
                : `${open.title} did not finish`
            ),
            el('span', {}, open.error),
            el(
              'div',
              { className: 'row' },
              el('button', { type: 'button', className: 'quiet', onclick: () => watch(open.id) }, 'Show it')
            )
          )
        ]
      : [])
  );
}

const COMMON = ['unblock', 'add-device', 'create-container']; // updates come up under Needs you by themselves
const JOB_ICONS = {
  'update-ha': 'refresh-cw',
  'restore-tested': 'clipboard-check',
  'fix-no-response': 'wrench',
  'fix-tv': 'tv',
  'publish-dashboard': 'upload',
  'add-device': 'plus',
  'add-meross': 'plus',
  'pin-meross': 'pin',
  'rename-device': 'tag',
  'publish-site': 'globe',
  'remove-site': 'trash-2',
  'use-wildcard': 'badge-check',
  unblock: 'lock-open',
  'block-again': 'shield',
  'remove-list': 'list-x',
  'update-opnsense': 'shield',
  'update-proxmox': 'server',
  'match-code': 'git-compare',
  'match-all': 'git-compare',
  'copy-settings': 'file-text',
  'change-bridge': 'house',
  describe: 'network',
  'set-up-page': 'layout-dashboard',
  'phone-alerts': 'triangle-alert',
  'back-up': 'database-backup',
  'update-container': 'refresh-cw',
  'update-containers': 'refresh-cw',
  'create-container': 'box',
  'delete-container': 'trash-2',
  'rebuild-container': 'rotate-ccw',
  'copy-rules': 'shield',
  'copy-wifi': 'wifi',
  'match-wifi': 'git-compare',
  'add-wifi': 'plus',
  'add-omada-device': 'router',
  'copy-tailscale': 'network',
  'match-tailscale': 'git-compare',
  'update-page': 'refresh-cw',
  'go-back': 'rotate-ccw'
};
// Small areas share a heading. What compares or copies the code has its own.
const TOGETHER = {
  DNS: 'Websites and DNS',
  Websites: 'Websites and DNS',
  Updates: 'Containers and server',
  Containers: 'Containers and server'
};
const areaOf = j =>
  /^(copy|match)-/.test(j.id) ? 'Code' : j.id === 'phone-alerts' ? 'This page' : TOGETHER[j.area] || j.area;
const jobText = (title, about) => el('span', {}, title, el('small', {}, about));
const jobButton = j =>
  el(
    'button',
    { type: 'button', className: 'job', disabled: !!j.unavailable, onclick: () => openJob(j) },
    icon(state.extra.icons[j.id] || JOB_ICONS[j.id] || 'wrench'),
    jobText(j.title, j.unavailable || j.about)
  );
const shells = () =>
  el(
    'a',
    { className: 'job', href: '#proxmox' },
    icon('square-terminal'),
    jobText('Open a shell', 'Pick a container. Opens in Proxmox.')
  );
const approve = () =>
  state.minecraft &&
  el(
    'a',
    { className: 'job', href: state.minecraft },
    icon('user-check'),
    jobText('Approve a player', 'Opens the Minecraft approval page.')
  );

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | showJobs | //
// ------------ //
// The common jobs, and all of them by area. What can't be done now comes last.
function showJobs() {
  const areas = new Map(),
    listed = state.jobs.filter(j => !j.hidden).sort((a, b) => !!a.unavailable - !!b.unavailable),
    words = $('job-search').value.trim().toLowerCase();
  for (const j of state.jobs.filter(x => !x.hidden)) areas.set(areaOf(j), []);
  for (const j of listed) areas.get(areaOf(j)).push(jobButton(j));
  if (state.minecraft) areas.set('Minecraft', [...(areas.get('Minecraft') || []), approve()]);
  const found = listed.filter(j => `${j.title} ${j.about} ${j.area}`.toLowerCase().includes(words));
  $('common').replaceChildren(
    ...[...COMMON, ...state.extra.common]
      .map(id => state.jobs.find(j => j.id === id))
      .filter(Boolean)
      .map(jobButton),
    shells(),
    approve(),
    el('a', { className: 'more', href: '#jobs' }, 'All jobs')
  );
  $('job-list').replaceChildren(
    ...(words
      ? [
          found.length
            ? el('div', { className: 'job-grid' }, found.map(jobButton))
            : el('p', { className: 'lead' }, 'No job has those words.')
        ]
      : [
          el(
            'div',
            { className: 'job-areas' },
            [...areas].map(([area, list]) => el('div', {}, el('h3', {}, area), list))
          )
        ])
  );
  $('runs').replaceChildren(
    ...(state.runs.length
      ? [
          el(
            'ul',
            { className: 'checks' },
            state.runs.map(r =>
              el(
                'li',
                {},
                pill(r.state),
                el('span', {}, el('b', {}, r.title), `${time(r.at)}${r.by ? ', ' + r.by : ''}. ${r.lines[0] || ''}`)
              )
            )
          )
        ]
      : [el('p', { className: 'lead' }, 'No jobs have run yet.')])
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ----------- //
// | refresh | //
// ----------- //
// Reads the state again and redraws what depends on it.
async function refresh() {
  try {
    state = await api('/api/state');
  } catch (x) {
    $('checked').textContent = 'This page could not be reached.';
    return;
  }
  if (FAMILY) {
    showOpen();
    $('common').replaceChildren(...state.jobs.filter(j => !j.hidden && !/-world$/.test(j.id)).map(jobButton));
    return;
  }
  showStatus();
  showJobs();
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | alertsOn | //
// ------------ //
// Asks this device for permission, and gives the page its address for alerts.
async function alertsOn(key) {
  if ((await Notification.requestPermission()) !== 'granted')
    throw new Error("This device doesn't allow them. Turn on notifications for this page in its settings.");
  await navigator.serviceWorker.register('/sw.js');
  const { pushManager } = await navigator.serviceWorker.ready,
    old = await pushManager.getSubscription();
  if (old) await old.unsubscribe();
  const raw = atob(key.replaceAll('-', '+').replaceAll('_', '/')),
    applicationServerKey = Uint8Array.from(raw, c => c.charCodeAt(0));
  const made = await pushManager.subscribe({ userVisibleOnly: true, applicationServerKey });
  await api('/api/push', { add: made.toJSON() });
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// -------------- //
// | showAlerts | //
// -------------- //
// The devices that get alerts, and a button for this one.
async function showAlerts(said = '') {
  let v, own;
  try {
    v = await api('/api/push');
    const worker = 'serviceWorker' in navigator && (await navigator.serviceWorker.getRegistration());
    own = worker && worker.pushManager && (await worker.pushManager.getSubscription());
  } catch (x) {
    return $('alerts').replaceChildren(el('h3', {}, 'Alerts'), el('p', { className: 'error' }, x.message));
  }
  const press = (label, act, done = '') => {
    const b = el('button', { type: 'button', className: label === 'Turn on alerts here' ? '' : 'plain' }, label);
    b.onclick = async () => {
      b.disabled = true;
      let text = done;
      await act().catch(x => (text = x.message));
      showAlerts(text);
    };
    return b;
  };
  const here = d => own && own.endpoint === d.endpoint;
  $('alerts').replaceChildren(
    el('h3', {}, 'Alerts'),
    el('p', { className: 'lead' }, 'A message when something breaks, and another when it is fixed.'),
    v.phones.length
      ? el(
          'ul',
          { className: 'facts' },
          v.phones.map(d =>
            el(
              'li',
              {},
              el('span', {}, icon('triangle-alert'), d.name + (here(d) ? ' (this one)' : '')),
              press('Turn off', () => api('/api/push', { remove: d.endpoint }))
            )
          )
        )
      : '',
    el(
      'div',
      { className: 'row' },
      v.phones.some(here)
        ? ''
        : 'PushManager' in window && 'Notification' in window
          ? press('Turn on alerts here', () => alertsOn(v.key), 'On. A first message is on its way to this device.')
          : el(
              'span',
              {},
              'To get them on an iPhone or iPad, add this page to your Home Screen and open it from there. If it is there already, remove it and add it again.'
            ),
      v.phones.length ? press('Send a test', () => api('/api/push', {}), 'Sent.') : ''
    ),
    el('p', { role: 'status' }, said)
  );
}

const size = b => (b >= 2 ** 40 ? (b / 2 ** 40).toFixed(1) + ' TB' : Math.round(b / 2 ** 30) + ' GB');
const many = (n, one, more = one + 's') => `${n} ${n === 1 ? one : more}`;
const row = (name, value, look = '', picture = 'gauge') =>
  el('li', {}, el('span', {}, icon(picture), name), el('b', { className: look }, value));
const down = (p, who) => el('p', { className: 'down' }, p.error.startsWith(who) ? p.error : `${who}: ${p.error}`);

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// --------- //
// | meter | //
// --------- //
// A bar that shows how full something is.
function meter(name, used, of, note, picture, [bad, warn] = [90, 75]) {
  const share = Math.round((100 * used) / of),
    bar = el('span', { className: 'meter' + (share >= bad ? ' bad' : share >= warn ? ' warn' : '') }, el('i'));
  bar.firstChild.style.width = Math.min(share, 100) + '%';
  return el('li', {}, el('span', {}, icon(picture), name), el('b', {}, share + '%'), bar, el('small', {}, note));
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// --------- //
// | trend | //
// --------- //
// The processor over the day, as a small line.
function trend(points, caption) {
  if (points.length < 2) return null;
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg'),
    line = document.createElementNS(svg.namespaceURI, 'polyline'),
    top = Math.max(25, ...points);
  svg.setAttribute('viewBox', '0 0 300 48');
  svg.setAttribute('preserveAspectRatio', 'none');
  svg.setAttribute('aria-hidden', 'true');
  line.setAttribute(
    'points',
    points
      .map((v, i) => `${((300 * i) / (points.length - 1)).toFixed(1)},${(46 - (44 * v) / top).toFixed(1)}`)
      .join(' ')
  );
  svg.append(line);
  return el('figure', {}, svg, el('figcaption', {}, caption));
}

// Lists that were opened stay open when the numbers refresh.
const opened = new Set();

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------- //
// | sum | //
// ------- //
// What a part of Home comes down to, on the line that opens it.
function sum(id, text, look) {
  const line = $(id + '-line');
  if (line) {
    line.textContent = text;
    line.className = look ? 'look' : '';
  }
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | showPath | //
// ------------ //
// The network in the order traffic takes, so the first red stop is where to
// look.
function showPath(p) {
  const w = p.wifi.data,
    off = w ? w.devices.filter(d => !d.up) : [],
    h = p.house.data;
  const stops = [
    ['Internet', '#topology', p.internet, d => ['Online', `answers in ${d.ms} ms`]],
    ['Firewall', '#firewall', p.firewall, d => ['Up', many(d.leases, 'address', 'addresses') + ' given out']],
    [
      'Wi-Fi',
      '#wifi',
      off.length ? { error: `${off.map(d => d.name).join(', ')} offline` } : p.wifi,
      d => [many(d.wireless, 'device'), `${d.wired} wired, ${d.six} on 6 GHz`]
    ],
    [
      'Server',
      '#proxmox',
      p.server,
      d => [
        `${d.running} of ${d.guests} running`,
        d.stopped.length ? `off: ${d.stopped.join(', ')}` : `up ${many(d.days, 'day')}`
      ]
    ],
    [
      'House',
      '#smarthome',
      p.house,
      () => [
        h.lights.length ? many(h.lights.length, 'light') + ' on' : 'Lights off',
        h.updates == null ? '' : h.updates ? many(h.updates, 'update') + ' waiting' : 'up to date'
      ]
    ]
  ];
  const pictures = { Internet: 'globe', Firewall: 'shield', 'Wi-Fi': 'wifi', Server: 'server', House: 'house' };
  $('path').replaceChildren(
    ...stops
      .filter(([, , part]) => part && !part.off)
      .map(([name, href, part, say]) => {
        const [main, note] = part.error ? ['Problem', part.error] : say(part.data);
        return el(
          'li',
          { className: part.error ? 'broken' : 'ok' },
          el(
            'a',
            FAMILY ? {} : { href },
            el('i', { className: 'stop' }, icon(pictures[name])),
            el('span', {}, name),
            el('b', {}, main),
            el('small', {}, note)
          )
        );
      })
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | showApps | //
// ------------ //
// The websites, and whether each one answers.
function showApps(p) {
  if (p.apps.error) return $('apps').replaceChildren(down(p.apps, 'Apps'));
  $('apps').replaceChildren(
    ...p.apps.data.map(a =>
      el(
        'a',
        { href: a.url, className: a.up ? 'app' : 'app off', target: '_blank', rel: 'noopener' },
        icon(a.icon),
        el('b', {}, a.title),
        el('small', {}, a.up ? a.about : 'Not answering')
      )
    )
  );
}

const said = s => s.charAt(0).toUpperCase() + s.slice(1).replaceAll('_', ' ');
const since = t => {
  const minutes = Math.max(0, Math.round((Date.now() - new Date(t)) / 60000));
  return minutes < 60
    ? `${minutes} min`
    : minutes < 2880
      ? many(Math.round(minutes / 60), 'hour')
      : many(Math.round(minutes / 1440), 'day');
};
const fold = (id, title, look, ...inside) =>
  el(
    'details',
    { className: 'fold ' + look, open: opened.has(id), ontoggle: e => opened[e.target.open ? 'add' : 'delete'](id) },
    el('summary', {}, title),
    ...inside
  );

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------- //
// | offButton | //
// ------------- //
// A button that turns off some lights.
function offButton(list, text, label) {
  return el(
    'button',
    {
      type: 'button',
      className: 'quiet turn-off',
      ariaLabel: label,
      onclick: async event => {
        const b = event.currentTarget;
        b.disabled = true;
        b.textContent = 'Turning off…';
        try {
          await api('/api/lights/off', { lights: list.map(l => l.id) });
          await pause(1500);
          await showLive();
        } catch (x) {
          b.textContent = text;
          b.disabled = false;
          b.after(el('span', { className: 'error', role: 'alert' }, x.message));
        }
      }
    },
    text
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | lightsOn | //
// ------------ //
// The lights that are on, by room.
function lightsOn(all) {
  const line = (l, note) =>
    el(
      'li',
      {},
      el('span', {}, l.name, el('small', {}, note)),
      offButton([l], 'Turn off', `Turn off ${l.name}${l.room ? ' in ' + l.room : ''}`)
    );
  const rooms = new Map();
  for (const l of all) rooms.set(l.room || 'No room', [...(rooms.get(l.room || 'No room') || []), l]);
  if (!all.length) return [el('ul', { className: 'facts' }, row('Lights on', 'None', '', 'lightbulb'))];
  return [
    fold(
      'lights',
      `${many(all.length, 'light')} on`,
      '',
      [...rooms]
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([name, list]) =>
          el(
            'div',
            { className: 'room' },
            el(
              'h4',
              {},
              name,
              list.length > 1
                ? offButton(list, `Turn off all ${list.length}`, `Turn off all ${list.length} in ${name}`)
                : null
            ),
            el(
              'ul',
              { className: 'lights' },
              list.map(l => line(l, `on for ${since(l.since)}`))
            )
          )
        )
    )
  ];
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ---------------- //
// | notAnswering | //
// ---------------- //
// The devices that don't answer, with leftovers apart.
function notAnswering(all) {
  const line = d =>
    el(
      'li',
      {},
      el('a', { href: d.url, target: '_blank', rel: 'noopener' }, d.name),
      el('small', {}, [d.room, d.from.replaceAll('_', ' ')].filter(Boolean).join(', '))
    );
  const clear = can('remove-leftovers'),
    gone = all.filter(d => d.left_over),
    quiet = all.filter(d => !d.left_over);
  return [
    quiet.length
      ? fold(
          'silent',
          `${quiet.length} not responding`,
          'look',
          el('p', {}, 'Off, out of battery, or out of Wi-Fi.'),
          el('ul', { className: 'plain' }, quiet.map(line))
        )
      : null,
    gone.length
      ? fold(
          'gone',
          `${gone.length} left over in Home Assistant`,
          '',
          el('p', {}, "Whatever made these was removed or didn't load. The preview shows which ones are still used."),
          el('ul', { className: 'plain' }, gone.map(line)),
          clear
            ? el(
                'button',
                {
                  type: 'button',
                  className: 'quiet',
                  onclick: () => openJob(clear, { entities: gone.flatMap(d => d.entities).join(' ') }, '', true)
                },
                'Remove them'
              )
            : null
        )
      : null
  ].filter(Boolean);
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------- //
// | showHouse | //
// ------------- //
// What Home Assistant says about the house.
function showHouse(p) {
  const out = [],
    h = p.house.data;
  if (!h) out.push(down(p.house, 'Home Assistant'));
  else
    out.push(
      el(
        'ul',
        { className: 'facts' },
        h.doors.map(d =>
          row(
            d.name,
            d.state === 'unavailable' ? 'No answer' : said(d.state),
            d.state === 'closed' ? '' : 'look',
            'warehouse'
          )
        ),
        h.climate.map(c =>
          row(
            c.name,
            (c.now == null ? '' : `${c.now}°`) +
              (c.mode === 'off' ? ' off' : c.target == null ? '' : `, set to ${c.target}°`) || said(c.mode),
            '',
            'thermometer'
          )
        ),
        h.show.map(x => row(x.name, said(x.value))),
        h.tvs ? row('TVs on', h.tvs.length ? h.tvs.join(', ') : 'None', '', 'tv') : null
      )
    );
  if (h) out.push(...lightsOn(h.lights));
  $('house').replaceChildren(...out);
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// -------------- //
// | showWorlds | //
// -------------- //
// The Minecraft worlds and who is playing.
function showWorlds(p) {
  const m = p.minecraft.data;
  if (!m) return $('worlds').replaceChildren(down(p.minecraft, 'Minecraft'));
  const say = w =>
    w.busy
      ? w.busy[0].toUpperCase() + w.busy.slice(1)
      : !w.up
        ? w.crashed
          ? 'Crashed'
          : m.manager
            ? 'Off'
            : 'Not running'
        : w.updating
          ? 'Updating'
          : !m.detail
            ? 'Running'
            : w.players
              ? w.who
                ? `${w.who.join(', ')} on now`
                : `${many(w.players, 'player')} on now`
              : 'Running, nobody on';
  $('worlds').replaceChildren(
    ...m.worlds.map(w =>
      el(
        'div',
        { className: 'world' + (w.up || m.manager ? '' : ' off') },
        el('b', {}, icon('blocks'), w.name),
        el('span', { className: 'say' }, say(w)),
        el(
          'dl',
          {},
          [
            ['Join', w.join && `${w.join}, port 443`],
            ['Players', w.most && w.up ? `${w.players} of ${w.most}` : ''],
            ['Version', w.version],
            ['Up for', w.since && since(w.since.replace(' ', 'T') + 'Z')],
            ['Backup', w.saved && `${since(w.saved * 1000)} ago`]
          ]
            .filter(([, v]) => v)
            .map(([k, v]) => el('div', {}, el('dt', {}, k), el('dd', {}, v)))
        ),
        ...(w.busy ? [] : w.jobs || []).map(({ id, label, values }) => {
          const job = state && state.jobs.find(j => j.id === id && !j.unavailable);
          return job
            ? el(
                'button',
                {
                  type: 'button',
                  className: 'quiet',
                  ariaLabel: `${label} ${w.name}`,
                  onclick: () => openJob(job, values, '', true)
                },
                label
              )
            : '';
        })
      )
    ),
    el(
      'p',
      { className: 'hint' },
      m.problem ? m.problem + ' ' : '',
      m.detail || !m.url ? '' : 'Add a Crafty API key with lab setup to see players and versions. ',
      m.url ? el('a', { href: m.url, target: '_blank', rel: 'noopener' }, `Open ${m.manager || 'Crafty'}`) : ''
    )
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | showLoad | //
// ------------ //
// How busy each access point is.
function showLoad(p) {
  const w = p.wifi.data;
  if (!w) return (sum('load', 'No answer', true), $('load').replaceChildren(down(p.wifi, 'Omada')));
  const busy = n => (n >= 75 ? 'very busy' : n >= 50 ? 'busy' : 'quiet');
  const most = w.load
    .flatMap(a => a.radios.map(r => ({ ...r, name: a.name })))
    .reduce((a, b) => (b.busy > a.busy ? b : a), { busy: 0 });
  sum('load', most.name ? `${said(busy(most.busy))}, at most ${most.busy}%` : '', most.busy >= 75);
  $('load').replaceChildren(
    ...w.load.map(a =>
      el(
        'div',
        { className: 'world' },
        el('b', {}, icon('wifi'), a.name),
        el('span', { className: 'say' }, a.error || many(a.clients, 'device')),
        el(
          'ul',
          { className: 'facts' },
          a.radios.map(r =>
            meter(
              r.band,
              r.busy,
              100,
              `${busy(r.busy)}${r.channel ? `, channel ${r.channel}` : ''}${r.others == null ? '' : `, neighbors ${r.others}%`}`,
              'gauge',
              [75, 50]
            )
          )
        )
      )
    ),
    el('p', { className: 'hint' }, 'How much of the time the air is in use. Above 75%, things get slow.')
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------- //
// | showSpeed | //
// ------------- //
// The last speed test and the ones before it.
function showSpeed(p) {
  const d = p.speed.data;
  if (!d) return (sum('speed', 'No answer', true), $('speed').replaceChildren(down(p.speed, 'Speed test')));
  const good = d.rows.filter(r => !r.error),
    last = d.rows[d.rows.length - 1],
    top = good[good.length - 1];
  sum(
    'speed',
    last && last.error ? 'Last test failed' : top ? `${top.down} down, ${top.up} up` : 'Not tested yet',
    last && last.error
  );
  const go = el(
    'button',
    {
      type: 'button',
      className: 'quiet turn-off',
      disabled: d.running,
      onclick: async () => {
        go.disabled = true;
        go.textContent = 'Testing…';
        try {
          await api('/api/speed', {});
          do {
            await pause(4000);
            p = await api('/api/live');
          } while (p.speed.data && p.speed.data.running);
          showSpeed(p);
        } catch (x) {
          go.after(el('span', { className: 'error' }, x.message));
        }
      }
    },
    d.running ? 'Testing…' : 'Test now'
  );
  $('speed').replaceChildren(
    ...[
      last && last.error ? el('p', { className: 'down' }, `The last test failed: ${last.error}`) : null,
      top
        ? el(
            'ul',
            { className: 'facts' },
            row('Download', `${top.down} Mbps`, '', 'arrow-down'),
            row('Upload', `${top.up} Mbps`, '', 'arrow-up'),
            row('Delay', `${top.ping} ms`, '', 'gauge')
          )
        : el('p', { className: 'lead' }, 'Not tested yet.'),
      trend(
        good.map(r => r.down),
        `Download, last ${good.length} tests.`
      ),
      el('p', { className: 'hint' }, top ? `Tested ${time(top.at)}, and every night. ` : 'Runs every night. ', go)
    ].filter(Boolean)
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | showTodo | //
// ------------ //
// What needs the person, from everything the page knows. The checks that fail
// are above it.
const known = { live: null, updates: null, plans: null };
const can = id => state && state.jobs.find(j => j.id === id && !j.unavailable);
const wants = r => r.latest || r.waiting; // unknown: its app does not say its version, so only Debian's packages were looked at
function showTodo() {
  const house = known.live && known.live.house.data,
    waiting = known.updates ? known.updates.rows.filter(r => wants(r) && can(r.job)) : [],
    boxes = waiting.filter(r => r.job === 'update-container'),
    together = boxes.length > 1 && can('update-containers');
  const line = (picture, name, note, job, values, text = 'Update') =>
    el(
      'li',
      {},
      el('span', {}, icon(picture), name),
      job
        ? el(
            'button',
            {
              type: 'button',
              className: 'quiet turn-off',
              ariaLabel: `${text}: ${name}`,
              onclick: () => openJob(job, values, '', true)
            },
            text
          )
        : null,
      note ? el('small', {}, note) : null
    );
  const plan = (known.plans || []).find(p => p.status === 'now' && p.steps.some(s => !ticked(s)));
  const rows = [
    together
      ? line(
          'refresh-cw',
          `${boxes.length} containers have updates`,
          boxes.map(r => r.name).join(', '),
          together,
          {},
          'Update all'
        )
      : null,
    ...waiting
      .filter(r => !together || !boxes.includes(r))
      .map(r =>
        line(
          r.icon,
          `${r.name} has ${r.latest ? 'a new version' : 'updates'}`,
          r.latest ? String(r.latest) : many(r.waiting, 'package'),
          can(r.job),
          r.values
        )
      ),
    ...(house ? house.printers.flatMap(x => x.ink) : [])
      .filter(i => i.level <= 10)
      .map(i => line('droplet', `${i.name} is at ${i.level}%`)),
    plan
      ? el(
          'li',
          {},
          el('span', {}, icon('map'), plan.steps.find(s => !ticked(s)).text),
          el('a', { href: '#roadmap' }, 'Roadmap'),
          el('small', {}, `Next step of "${plan.title}"`)
        )
      : null
  ].filter(Boolean);
  const folds = house ? notAnswering(house.silent) : [];
  $('needs').hidden = !rows.length && !folds.length;
  $('todo').replaceChildren(rows.length ? el('ul', { className: 'facts' }, rows) : '', ...folds);
}
// A step is done when it was ticked, or when the page sees that it is.
const ticked = s => s.done || !!(s.seen && s.seen.done);

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// --------------- //
// | showUpdates | //
// --------------- //
// What runs where. A list of its own, because asking every system takes
// minutes, so it is only done at night or on request.
async function showUpdates() {
  let u;
  try {
    u = await api('/api/updates');
  } catch (x) {
    return $('updates').replaceChildren(el('p', { className: 'down' }, x.message));
  }
  u.rows = u.rows.filter(r => r.id !== 'page'); // has its own line at the top
  if (state) u.rows = u.rows.filter(r => !r.job || state.jobs.some(j => j.id === r.job)); // not for a module that is off
  for (const r of u.rows)
    for (const x of document.querySelectorAll(`[data-version="${r.id}"]`)) if (r.version) x.textContent = r.version;
  const line = r => {
    const job = can(r.job);
    const what =
      r.error ||
      [
        r.latest && `${r.latest} is out`,
        r.waiting && r.id !== 'home_assistant' ? many(r.waiting, 'package') + ' waiting' : '',
        r.unknown && "The app's own version can't be read here"
      ]
        .filter(Boolean)
        .join(', ');
    return el(
      'li',
      {},
      el('span', {}, icon(r.icon), r.name, r.version ? ` ${r.version}` : ''),
      wants(r) && job
        ? el(
            'button',
            {
              type: 'button',
              className: 'quiet turn-off',
              ariaLabel: `Update ${r.name}`,
              onclick: () => openJob(job, r.values, '', true)
            },
            'Update'
          )
        : null,
      what ? el('small', { className: r.error ? 'error' : '' }, what) : null
    );
  };
  known.updates = u;
  showTodo();
  const waiting = u.rows.filter(wants).length;
  sum('updates', waiting ? `${waiting} waiting` : u.at ? 'Up to date' : 'Not looked up');
  const some = u.rows.filter(r => wants(r) || r.error || r.unknown),
    rest = u.rows.filter(r => !some.includes(r));
  const go = el(
    'button',
    {
      type: 'button',
      className: 'quiet turn-off',
      disabled: u.running,
      onclick: async () => {
        go.disabled = true;
        go.textContent = 'Looking…';
        try {
          await api('/api/updates', {});
          await waitUpdates();
        } catch (x) {
          go.after(el('span', { className: 'error' }, x.message));
        }
      }
    },
    u.running ? 'Looking…' : 'Look now'
  );
  const all = can('update-containers'),
    several = u.rows.filter(r => wants(r) && r.job === 'update-container').length > 1;
  $('updates').replaceChildren(
    ...[
      all && several
        ? el(
            'button',
            { type: 'button', className: 'quiet', onclick: () => openJob(all, {}, '', true) },
            'Update all containers'
          )
        : null,
      some.length
        ? el('ul', { className: 'facts' }, some.map(line))
        : el('p', { className: 'lead' }, u.at ? 'Everything is up to date.' : 'Not looked up yet.'),
      rest.length
        ? fold('versions', `Up to date (${rest.length})`, '', el('ul', { className: 'facts' }, rest.map(line)))
        : null,
      el('p', { className: 'hint' }, u.at ? `Looked ${time(u.at)}, and every night. ` : 'Looks every night. ', go)
    ].filter(Boolean)
  );
  return u.running;
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// --------------- //
// | waitUpdates | //
// --------------- //
// Asks again until the look for updates is done.
async function waitUpdates() {
  do await pause(4000);
  while (await showUpdates());
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | showPage | //
// ------------ //
// The version of this page itself, with a button to update it. Pressing it
// goes straight to the preview.
async function showPage(ask) {
  const job = state && state.jobs.find(j => j.id === 'update-page');
  let v;
  try {
    v = await api('/api/page', ask);
  } catch (x) {
    v = { error: x.message };
  }
  const again = el('button', { type: 'button', className: 'plain' }, 'Look again');
  again.onclick = () => {
    again.disabled = true;
    again.textContent = 'Looking…';
    showPage({});
  };
  // The usual answer is of no interest, so it is with the checks.
  if ($('version')) $('version').replaceChildren(...(v.error || v.latest ? [] : ['This page is up to date. ', again]));
  $('this-page').replaceChildren(
    v.error
      ? el('p', { className: 'error' }, `Could not look for a new version of this page: ${v.error} `, again)
      : !v.latest
        ? ''
        : el(
            'div',
            { className: 'callout' },
            el('b', {}, 'A new version of this page is out'),
            v.root ? el('span', {}, 'It changes parts that run as root, so Proxmox installs it.') : '',
            el(
              'div',
              { className: 'row' },
              el('button', { type: 'button', onclick: () => openJob(job, {}, '', true) }, 'Update this page')
            )
          )
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ----------- //
// | restart | //
// ----------- //
// Opens the page again once its new version answers.
async function restart() {
  for (let ok = false; !ok;) {
    await pause(8000); // it takes a few seconds to stop, and a few to start
    ok = await fetch('/static/theme.js', { cache: 'no-store' }).then(
      r => r.ok,
      () => false
    );
  }
  location.reload();
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------- //
// | showSaved | //
// ------------- //
// How old the backups are: one line for each kind, as old as its oldest, and
// one for each that needs a look. The rest is behind a fold.
function showSaved(p) {
  const rows = p.backups.data;
  if (!rows) return (sum('saved', 'No answer', true), $('saved').replaceChildren(down(p.backups, 'Backups')));
  const old = rows.filter(b => !b.ok).length;
  sum('saved', old ? `${many(old, 'needs', 'need')} a look` : 'All recent', old);
  const line = b =>
    el(
      'li',
      {},
      el('span', {}, icon('database-backup'), b.name),
      el('b', { className: b.ok ? '' : 'look' }, b.at ? since(b.at * 1000) + ' ago' : 'Unknown'),
      b.note ? el('small', {}, b.note) : null
    );
  const kinds = [...new Set(rows.map(b => b.group))].flatMap(group => {
    const good = rows.filter(b => b.group === group && b.ok);
    return [
      ...(good.length ? [{ name: group, ok: true, at: Math.min(...good.map(b => b.at)) }] : []),
      ...rows.filter(b => b.group === group && !b.ok)
    ];
  });
  $('saved').replaceChildren(
    el('ul', { className: 'facts' }, kinds.map(line)),
    fold('each-backup', `Each one (${rows.length})`, '', el('ul', { className: 'facts' }, rows.map(line)))
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// --------------- //
// | showPrinter | //
// --------------- //
// The printer and its ink, each in its own color.
const INKS = [
  ['magenta', /magenta|^l?m$/i],
  ['cyan', /cyan|^l?c$/i],
  ['yellow', /yellow|^y$/i],
  ['gray', /gr[ae]y|^l?gy$/i],
  ['black', /black|^[pm]?bk$|^k$/i]
];
const inkColor = name => (INKS.find(([, words]) => words.test(name.replace(/ ink.*$/i, '').trim())) || [''])[0];

function showPrinter(p) {
  const h = p.house.data,
    low = h ? h.printers.flatMap(x => x.ink).filter(i => i.level <= 10) : [];
  sum(
    'printer',
    !h
      ? 'No answer'
      : !h.printers.length
        ? 'Not added'
        : low.length
          ? low.map(i => i.name).join(', ') + ' low'
          : 'Ink is fine',
    !h || low.length
  );
  $('printer').replaceChildren(
    ...(!h
      ? [down(p.house, 'Home Assistant')]
      : !h.printers.length
        ? [el('p', { className: 'lead' }, 'Add your printer in Home Assistant with the IPP integration.')]
        : h.printers.map(x =>
            el(
              'ul',
              { className: 'facts' },
              row(
                x.name,
                {
                  idle: 'Ready',
                  printing: 'Printing',
                  stopped: 'Stopped',
                  unavailable: 'Asleep or off',
                  unknown: 'Unknown'
                }[x.state] || said(x.state),
                x.state === 'stopped' ? 'look' : '',
                'printer'
              ),
              x.ink.map(i => {
                const m = meter(i.name, i.level, 100, i.level <= 10 ? 'Buy ink' : '', 'droplet', [101, 101]);
                m.className = `ink ${inkColor(i.name)}${i.level <= 10 ? ' low' : ''}`;
                return m;
              })
            )
          ))
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// -------------- //
// | showServer | //
// -------------- //
// Memory, disks and processor of the Proxmox host.
function showServer(p) {
  const s = p.server.data;
  if (!s) return (sum('server', 'No answer', true), $('server').replaceChildren(down(p.server, 'Proxmox')));
  const full = [s.memory, ...s.disks, ...s.others.filter(h => h.up).flatMap(h => [h.memory, ...h.disks])].some(
    x => x.used / x.of >= 0.9
  );
  sum('server', `Memory ${Math.round((100 * s.memory.used) / s.memory.of)}%`, full || s.others.some(h => !h.up));
  const numbers = h =>
    el(
      'ul',
      { className: 'facts' },
      meter('Processor', h.cpu, 100, 'right now', 'cpu'),
      meter('Memory', h.memory.used, h.memory.of, `${size(h.memory.used)} of ${size(h.memory.of)}`, 'memory-stick'),
      h.disks.map(d =>
        meter(
          d.name === 'local' ? 'Disk for backups' : d.name === 'local-lvm' ? 'Disk for guests' : d.name,
          d.used,
          d.of,
          `${size(d.used)} of ${size(d.of)}`,
          'hard-drive'
        )
      )
    );
  $('server').replaceChildren(
    ...[
      s.others.length ? el('h3', {}, s.name) : null,
      numbers(s),
      trend(s.trend, `Processor over the last day. Highest ${Math.round(Math.max(...s.trend))}%.`),
      ...s.others.flatMap(h => [
        el('h3', {}, h.name),
        h.up ? numbers(h) : el('p', { className: 'down' }, "This host is off or can't be reached.")
      ])
    ].filter(Boolean)
  );
}

const NODE_ICONS = {
  internet: 'globe',
  modem: 'router',
  router: 'shield',
  switch: 'ethernet-port',
  ap: 'wifi',
  server: 'server'
};

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ----------- //
// | mapNode | //
// ----------- //
// One box on the network map, with everything behind it.
function mapNode(n, nets) {
  const groups = nets.map((net, i) => [i, n.clients.filter(c => c.net === i).length]).filter(([, count]) => count);
  const list = n.clients.length
    ? el(
        'details',
        { open: opened.has(n.name), ontoggle: e => opened[e.target.open ? 'add' : 'delete'](n.name) },
        el(
          'summary',
          {},
          many(n.clients.length, n.kind === 'server' ? 'guest' : 'device'),
          groups.map(([i, count]) => el('span', { className: `count n${i % 4}`, title: nets[i].name }, String(count)))
        ),
        el(
          'ul',
          {},
          n.clients.map(c =>
            el(
              'li',
              { className: c.net === null ? '' : `n${c.net % 4}` },
              c.icon ? icon(c.icon) : null,
              c.name,
              c.ip ? el('small', {}, ' ' + c.ip) : null
            )
          )
        )
      )
    : null;
  return el(
    'li',
    {},
    el(
      'div',
      { className: `node ${n.kind}${n.up ? '' : ' off'}` },
      el('b', {}, icon(NODE_ICONS[n.kind] || 'box'), n.name),
      el('small', {}, n.up ? n.note : 'Offline'),
      list
    ),
    n.children.length
      ? el(
          'ul',
          {},
          n.children.map(c => mapNode(c, nets))
        )
      : null
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ----------- //
// | showMap | //
// ----------- //
// The network map.
function showMap(p) {
  if (p.map.error) return $('map').replaceChildren(down(p.map, 'Map'));
  const { root, networks, described } = p.map.data,
    job = state && state.jobs.find(j => j.id === 'describe');
  $('map').replaceChildren(
    ...[
      p.wifi.error ? down(p.wifi, 'Omada') : null,
      p.server.error ? down(p.server, 'Proxmox') : null,
      el(
        'div',
        { className: 'tree', tabIndex: 0, role: 'group', ariaLabel: 'What is connected to what' },
        el('ul', {}, mapNode(root, networks))
      ),
      job
        ? el(
            'p',
            { className: 'lead' },
            described
              ? 'Drawn from what is connected right now. '
              : 'Nothing can report what is in front of your firewall, so tell the page. ',
            el('button', { type: 'button', className: 'plain', onclick: () => openJob(job) }, job.title)
          )
        : null,
      el(
        'ul',
        { className: 'nets' },
        networks.map((n, i) =>
          el(
            'li',
            { className: `n${i % 4}` },
            el('b', {}, n.name),
            el('span', {}, n.vlan ? `VLAN ${n.vlan}` : 'Main network'),
            el('span', {}, n.subnet),
            el('span', {}, n.wifi.length ? 'Wi-Fi: ' + n.wifi.join(', ') : 'No Wi-Fi of its own'),
            el('span', {}, p.wifi.error || p.wifi.off ? '' : many(n.devices, 'device') + ' now')
          )
        )
      )
    ].filter(Boolean)
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// -------------- //
// | showFamily | //
// -------------- //
// The verdict of a family login, from the live numbers.
function showFamily(p) {
  const wrong = [
    [p.internet.error, 'The internet is down'],
    [p.firewall.error, 'The firewall does not answer'],
    [p.wifi.error || (p.wifi.data && p.wifi.data.devices.some(d => !d.up)), 'Part of the Wi-Fi is off'],
    [p.house.error, 'Home Assistant does not answer'],
    [p.minecraft.error, 'Minecraft does not answer'],
    [p.sites.data && p.sites.data.down, 'A website at home does not answer']
  ].filter(([is]) => is);
  $('verdict').textContent =
    wrong.length > 1 ? `${wrong.length} things don't work` : wrong.length ? wrong[0][1] : 'Everything works';
  $('verdict').className = wrong.length ? 'look' : '';
  $('checked').textContent = wrong.length > 1 ? wrong.map(([, text]) => text).join('. ') + '.' : '';
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | showLive | //
// ------------ //
// Reads the live numbers and draws Home and the map.
async function showLive() {
  if (document.hidden || !['home', 'network'].includes(document.body.dataset.view)) return;
  let p;
  try {
    p = await api('/api/live');
  } catch (x) {
    // Old numbers would look current, so take them away.
    $('path').replaceChildren(
      el(
        'li',
        { className: 'broken' },
        el(
          'a',
          { href: '#home' },
          el('i', { className: 'stop' }, icon('triangle-alert')),
          el('span', {}, 'This page'),
          el('b', {}, 'No answer'),
          el('small', {}, x.message)
        )
      )
    );
    for (const id of ['apps', 'house', 'server', 'map', 'worlds', 'load', 'speed', 'saved', 'printer'].filter($))
      $(id).replaceChildren(el('p', { className: 'down' }, 'No live numbers right now.'));
    return;
  }
  const parts = {
    path: showPath,
    apps: showApps,
    house: showHouse,
    server: showServer,
    map: showMap,
    worlds: showWorlds,
    load: showLoad,
    speed: showSpeed,
    saved: showSaved,
    printer: showPrinter
  };
  for (const id of Object.keys(parts).filter($)) parts[id](p); // a module that is off has no place on the page
  if (FAMILY) return showFamily(p);
  known.live = p;
  showTodo();
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// -------- //
// | show | //
// -------- //
// Opens the dialog with a title and some parts.
function show(title, ...parts) {
  $('dialog-body').replaceChildren(el('h2', { id: 'dialog-title' }, title), ...parts.flat().filter(Boolean));
  if (!dialog.open) dialog.showModal();
}
const closer = (text = 'Close') =>
  el('button', { type: 'button', className: 'quiet', onclick: () => dialog.close() }, text);

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ----------- //
// | workOut | //
// ----------- //
// Asks what a job would do. Nothing when something else was opened meanwhile.
async function workOut(job, filled, mine) {
  const { preview } = await api('/api/jobs/' + job.id, filled);
  let p;
  do {
    await pause(700);
    if (mine !== watching) return null;
    p = await api('/api/previews/' + preview);
  } while (p.state === 'working');
  if (p.state === 'error') {
    if (!FAMILY && job.id.startsWith('update-')) showUpdates(); // it may have found nothing to do
    throw new Error(p.error);
  }
  return p;
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ---------------- //
// | showSettings | //
// ---------------- //
// The name of the page, its modules, and who may sign in.
async function showSettings() {
  const press = (text, id, values, label = text, now = false) =>
    el(
      'button',
      {
        type: 'button',
        className: 'quiet',
        ariaLabel: label,
        onclick: () =>
          openJob(
            state.jobs.find(j => j.id === id),
            values,
            '',
            now
          )
      },
      text
    );
  let list;
  try {
    list = (await api('/api/people')).map(p =>
      el(
        'li',
        {},
        el('span', {}, p.name, el('small', {}, p.kind === 'family' ? 'Family' : 'Manager')),
        press('Change', 'set-person', { person: p.name, kind: p.kind }, `Change the login of ${p.name}`),
        press('Remove', 'remove-person', { person: p.name }, `Remove the login of ${p.name}`, true)
      )
    );
  } catch (x) {
    list = [el('li', { className: 'error' }, x.message)];
  }
  show(
    'Settings',
    el('h3', {}, 'This page'),
    el('p', { className: 'lead' }, 'What it is called, and which parts are on.'),
    el('div', { className: 'row' }, press('Name and modules', 'set-up-page')),
    el('h3', {}, 'People'),
    el(
      'p',
      { className: 'lead' },
      'The main password always works and may do everything. Give others their own login.'
    ),
    list.length ? el('ul', { className: 'people' }, list) : null,
    el('div', { className: 'row' }, press('Add someone', 'set-person'), closer())
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------------ //
// | changePassword | //
// ------------------ //
// For someone with a login of their own.
function changePassword() {
  const box = (id, label, autocomplete) => [
    el('label', { htmlFor: id }, label),
    el('input', { id, name: id, type: 'password', required: true, autocomplete })
  ];
  const problem = el('p', { className: 'error', role: 'alert' }),
    go = el('button', { type: 'submit' }, 'Change it'),
    form = el(
      'form',
      {},
      box('old', 'Current password', 'current-password'),
      box('new', 'New password, 10 characters or more', 'new-password'),
      box('again', 'The new one again', 'new-password'),
      problem,
      el('div', { className: 'row' }, go, closer('Cancel'))
    );
  form.onsubmit = async event => {
    event.preventDefault();
    const v = Object.fromEntries(new FormData(form));
    if (v.new !== v.again) return (problem.textContent = "The new passwords don't match");
    go.disabled = true;
    try {
      await api('/api/password', { old: v.old, new: v.new });
      show(
        'Password changed',
        el('p', {}, 'Use the new one from now on. Other devices have to sign in again.'),
        closer()
      );
    } catch (x) {
      problem.textContent = x.message;
      go.disabled = false;
    }
  };
  show('Change password', form);
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ----------- //
// | openJob | //
// ----------- //
// The form of a job. With now, nothing has to be filled in, and it goes
// straight to the preview.
function openJob(job, values = {}, error = '', now = false) {
  const mine = ++watching;
  const fields = job.fields.map(f => {
    const id = 'field-' + f.name;
    const input =
      f.kind === 'select'
        ? el(
            'select',
            { id, name: f.name },
            f.choices.map(([v, t]) => el('option', { value: v, selected: v === (values[f.name] ?? f.default) }, t))
          )
        : f.kind === 'switch'
          ? el('input', {
              id,
              name: f.name,
              type: 'checkbox',
              value: 'on',
              checked: (values[f.name] ?? f.default) === 'on'
            })
          : f.kind === 'textarea'
            ? el('textarea', {
                id,
                name: f.name,
                className: 'yaml',
                rows: 18,
                spellcheck: false,
                value: values[f.name] ?? f.default
              })
            : el('input', {
                id,
                name: f.name,
                type: f.kind,
                value: (f.kind === 'password' ? '' : values[f.name]) || f.default,
                required: !f.optional,
                autocomplete: 'off',
                spellcheck: false
              });
    if (f.kind === 'switch') return el('label', { className: 'switch' }, input, f.label);
    if (f.kind === 'hidden') return input;
    if (f.kind !== 'select') input.setAttribute('autocapitalize', 'off');
    if (f.hint) input.setAttribute('aria-describedby', id + '-hint');
    return el(
      'div',
      { className: f.under ? 'under' : '' },
      el('label', { htmlFor: id }, f.label + (f.optional ? ' (optional)' : '')),
      input,
      f.hint ? el('span', { className: 'hint', id: id + '-hint' }, f.hint) : null
    );
  });
  const go = el('button', { type: 'submit' }, 'Preview');
  const form = el(
    'form',
    { className: 'fields' },
    fields,
    error ? el('p', { className: 'error', role: 'alert' }, error) : null,
    el('div', { className: 'row' }, go, closer('Cancel'))
  );
  // A box for a typed address only shows when its list says so.
  for (const box of form.querySelectorAll('[name$="_typed"]')) {
    const list = form.elements[box.name.replace('_typed', '')],
      fit = () => {
        box.parentNode.hidden = !list.value.endsWith('typed');
        if (box.parentNode.hidden) box.value = '';
      };
    list.addEventListener('change', fit);
    fit();
  }
  // What belongs to a switch is only there while that is on.
  const under = () => {
    for (const f of job.fields.filter(x => x.under))
      form.elements[f.name].parentNode.hidden = !form.elements[f.under].checked;
  };
  form.addEventListener('change', under);
  under();
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const filled = {
      ...Object.fromEntries(job.fields.filter(f => f.kind === 'switch').map(f => [f.name, 'off'])),
      ...Object.fromEntries(new FormData(form))
    };
    go.disabled = true;
    go.textContent = 'Working it out…';
    try {
      const p = await workOut(job, filled, mine);
      if (p) showPreview(job, p, () => openJob(job, filled));
    } catch (x) {
      if (mine === watching) openJob(job, filled, x.message);
    }
  });
  show(job.title, el('p', { className: 'lead' }, job.about), form);
  if (now) form.requestSubmit();
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// --------------- //
// | showPreview | //
// --------------- //
// What a job is about to do. Nothing has changed yet.
function showPreview(job, p, back) {
  const apply = el('button', { type: 'button' }, 'Apply');
  const problem = el('p', { className: 'error', role: 'alert' });
  apply.onclick = async () => {
    apply.disabled = true;
    try {
      watch((await api('/api/apply', { key: p.key })).run);
    } catch (x) {
      problem.textContent = x.message;
    }
  };
  show(
    job.title,
    el('p', {}, el('b', {}, 'This will:')),
    el(
      'ul',
      { className: 'plain' },
      p.lines.map(l => el('li', {}, l))
    ),
    p.warning ? el('div', { className: 'callout warn' }, p.warning) : null,
    el(
      'p',
      { className: 'hint' },
      'Steps: ' +
        p.steps.map(s => s.label).join(' → ') +
        '. ' +
        (p.alone
          ? 'If one fails, it goes back by itself.'
          : p.confirm
            ? 'Then you have two minutes to say it still works. Without a yes, everything goes back by itself.'
            : p.steps.some(s => s.undo)
              ? 'If one fails, it stops there and offers to undo.'
              : 'If one fails, it stops there. There is no automatic undo.')
    ),
    p.detail
      ? el(
          'details',
          { className: 'notes' },
          el('summary', {}, 'Full details'),
          el('pre', { className: 'plan', tabIndex: 0 }, p.detail)
        )
      : null,
    problem,
    el(
      'div',
      { className: 'row' },
      apply,
      el('button', { type: 'button', className: 'quiet', onclick: back }, 'Back'),
      closer('Cancel')
    )
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// --------- //
// | watch | //
// --------- //
// Follows a run until it ends.
async function watch(id) {
  const mine = ++watching;
  let misses = 0;
  while (mine === watching) {
    let r = null;
    try {
      r = await api('/api/runs/' + id);
      misses = 0;
    } catch {
      misses += 1;
    }
    if (mine !== watching) return;
    if (r) showRun(r);
    const later = r && r.steps.some(s => s.label === 'Let Proxmox install it');
    if (r && r.state === 'done' && !later && ['update-page', 'go-back'].includes(r.job)) return restart();
    if (r && !['running', 'undoing'].includes(r.state)) break;
    if (misses > 800) {
      show('Lost contact', el('p', {}, 'The job may still be running. Reload the page to see it.'), closer());
      break;
    }
    await pause(1500);
  }
  refresh();
  dispatchEvent(new Event('changed')); // what the job changed is shown on the page behind it
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ----------- //
// | showRun | //
// ----------- //
// The steps of a run, and what can be done with it now.
function showRun(r) {
  const busy = ['running', 'undoing'].includes(r.state);
  const act = what => async event => {
    event.target.disabled = true;
    try {
      await api(`/api/runs/${r.id}/${what}`, {});
      if (['undo', 'keep', 'revert'].includes(what)) watch(r.id);
      else {
        dialog.close();
        refresh();
      }
    } catch (x) {
      event.target.after(el('p', { className: 'error', role: 'alert' }, x.message));
    }
  };
  const stuck = ['failed', 'undo failed', 'interrupted'].includes(r.state);
  const checking = r.ask
    ? 'Applied. Waiting for you.'
    : r.steps.every(s => s.state === 'done')
      ? 'Done. Running the checks…'
      : r.steps.some(s => s.state === 'failed')
        ? 'It stopped. Running the checks…'
        : 'Working…';
  const words = {
    done: 'Done.',
    undone: 'Undone. Everything is back as it was.',
    undoing: 'Undoing…',
    running: checking,
    failed: 'It stopped partway.',
    'undo failed': 'Some of it could not be undone.',
    interrupted: 'It was interrupted.',
    'dealt with': 'Marked as dealt with.'
  };
  show(
    r.title,
    el('p', { role: 'status' }, el('b', {}, words[r.state] || r.state)),
    r.error ? el('p', { className: 'error' }, r.error) : null,
    el(
      'ul',
      { className: 'steps-now' },
      r.steps.map(s =>
        el(
          'li',
          {},
          pill(s.state),
          el('span', {}, s.label, s.note ? el('span', { className: 'hint' }, ' · ' + s.note) : null)
        )
      )
    ),
    r.ask
      ? el(
          'div',
          { className: 'callout warn' },
          el('b', {}, 'Does everything still work?'),
          r.ask,
          el('span', {}, ` It goes back by itself in ${r.left} seconds.`),
          el(
            'div',
            { className: 'row' },
            el('button', { type: 'button', onclick: act('keep') }, 'Yes, keep it'),
            el('button', { type: 'button', className: 'quiet', onclick: act('revert') }, 'No, put it back')
          )
        )
      : null,
    !busy && !stuck && r.state === 'done' && r.after
      ? el('div', { className: 'callout' }, el('b', { className: 'k' }, 'Now you'), r.after)
      : null,
    el(
      'div',
      { className: 'row' },
      stuck && r.can_undo ? el('button', { type: 'button', onclick: act('undo') }, 'Undo what it did') : null,
      stuck ? el('button', { type: 'button', className: 'quiet', onclick: act('dismiss') }, "I'll deal with it") : null,
      closer(busy ? 'Close (it keeps going)' : 'Close')
    )
  );
}

dialog.addEventListener('close', () => {
  watching += 1;
});
if (!FAMILY)
  $('check').onclick = async () => {
    try {
      await api('/api/check', {});
    } catch (x) {
      $('checked').textContent = x.message;
      return;
    }
    await refresh();
    while (state && state.checking) {
      await pause(2500);
      await refresh();
    }
    if (!dialog.open) location.reload();
  };
$('theme').value = document.documentElement.dataset.theme || '';
$('theme').onchange = () => {
  try {
    localStorage.setItem('theme', $('theme').value);
  } catch {
    /* private window: it lasts until the page is reloaded */
  }
  if ($('theme').value) document.documentElement.dataset.theme = $('theme').value;
  else delete document.documentElement.dataset.theme;
};
if (!FAMILY) {
  $('job-search').oninput = () => state && showJobs();
  $('setup').onclick = showSettings;
}
if ($('own-password')) $('own-password').onclick = changePassword;
$('logout').onclick = async () => {
  await api('/api/logout', {});
  location.reload();
};
addEventListener('hashchange', () => {
  showView();
  showLive();
});
showView();
const ready = refresh()
  .then(() => {
    showLive();
    if (FAMILY) return null;
    showPage();
    showAlerts();
    if ($('roadmap'))
      api('/api/plans').then(
        plans => {
          known.plans = plans;
          showTodo();
        },
        () => {} // the Roadmap tab says what is wrong
      );
    return showUpdates();
  })
  .then(busy => busy && waitUpdates());
addEventListener('changed', () => (FAMILY ? showLive() : waitUpdates()));
setInterval(showLive, 30000);
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) {
    showLive();
    if (!dialog.open) refresh().then(() => FAMILY || showPage());
  }
});
