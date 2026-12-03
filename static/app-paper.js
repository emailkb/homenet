'use strict';
/* homenet front end. All DOM is built with h()/s(); nothing from the network is ever parsed as HTML. */

const ui = { sort: { key: 'ip', dir: 1 }, filter: 'all', q: '', confirm: null, editing: null };
let data = null;
let queries = [];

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
const mount = (id, ...kids) => { const el = document.getElementById(id); el.replaceChildren(...kids.flat(Infinity).filter(Boolean)); };

// ---------- formatting ----------
const rate = kb => kb >= 1024 ? `${(kb / 1024).toFixed(1)} MB/s` : `${kb} KB/s`;
const clock = iso => iso ? new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }) : '–';
const clockS = iso => new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });
const dayTime = iso => iso ? new Date(iso).toLocaleString([], { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '–';
const ipNum = ip => ip.split('.').reduce((a, b) => a * 256 + (+b || 0), 0);
const needsName = d => /^(android|network device|unknown)$/i.test(d.name) || d.name === d.mac;
const total = d => d.down + d.up;
const plural = (n, a, b) => n === 1 ? a : b;

// ---------- API ----------
async function load() {
  const r = await fetch('/api/overview');
  if (!r.ok) throw new Error(`overview: HTTP ${r.status}`);
  data = await r.json();
  if (data.source.pihole === 'live') {
    try { queries = await (await fetch('/api/pihole/queries')).json(); } catch { /* keep old */ }
  } else queries = [];
}
async function act(path, body) {
  try {
    const r = await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Homenet': '1' }, body: JSON.stringify(body || {}) });
    if (!r.ok) { const e = await r.json().catch(() => ({})); throw new Error(typeof e.detail === 'string' ? e.detail : r.statusText); }
    ui.confirm = null; ui.editing = null;
    await refresh();
  } catch (e) { toast(e.message); }
}
let toastTimer;
function toast(msg) {
  const t = document.getElementById('toast');
  t.textContent = msg; t.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.hidden = true; }, 5000);
}

// ---------- masthead, hero, strip ----------
function renderMasthead() {
  const src = data.source;
  let cls = 'snap', text;
  if (src.deco === 'live') { cls = 'live'; text = `Live from the Deco${src.pihole === 'live' ? ' and Pi-hole' : ''}, updated ${clockS(src.updated)}`; }
  else if (src.deco === 'error') { cls = 'err'; text = 'Deco unavailable. Mesh readings are not live.'; }
  else if (['idle','stale','cached'].includes(src.deco)) { text = `Deco ${src.deco}. Last observation: ${dayTime(src.deco_data_at || src.snapshot_at)}.`; }
  else text = `Snapshot from ${dayTime(src.snapshot_at)}. Not live yet.`;
  mount('masthead', h('div', { class: 'wordmark' }, 'Home network'), h('div', { class: `status ${cls}` }, h('i'), text));
}

