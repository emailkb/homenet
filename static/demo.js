'use strict';
/* Demo mode: open /?demo=1 and the page runs on invented data generated here in the browser.
   No devices, no network calls, nothing real: every name, address and number below is made up.
   Used for the README screenshots and to try the page without owning a Deco or Pi-hole. */

function startDemo(push) {
  let seed = 7;
  const rnd = () => { seed = (seed * 1664525 + 1013904223) % 4294967296; return seed / 4294967296; };
  const iso = ms => new Date(ms).toISOString();
  const start = Date.now();

  // name, ip suffix, band, node, kind, MAC (02:... = private/random), typical KB/s
  const SPEC = [
    ['Living-Room-TV',   10, '5G',   'Living Room', 'stream', '3C:5A:B4:11:22:01', 5200],
    ['Work-Laptop',      11, '5G',   'Office',      'burst',  '8C:85:90:4D:10:02', 900],
    ['Pixel-8',          12, '5G',   'Upstairs',    'light',  '02:1A:7C:55:E0:03', 60],
    ['iPhone-Anna',      13, '5G',   'Upstairs',    'light',  '02:9F:11:C3:A4:04', 45],
    ['Kids-Tablet',      14, '5G',   'Upstairs',    'burst',  '02:44:D2:0B:77:05', 600],
    ['Game-Console',     15, '5G',   'Living Room', 'burst',  '7C:BB:8A:21:90:06', 400],
    ['Desktop-PC',       16, 'wired','Office',      'burst',  'D8:BB:C1:5E:33:07', 300],
    ['Smart-Fridge',     17, '2.4G', 'Living Room', 'idle',   '1C:E8:9E:40:55:08', 3],
    ['Thermostat',       18, '2.4G', 'Upstairs',    'idle',   '50:14:79:A2:19:09', 2],
    ['Smart-Bulb-01',    19, '2.4G', 'Living Room', 'idle',   '98:77:D5:00:C1:0A', 1],
    ['Smart-Bulb-02',    20, '2.4G', 'Upstairs',    'idle',   '98:77:D5:00:C2:0B', 1],
    ['Printer',          21, '2.4G', 'Office',      'idle',   '00:1B:A9:77:3E:0C', 1],
    ['Smartwatch',       22, '2.4G', 'Upstairs',    'light',  '02:E1:08:6A:5D:0D', 8],
    ['Android',          23, '5G',   'Upstairs',    'light',  '02:7B:6E:90:12:0E', 30],
    ['Pi-hole',          2,  '2.4G', 'Living Room', 'light',  'B8:27:EB:00:AA:0F', 12],
  ];
  const BLOCKED = { name: 'Unknown-Guest', ip: 30, mac: '02:CC:21:8E:F0:10' };

  const devices = SPEC.map(([name, ip, band, node, kind, mac, typ], i) => ({
    mac, name, ip: `192.168.1.${ip}`, band, node, kind, typ, phase: rnd() * 6.28,
    randomized: parseInt(mac.slice(0, 2), 16) & 2 ? true : false, blocked: false, online: true, client_type: '',
    down: 0, up: 0, history: Array(60).fill(0),
    first_seen: iso(start - (2 + i * 3) * 86400000 - rnd() * 7200000), last_seen: iso(start),
    dns: { queries: Math.round(80 + rnd() * 1400 * (kind === 'idle' ? .15 : 1)), blocked: 0 },
  }));
  devices.forEach(d => { d.dns.blocked = Math.round(d.dns.queries * (.08 + rnd() * .3)); });
  devices.push({
    mac: BLOCKED.mac, name: BLOCKED.name, ip: `192.168.1.${BLOCKED.ip}`, band: '5G', node: 'Upstairs', kind: 'idle', typ: 0, phase: 0,
    randomized: true, blocked: true, online: true, client_type: '', down: 0, up: 0, history: Array(60).fill(0),
    first_seen: iso(start - 3600000), last_seen: iso(start), dns: null,
  });

  const nodes = [
    { mac: '00:00:5E:00:53:01', name: 'Living Room', role: 'master', ip: '192.168.1.1',   model: 'Demo-Mesh', firmware: '', online: true },
    { mac: '00:00:5E:00:53:02', name: 'Upstairs',    role: 'slave',  ip: '192.168.1.250', model: 'Demo-Mesh', firmware: '', online: true },
    { mac: '00:00:5E:00:53:03', name: 'Office',      role: 'slave',  ip: '192.168.1.248', model: 'Demo-Mesh', firmware: '', online: true },
  ];

  const DOMAINS_OK = ['api.weather-example.com', 'cdn.video-example.net', 'mail.example.org', 'updates.os-example.com', 'static.shop-example.com', 'time.example.net', 'chat.example.io', 'maps.example.com'];
  const DOMAINS_BAD = ['ads.tracker-example.com', 'telemetry.smart-tv.example', 'pixel.analytics-example.net', 'metrics.app-example.io', 'beacon.adnetwork-example.com'];
  const TOP_BLOCKED = [['ads.tracker-example.com', 1842], ['telemetry.smart-tv.example', 1310], ['pixel.analytics-example.net', 977], ['metrics.app-example.io', 654], ['beacon.adnetwork-example.com', 421], ['stats.game-example.net', 233]];

  const now0 = Math.floor(Date.now() / 1000);
  const history = Array.from({ length: 144 }, (_, i) => {
    const hour = ((i / 6) + 6) % 24;                       // quieter at night, busier in the evening
    const load = .35 + .65 * Math.max(0, Math.sin((hour - 7) / 24 * 6.28));
    const total = Math.round(60 + 190 * load * (.8 + rnd() * .4));
    return { ts: now0 - (144 - i) * 600, total, blocked: Math.round(total * (.16 + rnd() * .14)) };
  });
  const pi = { total: history.reduce((a, b) => a + b.total, 0), blocked: history.reduce((a, b) => a + b.blocked, 0) };

  let queries = [];
  const newQuery = ts => {
    const bad = rnd() < .24, dev = devices[Math.floor(rnd() * 13)];
    const list = bad ? DOMAINS_BAD : DOMAINS_OK;
    return { time: ts, domain: list[Math.floor(rnd() * list.length)], client: dev.name, client_ip: dev.ip, status: bad ? 'GRAVITY' : 'FORWARDED', blocked: bad };
  };
  for (let i = 0; i < 30; i++) queries.push(newQuery(now0 - i * 3));

  const events = [
    { ts: iso(start - 180000), kind: 'joined', mac: '', name: 'Smartwatch' },
    { ts: iso(start - 1260000), kind: 'left',   mac: '', name: 'Work-Laptop' },
    { ts: iso(start - 1380000), kind: 'joined', mac: '', name: 'Work-Laptop' },
    { ts: iso(start - 5400000), kind: 'joined', mac: '', name: BLOCKED.name },
    { ts: iso(start - 9000000), kind: 'left',   mac: '', name: 'Kids-Tablet' },
  ];

  let version = 0;
  function step() {
    const t = (Date.now() - start) / 1000;
    for (const d of devices) {
      if (d.blocked) continue;
      let v = 0;
      if (d.kind === 'stream') v = d.typ * (.7 + .3 * Math.sin(t / 5 + d.phase)) * (.85 + rnd() * .3);
      else if (d.kind === 'burst') v = Math.sin(t / 9 + d.phase) > .35 ? d.typ * (.3 + rnd() * .9) : rnd() < .2 ? d.typ * .05 : 0;
      else if (d.kind === 'light') v = rnd() < .45 ? d.typ * (.2 + rnd() * 1.2) : 0;
      else v = rnd() < .12 ? d.typ * (.5 + rnd()) : 0;
      d.down = Math.round(v);
      d.up = Math.round(v * (d.kind === 'stream' ? .02 : .12 + rnd() * .1));
      d.history = d.history.slice(1).concat(d.down + d.up);
      d.last_seen = iso(Date.now());
      if (d.dns && rnd() < .5) { const q = 1 + Math.floor(rnd() * 3); d.dns.queries += q; if (rnd() < .24) d.dns.blocked += 1; }
    }
    // a new query every step, newest first
    queries = [newQuery(Math.floor(Date.now() / 1000))].concat(queries).slice(0, 30);
    const online = devices.filter(d => d.online);
    const bands = {};
    online.forEach(d => { bands[d.band] = (bands[d.band] || 0) + 1; });
    pi.total += 2 + Math.floor(rnd() * 5); pi.blocked += rnd() < .5 ? 1 : 0;
    version += 1;
    const nowIso = iso(Date.now());
    push({
      version,
      source: { deco: 'live', pihole: 'live', deco_error: null, pihole_error: null, updated: nowIso, deco_data_at: nowIso, snapshot_at: null, poll_ms: 380 + Math.round(rnd() * 160), demo: true },
      devices: devices.map(d => ({ ...d })), nodes, internet_up: true,
      totals: { online: online.length, down: online.reduce((a, d) => a + d.down, 0), up: online.reduce((a, d) => a + d.up, 0), bands },
      pihole: { blocking: 'enabled', timer: null, total: pi.total, blocked: pi.blocked, percent: pi.blocked / pi.total * 100, gravity: 812406,
                history, top_blocked: TOP_BLOCKED.map(([domain, count]) => ({ domain, count })) },
      queries, events: events.slice(),
    });
  }
  step();
  setInterval(step, 1500);
}
