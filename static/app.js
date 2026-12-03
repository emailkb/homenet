'use strict';
/* homenet terminal front end.
   Data arrives over Server-Sent Events (/api/stream); nothing polls. All DOM is built with h()/s();
   nothing from the network is ever parsed as HTML. Re-rendering never steals focus from an input,
   never replaces a button mid-click, and pauses while you are selecting text. */

const DEMO = new URLSearchParams(location.search).has('demo');   // /?demo=1 runs on invented data
const ui = { sort: { key: 'ip', dir: 1 }, filter: 'all', q: '', confirm: null, editing: null };
let data = null, prev = null, queries = [];
let conn = 'connecting';                 // connecting | live | down
let pendingRender = false, pointerDown = false;
let frozenQueries = null, frozenOrder = null, lastOrder = [];
const agg = { down: [], up: [] };        // total traffic history, built while the page is open
const logLines = [];                     // client-side session log
let lastVersion = 0, lastStates = '', lastErrs = '|';

// ---------- DOM helpers ----------
function apply(el, attrs, kids) {
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat(Infinity)) {
    if (kid == null || kid === false) continue;
    el.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const h = (tag, attrs, ...kids) => apply(document.createElement(tag), attrs, kids);
const s = (tag, attrs, ...kids) => apply(document.createElementNS('http://www.w3.org/2000/svg', tag), attrs, kids);
const $ = id => document.getElementById(id);
const mount = (id, ...kids) => { $(id).replaceChildren(...kids.flat(Infinity).filter(Boolean)); };
const fill = (id, ...kids) => mount(id, ...kids);
const setText = (id, t) => { const el = $(id); if (el && el.textContent !== t) el.textContent = t; };

// ---------- formatting ----------
const rate = kb => kb >= 1024 ? `${(kb / 1024).toFixed(1)} MB/s` : `${kb} KB/s`;
const hhmmss = d => d.toLocaleTimeString([], { hour12: false });
const clock = iso => iso ? hhmmss(new Date(iso)) : '--:--:--';
const dayTime = iso => iso ? new Date(iso).toLocaleString([], { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false }) : '-';
const ipNum = ip => ip.split('.').reduce((a, b) => a * 256 + (+b || 0), 0);
const needsName = d => /^(android|network device|unknown)$/i.test(d.name) || d.name === d.mac;
const total = d => d.down + d.up;
const plural = (n, a, b) => n === 1 ? a : b;
const SPARK = '▁▂▃▄▅▆▇█';
function blocks(arr, width) {
  const a = (arr || []).slice(-width);
  while (a.length < width) a.unshift(0);
  const max = Math.max(1, ...a);
  return a.map(v => v <= 0 ? '▁' : SPARK[Math.min(7, Math.ceil(v / max * 7))]).join('');
}
const bar = (frac, w) => { const n = Math.max(0, Math.min(w, Math.round(frac * w))); return '█'.repeat(n) + '░'.repeat(w - n); };
const prompt = (cmd, extra) => h('div', { class: 'prompt' }, h('span', { class: 'ps' }, 'kb@homenet'), h('span', { class: 'ps' }, ':~$ '), h('span', { class: 'cmd' }, cmd), extra);

// ---------- actions ----------
async function act(path, body) {
  if (DEMO) { logLine(`demo: ${path} not sent, nothing changed`, 'warnl'); renderLog(); setConfirm(null); ui.editing = null; toast('demo mode: nothing was changed'); return; }
  try {
    const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Homenet': '1' }, body: JSON.stringify(body || {}) });
    if (!r.ok) { const e = await r.json().catch(() => ({})); throw new Error(typeof e.detail === 'string' ? e.detail : r.statusText); }
    setConfirm(null); ui.editing = null;
    logLine(`ok  POST ${path}`, 'joined');
    renderLog();   // the fresh state arrives over the stream by itself
  } catch (e) { logLine(`err POST ${path}: ${e.message}`, 'err'); renderLog(); toast(e.message); }
}
function setConfirm(key) {
  ui.confirm = key;
  // Freeze what is on screen while a confirmation is open, so the button cannot move under the pointer.
  frozenQueries = key && key.startsWith('dom:') ? queries.slice() : null;
  frozenOrder = key && key.startsWith('block:') ? lastOrder.slice() : null;
}
let toastTimer;
function toast(msg) {
  const t = $('toast');
  t.textContent = msg.startsWith('demo') ? msg : `error: ${msg}`; t.hidden = false;
  t.classList.toggle('info', msg.startsWith('demo'));
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.hidden = true; }, 5000);
}
function logLine(text, cls) {
  logLines.push({ t: new Date().toISOString(), text, cls: cls || '' });
  if (logLines.length > 14) logLines.shift();
}