function houseSVG() {
  const nodes = data.nodes.slice(0, 3);
  const gw = nodes.find(n => n.role === 'gateway') || nodes[0];
  const others = nodes.filter(n => n !== gw);
  const slots = [{ n: others[0], x: 130 }, { n: gw, x: 265 }, { n: others[1], x: 394 }].filter(o => o.n);
  const y = 282;
  const up = data.internet_up;
  const cable = s('path', { d: `M265 ${y - 56} L266 190 L264 120 L265 52`, class: up === false ? 'line down' : up === null ? 'line unknown' : 'line' });
  const g = s('svg', { class: 'house', viewBox: '0 0 520 380', role: 'img', 'aria-label': 'Mesh nodes inside a house, connected to the internet' },
    s('path', { class: 'line', d: 'M8 342 L512 344' }),
    s('path', { class: 'line', d: 'M62 342 L60 178 L260 66 L460 180 L458 342' }),
    s('path', { class: 'line', d: 'M358 128 L359 92 L392 91 L392 152' }),
    s('path', { class: 'thin', d: 'M200 216 L201 342' }),
    s('path', { class: 'thin', d: 'M330 172 L329 342' }),
    // cloud
    s('path', { class: 'line', d: 'M222 44 C205 44 200 22 220 20 C226 2 252 -2 262 12 C276 0 304 6 304 24 C322 24 326 46 304 46 Z' }),
    cable,
  );
  for (const { n, x } of slots) {
    const on = n.online !== false;
    g.append(
      s('path', { class: 'thin', d: `M${x - 22} ${y - 24} Q${x} ${y - 42} ${x + 22} ${y - 24}` }),
      s('path', { class: 'thin', d: `M${x - 34} ${y - 34} Q${x} ${y - 66} ${x + 34} ${y - 34}` }),
      s('circle', { cx: x, cy: y, r: 13, class: 'line', style: on ? '' : 'stroke:var(--red)' }),
      on ? s('circle', { cx: x, cy: y, r: 4.5, fill: 'var(--ink)' }) : null,
      s('text', { x, y: y + 38, 'text-anchor': 'middle', class: 'label' }, n.name),
    );
    const count = data.devices.filter(d => d.node === n.name && d.online).length;
    if (count) g.append(s('text', { x, y: y + 54, 'text-anchor': 'middle', class: 'count' }, `${count} ${plural(count, 'device', 'devices')}`));
  }
  g.append(s('text', { x: 334, y: 38, class: 'label' }, up === false ? 'Internet is down' : 'Internet'));
  return g;
}

function renderHero() {
  const online = data.devices.filter(d => d.online);
  const busy = [...online].sort((a, b) => total(b) - total(a))[0];
  const ph = data.pihole;
  let second, alert = false;
  if (ph && ph.blocking !== 'enabled') { second = 'Pi-hole blocking is paused.'; alert = true; }
  else if (ph) second = `Pi-hole blocked ${Math.round(ph.percent)}% of the last 24 hours of queries.`;
  else if (busy && total(busy) >= 20) second = `${busy.name} is the busiest right now.`;
  else second = 'The network is quiet.';
  if (data.internet_up === false) { second = 'The internet is down.'; alert = true; }

  const moving = online.filter(d => total(d) > 0);
  const lede = [];
  if (moving.length) lede.push(h('p', {}, moving.length === 1 ? h('strong', {}, moving[0].name) : h('strong', {}, `${moving.length} devices`), ` ${moving.length === 1 ? 'is' : 'are'} moving data: ${moving.map(d => `${rate(d.down)} down, ${rate(d.up)} up`).slice(0, 1).join('')}${moving.length > 1 ? ' for the busiest' : ''}.`));
  const unnamed = online.filter(needsName);
  if (unnamed.length) lede.push(h('p', {}, `${unnamed.length} ${plural(unnamed.length, 'device has', 'devices have')} a generic name (`, unnamed.map(d => d.name).join(', '), `). Name ${plural(unnamed.length, 'it', 'them')} so you can tell who is who.`));
  const rnd = online.filter(d => d.randomized).length;
  if (rnd) lede.push(h('p', {}, `${rnd} of ${online.length} use a randomised MAC address, which is normal for phones and means the address can change.`));

  mount('hero',
    h('div', {},
      h('h1', {}, `${online.length} ${plural(online.length, 'device', 'devices')} online.`, h('span', { class: `second${alert ? ' alert' : ''}` }, second)),
      lede),
    h('div', {}, houseSVG(), h('p', { class: 'caption' }, 'Mesh nodes, not to scale.')));
}

function renderStrip() {
  const t = data.totals, ph = data.pihole;
  const b = t.bands;
  const bandText = Object.keys(b).sort().map(k => `${b[k]} on ${k === 'wired' ? 'cable' : k.replace('G', ' GHz')}`).join(', ');
  const fig = (value, small, what, cls) => h('div', {}, h('div', { class: `fig ${cls || ''}` }, value, small && h('small', {}, small)), h('div', { class: 'what' }, what));
  mount('strip',
    fig(t.online, plural(t.online, 'device', 'devices'), bandText || 'none connected'),
    fig(rate(t.down).split(' ')[0], rate(t.down).split(' ')[1], 'download, all devices'),
    fig(rate(t.up).split(' ')[0], rate(t.up).split(' ')[1], 'upload, all devices'),
    ph ? fig(ph.blocked.toLocaleString(), `of ${ph.total.toLocaleString()}`, 'queries blocked in the last 24 hours', 'red')
       : fig('Off', '', 'Pi-hole is not connected yet'));
}

