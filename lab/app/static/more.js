// SPDX-License-Identifier: AGPL-3.0-or-later
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
//
//   more.js
//
//   Version:   1.0.0
//   Author:    Joshua Miller
//   Created:   2026-12-27
//   Updated:   2026-12-27
//
//   Purpose:   The Firewall, Wi-Fi and Tailscale sections, and the Dashboards,
//              Roadmap, Guides and Code tabs. Shares the helpers in lab.js.
//
//   CHANGELOG
//   | Version | Date       | Author        | Description                     |
//   |---------|------------|---------------|---------------------------------|
//   | 1.0.0   | 2026-12-27 | Joshua Miller | First version.                  |
//
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
'use strict';

const button = (text, onclick, className = 'quiet', more = {}) =>
  el('button', { type: 'button', className, onclick, ...more }, text);
const small = (picture, label, onclick, more = {}) =>
  el('button', { type: 'button', className: 'tiny', ariaLabel: label, title: label, onclick, ...more }, icon(picture));
const jobNamed = id => state && state.jobs.find(j => j.id === id);
const run = (id, values) => {
  const j = jobNamed(id);
  if (j) openJob(j, values);
};
const tag = (text, look = 'dim') => el('span', { className: 'pill ' + look }, text);

// `like this` in a text becomes code.
const rich = text => text.split('`').map((t, i) => (i % 2 ? el('code', {}, t) : t));

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------- //
// | codeBlock | //
// ------------- //
// Text to copy, with a button for it.
function codeBlock(text) {
  const copy = button('Copy', async () => {
    try {
      await navigator.clipboard.writeText(text);
      copy.textContent = 'Copied';
    } catch {
      copy.textContent = 'Select it by hand';
    }
    setTimeout(() => {
      copy.textContent = 'Copy';
    }, 2000);
  });
  return el('div', { className: 'code' }, el('pre', { tabIndex: 0 }, text), copy);
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// FIREWALL
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //

const VERBS = { pass: ['Allow', 'ok'], block: ['Block', 'bad'], reject: ['Refuse', 'bad'] };
let network = ''; // the one that is open

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ----------- //
// | ruleRow | //
// ----------- //
// One firewall rule.
function ruleRow(r, i, all) {
  const edit = (id, more) => () => run(id, { rule: r.key, ...more });
  const [verb, look] = VERBS[r.action] || [r.action, 'dim'];
  return el(
    'li',
    { className: r.enabled ? 'rule' : 'rule asleep' },
    el('span', { className: 'n' }, String(i + 1)),
    tag(verb, r.enabled ? look : 'dim'),
    el(
      'div',
      {},
      el('b', {}, r.title),
      el(
        'small',
        {},
        r.text.charAt(0).toUpperCase() + r.text.slice(1) + (r.version === 'IPv4 and IPv6' ? '' : `, ${r.version}`)
      ),
      el(
        'div',
        { className: 'tags' },
        r.enabled ? null : tag('Off'),
        r.out ? tag('Outgoing', 'warn') : null,
        r.managed ? null : tag('Not in the code', 'warn'),
        r.differs ? tag('Different from the code', 'warn') : null
      )
    ),
    r.managed && r.edits
      ? el(
          'div',
          { className: 'tools' },
          small('arrow-up', `Move ${r.title} up`, edit('move-rule', { way: 'up' }), { disabled: i === 0 }),
          small('arrow-down', `Move ${r.title} down`, edit('move-rule', { way: 'down' }), {
            disabled: i === all.length - 1
          }),
          small('plus', `Add a rule above ${r.title}`, () =>
            run('add-rule', { network: r.form.network, before: r.key })
          ),
          small('pencil', `Change ${r.title}`, edit('edit-rule', r.form)),
          small('power', `Turn ${r.title} ${r.enabled ? 'off' : 'on'}`, edit('switch-rule')),
          small('trash-2', `Delete ${r.title}`, edit('remove-rule'))
        )
      : null
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ----------- //
// | listRow | //
// ----------- //
// One firewall list.
function listRow(a) {
  return el(
    'li',
    { className: 'rule' },
    el(
      'div',
      {},
      el('b', {}, a.name),
      el('small', {}, [a.about, a.holds.join(', ') || 'Empty'].filter(Boolean).join(': ')),
      el(
        'div',
        { className: 'tags' },
        tag(a.type),
        tag(a.used ? `Used ${many(a.used, 'time')}` : 'Not used'),
        a.enabled ? null : tag('Off'),
        a.missing ? tag('Not in the code', 'warn') : null,
        a.differs ? tag('Different from the code', 'warn') : null
      )
    ),
    a.edits
      ? el(
          'div',
          { className: 'tools' },
          small('pencil', `Change ${a.name}`, () =>
            run('edit-list', { list: a.key, content: a.holds.join('\n'), description: a.about })
          ),
          small('trash-2', `Delete ${a.name}`, () => run('drop-list', { list: a.key }), { disabled: a.used > 0 })
        )
      : null
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------- //
// | showRules | //
// ------------- //
// The firewall rules of the open network, and the lists.
async function showRules() {
  let f;
  try {
    f = await api('/api/firewall');
  } catch (x) {
    return $('rules').replaceChildren(el('p', { className: 'down' }, x.message));
  }
  if (!f.networks.length)
    return $('rules').replaceChildren(el('p', { className: 'lead' }, 'No rules have been read yet.'));
  const open = f.networks.find(n => n.id === network) || f.networks.find(n => n.vlan) || f.networks[0],
    strange =
      f.networks.some(n => n.rules.some(r => !r.managed || r.differs)) ||
      f.aliases.some(a => a.missing || a.differs) ||
      f.gone.length ||
      f.lists_gone.length;
  network = open.id;
  const pick = n => () => {
    network = n.id;
    showRules();
  };
  $('rules').replaceChildren(
    ...[
      !f.taken_over
        ? el(
            'div',
            { className: 'callout' },
            el('b', {}, 'Change these rules from here'),
            'Copy them into the code first. Nothing in OPNsense changes.',
            el(
              'div',
              { className: 'row' },
              button('Copy the firewall into the code', () => run('copy-rules'), '')
            )
          )
        : strange
          ? el(
              'div',
              { className: 'callout warn' },
              el('b', {}, "OPNsense and the code don't agree"),
              f.gone.length || f.lists_gone.length
                ? `Missing in OPNsense: ${[...f.gone, ...f.lists_gone].join(', ')}. `
                : '',
              'Someone changed a rule or a list outside this page.',
              el(
                'div',
                { className: 'row' },
                button('Keep what OPNsense has', () => run('copy-rules')),
                button('Put back what the code says', () => run('match-code'))
              )
            )
          : null,
      el(
        'div',
        { className: 'chips', role: 'group', ariaLabel: 'Network' },
        f.networks.map(n =>
          el(
            'button',
            { type: 'button', ariaPressed: String(n === open), onclick: pick(n) },
            n.name,
            el('small', {}, String(n.rules.length))
          )
        )
      ),
      el(
        'p',
        { className: 'lead' },
        'Rules are tried from the top. The first one that fits decides. Anything that fits none is blocked.'
      ),
      open.id === '' ? el('p', { className: 'lead' }, 'These come before the rules of each network.') : null,
      open.id === 'wan'
        ? el('p', { className: 'lead' }, 'This is the internet side. Change these rules in OPNsense itself.')
        : null,
      el('ol', { className: 'rules' }, open.rules.map(ruleRow)),
      f.taken_over && open.id && open.id !== 'wan'
        ? el(
            'div',
            { className: 'row' },
            button('Add a rule', () => run('add-rule', { network: open.id, source: open.id }), '')
          )
        : null,
      fold(
        'aliases',
        `Lists used in rules (${f.aliases.length})`,
        '',
        !f.lists_taken_over && f.taken_over
          ? el(
              'div',
              { className: 'callout' },
              el('b', {}, 'Change these lists from here'),
              'Copy them into the code first. Nothing in OPNsense changes.',
              el(
                'div',
                { className: 'row' },
                button('Copy the lists into the code', () => run('copy-rules'), '')
              )
            )
          : null,
        el('ul', { className: 'rules lists' }, f.aliases.map(listRow)),
        f.lists_taken_over
          ? el(
              'div',
              { className: 'row' },
              button('Add a list', () => run('add-list'), '')
            )
          : null
      )
    ].filter(Boolean)
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// WI-FI
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //

// ------------- //
// | deviceRow | //
// ------------- //
// One access point or switch, with its ports.
function deviceRow(d, w) {
  const go = (id, more) => () => run(id, { device: d.mac, ...more });
  return el(
    'li',
    { className: 'device' },
    el(
      'div',
      { className: 'tile' },
      icon(d.type === 'ap' ? 'wifi' : 'ethernet-port'),
      el(
        'div',
        {},
        el('b', {}, d.name),
        el('small', {}, [d.model, d.address, d.uplink ? `through ${d.uplink}` : ''].filter(Boolean).join(', ')),
        el('small', {}, d.firmware ? `Firmware ${d.firmware}` : ''),
        d.balancing ? tag('Load balancing on', 'warn') : null
      ),
      w.ready && ['ap', 'switch'].includes(d.type)
        ? el(
            'div',
            { className: 'tools' },
            small('pencil', `Change ${d.name}`, go('change-omada-device', { name: d.name })),
            small('rotate-ccw', `Restart ${d.name}`, go('restart-omada-device')),
            small(
              'trash-2',
              d.last ? `${d.name} is the only access point` : `Remove ${d.name}`,
              go('remove-omada-device'),
              { disabled: d.last }
            )
          )
        : null
    ),
    d.ports_error ? el('p', { className: 'down' }, `Its ports could not be read: ${d.ports_error}`) : null,
    d.ports.length
      ? el(
          'ul',
          { className: 'ports' },
          d.ports.map(p =>
            el(
              'li',
              {},
              el('i', {}, String(p.port)),
              el(
                'div',
                {},
                el('b', {}, p.name),
                el('small', {}, p.on ? (p.custom ? 'Its own settings' : p.profile_name) : 'Off')
              ),
              w.ready ? small('pencil', `Change port ${p.port} of ${d.name}`, () => run('change-port', p.form)) : null
            )
          )
        )
      : null
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | showWifi | //
// ------------ //
// The Wi-Fi networks, and the devices behind them.
async function showWifi() {
  let w;
  try {
    w = await api('/api/wifi');
  } catch (x) {
    return $('airwaves').replaceChildren(el('p', { className: 'down' }, x.message));
  }
  const strange = w.gone.length || w.networks.some(n => !n.managed || n.differs),
    edit = w.ready && w.taken_over,
    go = (id, n) => () => run(id, n.form);
  $('airwaves').replaceChildren(
    ...[
      !w.ready
        ? el(
            'div',
            { className: 'callout' },
            el('b', {}, 'This page can only look at Omada so far'),
            'To change things from here, make a second app in Omada under Global View, Settings, Platform Integration, Open API, in client mode with the Admin role, for this site only. Then run ',
            el('code', {}, 'lab setup'),
            ' in the container and enter it there.'
          )
        : !w.taken_over
          ? el(
              'div',
              { className: 'callout' },
              el('b', {}, 'Change your Wi-Fi from here'),
              'Copy it into the code first. Nothing in Omada changes, and passwords are left out.',
              el(
                'div',
                { className: 'row' },
                button('Copy Omada into the code', () => run('copy-wifi'), '')
              )
            )
          : strange
            ? el(
                'div',
                { className: 'callout warn' },
                el('b', {}, "Omada and the code don't agree"),
                w.gone.length ? `Missing in Omada: ${w.gone.join(', ')}. ` : '',
                'Someone changed the Wi-Fi outside this page.',
                el(
                  'div',
                  { className: 'row' },
                  button('Keep what Omada has', () => run('copy-wifi')),
                  button('Put back what the code says', () => run('match-wifi'))
                )
              )
            : null,
      el('h3', {}, 'Networks'),
      el(
        'ul',
        { className: 'rules' },
        w.networks.map(n =>
          el(
            'li',
            { className: n.enabled ? 'rule' : 'rule asleep' },
            tag(n.enabled ? 'On' : 'Off', n.enabled ? 'ok' : 'dim'),
            el(
              'div',
              {},
              el('b', {}, n.name),
              el('small', {}, n.text),
              el(
                'div',
                { className: 'tags' },
                w.taken_over && !n.managed ? tag('Not in the code', 'warn') : null,
                n.differs ? tag('Different from the code', 'warn') : null
              )
            ),
            edit && n.managed && !n.differs
              ? el(
                  'div',
                  { className: 'tools' },
                  small('pencil', `Change ${n.name}`, go('edit-wifi', n)),
                  small('power', `Turn ${n.name} ${n.enabled ? 'off' : 'on'}`, go('switch-wifi', n)),
                  small('trash-2', `Delete ${n.name}`, go('remove-wifi', n))
                )
              : null
          )
        )
      ),
      edit
        ? el(
            'div',
            { className: 'row' },
            button('Add a network', () => run('add-wifi'), '')
          )
        : null,
      el('h3', {}, 'Access points and switches'),
      w.pending && w.pending.length
        ? el(
            'div',
            { className: 'callout ok' },
            el(
              'b',
              {},
              w.pending.length === 1 ? 'A new device is waiting' : `${w.pending.length} new devices are waiting`
            ),
            w.pending.map(d => `${d.model} (${d.mac})`).join(', '),
            w.ready
              ? el(
                  'div',
                  { className: 'row' },
                  button('Add it', () => run('add-omada-device', { device: w.pending[0].mac }), '')
                )
              : null
          )
        : null,
      el(
        'ul',
        { className: 'devices' },
        w.devices.map(d => deviceRow(d, w))
      ),
      el(
        'p',
        { className: 'lead' },
        w.pending
          ? 'Plugged in something new? '
          : 'The view login may not look for new devices, so give it the Viewer role. ',
        button(
          'Look for new devices',
          async e => {
            e.target.disabled = true;
            e.target.textContent = 'Looking…';
            try {
              await api('/api/check', {});
              do {
                await pause(1500);
                await refresh();
              } while (state.checking);
            } finally {
              showWifi();
            }
          },
          'plain'
        )
      )
    ].filter(Boolean)
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// TAILSCALE
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //

// -------------- //
// | showAccess | //
// -------------- //
// Tailscale's access rules.
async function showAccess() {
  let t;
  try {
    t = await api('/api/tailscale');
  } catch (x) {
    return $('access').replaceChildren(el('p', { className: 'down' }, x.message));
  }
  if (!t.ready)
    return $('access').replaceChildren(
      el(
        'div',
        { className: 'callout' },
        el('b', {}, 'Not connected yet'),
        'Make an OAuth client in Tailscale under Settings, OAuth clients, with write access to Policy File. Then run ',
        el('code', {}, 'lab setup'),
        ' in the container and enter it there.'
      )
    );
  if (!t.text)
    return $('access').replaceChildren(
      el(
        'p',
        { className: t.problem ? 'down' : 'lead' },
        t.problem || 'Nothing has been read yet. Press Check again on Home.'
      )
    );
  $('access').replaceChildren(
    ...[
      t.problem ? el('p', { className: 'down' }, t.problem) : null,
      t.error ? el('p', { className: 'down' }, t.error) : null,
      !t.taken_over
        ? el(
            'div',
            { className: 'callout' },
            el('b', {}, 'Change these rules from here'),
            'Copy them into the code first. Nothing in Tailscale changes.',
            el(
              'div',
              { className: 'row' },
              button('Copy the rules into the code', () => run('copy-tailscale'), '')
            )
          )
        : t.differs
          ? el(
              'div',
              { className: 'callout warn' },
              el('b', {}, "Tailscale and the code don't agree"),
              'Someone changed the rules outside this page.',
              el(
                'div',
                { className: 'row' },
                button('Keep what Tailscale has', () => run('copy-tailscale')),
                button('Put back what the code says', () => run('match-tailscale'))
              )
            )
          : null,
      el('p', { className: 'lead' }, 'Who can reach what when away from home. Anything not listed is blocked.'),
      el(
        'ul',
        { className: 'rules' },
        t.rules.map(r =>
          el(
            'li',
            { className: 'rule' },
            tag('Allow', 'ok'),
            el('div', {}, el('b', {}, r.text)),
            t.taken_over && !t.differs
              ? el(
                  'div',
                  { className: 'tools' },
                  r.edits
                    ? small('pencil', `Change: ${r.text}`, () => run('edit-access', { rule: r.id, ...r.form }))
                    : null,
                  small('trash-2', `Delete: ${r.text}`, () => run('remove-access', { rule: r.id }))
                )
              : null
          )
        )
      ),
      t.taken_over && !t.differs
        ? el(
            'div',
            { className: 'row' },
            button('Add a rule', () => run('add-access'), ''),
            button('Edit the whole file', () => {
              draft = { path: 'tailscale/policy.hujson', text: t.text };
              location.hash = '#code/' + draft.path;
            })
          )
        : null,
      t.names.length
        ? fold(
            'ts-names',
            `Groups, names and tags (${t.names.length})`,
            '',
            el(
              'ul',
              { className: 'facts' },
              t.names.map(([a, b]) => el('li', {}, el('span', {}, a), el('small', {}, b)))
            )
          )
        : null,
      fold('ts-text', 'The policy file', '', el('pre', { className: 'plan', tabIndex: 0 }, t.text))
    ].filter(Boolean)
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// DASHBOARDS
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //

let boardView = 0;
const ENTITY_ICONS = {
  light: 'lightbulb',
  media_player: 'tv',
  climate: 'thermometer',
  weather: 'thermometer',
  scene: 'image',
  script: 'blocks',
  switch: 'power',
  fan: 'refresh-cw',
  sensor: 'gauge',
  binary_sensor: 'gauge'
};
const at = () => location.hash.slice(1).split('/')[1] || '';

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// --------------- //
// | changeBoard | //
// --------------- //
// Saves one change to a dashboard's draft. Returns whether it worked.
async function changeBoard(url, body, note) {
  try {
    await api('/api/dashboards/' + url, body);
  } catch (x) {
    if (note) {
      note.textContent = x.message;
      return false;
    }
    alert(x.message);
    return false;
  }
  if (dialog.open) dialog.close();
  await Promise.all([showDashboards(), refresh()]); // the publish job lists drafts too
  return true;
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | yamlForm | //
// ------------ //
// The dialog to edit YAML.
function yamlForm(title, about, text, save, names = true) {
  const area = el('textarea', {
      value: text,
      rows: Math.min(22, Math.max(8, text.split('\n').length + 1)),
      spellcheck: false,
      ariaLabel: 'YAML',
      className: 'yaml'
    }),
    problem = el('p', { className: 'error', role: 'alert' });
  // Two plain fields for the lines people change most. They write into the YAML below them.
  const plain = !names
    ? []
    : [
        ['name', 'Name'],
        ['entity', 'Controls']
      ]
        .map(([key, label]) => {
          const line = new RegExp(`^${key}: (?![|>&*{\\[])(.+)$`, 'm'),
            found = area.value.match(line);
          if (!found) return null;
          const box = el('input', {
            id: 'yaml-' + key,
            value: found[1].replace(/^(["'])(.*)\1$/, '$2'),
            autocomplete: 'off'
          });
          if (key === 'entity') box.setAttribute('list', 'entities');
          box.oninput = () => {
            area.value = area.value.replace(
              line,
              () => `${key}: ${key === 'entity' ? box.value : JSON.stringify(box.value)}`
            );
          };
          return el('div', {}, el('label', { htmlFor: box.id }, label), box);
        })
        .filter(Boolean);
  const go = el('button', { type: 'submit' }, 'Put it in the draft');
  const form = el(
    'form',
    { className: 'fields' },
    plain,
    el('div', {}, plain.length ? el('label', {}, 'Everything (YAML)') : null, area),
    problem,
    el('div', { className: 'row' }, go, closer('Cancel'))
  );
  form.addEventListener('submit', async e => {
    e.preventDefault();
    go.disabled = true;
    await save(area.value, problem);
    go.disabled = false;
  });
  show(title, about ? el('p', { className: 'lead' }, about) : null, form);
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------- //
// | boardCard | //
// ------------- //
// One card of a dashboard.
function boardCard(url, c, i, all) {
  const kind = c.entities.length ? c.entities[0].split('.')[0] : '',
    tell = (op, more) => () => changeBoard(url, { op, path: c.path, ...more });
  return el(
    'li',
    {},
    el(
      'div',
      { className: 'tile' },
      icon(ENTITY_ICONS[kind] || 'app-window'),
      el(
        'div',
        {},
        el('b', {}, c.title),
        el('small', {}, [c.type.replace('custom:', ''), c.state].filter(Boolean).join(', ')),
        c.missing.length
          ? el('small', { className: 'down' }, `Home Assistant doesn't have ${c.missing.join(', ')}`)
          : null
      ),
      el(
        'div',
        { className: 'tools' },
        small('arrow-up', `Move ${c.title} up`, tell('move', { way: 'up' }), { disabled: i === 0 }),
        small('arrow-down', `Move ${c.title} down`, tell('move', { way: 'down' }), { disabled: i === all.length - 1 }),
        c.yaml
          ? small('pencil', `Change ${c.title}`, () =>
              yamlForm(c.title, '', c.yaml, (yaml, note) =>
                changeBoard(url, { op: 'replace', path: c.path, yaml }, note)
              )
            )
          : null,
        small('trash-2', `Remove ${c.title}`, tell('remove'))
      )
    ),
    c.cards ? boardCards(url, c.cards, c.path + '.cards', c.title) : null
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// -------------- //
// | boardCards | //
// -------------- //
// A list of cards, with a button to add one.
function boardCards(url, cards, path, title) {
  return el(
    'div',
    { className: 'cards' },
    el(
      'ul',
      {},
      cards.map((c, i, all) => boardCard(url, c, i, all))
    ),
    el(
      'button',
      { type: 'button', className: 'plain', onclick: () => addCard(url, path, title) },
      icon('plus'),
      title ? `Add to ${title}` : 'Add a card'
    )
  );
}

let board = null;

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ----------- //
// | addCard | //
// ----------- //
// The dialog to add a card.
function addCard(url, path, title) {
  const problem = el('p', { className: 'error', role: 'alert' }),
    thing = el('input', { id: 'add-thing', autocomplete: 'off', placeholder: 'Type to search' }),
    name = el('input', { id: 'add-name', autocomplete: 'off' });
  thing.setAttribute('list', 'entities');
  thing.onchange = () => {
    const e = board.entities.find(x => x.entity === thing.value);
    if (e && !name.value) name.value = e.name;
  };
  const put = body => changeBoard(url, { op: 'add', path, ...body }, problem);
  show(
    title ? `Add to ${title}` : 'Add a card',
    problem,
    el(
      'form',
      {
        className: 'fields',
        onsubmit: e => {
          e.preventDefault();
          put({ entity: thing.value.trim(), name: name.value.trim() });
        }
      },
      el(
        'div',
        {},
        el('label', { htmlFor: 'add-thing' }, 'A button for'),
        thing,
        el('span', { className: 'hint' }, 'It copies the look of a similar card that is already there.')
      ),
      el('div', {}, el('label', { htmlFor: 'add-name' }, 'Name on the card'), name),
      el('div', { className: 'row' }, el('button', { type: 'submit' }, 'Add it'))
    ),
    el('h3', {}, 'Or pick an idea'),
    el(
      'ul',
      { className: 'suggest' },
      board.ideas.map(i =>
        el(
          'li',
          {},
          el('span', {}, el('b', {}, i.title), el('small', {}, i.about)),
          button('Add', () =>
            yamlForm(i.title, i.about, i.yaml, (yaml, note) => changeBoard(url, { op: 'add', path, yaml }, note))
          )
        )
      )
    ),
    el('h3', {}, 'Or paste YAML'),
    el(
      'div',
      { className: 'row' },
      button('Paste cards', () =>
        yamlForm(
          'Paste cards',
          'One card, or a list of cards. A card starts with type:',
          '',
          (yaml, note) => changeBoard(url, { op: 'add', path, yaml }, note),
          false
        )
      ),
      closer('Cancel')
    )
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------------ //
// | showDashboards | //
// ------------------ //
// The dashboards, or the one that is open.
async function showDashboards() {
  const box = $('dashboards'),
    url = at();
  let list;
  try {
    [list, board] = await Promise.all([api('/api/dashboards'), url ? api('/api/dashboards/' + url) : null]);
  } catch (x) {
    return box.replaceChildren(el('h2', {}, 'Dashboards'), el('p', { className: 'down' }, x.message));
  }
  if (url !== at()) return;
  if (!url)
    return box.replaceChildren(
      el('h2', {}, 'Dashboards'),
      el(
        'p',
        { className: 'lead' },
        "Your Home Assistant dashboards. Change one here, look at what's different, then publish it."
      ),
      list.length
        ? el(
            'div',
            { className: 'plans' },
            list.map(d =>
              el(
                'a',
                { className: 'plan-card', href: '#dashboards/' + d.url },
                el('b', {}, d.title),
                el('small', {}, d.url),
                d.draft
                  ? tag('Draft, not published', 'warn')
                  : d.in_code
                    ? tag('In the code', 'ok')
                    : tag('Only in Home Assistant')
              )
            )
          )
        : el(
            'p',
            {},
            'Home Assistant has no dashboards of its own to edit yet. Make one there under Settings, Dashboards.'
          )
    );
  const mine = list.find(d => d.url === url) || { title: url },
    back = el('p', {}, el('a', { href: '#dashboards' }, 'All dashboards'));
  const fetchIt = () =>
    show(
      'Take over from Home Assistant?',
      el(
        'p',
        {},
        'This replaces the draft with what Home Assistant shows now. Comments in your own file are lost in the draft. Your published file stays in git.'
      ),
      el('p', { className: 'error', role: 'alert', id: 'take-error' }),
      el(
        'div',
        { className: 'row' },
        button('Take over', () => changeBoard(url, { op: 'fetch' }, $('take-error')), ''),
        closer('Cancel')
      )
    );
  const whole = () =>
    yamlForm(
      'The whole dashboard',
      'Paste a full dashboard here, or change this one. It becomes the draft.',
      board.text || '',
      (yaml, note) => changeBoard(url, { op: 'text', yaml }, note),
      false
    );
  if (!board.in_code)
    return box.replaceChildren(
      back,
      el('h2', {}, mine.title),
      el(
        'p',
        { className: 'lead' },
        'This one only lives in Home Assistant. Bring it into the code to change it here. Nothing in Home Assistant changes.'
      ),
      el(
        'div',
        { className: 'row' },
        button(
          'Bring it into the code',
          e => {
            e.target.disabled = true;
            changeBoard(url, { op: 'fetch' });
          },
          ''
        ),
        button('Paste my own YAML', whole)
      )
    );
  const view = board.views[boardView] || board.views[0],
    tips = board.suggest.find(s => s.view === view.path),
    target = view.groups[view.groups.length - 1].path;
  box.replaceChildren(
    ...[
      back,
      el('h2', {}, mine.title),
      board.draft
        ? el(
            'div',
            { className: 'callout warn' },
            el('b', {}, 'This is a draft'),
            `${many(board.changed, 'line')} changed. Home Assistant still shows the old version.`,
            el(
              'div',
              { className: 'row' },
              button('Preview and publish', () => run('publish-dashboard', { dashboard: url }), ''),
              button('Throw the draft away', () => changeBoard(url, { op: 'discard' }))
            )
          )
        : null,
      el(
        'div',
        { className: 'row' },
        button('Edit or paste YAML', whole),
        button('Take over from Home Assistant', fetchIt),
        el('a', { href: board.open, target: '_blank', rel: 'noopener' }, 'Open in Home Assistant')
      ),
      el(
        'div',
        { className: 'chips', role: 'group', ariaLabel: 'View' },
        board.views.map((v, i) =>
          el(
            'button',
            {
              type: 'button',
              ariaPressed: String(v === view),
              onclick: () => {
                boardView = i;
                showDashboards();
              }
            },
            v.title
          )
        )
      ),
      el(
        'div',
        { className: 'cols board' },
        el(
          'div',
          { className: 'part' },
          view.groups.map(g =>
            el('div', {}, g.title ? el('h3', {}, g.title) : null, boardCards(url, g.cards, g.path, ''))
          )
        ),
        el(
          'div',
          { className: 'part' },
          el('h3', {}, 'Suggestions'),
          tips.gone.length
            ? el(
                'p',
                { className: 'down' },
                `Remove or fix: ${tips.gone.join(', ')}. Home Assistant doesn't have ${tips.gone.length === 1 ? 'it' : 'them'} any more.`
              )
            : null,
          tips.add.length
            ? el(
                'ul',
                { className: 'suggest' },
                tips.add.map(s =>
                  el(
                    'li',
                    {},
                    el('span', {}, el('b', {}, s.name), el('small', {}, s.why)),
                    button('Add', () =>
                      yamlForm(s.name, 'It goes at the end. Change it if you like.', s.yaml, (yaml, note) =>
                        changeBoard(url, { op: 'add', path: target, yaml }, note)
                      )
                    )
                  )
                )
              )
            : el('p', { className: 'lead' }, 'Everything in this room is already here.'),
          el('h3', {}, 'Ideas'),
          el(
            'ul',
            { className: 'suggest' },
            board.ideas.map(i =>
              el(
                'li',
                {},
                el('span', {}, el('b', {}, i.title), el('small', {}, i.about)),
                button('Add', () =>
                  yamlForm(i.title, i.about, i.yaml, (yaml, note) =>
                    changeBoard(url, { op: 'add', path: target, yaml }, note)
                  )
                )
              )
            )
          )
        )
      ),
      el(
        'datalist',
        { id: 'entities' },
        board.entities.map(e => el('option', { value: e.entity }, e.name))
      )
    ].filter(Boolean)
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ROADMAP
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //

const PLACES = [
  ['now', 'Doing now'],
  ['next', 'Next'],
  ['later', 'Later'],
  ['idea', 'Ideas'],
  ['done', 'Done']
];

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | savePlan | //
// ------------ //
// Saves one plan. Returns whether it worked.
async function savePlan(plan, note) {
  try {
    showPlans(await api('/api/plans', plan));
    if (dialog.open) dialog.close();
    return true;
  } catch (x) {
    if (note) note.textContent = x.message;
    else alert(x.message);
    return false;
  }
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | planForm | //
// ------------ //
// The dialog to add or change a plan.
function planForm(plan) {
  const title = el('input', { id: 'plan-title', value: plan.title || '', required: true, maxLength: 120 }),
    why = el('textarea', { id: 'plan-why', value: plan.why || '', rows: 3 }),
    problem = el('p', { className: 'error', role: 'alert' });
  const list = el('textarea', { id: 'plan-steps', value: (plan.steps || []).map(s => s.text).join('\n'), rows: 6 }),
    where = el(
      'select',
      { id: 'plan-where' },
      PLACES.map(([v, t]) => el('option', { value: v, selected: v === (plan.status || 'idea') }, t))
    );
  const steps = () => {
    const left = [...(plan.steps || [])];
    return list.value
      .split('\n')
      .map(t => t.trim())
      .filter(Boolean)
      .map(text => {
        const i = left.findIndex(s => s.text === text);
        return { text, done: i >= 0 && left.splice(i, 1)[0].done };
      });
  };
  const form = el(
    'form',
    { className: 'fields' },
    el('div', {}, el('label', { htmlFor: 'plan-title' }, 'Plan'), title),
    el('div', {}, el('label', { htmlFor: 'plan-why' }, 'Notes (optional)'), why),
    el(
      'div',
      {},
      el('label', { htmlFor: 'plan-steps' }, 'Steps, one per line (optional)'),
      list,
      el('small', {}, 'A step like "Delete VM 203" ticks itself once the page sees it.')
    ),
    el('div', {}, el('label', { htmlFor: 'plan-where' }, 'When'), where),
    problem,
    el(
      'div',
      { className: 'row' },
      el('button', { type: 'submit' }, 'Save'),
      closer('Cancel'),
      plan.id
        ? button(
            'Delete',
            e => {
              if (e.target.dataset.sure) savePlan({ id: plan.id, delete: true }, problem);
              else {
                e.target.dataset.sure = 'yes';
                e.target.textContent = 'Really delete it?';
              }
            },
            'danger'
          )
        : null
    )
  );
  form.addEventListener('submit', e => {
    e.preventDefault();
    savePlan({ id: plan.id, title: title.value, why: why.value, status: where.value, steps: steps() }, problem);
  });
  show(plan.id ? 'Change this plan' : 'Add a plan', form);
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | planCard | //
// ------------ //
// One plan on the roadmap.
function planCard(p) {
  const done = p.steps.filter(ticked).length;
  const tick = (s, i) =>
    el(
      'li',
      {},
      el(
        'label',
        {},
        el('input', {
          type: 'checkbox',
          checked: ticked(s),
          disabled: !s.done && ticked(s), // the page sees it, so there is nothing to take back
          onchange: e =>
            savePlan({ ...p, steps: p.steps.map((x, n) => (n === i ? { ...x, done: e.target.checked } : x)) })
        }),
        el('span', {}, s.text, s.seen && s.seen.note && !s.done ? el('small', {}, s.seen.note) : null)
      )
    );
  const ticks = want => p.steps.map((s, i) => (ticked(s) === want ? tick(s, i) : null)).filter(Boolean);
  return el(
    'article',
    { className: 'plan-card' },
    el(
      'div',
      { className: 'row head' },
      el('b', {}, p.title),
      button('Edit', () => planForm(p), 'plain')
    ),
    p.why ? el('p', {}, rich(p.why)) : null,
    done < p.steps.length ? el('ul', { className: 'ticks' }, ticks(false)) : null,
    done
      ? fold('done-' + p.id, `${done} of ${p.steps.length} done`, '', el('ul', { className: 'ticks' }, ticks(true)))
      : null
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------- //
// | showPlans | //
// ------------- //
// The roadmap, by when.
async function showPlans(given) {
  let plans = given;
  try {
    plans = plans || (await api('/api/plans'));
  } catch (x) {
    return $('roadmap').replaceChildren(el('h2', {}, 'Roadmap'), el('p', { className: 'down' }, x.message));
  }
  known.plans = plans;
  const group = ([status, name]) => {
    const list = plans.filter(p => p.status === status);
    return list.length ? [name, status, el('div', { className: 'plans' }, list.map(planCard)), list.length] : null;
  };
  $('roadmap').replaceChildren(
    el(
      'div',
      { className: 'verdict' },
      el('h2', {}, 'Roadmap'),
      button('Add a plan', () => planForm({}), '')
    ),
    ...(plans.length
      ? PLACES.map(group)
          .filter(Boolean)
          .map(([name, status, cards, n]) =>
            !['now', 'next'].includes(status)
              ? fold('plans-' + status, `${name} (${n})`, '', cards)
              : el('div', { className: 'part' }, el('h3', {}, name), cards)
          )
      : [el('p', { className: 'lead' }, 'No plans yet. Add the first one.')])
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// GUIDES
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //

let guides = null;
const SHELVES = [
  ['fix', "Something's wrong", 'triangle-alert'],
  ['do', 'Do a task', 'list-checks'],
  ['how', 'How it works', 'book-open']
];
const guideLink = g => el('a', { className: 'job', href: '#guides/' + g.id }, jobText(g.title, g.about));
const words = x => JSON.stringify(x).toLowerCase();

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------- //
// | guidePart | //
// ------------- //
// One part of a guide: steps, facts, or something to copy.
function guidePart(p) {
  if (p.note) return el('div', { className: 'callout' }, el('span', {}, rich(p.note)));
  const title = p.title ? el('h3', {}, p.title) : null;
  if (p.steps)
    return el(
      'div',
      {},
      title,
      el(
        'ol',
        { className: 'do' },
        p.steps.map((s, i) =>
          el(
            'li',
            {},
            el(
              'label',
              {},
              el('input', { type: 'checkbox', ariaLabel: `Step ${i + 1} done` }),
              el('span', { className: 'n', ariaHidden: 'true' }, String(i + 1)),
              el('span', {}, rich(s.text))
            ),
            s.code ? codeBlock(s.code) : null
          )
        )
      )
    );
  if (p.points)
    return el(
      'div',
      {},
      title,
      el(
        'ul',
        { className: 'plain' },
        p.points.map(t => el('li', {}, rich(t)))
      )
    );
  return el(
    'div',
    {},
    title,
    el(
      'dl',
      { className: 'pairs' },
      p.rows.map(([a, b]) => el('div', {}, el('dt', {}, rich(a)), el('dd', {}, rich(b))))
    )
  );
}

const factList = facts =>
  el(
    'div',
    {},
    facts.map(f => el('details', { className: 'fold' }, el('summary', {}, f.title), el('p', {}, rich(f.text))))
  );

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// -------------- //
// | showGuides | //
// -------------- //
// The guides, or the one that is open.
async function showGuides() {
  const box = $('guides');
  try {
    guides = guides || (await api('/api/guides'));
  } catch (x) {
    return box.replaceChildren(el('h2', {}, 'Guides'), el('p', { className: 'down' }, x.message));
  }
  const id = at(),
    g = guides.guides.find(x => x.id === id),
    back = el('p', {}, el('a', { href: '#guides' }, 'All guides'));
  if (g)
    return box.replaceChildren(
      back,
      el(
        'div',
        { className: 'guide' },
        el('div', {}, el('h2', {}, g.title), el('p', { className: 'lead' }, g.about)),
        g.jobs.map(jobNamed).filter(Boolean).length
          ? el('div', { className: 'doit' }, g.jobs.map(jobNamed).filter(Boolean).map(jobButton))
          : null,
        g.parts.map(guidePart)
      )
    );
  const topics = [...new Set(guides.facts.map(f => f.topic))];
  if (id === 'good-to-know')
    return box.replaceChildren(
      back,
      el(
        'div',
        { className: 'guide' },
        el(
          'div',
          {},
          el('h2', {}, 'Good to know'),
          el('p', { className: 'lead' }, "Things that went wrong once, so they don't again.")
        ),
        topics.map(t => el('div', {}, el('h3', {}, t), factList(guides.facts.filter(f => f.topic === t))))
      )
    );
  const search = el('input', {
      type: 'search',
      id: 'guide-search',
      placeholder: 'Search, like TV or Wi-Fi',
      ariaLabel: 'Search the guides'
    }),
    out = el('div', { className: 'shelves' });
  const fill = () => {
    const want = search.value.toLowerCase().split(/\s+/).filter(Boolean),
      hit = x => want.every(w => words(x).includes(w)),
      found = guides.guides.filter(hit),
      facts = guides.facts.filter(hit);
    out.replaceChildren(
      ...SHELVES.map(([k, name, picture]) => [name, picture, found.filter(x => x.group === k)])
        .filter(([, , l]) => l.length)
        .map(([name, picture, l]) => el('div', {}, el('h3', {}, icon(picture), name), l.map(guideLink))),
      ...(want.length
        ? facts.length
          ? [el('div', {}, el('h3', {}, icon('lightbulb'), 'Good to know'), factList(facts))]
          : []
        : [
            el(
              'div',
              {},
              el('h3', {}, icon('lightbulb'), 'Good to know'),
              topics.map(t =>
                el(
                  'a',
                  { className: 'job', href: '#guides/good-to-know' },
                  jobText(t, many(guides.facts.filter(f => f.topic === t).length, 'tip'))
                )
              )
            )
          ]),
      ...(want.length && !found.length && !facts.length
        ? [el('p', { className: 'lead' }, 'Nothing found. Try one word.')]
        : [])
    );
  };
  search.oninput = fill;
  fill();
  box.replaceChildren(el('h2', {}, 'Guides'), search, out);
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// CODE
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //

const origin = f => (f.local ? tag('Local') : null);
// Comments, texts and the words of the language, so a file reads more easily.
const colored = text =>
  [
    ...text.matchAll(
      /("(?:[^"\\\n]|\\.)*")|((?:#|\/\/).*)|\b(terraform|provider|resource|module|locals|import|variable|lifecycle|for_each|source)\b|[^"#/\w]+|\w+|./g
    )
  ].map(([all, quoted, comment, word]) =>
    quoted
      ? el('span', { className: 'quoted' }, all)
      : comment
        ? el('span', { className: 'comment' }, all)
        : word
          ? el('b', {}, all)
          : all
  );

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | editFile | //
// ------------ //
// The open file, ready to type in. The server reads along, so what it says
// here is what the preview would say. What was typed stays until it is saved
// or canceled, also on another tab.
let draft = null;
function editFile(box, f) {
  const mine = draft,
    input = el('textarea', { className: 'source', spellcheck: false, ariaLabel: f.path, value: mine.text }),
    said = el('span', { className: 'said', role: 'status' }),
    go = button('Preview', null, ''),
    add = button('Add an entry', null, 'quiet', { hidden: true }),
    changed = () => mine.text !== f.text;
  mine.was ??= f.text;
  let asked = 0,
    timer;
  input.setAttribute('autocapitalize', 'off');
  const see = line =>
    scrollTo(
      0,
      scrollY + input.getBoundingClientRect().top + (input.offsetHeight * (line - 1)) / input.rows - innerHeight / 3
    );
  const tell = (text, look = '', line = 0) => {
    said.className = 'said ' + look;
    said.replaceChildren(
      line
        ? button(
            text,
            () => {
              const lines = input.value.split('\n'),
                start = lines.slice(0, line - 1).join('\n').length + (line > 1);
              input.focus({ preventScroll: true });
              input.setSelectionRange(start, start + (lines[line - 1] || '').length);
              see(line);
            },
            'plain'
          )
        : text
    );
  };
  const check = async () => {
    const turn = ++asked;
    try {
      const x = await api('/api/code', { file: f.path, text: mine.text });
      if (turn !== asked) return;
      go.disabled = !!x.error || !changed();
      if (x.error) tell(x.error, 'error', x.line);
      else tell(changed() ? 'Looks right' : 'No changes yet', changed() ? 'fine' : '');
    } catch (x) {
      if (turn === asked) tell(x.message, 'error');
    }
  };
  const fit = () => {
    input.rows = input.value.split('\n').length + 1;
  };
  input.oninput = () => {
    mine.text = input.value;
    asked += 1; // an answer about the text before is no use now
    go.disabled = true;
    tell('Checking…');
    fit();
    clearTimeout(timer);
    timer = setTimeout(check, 350);
  };
  go.onclick = async () => {
    const job = jobNamed(f.job),
      turn = ++watching,
      values = f.job === 'edit-code' ? { file: f.path, mark: mine.mark, text: mine.text } : { text: mine.text };
    if (!job) return tell('This can not be changed right now', 'error');
    go.disabled = input.readOnly = true;
    go.textContent = 'Working it out…';
    try {
      const p = await workOut(job, values, turn);
      if (p) {
        mine.sent = true;
        showPreview(job, p, () => dialog.close());
      }
      tell('Looks right', 'fine');
    } catch (x) {
      tell(x.message, 'error', Number((x.message.match(/^Line (\d+)/) || [])[1] || 0));
    }
    go.disabled = input.readOnly = false;
    go.textContent = 'Preview';
  };
  box.replaceChildren(
    el('p', {}, el('a', { href: '#code' }, 'All files')),
    el('h2', {}, f.path),
    el('p', { className: 'lead' }, tag('Local'), ' ' + f.about),
    el(
      'div',
      { className: 'row editing' },
      go,
      button('Cancel', () => {
        if (changed() && !confirm('Throw away what you typed?')) return;
        draft = null;
        showCode();
      }),
      add,
      said
    ),
    el('div', { className: 'typing' }, input)
  );
  // Without suggestions it is still a good editor, so a failure says nothing.
  suggest(input, f.path, see).then(
    more => {
      add.hidden = !more;
      add.onclick = more;
    },
    () => {}
  );
  fit();
  go.parentNode.style.top = document.querySelector('.bar').offsetHeight + 'px'; // stays in view below the tabs
  go.disabled = true;
  input.setSelectionRange(0, 0);
  input.focus({ preventScroll: true });
  check();
}
addEventListener('beforeunload', e => {
  if (draft && draft.text !== draft.was) e.preventDefault();
});

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | showCode | //
// ------------ //
// The OpenTofu files, and the one that is open.
async function showCode() {
  const box = $('code');
  let c;
  try {
    c = await api('/api/code');
  } catch (x) {
    return box.replaceChildren(el('h2', {}, 'Code'), el('p', { className: 'down' }, x.message));
  }
  const f = c.files.find(x => x.path === location.hash.slice(6));
  if (f) {
    if (draft && draft.path === f.path && f.job) {
      draft.mark ??= f.mark;
      if (draft.mark === f.mark || !draft.sent) return editFile(box, f);
      draft = null; // it was saved
    }
    const text = el('pre', { className: 'source', tabIndex: 0 }, f.path.endsWith('.json') ? f.text : colored(f.text));
    return box.replaceChildren(
      el('p', {}, el('a', { href: '#code' }, 'All files')),
      el('h2', {}, f.path),
      el('p', { className: 'lead' }, f.local ? tag('Local') : tag('Public'), ' ' + f.about),
      f.job
        ? el(
            'div',
            { className: 'row' },
            button(
              'Edit',
              () => {
                draft = { path: f.path, mark: f.mark, text: f.text };
                editFile(box, f);
              },
              ''
            )
          )
        : f.local
          ? null
          : el('p', { className: 'hint' }, 'The same for everyone, so an update would undo a change made here.'),
      text
    );
  }
  box.replaceChildren(
    el('h2', {}, 'Code'),
    el(
      'p',
      { className: 'lead' },
      'What your home should look like. OpenTofu, and the jobs for Omada and Home Assistant, compare these files with the real thing and change only what differs.'
    ),
    el(
      'p',
      { className: 'lead' },
      tag('Local'),
      ' files are only yours, and most can be edited here. The others come from GitHub, and updates replace them.'
    ),
    el(
      'div',
      { className: 'shelves' },
      Object.entries(c.folders)
        .map(([k, name]) => [name, c.files.filter(x => x.folder === k).sort((a, b) => b.local - a.local)])
        .filter(([, l]) => l.length)
        .map(([name, l]) =>
          el(
            'div',
            {},
            el('h3', {}, name),
            l.map(x =>
              el(
                'a',
                { className: 'job file', href: '#code/' + x.path },
                icon('file-text'),
                jobText(x.path.split('/').slice(1).join('/'), x.about),
                origin(x)
              )
            )
          )
        )
    )
  );
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// WHICH ONE TO SHOW
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //

const SHOW = {
  dashboards: showDashboards,
  roadmap: () => showPlans(),
  guides: showGuides,
  code: showCode,
  network: async () => {
    await Promise.all([$('rules') && showRules(), $('airwaves') && showWifi(), $('access') && showAccess()]);
  }
};
// The Reserve buttons in the list of addresses.
addEventListener('click', e => {
  const b = e.target.closest('[data-keep]');
  if (b) run('keep-address', { container: b.dataset.keep });
});
const showMore = () => (SHOW[document.body.dataset.view] || (() => {}))();
addEventListener('hashchange', showMore);
addEventListener('changed', showMore);
ready.then(showMore);
