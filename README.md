# homenet

One live page for your TP-Link Deco mesh and your Pi-hole. See every device on the network, how much data each one is moving, what the Pi-hole is blocking, and act on it: rename or block a device, pause ad-blocking, allow or block a domain. Black-and-green terminal look. Updates are pushed to the page, so you never refresh.

![homenet overview: 16 devices online, topology, bandwidth, radio and Pi-hole panes](docs/screenshots/overview.png)

*Every screenshot on this page comes from the built-in demo mode: all devices and numbers are invented.*

## Try it without any hardware

    git clone https://github.com/emailkb/homenet.git && cd homenet
    python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
    ./run.sh

Then open **http://127.0.0.1:8765/?demo=1**. The page runs on invented data generated in your browser: 16 devices with moving traffic and a Pi-hole with a live query log. Buttons answer "demo mode: nothing was changed". Nothing is sent to any device.

## What you get

**Devices.** A live table of everything on the mesh: name, address, band, a speed history per device, DNS queries and block rate per device, and when it was first seen. Filter by moving, 2.4 GHz, random MAC or unnamed; search by name, IP or MAC; sort any column. Rename a device. Block or unblock it, with a confirmation step.

![Device table with filters, sparklines and per-device DNS stats](docs/screenshots/devices.png)

**Pi-hole.** Blocking state, with bounded pauses (5 minutes, 30 minutes or 4 hours). The native Pi-hole Admin is separate and applies its own policies. A 24-hour chart of answered and blocked queries, the most blocked domains, the chattiest devices, and a live query log.

![Pi-hole section: blocking state, 24 hour chart, top lists and live query log](docs/screenshots/pihole.png)

**Also:** a text map of the mesh with the number of clients on each node, a bandwidth and radio-band summary, a log of devices joining and leaving, a session log, and a clock that ticks every second beside a counter showing how old the data is.

It works on a phone too:

<img src="docs/screenshots/mobile.png" alt="homenet on a phone-width screen" width="300">

## Requirements

- A TP-Link Deco mesh (developed on an M5 set) and a Pi-hole **v6** (the v6 REST API).
- macOS Keychain or Linux systemd credentials. The production deployment is a Raspberry Pi with an isolated Python runtime.
- Python 3.14 or newer for the pinned Deco SDK.
- The machine running it must be able to reach both devices on your network.

## Install

    python3 -m venv .venv
    .venv/bin/pip install -r requirements.txt

With uv: `uv venv --python 3.14 .venv && uv pip install --python .venv/bin/python -r requirements.txt`

## Connect your devices (once)

    .venv/bin/python setup_credentials.py

It asks for each password with hidden input (twice, to catch typos), tests the login, and saves it to the macOS Keychain (service `homenet`, accounts `deco` and `pihole`). Press Enter at a prompt to skip that device. No restart needed: the server picks up new credentials within a poll or two.

- Use a Pi-hole **app password** (Pi-hole Settings, Web interface / API, "Configure app password"; it may need Expert mode on), not your main password. It works with two-factor on and can be revoked on its own.
- The Deco allows **one admin session at a time**. Close the TP-Link phone app while connecting.
- Passwords never go in a file, an environment variable, a log or the page.

## Run

    ./run.sh                          # http://127.0.0.1:8765, this machine only
    # Access remotely with the owner-gated Tailscale portal or a trusted SSH tunnel.

Until a device is connected the page starts empty and says so in the header. If you put a `data/snapshot.json` in place (the same `devices` and `nodes` shape the API returns), it is shown as a clearly labelled snapshot.

## How it works

    Deco mesh ──┐                              ┌── page ┐
                ├── poller ── shared state ────┼── page ├── GET /api/stream
    Pi-hole ────┘  (background)   (cache)      └── page ┘

- One background poller reads both devices **in parallel** and keeps the result in memory. Browsers only read that cache, so ten open tabs cost the Deco nothing extra.
- Each new reading is pushed to every open page over Server-Sent Events (`/api/stream`). Polling is fast while a page is open (`POLL_ACTIVE`, 0.3 s pause) and slow when none is (`POLL_IDLE`, 30 s).
- The Deco is slow: a client-list read takes 2 to 5 seconds. So data updates about every 5 seconds, and the header shows its age. Slow-changing data (mesh nodes, internet status, which node each client is on, the blocked list) refreshes about once a minute in a background thread.
- If a device hiccups, the last good data stays on screen for 45 seconds with a warning. A device that disappears from the Deco's list stays listed for 60 seconds before it counts as having left, because the Deco drops sleeping devices for a few seconds at a time. Join and leave events start 75 seconds after the server starts.
- A password a device **rejects** is never retried until you save a different one, so a typo cannot lock you out of the Deco.
- The page builds every element with DOM calls and text nodes, never `innerHTML`: device names come from the network and are not trusted. Typing in a box, a click in progress and a text selection are never interrupted by an update.

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `DECO_HOST` | `192.168.68.1` | Address of the main Deco |
| `PIHOLE_HOST` | `192.168.68.111` | Address of the Pi-hole |
| `POLL_ACTIVE` | `0.3` | Seconds to pause between polls while a page is open |
| `POLL_IDLE` | `30` | Seconds to pause between polls when no page is open |
| `PORT` | `8765` | Port to serve on |
| `HOMENET_HOST` | `127.0.0.1` | Only accepted bind value in the launcher |