// ---------- devices ----------
const FILTERS = [
  ['all', 'All', () => true],
  ['moving', 'Moving data', d => total(d) > 0],
  ['2g', '2.4 GHz', d => d.band === '2.4G'],
  ['random', 'Randomised MAC', d => d.randomized],
  ['name', 'Needs a name', needsName],
  ['blocked', 'Blocked', d => d.blocked],
];
const SORTS = {
  name: d => d.name.toLowerCase(), ip: d => ipNum(d.ip), band: d => d.band,
  traffic: d => total(d), dns: d => d.dns ? d.dns.queries : -1, seen: d => d.first_seen || '',
};

function spark(hist) {
  const w = 84, hgt = 22, pts = (hist && hist.length > 1) ? hist : [0, 0];
  const max = Math.max(20, ...pts);
  const xy = pts.map((v, i) => `${(i / (pts.length - 1) * w).toFixed(1)},${(hgt - 2 - (v / max) * (hgt - 4)).toFixed(1)}`).join(' ');
  return s('svg', { class: `spark${pts.every(v => v === 0) ? ' flat' : ''}`, width: w, height: hgt, viewBox: `0 0 ${w} ${hgt}` }, s('line', { x1: 0, y1: hgt - 1, x2: w, y2: hgt - 1 }), s('polyline', { points: xy }));
}

function deviceRow(d, live, showDns) {
  const t = total(d);
  const tags = [];
  if (d.blocked) tags.push(h('span', { class: 'bad' }, 'blocked'));
  if (needsName(d)) tags.push(h('span', { class: 'warn' }, 'needs a name'));
  if (d.randomized) tags.push('randomised MAC');
  if (!d.online) tags.push('offline');
  const sep = tags.flatMap((x, i) => i ? [' · ', x] : [x]);

  const editing = ui.editing === d.mac;
  const nameCell = editing
    ? h('input', { class: 'rn', value: d.name, maxlength: 48, id: 'rename-input',
        onkeydown: e => { if (e.key === 'Enter') act(`/api/devices/${encodeURIComponent(d.mac)}/rename`, { name: e.target.value }); if (e.key === 'Escape') { ui.editing = null; renderDevices(); } } })
    : h('span', { class: 'nm' }, d.name);

  const lock = live ? null : 'Connect the Deco first (see the note at the top)';
  const confirming = ui.confirm === `block:${d.mac}`;
  const actions = editing
    ? [h('button', { class: 'btn solid', onclick: () => act(`/api/devices/${encodeURIComponent(d.mac)}/rename`, { name: document.getElementById('rename-input').value }) }, 'Save'),
       h('button', { class: 'link', onclick: () => { ui.editing = null; renderDevices(); } }, 'Cancel')]
    : [h('button', { class: 'link', disabled: !live, title: lock, onclick: () => { ui.editing = d.mac; renderDevices(); setTimeout(() => document.getElementById('rename-input')?.select(), 0); } }, 'Rename'),
       d.blocked
         ? h('button', { class: 'btn', disabled: !live, title: lock, onclick: () => act(`/api/devices/${encodeURIComponent(d.mac)}/unblock`) }, 'Unblock')
         : confirming
           ? h('span', {}, h('button', { class: 'btn solid danger', onclick: () => act(`/api/devices/${encodeURIComponent(d.mac)}/block`) }, `Cut ${d.name.slice(0, 14)} off`),
               h('button', { class: 'link', onclick: () => { ui.confirm = null; renderDevices(); } }, 'Keep'))
           : h('button', { class: 'btn danger', disabled: !live, title: lock, onclick: () => { ui.confirm = `block:${d.mac}`; renderDevices(); } }, 'Block')];

  return h('tr', { class: `${t > 0 ? 'active' : ''} ${d.blocked ? 'blocked' : ''}` },
    h('td', {}, nameCell, h('span', { class: 'tags' }, sep)),
    h('td', {}, d.ip),
    h('td', { class: 'hide-s' }, d.band === 'wired' ? 'cable' : d.band.replace('G', ' GHz')),
    h('td', { class: 'traffic' }, spark(d.history), h('span', { class: `rate ${t ? '' : 'idle'}` }, t ? `${rate(d.down)} down` : 'idle')),
    showDns ? h('td', { class: 'hide-s' }, d.dns ? `${d.dns.queries.toLocaleString()} · ${d.dns.queries ? Math.round(d.dns.blocked / d.dns.queries * 100) : 0}% blocked` : '–') : null,
    h('td', { class: 'hide-s' }, dayTime(d.first_seen)),
    h('td', { class: 'act' }, actions));
}

