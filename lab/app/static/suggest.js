// SPDX-License-Identifier: AGPL-3.0-or-later
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
//
//   suggest.js
//
//   Version:   1.0.0
//   Author:    Joshua Miller
//   Created:   2026-12-31
//   Updated:   2026-12-31
//
//   Purpose:   Fills in what the page knows while a file is edited under
//              Code: new entries, names of settings and their values. The
//              server says what it knows (words.py); this finds out where
//              the cursor is and shows the list.
//
//   CHANGELOG
//   | Version | Date       | Author        | Description                    |
//   |---------|------------|---------------|--------------------------------|
//   | 1.0.0   | 2026-12-31 | Joshua Miller | First version.                 |
//
// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //

const HERE = '$0'; // where typing goes on after something was filled in

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ------------ //
// | inBraces | //
// ------------ //
// Where the cursor is in JSON: a name or a value, of what, and the part that
// is typed already. Comments are allowed, for Tailscale's file.
function inBraces(text, at) {
  const stack = [{ open: '', name: '' }];
  let start = -1,
    word = '',
    end = 0; // of what stands before the cursor, without comments
  for (const m of text
    .slice(0, at)
    .matchAll(/\/\/[^\n]*|\/\*[^]*?(?:\*\/|$)|"(?:[^"\\\n]|\\.)*("?)|[{}[\]:,]|[^\s{}[\]:,"/]+|\//g)) {
    const [part, closed] = m,
      top = stack[stack.length - 1],
      last = m.index + part.length === at;
    if (part.startsWith('//') || part.startsWith('/*')) {
      if (last) return null; // in a comment
      continue;
    }
    start = -1;
    if (part[0] === '"') {
      if (last && (part.length === 1 || !closed)) start = m.index;
      else {
        word = part.slice(1, -1);
        if (top.value) top.value = 'done';
      }
    } else if (part === ':') [top.name, top.value] = [word, true];
    else if (part === ',') top.value = false;
    else if (part === '{' || part === '[') stack.push({ open: part, name: '' });
    else if (part === '}' || part === ']') {
      if (stack.length > 1) stack.pop();
      if (stack[stack.length - 1].value) stack[stack.length - 1].value = 'done';
    } else if (last) start = m.index;
    else if (top.value) top.value = 'done';
    if (start < 0) end = m.index + part.length;
  }
  const top = stack[stack.length - 1],
    naming = top.open === '{' && top.value !== true, // behind a finished value comes the next name
    named = stack.slice(0, naming ? -1 : undefined).filter(x => x.name);
  if (!top.open) return null;
  return {
    what: naming ? 'name' : 'value',
    end,
    of: named.length ? named[named.length - 1].name : '',
    depth: stack.length - 1,
    from: start < 0 ? at : start,
    typed: start < 0 ? '' : text.slice(start, at).replace(/^"/, '')
  };
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ---------- //
// | inLine | //
// ---------- //
// The same for OpenTofu and YAML, where one line is enough to know.
function inLine(text, at, yaml) {
  const line = text.slice(text.lastIndexOf('\n', at - 1) + 1, at),
    before = text.slice(0, at - line.length),
    spot = (what, of, typed) => ({ what, of, typed, depth: /^\s/.test(line) ? 2 : 1, from: at - typed.length });
  let m;
  if (/^\s*(#|\/\/)/.test(line)) return null;
  if (yaml) {
    if ((m = line.match(/^[\s-]*[\w-]+:\s+(["']?)([\w.]*)$/) || line.match(/^\s*-\s+(["']?)(\w+\.\w*)$/)))
      return spot('value', '*', m[2]);
    return (m = line.match(/^[\s-]*(\w*)$/)) ? spot('name', '', m[1]) : null;
  }
  if ((m = line.match(/^\s+(\w+)\s*=\s*([^\s#]*)$/))) return spot('value', m[1], m[2]);
  if ((m = line.match(/^(\s*)(\w*)$/))) {
    const kind = [...before.matchAll(/^(?:resource "(\w+)"|\})/gm)].pop();
    return spot('name', (m[1] && kind && kind[1]) || '', m[2]);
  }
  return null;
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ----------- //
// | offered | //
// ----------- //
// What fits at the cursor: [{ show, about, text, from, to, ... }].
function offered(file, text, at, words) {
  const json = /\.(hu)?json$/.test(file),
    spot = json ? inBraces(text, at) : inLine(text, at, !file.endsWith('.tf'));
  if (!spot) return [];
  let rows;
  const top = json ? spot.depth === 1 && words.by_name : file.endsWith('.tf') && spot.depth === 1;
  if (spot.what === 'name' && top)
    rows = words.entries.map(x => ({ show: x.name, about: '', text: x.text.trimStart(), whole: true }));
  else if (spot.what === 'name')
    rows = (words.keys[json && words.by_name && spot.depth === 2 ? '' : spot.of] || []).map(k => ({
      show: k,
      about: '',
      text: json ? `"${k}": ` : file.endsWith('.tf') ? `${k} = ` : `${k}: `
    }));
  else
    rows = (words.values[spot.of] || []).map(([v, about]) => ({
      show: String(v),
      about,
      text: json ? JSON.stringify(v) : String(v)
    }));
  const typed = spot.typed.toLowerCase().replace(/^"/, ''),
    rank = r => {
      const show = r.show.toLowerCase().replace(/^"/, '');
      return show.startsWith(typed)
        ? 0
        : `${show} ${r.about} ${r.whole ? r.text : ''}`.toLowerCase().includes(typed)
          ? 1
          : 2;
    };
  // What is behind the cursor belongs to the same word, up to its closing quote.
  const rest = text.slice(at).match(json ? (text[spot.from] === '"' ? /^[^"\n:,{}[\]]*"/ : /^[\w.-]*/) : /^[\w.-]*"?/),
    to = at + (rest ? rest[0].length : 0);
  return rows
    .filter(r => rank(r) < 2 && r.text !== text.slice(spot.from, to))
    .sort((a, b) => rank(a) - rank(b))
    .slice(0, 50)
    .map(r => ({ ...r, from: spot.from, to, end: spot.end, json, name: spot.what === 'name' }));
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// -------- //
// | fill | //
// -------- //
// The text to put in, with the commas JSON needs around it: { from, to, text }.
function fill(text, r) {
  let { from, to, text: put } = r;
  if (r.json && r.name) {
    const before = text.slice(0, r.end),
      after = text.slice(to);
    if (!/[{,]$/.test(before)) {
      // the entry before this one still needs its comma
      put = ',' + (text.slice(before.length, from) || '\n') + put;
      from = before.length;
    }
    if (/^\s*:/.test(after)) put = put.replace(/: $/, ''); // only the name was changed
    if (r.whole && /^\s*"/.test(after)) put += ',';
  }
  return { from, to, text: put };
}

// ::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::::: //
// ----------- //
// | suggest | //
// ----------- //
// Adds the list to a text box. Arrows pick, Enter or Tab fills in, Escape
// closes, and Ctrl+Space opens it without typing. Gives back a button for
// new entries, or nothing.
async function suggest(input, file, see) {
  const words = await api('/api/words', { file });
  const list = el('ul', {
    className: 'suggest',
    id: 'suggest',
    role: 'listbox',
    hidden: true,
    ariaLabel: 'Suggestions'
  });
  let rows = [],
    at = 0;
  input.after(list);
  for (const [k, v] of [
    ['aria-autocomplete', 'list'],
    ['aria-controls', 'suggest']
  ])
    input.setAttribute(k, v);
  const close = () => {
    list.hidden = true;
    input.removeAttribute('aria-activedescendant');
  };
  const pick = i => {
    at = (i + rows.length) % rows.length;
    [...list.children].forEach((x, n) => x.setAttribute('aria-selected', String(n === at)));
    list.children[at].scrollIntoView({ block: 'nearest', behavior: 'instant' });
    input.setAttribute('aria-activedescendant', 'suggest-' + at);
  };
  const put = r => {
    const { from, to, text } = fill(input.value, r),
      stop = text.indexOf(HERE);
    close();
    input.focus({ preventScroll: true });
    input.setSelectionRange(from, to);
    // This way the browser's own undo still works.
    if (!document.execCommand('insertText', false, text.replace(HERE, ''))) {
      input.setRangeText(text.replace(HERE, ''), from, to, 'end');
      input.dispatchEvent(new Event('input'));
    }
    close();
    if (stop >= 0) input.setSelectionRange(from + stop, from + stop);
    if (r.whole) see(input.value.slice(0, input.selectionStart).split('\n').length);
    else if (r.name) open(); // its values come next
  };
  const draw = (found, x, y) => {
    rows = found;
    if (!rows.length) return close();
    list.replaceChildren(
      ...rows.map((r, i) =>
        el(
          'li',
          {
            id: 'suggest-' + i,
            role: 'option',
            onpointerdown: e => e.preventDefault(), // the text box keeps the cursor
            onclick: () => put(r)
          },
          r.show,
          r.about ? el('small', {}, r.about) : null
        )
      )
    );
    list.hidden = false;
    list.style.left = Math.max(0, Math.min(x, input.offsetWidth - list.offsetWidth)) + input.offsetLeft + 'px';
    list.style.top = y + input.offsetTop + 'px';
    pick(0);
  };
  const open = () => {
    const lines = input.value.slice(0, input.selectionStart).split('\n'),
      look = getComputedStyle(input),
      pen = document.createElement('canvas').getContext('2d');
    pen.font = `${look.fontSize} ${look.fontFamily}`;
    draw(
      offered(file, input.value, input.selectionStart, words),
      parseFloat(look.paddingLeft) + pen.measureText(lines[lines.length - 1]).width - input.scrollLeft,
      parseFloat(look.paddingTop) + lines.length * parseFloat(look.lineHeight) + 4
    );
  };
  input.addEventListener('input', e => {
    const typed = input.value.slice(0, input.selectionStart);
    // Only after a letter, an opening quote or a space behind : or =, so Enter still makes a line.
    if (e.inputType && e.inputType.startsWith('insert') && /(?:[\w.:"-]|[:=] )$/.test(typed)) open();
    else close();
  });
  input.addEventListener('keydown', e => {
    if (e.key === ' ' && e.ctrlKey) {
      e.preventDefault();
      return open();
    }
    if (list.hidden) return;
    const act = {
      ArrowDown: () => pick(at + 1),
      ArrowUp: () => pick(at - 1),
      Enter: () => put(rows[at]),
      Tab: () => put(rows[at]),
      Escape: close
    }[e.key];
    if (act) {
      e.preventDefault();
      act();
    } else if (['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) close();
  });
  input.addEventListener('blur', close);
  if (!words.entries.length) return null;
  return () => {
    const text = input.value,
      json = file.endsWith('json'),
      end = json ? text.lastIndexOf('}') : text.trimEnd().length;
    if (json && end < 0) return;
    const from = text.slice(0, end).trimEnd().length,
      found = words.entries.map(x => ({
        show: x.name,
        about: '',
        text: json ? x.text + '\n' : '\n\n' + x.text + '\n',
        whole: true,
        name: true,
        json,
        from,
        end: from,
        to: json ? end : text.length
      }));
    if (json) for (const r of found) if (text[from - 1] === '{') r.text = '\n  ' + r.text.trimStart();
    if (found.length === 1) put(found[0]);
    else {
      input.focus({ preventScroll: true });
      draw(found, 0, Math.max(8, 170 - input.getBoundingClientRect().top));
    }
  };
}