// ---------- top bar: ticking clock and data age ----------
function badgeState() {
  if (!data) return ['snap', 'CONNECTING'];
  const src = data.source;
  if (src.demo) return ['snap', 'DEMO'];
  if (conn !== 'live') return ['err', 'RECONNECTING'];
  if (src.deco === 'idle') return ['snap','DECO IDLE'];
  if (src.deco === 'stale' || src.deco === 'cached') return ['snap','LAST READING'];
  if (src.deco === 'error') return ['err','DECO ERROR'];
  const age = (Date.now() - new Date(src.deco_data_at || src.updated)) / 1000;
  if (age > 30) return ['err', 'STALE'];
  if (src.deco === 'live') return ['live', 'LIVE'];
  if (src.deco === 'error') return ['err', 'DECO ERROR'];
  return ['snap', 'SNAPSHOT'];
}
function tick() {     // runs every second; touches only text, never rebuilds sections
  const now = hhmmss(new Date());
  setText('clock', now); setText('sb-clock', now);
  if (!data) return;
  const src = data.source;
  const [cls, label] = badgeState();
  const badge = $('badge');
  if (badge && badge.dataset.state !== label) {
    badge.dataset.state = label; badge.className = `badge ${cls}`;
    badge.replaceChildren(h('i', { class: 'beat' }), label);
  }
  const age = Math.max(0, Math.round((Date.now() - new Date(src.deco_data_at || src.updated)) / 1000));
  let t = src.demo ? 'invented data, generated in this browser' : src.deco === 'live' ? `data ${age}s old · poll ${src.poll_ms} ms` : `snapshot from ${dayTime(src.snapshot_at)}, not live`;
  if (src.deco === 'live' && src.deco_error) t += ' · deco slow, showing last good data';
  if (['idle','cached','stale','error'].includes(src.deco)) t = `Deco ${src.deco} · last observation ${dayTime(src.deco_data_at || src.snapshot_at)} · not live`;
  if (src.pihole === 'live' && src.pihole_error) t += ' · pi-hole slow, showing last good data';
  if (pendingRender) t += ' · paused while you select or click';
  setText('age', t); setText('sb-age', src.demo ? 'demo data' : src.deco === 'live' ? `${age}s old` : 'snapshot');
}
function renderMasthead() {
  mount('masthead',
    h('div', { class: 'wordmark' }, 'HOMENET', h('small', {}, 'deco + pi-hole monitor')),
    h('div', { class: 'topright' }, h('span', { id: 'badge', class: 'badge' }), h('span', { id: 'age', class: 'dim age' }), h('span', { id: 'clock', class: 'clock' })));
  tick();
}

// ---------- hero, panes ----------
function topology() {
  const nodes = data.nodes;
  const gw = nodes.find(n => n.role === 'gateway' || n.role === 'master') || nodes[0];
  const others = nodes.filter(n => n !== gw);
  const up = data.internet_up;
  const wan = up === false ? h('span', { class: 'bad' }, 'DOWN') : up === true ? h('span', { class: 'ok' }, 'UP') : h('span', { class: 'dim' }, '?? ');
  if (!gw) return h('div', {class:'pane'}, h('div',{class:'t'},'topology'), 'No mesh sample yet.');
  const w = Math.max(...nodes.map(n => n.name.length), 4);
  const cnt = n => { const c = data.devices.filter(d => d.node === n.name && d.online).length; return c ? `  ${c} ${plural(c, 'client', 'clients')}` : ''; };
  const st = n => n.online === false ? h('span', { class: 'bad' }, '  OFFLINE') : null;
  const lines = [
    ['net ', wan, ' ══ ', h('b', {}, gw.name.padEnd(w)), h('span', { class: 'dim' }, `  ${(gw.ip || '').padEnd(15)}`), st(gw), cnt(gw), '\n'],
    ...others.map((n, i) => ['        ', i === others.length - 1 ? '└─ ' : '├─ ', h('b', {}, n.name.padEnd(w)), h('span', { class: 'dim' }, `  ${(n.ip || '').padEnd(15)}`), st(n), cnt(n), '\n']),
  ];
  const slow = !data.devices.some(d => d.node);
  return h('div', { class: 'pane' }, h('div', { class: 't' }, 'topology'), h('pre', {}, ...lines.flat()),
    slow && data.source.deco === 'live' ? h('div', { class: 'dim', style: 'margin-top:8px' }, 'per-node client counts load about a minute after start') : null,
    !slow ? null : data.source.deco !== 'live' ? h('div', { class: 'dim', style: 'margin-top:8px' }, 'snapshot: node details and client counts need the live Deco') : null);
}