function renderDevices() {
  if (!data) return;
  const live = data.source.deco === 'live', showDns = !!data.pihole;
  const f = FILTERS.find(x => x[0] === ui.filter)[2];
  const q = ui.q.trim().toLowerCase();
  const rows = data.devices.filter(f).filter(d => !q || `${d.name} ${d.ip} ${d.mac}`.toLowerCase().includes(q));
  const key = SORTS[ui.sort.key];
  rows.sort((a, b) => { const x = key(a), y = key(b); return (x < y ? -1 : x > y ? 1 : 0) * ui.sort.dir; });

  const th = (label, k, cls) => h('th', { class: `${cls || ''} ${ui.sort.key === k ? 'sorted' : ''}` },
    h('button', { onclick: () => { ui.sort = { key: k, dir: ui.sort.key === k ? -ui.sort.dir : 1 }; renderDevices(); } }, label + (ui.sort.key === k ? (ui.sort.dir > 0 ? ' ↑' : ' ↓') : '')));

  const search = h('input', { class: 'search', type: 'search', placeholder: 'Search name, IP or MAC', value: ui.q, id: 'dev-search',
    oninput: e => { ui.q = e.target.value; renderDevices(); document.getElementById('dev-search').focus(); } });

  mount('devices',
    h('div', { class: 'head' }, h('h2', {}, 'Devices')),
    h('p', { class: 'sub' }, 'Everything the Deco mesh can see. The bar on the left marks a device that is moving data right now.'),
    h('div', { class: 'tools' },
      h('div', { class: 'filters' }, FILTERS.map(([id, label, fn]) => h('button', { class: ui.filter === id ? 'on' : '', onclick: () => { ui.filter = id; renderDevices(); } }, `${label} ${data.devices.filter(fn).length}`))),
      search),
    rows.length ? h('table', { class: 'ledger' },
      h('thead', {}, h('tr', {}, th('Device', 'name'), th('Address', 'ip'), th('Band', 'band', 'hide-s'), th('Traffic', 'traffic'), showDns ? th('DNS, 24 h', 'dns', 'hide-s') : null, th('First seen', 'seen', 'hide-s'), h('th'))),
      h('tbody', {}, rows.map(d => deviceRow(d, live, showDns))))
      : h('div', { class: 'empty' }, 'No devices match.'));
  if (ui.q) { const el = document.getElementById('dev-search'); el.focus(); el.setSelectionRange(ui.q.length, ui.q.length); }
}

// ---------- Pi-hole ----------
function historyChart(hist) {
  if (!hist || !hist.length) return null;
  const W = 640, H = 130, n = hist.length, bw = W / n;
  const max = Math.max(1, ...hist.map(x => x.total));
  const g = s('svg', { viewBox: `0 0 ${W} ${H + 18}`, role: 'img', 'aria-label': 'Queries over the last 24 hours, blocked in red' });
  hist.forEach((x, i) => {
    const th = x.total / max * H, bh = x.blocked / max * H;
    g.append(s('rect', { class: 'allowed', x: (i * bw).toFixed(2), y: (H - th).toFixed(2), width: Math.max(1, bw - 1).toFixed(2), height: Math.max(0, th - bh).toFixed(2) }),
             s('rect', { class: 'blockedbar', x: (i * bw).toFixed(2), y: (H - bh).toFixed(2), width: Math.max(1, bw - 1).toFixed(2), height: bh.toFixed(2) }));
  });
  const tm = ts => new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  g.append(s('text', { x: 0, y: H + 14 }, tm(hist[0].ts)), s('text', { x: W, y: H + 14, 'text-anchor': 'end' }, 'now'));
  return h('div', { class: 'chart' }, h('h3', {}, 'Queries, last 24 hours'), g,
    h('div', { class: 'legend' }, h('span', {}, h('i', { style: 'background:var(--rule-2)' }), 'Answered'), h('span', {}, h('i', { style: 'background:var(--red)' }), 'Blocked')));
}