Do not name the bind variable `HOST`: zsh sets `$HOST` to your machine's hostname, which would silently expose the server.

## HTTP API

| Method and path | What it does |
|---|---|
| `GET /api/overview` | The latest reading as JSON (devices, nodes, totals, Pi-hole, events) |
| `GET /api/stream` | The same, pushed as Server-Sent Events after every poll |
| `GET /api/pihole/queries` | The latest 30 Pi-hole queries |
| `POST /api/devices/{mac}/block` and `/unblock` | Block or unblock a device on the Deco |
| `POST /api/devices/{mac}/rename` | Rename a device (`{"name": "..."}`) |
| `POST /api/pihole/blocking` | Turn blocking on or off (`{"enabled": false, "timer": 300}`) |
| `POST /api/pihole/domains` | Add a domain to the allow or deny list (`{"domain": "...", "kind": "deny"}`) |

Every `POST` needs the header `X-Homenet: 1`; without it the server answers 403. A web page on another site cannot send that header without a preflight, so it cannot trigger a block or a pause from another tab.

## Security

- **The loopback service trusts local processes, not LAN devices.** The launcher refuses non-loopback binding. Remote access uses a Tailscale identity check at the portal or an authenticated SSH tunnel. The `X-Homenet` header is a browser cross-site protection, not a password. Never start Uvicorn manually on a LAN address.
- Credentials live in macOS Keychain or in systemd encrypted credential files on the Pi. The CA certificate deployed to `/opt/homenet/certs/` is public; do not copy the TLS private key. Replace the public CA copy if the Pi-hole CA is rotated. `data/` is private and git-ignored.
- Block and allow/deny buttons ask for confirmation in the page before anything is sent.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Header says SNAPSHOT, or the Pi-hole section says "not connected" | No password in the Keychain yet. Run `setup_credentials.py` |
| `[Errno 65] No route to host` in Terminal, but `curl` works | Terminal.app's Python is blocked from the local network. The setup script then saves the password untested and the server tests it on its first poll; the header shows the result. If it persists, allow Terminal under System Settings, Privacy & Security, Local Network |
| Header says the Deco rejected the password | Run `setup_credentials.py` again with the right one. The server will not retry the old one |
| Deco login fails while the TP-Link app is open | One admin session at a time. Close the app |
| First load takes 10 to 30 seconds | The Deco is logging in. Later updates are faster |
| The Pi-hole counts only one or two devices under "DNS" | Most devices are not using the Pi-hole for DNS. Point the router's DHCP DNS setting at the Pi-hole |
| A phone shows up under a new address | Phones use random MAC addresses (tagged `random-mac`), and the address can change |

## Project layout

    app/                 FastAPI backend
      main.py              poller, shared state, SSE stream and API
      deco.py              TP-Link Deco adapter (one session, slow-data refresh thread)
      pihole.py            Pi-hole v6 REST adapter
      store.py             first/last seen, joins and leaves, speed history
      config.py            hosts, poll timing, Keychain access
    static/              the page
      index.html, app.css, app.js
      demo.js              the invented network behind /?demo=1
      fonts/               VT323, IBM Plex Mono and Sans, Source Serif 4 (SIL Open Font License)
      paper.html           an earlier light theme, kept at /static/paper.html
    docs/screenshots/    the images above, taken in demo mode
    setup_credentials.py   stores passwords in the Keychain
    clear_events.py        clears the join/leave history (stop the server first)

## Known gaps

- Block, unblock, rename, Pi-hole pause and allow/deny are written against the SDK and Pi-hole docs but have not been tested on real hardware.
- No "pause the Pi-hole for this one device" (that needs Pi-hole groups).
- The Deco's own web UI does not label upload and download; the direction comes from the SDK's field names.
- Only a Deco M5 mesh and Pi-hole v6 have been tried.
- No license has been chosen yet, so by default all rights are reserved. The bundled fonts are under the SIL Open Font License.