function renderHero() {
  const online = data.devices.filter(d => d.online);
  const busy = [...online].sort((a, b) => total(b) - total(a))[0];
  const ph = data.pihole;
  let second, alert = false;
  if (data.internet_up === false) { second = 'The internet is down.'; alert = true; }
  else if (ph && ph.blocking !== 'enabled') { second = 'Pi-hole blocking is paused.'; alert = true; }
  else if (ph) second = `Pi-hole blocked ${Math.round(ph.percent)}% of the last 24 h of queries.`;
  else if (busy && total(busy) >= 20) second = `${busy.name} is the busiest right now.`;
  else second = 'The network is quiet.';

  const out = [];
  const moving = online.filter(d => total(d) > 0);
  if (moving.length) out.push(`${moving.map(d => d.name).slice(0, 3).join(', ')} ${moving.length === 1 ? 'is' : 'are'} moving data.`);
  const unnamed = online.filter(needsName);
  if (unnamed.length) out.push(`${unnamed.length} generic ${plural(unnamed.length, 'name', 'names')}: ${unnamed.map(d => d.name).join(', ')}. Rename ${plural(unnamed.length, 'it', 'them')} to keep track.`);
  const rnd = online.filter(d => d.randomized).length;
  if (rnd) out.push(`${rnd} of ${online.length} use a randomised MAC (typical for phones; the address can change).`);

  mount('hero',
    h('div', {},
      prompt('homenet status'),
      h('h1', {}, data.source.deco === 'live' || data.source.demo ? `${online.length} ${plural(online.length, 'device', 'devices')} online.` : 'Mesh data is not live.', h('span', { class: `second${alert ? ' alert' : ''}` }, data.source.deco === 'live' || data.source.demo || ph ? (data.source.deco !== 'live' && !data.source.demo && ph ? `Pi-hole blocking: ${ph.blocking}.` : second) : 'Waiting for a fresh Deco reading.')),
      (data.source.deco === 'live' || data.source.demo ? out : []).map(t => h('p', { class: 'out' }, t))),
    topology());
}

function renderPanels() {
  const t = data.totals, ph = data.pihole;
  const sp = arr => h('span', { class: `spark${arr.every(v => v === 0) ? ' flat' : ''}` }, blocks(arr, 24));
  const bands = Object.entries(t.bands).sort();
  const maxBand = Math.max(1, ...bands.map(([, n]) => n));

  mount('panels',
    h('div', { class: 'pane' }, h('div', { class: 't' }, 'bandwidth'),
      h('div', { class: 'kv' }, h('span', { class: 'k' }, 'down'), sp(agg.down), h('span', { class: 'v' }, rate(t.down)),
                                h('span', { class: 'k' }, 'up  '), sp(agg.up), h('span', { class: 'v' }, rate(t.up))),
      h('div', { class: 'dim', style: 'margin-top:8px;font-size:12px' }, `last ${agg.down.length} updates, kept while this page is open`)),
    h('div', { class: 'pane' }, h('div', { class: 't' }, 'radio'),
      bands.length ? h('pre', {}, ...bands.flatMap(([k, n]) => [k === 'wired' ? 'cable  ' : `${k.replace('G', ' GHz')}`.padEnd(8), h('span', { class: 'ok' }, bar(n / maxBand, 14)), ` ${String(n).padStart(2)}\n`])) : h('div', { class: 'dim' }, 'no clients')),
    h('div', { class: 'pane' }, h('div', { class: 't' }, 'pi-hole'),
      ph ? h('pre', {}, 'blocked ', h('span', { class: 'bad' }, bar(ph.total ? ph.blocked / ph.total : 0, 14)), ` ${Math.round(ph.percent)}%\n`,
            h('span', { class: 'dim' }, `${ph.blocked.toLocaleString()} of ${ph.total.toLocaleString()} in 24 h\n${ph.gravity.toLocaleString()} domains on the list`))
         : h('div', {}, h('span', { class: 'warn' }, data.source.pihole === 'error' ? 'login problem' : 'not connected'), h('div', { class: 'dim' }, 'see the pi-hole section below'))));
}