function rankList(items, labelKey, countKey, cls, sub) {
  const max = Math.max(1, ...items.map(i => i[countKey]));
  return h('ul', { class: 'rank' }, items.map(i => h('li', {},
    h('span', { class: 'd', title: i[labelKey] }, i[labelKey]), h('span', { class: 'n' }, sub ? sub(i) : i[countKey].toLocaleString()),
    h('span', { class: `bar ${cls || ''}` }, h('b', { style: `width:${(i[countKey] / max * 100).toFixed(1)}%` })))));
}

function renderPihole() {
  const src = data.source, ph = data.pihole;
  if (!ph) {
    mount('pihole',
      h('div', { class: 'head' }, h('h2', {}, 'Pi-hole')),
      h('div', { class: 'setup' },
        h('p', {}, src.pihole === 'error' ? 'The Pi-hole login failed, so this section is paused for 5 minutes.' : 'Pi-hole is not connected yet.'),
        h('p', {}, 'Run this in a terminal. It asks for the passwords with hidden input and saves them to your Keychain, so they never appear on this page.'),
        h('code', {}, 'cd ~/projects/homenet && .venv/bin/python setup_credentials.py'),
        h('p', {}, 'Then restart the server. Once connected, this section shows blocking controls, the 24-hour chart, the most blocked domains and the live query log.'),
        src.pihole_error ? h('p', { class: 'err' }, src.pihole_error) : null));
    return;
  }
  const paused = ph.blocking !== 'enabled';
  const pause = (secs) => act('/api/pihole/blocking', { enabled: false, timer: secs });
  const chatty = data.devices.filter(d => d.dns && d.dns.queries).sort((a, b) => b.dns.queries - a.dns.queries).slice(0, 6);
  const fmtTimer = t => `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, '0')}`;

  mount('pihole',
    h('div', { class: 'head' }, h('h2', {}, 'Pi-hole')),
    h('div', { class: 'two' },
      h('div', {},
        h('p', { class: `state ${paused ? 'paused' : ''}` }, paused ? `Blocking is paused${ph.timer ? `, ${fmtTimer(ph.timer)} left` : ''}.` : 'Blocking is on.'),
        h('p', { class: 'sub' }, `${ph.gravity.toLocaleString()} domains are on the blocklist. ${ph.blocked.toLocaleString()} of ${ph.total.toLocaleString()} queries were blocked in the last 24 hours (${Math.round(ph.percent)}%).`),
        h('div', { class: 'btnrow' }, paused
          ? h('button', { class: 'btn solid', onclick: () => act('/api/pihole/blocking', { enabled: true }) }, 'Resume blocking')
          : [h('button', { class: 'btn', onclick: () => pause(300) }, 'Pause 5 minutes'), h('button', { class: 'btn', onclick: () => pause(1800) }, 'Pause 30 minutes'), h('button', { class: 'btn danger', onclick: () => pause(14400) }, 'Pause 4 hours (maximum)')]),
        historyChart(ph.history)),
      h('div', {},
        h('h3', {}, 'Most blocked domains'),
        ph.top_blocked && ph.top_blocked.length ? rankList(ph.top_blocked, 'domain', 'count') : h('p', { class: 'sub' }, 'Nothing blocked yet.'),
        h('h3', {}, 'Chattiest devices'),
        chatty.length ? rankList(chatty.map(d => ({ name: d.name, n: d.dns.queries, b: d.dns.blocked })), 'name', 'n', 'ink', i => `${i.n.toLocaleString()} · ${i.n ? Math.round(i.b / i.n * 100) : 0}% blocked`) : h('p', { class: 'sub' }, 'No per-device data yet.'))),
    h('div', { class: 'qlog' },
      h('h3', {}, 'Latest queries'),
      queries.length ? h('table', { class: 'ledger' },
        h('thead', {}, h('tr', {}, h('th', { style: 'width:104px' }, 'Time'), h('th', {}, 'Domain'), h('th', { class: 'hide-s', style: 'width:170px' }, 'Device'), h('th', { style: 'width:90px' }, 'Result'), h('th', { style: 'width:150px' }))),
        h('tbody', {}, queries.map(qr => {
          const key = `dom:${qr.domain}:${qr.blocked ? 'allow' : 'deny'}`, kind = qr.blocked ? 'allow' : 'deny';
          return h('tr', {}, h('td', {}, qr.time ? clock(new Date(qr.time * 1000).toISOString()) : '–'), h('td', { title: qr.domain }, qr.domain), h('td', { class: 'hide-s' }, qr.client || '–'),
            h('td', {}, h('span', { class: `st ${qr.blocked ? 'b' : 'a'}` }, qr.blocked ? 'Blocked' : 'Allowed')),
            h('td', { class: 'act' }, ui.confirm === key
              ? [h('button', { class: `btn solid ${kind === 'deny' ? 'danger' : ''}`, onclick: () => act('/api/pihole/domains', { domain: qr.domain, kind }) }, `Yes, ${kind}`), h('button', { class: 'link', onclick: () => { ui.confirm = null; renderPihole(); } }, 'No')]
              : h('button', { class: 'link', onclick: () => { ui.confirm = key; renderPihole(); } }, qr.blocked ? 'Always allow' : 'Always block')));
        }))) : h('p', { class: 'sub' }, 'No queries yet.'),
      h('form', { class: 'adder', onsubmit: e => { e.preventDefault(); const f = e.target; act('/api/pihole/domains', { domain: f.domain.value, kind: f.kind.value }); f.reset(); } },
        h('input', { name: 'domain', placeholder: 'example.com', required: true, 'aria-label': 'Domain' }),
        h('select', { name: 'kind', 'aria-label': 'List' }, h('option', { value: 'deny' }, 'Block it'), h('option', { value: 'allow' }, 'Allow it')),
        h('button', { class: 'btn', type: 'submit' }, 'Add to list'))));
}