// ---------- devices ----------
const FILTERS = [
  ['all', 'all', () => true],
  ['moving', 'moving', d => total(d) > 0],
  ['2g', '2.4ghz', d => d.band === '2.4G'],
  ['random', 'random-mac', d => d.randomized],
  ['name', 'unnamed', needsName],
  ['blocked', 'blocked', d => d.blocked],
];
const SORTS = {
  name: d => d.name.toLowerCase(), ip: d => ipNum(d.ip), band: d => d.band,
  traffic: d => total(d), dns: d => d.dns ? d.dns.queries : -1, seen: d => d.first_seen || '',
};

function deviceRow(d, live, showDns) {
  const t = total(d);
  const tags = [];
  if (d.blocked) tags.push(h('span', { class: 'bad' }, 'BLOCKED'));
  if (needsName(d)) tags.push(h('span', { class: 'warn' }, 'unnamed'));
  if (d.randomized) tags.push('random-mac');
  if (d.node) tags.push(d.node);
  if (!d.online) tags.push('offline');
  const sep = tags.flatMap((x, i) => i ? [' · ', x] : [x]);

  const editing = ui.editing === d.mac;
  const nameCell = editing
    ? h('input', { class: 'rn', value: d.name, maxlength: 48, id: 'rename-input',
        onkeydown: e => { if (e.key === 'Enter') act(`/api/devices/${encodeURIComponent(d.mac)}/rename`, { name: e.target.value }); if (e.key === 'Escape') { ui.editing = null; renderDevices(); } } })
    : h('span', { class: 'nm' }, d.name);

  const lock = live ? null : 'connect the Deco first (see pi-hole section for setup)';
  const confirming = ui.confirm === `block:${d.mac}`;
  const q = encodeURIComponent(d.mac);
  const actions = editing
    ? [h('button', { class: 'btn solid', onclick: () => act(`/api/devices/${q}/rename`, { name: $('rename-input').value }) }, '[ save ]'),
       h('button', { class: 'btn', onclick: () => { ui.editing = null; renderDevices(); } }, '[ esc ]')]
    : [h('button', { class: 'btn', disabled: !live, title: lock, onclick: () => { ui.editing = d.mac; renderDevices(); setTimeout(() => $('rename-input')?.select(), 0); } }, '[ rename ]'),
       d.blocked
         ? h('button', { class: 'btn', disabled: !live, title: lock, onclick: () => act(`/api/devices/${q}/unblock`) }, '[ unblock ]')
         : confirming
           ? h('span', {}, h('span', { class: 'bad' }, 'cut off? '), h('button', { class: 'btn solid danger', onclick: () => act(`/api/devices/${q}/block`) }, '[ y ]'), h('button', { class: 'btn', onclick: () => { setConfirm(null); renderDevices(); } }, '[ n ]'))
           : h('button', { class: 'btn danger', disabled: !live, title: lock, onclick: () => { setConfirm(`block:${d.mac}`); renderDevices(); } }, '[ block ]')];

  return h('tr', { class: d.blocked ? 'blocked' : '' },
    h('td', { class: 'mk' }, t > 0 ? '▌' : ''),
    h('td', {}, nameCell, h('span', { class: 'tags' }, sep)),
    h('td', {}, d.ip),
    h('td', { class: 'hide-s' }, d.band === 'wired' ? 'cable' : d.band.replace('G', ' GHz')),
    h('td', {}, h('span', { class: `spark${t ? '' : ' flat'}` }, blocks(d.history, 14)), h('span', { class: `rate${t ? '' : ' idle'}` }, t ? `${rate(d.down)}` : 'idle')),
    showDns ? h('td', { class: 'hide-s' }, d.dns ? `${d.dns.queries.toLocaleString()} q · ${d.dns.queries ? Math.round(d.dns.blocked / d.dns.queries * 100) : 0}%` : '-') : null,
    h('td', { class: 'hide-s dim' }, dayTime(d.first_seen)),
    h('td', { class: 'act' }, actions));
}

function renderDevices() {
  if (!data) return;
  if (!$('devhost')) {      // build the frame once, so the search box keeps focus and your typing
    mount('devices', h('div', { id: 'dev-prompt' }),
      h('div', { class: 'tools' }, h('div', { class: 'filters', id: 'dev-filters' }),
        h('label', { class: 'grep' }, 'grep:', h('input', { type: 'text', placeholder: 'name, ip or mac', value: ui.q, id: 'dev-search', autocomplete: 'off', spellcheck: 'false',
          oninput: e => { ui.q = e.target.value; renderDevices(); } }))),
      h('div', { id: 'devhost' }), h('div', { class: 'note' }, '▌ marks a device moving data right now.'));
  }
  const live = data.source.deco === 'live', showDns = !!data.pihole;
  const f = FILTERS.find(x => x[0] === ui.filter)[2];
  const q = ui.q.trim().toLowerCase();
  const rows = data.devices.filter(f).filter(d => !q || `${d.name} ${d.ip} ${d.mac}`.toLowerCase().includes(q));
  const key = SORTS[ui.sort.key];
  rows.sort((a, b) => { const x = key(a), y = key(b); return (x < y ? -1 : x > y ? 1 : 0) * ui.sort.dir; });
  if (frozenOrder) rows.sort((a, b) => { const i = frozenOrder.indexOf(a.mac), j = frozenOrder.indexOf(b.mac); return (i < 0 ? 1e9 : i) - (j < 0 ? 1e9 : j); });
  lastOrder = rows.map(d => d.mac);

  const th = (label, k, cls) => h('th', { class: `${cls || ''} ${ui.sort.key === k ? 'sorted' : ''}` },
    h('button', { onclick: () => { ui.sort = { key: k, dir: ui.sort.key === k ? -ui.sort.dir : 1 }; frozenOrder = null; renderDevices(); } }, label + (ui.sort.key === k ? (ui.sort.dir > 0 ? ' ▲' : ' ▼') : '')));

  fill('dev-prompt', prompt(`homenet clients --sort ${ui.sort.key}${ui.sort.dir < 0 ? ' --desc' : ''} --filter ${ui.filter}`));
  fill('dev-filters', FILTERS.map(([id, label, fn]) => h('button', { class: ui.filter === id ? 'on' : '', onclick: () => { ui.filter = id; renderDevices(); } }, `${label}(${data.devices.filter(fn).length})`)));
  const old = document.querySelector('#devhost .tablewrap');
  const sx = old ? old.scrollLeft : 0;
  fill('devhost', rows.length ? h('div', { class: 'tablewrap' }, h('table', { class: 'ledger' },
    h('thead', {}, h('tr', {}, h('th'), th('name', 'name'), th('ip', 'ip'), th('band', 'band', 'hide-s'), th('traffic', 'traffic'), showDns ? th('dns 24h', 'dns', 'hide-s') : null, th('first seen', 'seen', 'hide-s'), h('th'))),
    h('tbody', {}, rows.map(d => deviceRow(d, live, showDns))))) : h('div', { class: 'empty' }, 'no devices match.'));
  const nw = document.querySelector('#devhost .tablewrap'); if (nw) nw.scrollLeft = sx;
}

// ---------- Pi-hole ----------
function historyChart(hist) {
  if (!hist || !hist.length) return null;
  const W = 640, H = 120, n = hist.length, bw = W / n;
  const max = Math.max(1, ...hist.map(x => x.total));
  const g = s('svg', { viewBox: `0 0 ${W} ${H + 18}`, role: 'img', 'aria-label': 'Queries over the last 24 hours, blocked in red' });
  hist.forEach((x, i) => {
    const th = x.total / max * H, bh = x.blocked / max * H;
    g.append(s('rect', { class: 'allowed', x: (i * bw).toFixed(2), y: (H - th).toFixed(2), width: Math.max(1, bw - 1).toFixed(2), height: Math.max(0, th - bh).toFixed(2) }),
             s('rect', { class: 'blockedbar', x: (i * bw).toFixed(2), y: (H - bh).toFixed(2), width: Math.max(1, bw - 1).toFixed(2), height: bh.toFixed(2) }));
  });
  const tm = ts => new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });
  g.append(s('text', { x: 0, y: H + 14 }, tm(hist[0].ts)), s('text', { x: W, y: H + 14, 'text-anchor': 'end' }, 'now'));
  return h('div', { class: 'chart' }, prompt('pihole history --24h'), g,
    h('div', { class: 'legend' }, h('span', {}, h('i', { style: 'background:var(--g3)' }), 'answered'), h('span', {}, h('i', { style: 'background:var(--red)' }), 'blocked')));
}

function rankList(items, labelKey, countKey, colour, sub) {
  const max = Math.max(1, ...items.map(i => i[countKey]));
  return h('div', { class: 'rank' }, items.map(i => h('div', { class: 'row' },
    h('span', { class: colour }, bar(i[countKey] / max, 12)), h('span', { class: 'n' }, sub ? sub(i) : i[countKey].toLocaleString()), h('span', { class: 'd', title: i[labelKey] }, i[labelKey]))));
}