// ---------- activity + footer ----------
function renderActivity() {
  const ev = data.events;
  mount('activity',
    h('div', { class: 'head' }, h('h2', {}, 'Recent activity')),
    ev.length ? h('ul', { class: 'events' }, ev.map(e => h('li', { class: e.kind }, h('span', { class: 't' }, dayTime(e.ts)), h('span', {}, h('b', {}, e.name), e.kind === 'joined' ? ' joined the network' : ' left the network'))))
      : h('p', { class: 'sub' }, data.source.deco === 'live' ? 'Nothing has joined or left since this page started watching.' : 'Joins and leaves appear here once the Deco is connected.'));
}

function renderFooter() {
  const src = data.source;
  mount('footer', h('span', {}, `Deco ${src.deco}${src.pihole === 'off' ? '' : `, Pi-hole ${src.pihole}`}. Mesh sampling stops when no page is visible.`), h('span', {}, `Last update ${clockS(src.updated)}`));
}

// ---------- loop ----------
function renderAll() {
  renderMasthead(); renderHero(); renderStrip();
  if (!ui.editing) renderDevices();
  renderPihole(); renderActivity(); renderFooter();
}
async function refresh() {
  try { await load(); renderAll(); }
  catch (e) { if (!data) mount('hero', h('h1', {}, 'The server is not answering.', h('span', { class: 'second alert' }, e.message))); else toast(e.message); }
}
let stream = null;
function detach() { if (stream) stream.close(); stream = null; }
function attach() {
  if (document.hidden || stream) return;
  stream = new EventSource('/api/stream');
  stream.onmessage = ev => {
    if (ui.confirm || ui.editing) return;
    data = JSON.parse(ev.data); queries = data.queries || []; renderAll();
  };
}
attach();
document.addEventListener('visibilitychange', () => document.hidden ? detach() : attach());
addEventListener('pagehide',detach); addEventListener('pageshow',attach);