let phMode = null, phSig = {};
function renderPihole() {
  const src = data.source, ph = data.pihole;
  const mode = ph ? 'live' : 'off';
  if (mode !== phMode) {          // build the frame once per mode; the add-domain form keeps what you type
    phMode = mode; phSig = {};
    if (mode === 'off') mount('pihole', prompt('pihole status'), h('div', { id: 'ph-off' }));
    else mount('pihole', prompt('pihole status'), h('div', { id: 'ph-main' }),
      h('div', { class: 'qlog' }, prompt('pihole tail -f queries', h('span', { class: 'cursor' })), h('div', { id: 'ph-q' }),
        h('form', { class: 'adder', onsubmit: e => { e.preventDefault(); const f = e.target; act('/api/pihole/domains', { domain: f.domain.value, kind: f.kind.value }); f.reset(); } },
          h('span', { class: 'dim' }, 'pihole add'),
          h('select', { name: 'kind', 'aria-label': 'List' }, h('option', { value: 'deny' }, '--deny'), h('option', { value: 'allow' }, '--allow')),
          h('input', { name: 'domain', placeholder: 'example.com', required: true, 'aria-label': 'Domain', autocomplete: 'off', spellcheck: 'false' }),
          h('button', { class: 'btn', type: 'submit' }, '[ run ]'))));
  }
  if (mode === 'off') {
    const sig = JSON.stringify([src.pihole, src.pihole_error, src.deco, src.deco_error]);
    if (sig === phSig.off) return;
    phSig.off = sig;
    fill('ph-off', h('div', { class: 'setup' },
      h('p', { class: 'warn' }, src.pihole === 'error' ? 'error: Pi-hole login did not work.' : 'not connected: no Pi-hole password in the Keychain.'),
      src.deco !== 'live' ? h('p', { class: 'warn' }, src.deco === 'error' ? 'error: Deco login did not work.' : 'deco: showing a snapshot. Writes are disabled.') : null,
      h('p', {}, 'Run this in your own terminal. It asks for each password with hidden input and stores it in the macOS Keychain. Passwords never go through this page or a chat.'),
      h('span', { class: 'cmdline' }, 'cd ~/projects/homenet && .venv/bin/python setup_credentials.py'),
      h('p', {}, 'Once saved, this page switches to live within a few seconds. No restart needed.'),
      src.pihole_error ? h('p', { class: 'bad' }, src.pihole_error) : null,
      src.deco_error ? h('p', { class: 'bad' }, src.deco_error) : null));
    return;
  }

  const paused = ph.blocking !== 'enabled';
  const pause = secs => act('/api/pihole/blocking', { enabled: false, timer: secs });
  const chatty = data.devices.filter(d => d.dns && d.dns.queries).sort((a, b) => b.dns.queries - a.dns.queries).slice(0, 6);
  const fmtTimer = t => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, '0')}`;

  const mainSig = JSON.stringify([ph, chatty.map(d => [d.name, d.dns])]);
  if (mainSig !== phSig.main) {
    phSig.main = mainSig;
    fill('ph-main', h('div', { class: 'two' },
      h('div', {},
        h('p', { class: `state ${paused ? 'paused' : ''}` }, paused ? `BLOCKING PAUSED${ph.timer ? ` ${fmtTimer(ph.timer)}` : ''}` : 'BLOCKING ON'),
        h('p', { class: 'note' }, `${ph.gravity.toLocaleString()} domains on the list. ${ph.blocked.toLocaleString()} of ${ph.total.toLocaleString()} queries blocked in the last 24 h (${Math.round(ph.percent)}%).`),
        h('div', { class: 'btnrow' }, paused
          ? h('button', { class: 'btn solid', onclick: () => act('/api/pihole/blocking', { enabled: true }) }, '[ resume blocking ]')
          : [h('button', { class: 'btn', onclick: () => pause(300) }, '[ pause 5m ]'), h('button', { class: 'btn', onclick: () => pause(1800) }, '[ pause 30m ]'), h('button', { class: 'btn danger', onclick: () => pause(14400) }, '[ pause 4h max ]')]),
        historyChart(ph.history)),
      h('div', {},
        prompt('pihole top --blocked'),
        ph.top_blocked && ph.top_blocked.length ? rankList(ph.top_blocked, 'domain', 'count', 'b') : h('p', { class: 'note' }, 'nothing blocked yet.'),
        prompt('pihole top --clients'),
        chatty.length ? rankList(chatty.map(d => ({ name: d.name, n: d.dns.queries, b: d.dns.blocked })), 'name', 'n', 'g', i => `${i.n.toLocaleString()} ${i.n ? Math.round(i.b / i.n * 100) : 0}%`) : h('p', { class: 'note' }, 'no per-device data yet.'))));
  }

  const ql = frozenQueries || queries;
  const qSig = JSON.stringify([ql, ui.confirm]);
  if (qSig !== phSig.q) {
    phSig.q = qSig;
    fill('ph-q', ql.length ? h('table', { class: 'ledger' },
      h('thead', {}, h('tr', {}, h('th', { style: 'width:90px' }, 'time'), h('th', { style: 'width:80px' }, 'result'), h('th', {}, 'domain'), h('th', { class: 'hide-s', style: 'width:170px' }, 'device'), h('th', { style: 'width:150px' }))),
      h('tbody', {}, ql.map(qr => {
        const key = `dom:${qr.domain}:${qr.blocked ? 'allow' : 'deny'}`, kind = qr.blocked ? 'allow' : 'deny';
        return h('tr', {}, h('td', {}, qr.time ? clock(new Date(qr.time * 1000).toISOString()) : '-'),
          h('td', {}, h('span', { class: `st ${qr.blocked ? 'b' : 'a'}` }, qr.blocked ? 'BLOCK' : 'ok')),
          h('td', { title: qr.domain }, qr.domain), h('td', { class: 'hide-s' }, qr.client || '-'),
          h('td', { class: 'act' }, ui.confirm === key
            ? [h('button', { class: `btn solid ${kind === 'deny' ? 'danger' : ''}`, onclick: () => act('/api/pihole/domains', { domain: qr.domain, kind }) }, `[ yes, ${kind} ]`), h('button', { class: 'btn', onclick: () => { setConfirm(null); renderPihole(); } }, '[ no ]')]
            : h('button', { class: 'btn', onclick: () => { setConfirm(key); renderPihole(); } }, qr.blocked ? '[ always allow ]' : '[ always block ]')));
      }))) : h('p', { class: 'note' }, 'no queries yet.'));
  }
}

// ---------- events, session log, status bar ----------
function renderActivity() {
  const ev = data.events;
  mount('activity', prompt('tail events.log'),
    ev.length ? h('ul', { class: 'lines' }, ev.map(e => h('li', { class: e.kind }, h('span', { class: 't' }, dayTime(e.ts)), h('span', {}, e.kind === 'joined' ? '+ ' : '- ', e.name, e.kind === 'joined' ? ' joined' : ' left'))))
      : h('p', { class: 'note' }, data.source.deco === 'live' ? 'nothing has joined or left since the server started watching.' : 'joins and leaves are recorded once the Deco is live.'));
}

function recordPoll() {                 // runs for every message, even while rendering is paused
  const src = data.source;
  if (data.version === lastVersion) return;
  lastVersion = data.version;
  if ((src.demo || src.deco === 'live') && (src.demo || !prev || prev.source.deco_data_at !== src.deco_data_at)) { agg.down.push(data.totals.down); agg.up.push(data.totals.up); }
  if (agg.down.length > 60) { agg.down.shift(); agg.up.shift(); }
  if (prev && prev.source.deco === 'live' && src.deco === 'live') {
    const was = new Map(prev.devices.filter(d => d.online).map(d => [d.mac, d]));
    const now = new Map(data.devices.filter(d => d.online).map(d => [d.mac, d]));
    for (const [m, d] of now) if (!was.has(m)) logLine(`+ ${d.name} (${d.ip}) joined`, 'joined');
    for (const [m, d] of was) if (!now.has(m)) logLine(`- ${d.name} left`, 'left');
  }
  const errs = `${src.deco_error || ''}|${src.pihole_error || ''}`;
  if (errs !== lastErrs) {                                   // log when a warning appears or clears
    lastErrs = errs;
    if (src.deco_error) logLine(`deco: ${src.deco_error}`, 'warnl');
    if (src.pihole_error) logLine(`pihole: ${src.pihole_error}`, 'warnl');
    if (!src.deco_error && !src.pihole_error) logLine('devices answering normally again', 'joined');
  }
  const states = `${src.deco}/${src.pihole}`;
  if (states !== lastStates || data.version % 30 === 0) {   // a poll line on state changes and every ~30 updates
    lastStates = states;
    const t = data.totals;
    logLine(`poll deco=${src.deco} pihole=${src.pihole} up=${t.online} dn=${rate(t.down)} ul=${rate(t.up)} (${src.poll_ms} ms)`, src.deco === 'error' ? 'err' : '');
  }
}

function renderLog() {
  if (!data) return;
  mount('log', prompt('tail -f homenet.log', h('span', { class: 'cursor' })),
    h('ul', { class: 'lines' }, logLines.map(l => h('li', { class: l.cls }, h('span', { class: 't' }, clock(l.t)), h('span', {}, l.text)))));
}

function renderStatusbar() {
  const src = data.source, t = data.totals;
  mount('statusbar',
    h('div', {}, h('span', {}, 'homenet'), h('span', {}, `deco:${src.deco}`), h('span', {}, `pihole:${src.pihole}`), h('span', {}, `${t.online} up`), h('span', {}, `dn ${rate(t.down)}  ul ${rate(t.up)}`)),
    h('div', {}, h('span', {}, 'stream ', conn === 'live' ? 'on' : 'off'), h('span', { id: 'sb-age' }), h('span', { id: 'sb-clock' })));
  tick();
}

// ---------- live stream ----------
function renderAll() {
  pendingRender = false;
  renderMasthead(); renderHero(); renderPanels();
  if (!ui.editing) renderDevices();
  renderPihole(); renderActivity(); renderLog(); renderStatusbar();
}
function interacting() {
  const sel = window.getSelection();
  return pointerDown || (sel && !sel.isCollapsed && sel.toString().length > 0);
}
function onData(d) {
  prev = data; data = d; conn = 'live';
  queries = d.queries || [];
  recordPoll();
  if (interacting()) { pendingRender = true; tick(); return; }   // do not rebuild under a click or a selection
  renderAll();
}
function flushIfIdle() { if (pendingRender && data && !interacting()) renderAll(); }
addEventListener('pointerdown', () => { pointerDown = true; }, true);
for (const ev of ['pointerup', 'pointercancel']) addEventListener(ev, () => { pointerDown = false; setTimeout(flushIfIdle, 0); }, true);   // after the click has fired
document.addEventListener('selectionchange', flushIfIdle);

async function renderQuality() {
  if (DEMO || document.hidden) return;
  try {
    const r = await fetch('/api/network-quality', {cache:'no-store'}); if (!r.ok) throw Error();
    const v = await r.json(); const ms = x => x == null ? '–' : `${x.toFixed(1)} ms`;
    const row = (label, x) => `${label}: ${ms(x.latency_ms)} average · ${ms(x.jitter_ms)} variation · ${x.loss_pct == null ? 'unknown loss' : x.loss_pct+'% loss'}`;
    const old = Date.now()-Date.parse(v.measured_at)>180000;
    mount('quality', prompt('network quality'), h('p',{class:old?'warn':'note'},`${old?'Stale · ':''}Measured from the Pi at ${dayTime(v.measured_at)}; three pings per target. No Deco login.`),h('p',{},row('Gateway',v.gateway)),h('p',{},row('1.1.1.1',v.external)),h('p',{class:v.dns.answered?'':'warn'},`Pi-hole DNS: ${v.dns.answered?'answered':'no usable answer'} · ${ms(v.dns.latency_ms)}`));
  } catch { mount('quality', prompt('network quality'), h('p',{class:'note'},'No Pi probe reading available.')); }
}
renderQuality(); setInterval(renderQuality,60000);
let streamConnection = null;
function connect() {
  if (DEMO) { startDemo(onData); return; }   // invented data from demo.js, no server involved
  if (document.hidden || streamConnection) return;
  const es = streamConnection = new EventSource('/api/stream');
  es.onopen = () => { conn = 'live'; tick(); };
  es.onmessage = ev => { try { onData(JSON.parse(ev.data)); } catch (e) { logLine(`err bad message: ${e.message}`, 'err'); } };
  es.onerror = () => { conn = 'down'; tick(); if (data) logLine('stream lost, reconnecting', 'err'); };   // the browser retries by itself
}
mount('hero', h('div', {}, prompt('homenet status', h('span', { class: 'cursor' })), h('p', { class: 'out' }, 'connecting to the Deco and Pi-hole. The first read can take 10 to 30 seconds while the Deco logs in.')));
connect();
function suspendViewer() { if (streamConnection) { streamConnection.close(); streamConnection = null; conn = 'down'; } }
if (!DEMO) {
  document.addEventListener('visibilitychange', () => document.hidden ? suspendViewer() : connect());
  addEventListener('pagehide', suspendViewer);
  addEventListener('pageshow', connect);
}
setInterval(tick, 1000);
setInterval(() => { if (!document.hidden && data && conn === 'live') renderLog(); }, 5000);   // keeps log timestamps honest, cheap
