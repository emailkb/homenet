# homenet

One live page for a TP-Link Deco mesh and a Pi-hole (v6). Black-and-green terminal look, updates pushed to the page without refreshing. Built on macOS: passwords are stored in the macOS Keychain.

Defaults assume the Deco at `192.168.68.1` and the Pi-hole at `192.168.68.111`. Change them with the `DECO_HOST` and `PIHOLE_HOST` environment variables.

## Install

Needs Python 3.10 or newer (the Deco SDK needs a recent one; 3.14 was used).

    python3 -m venv .venv
    .venv/bin/pip install -r requirements.txt

With uv: `uv venv --python 3.14 .venv && uv pip install --python .venv/bin/python -r requirements.txt`

## Connect the devices (once)

    .venv/bin/python setup_credentials.py

Prompts with hidden input (each password twice), tests the login, saves to the macOS Keychain (service `homenet`, accounts `deco` and `pihole`). No restart needed: the poller picks up new credentials on its next cycle.

- Use a Pi-hole app password (Pi-hole Settings), not the main password.
- The Deco allows one admin session at a time, so close the TP-Link app while testing.
- If Terminal.app cannot reach the Deco ("No route to host" even though `curl` works), the script saves the password untested and the server tests it on its first poll. The page header shows the result.

## Run

    ./run.sh                          # http://127.0.0.1:8765, this Mac only
    HOMENET_HOST=0.0.0.0 ./run.sh     # open to the LAN: the page has no login, only do this on a trusted network

Never name the variable `HOST`: zsh sets it to the machine's hostname, which would silently expose the server.

Without credentials the page starts empty and says so in the header. Writes are refused until the Deco or Pi-hole is connected. If you put a `data/snapshot.json` there (same shape the API returns: `devices` and `nodes`), it is shown as a clearly labelled snapshot. `data/` is git-ignored because it holds device names and MAC addresses.

## How it stays live

The server polls the Deco and Pi-hole in the background and pushes every new overview to open pages over Server-Sent Events (`/api/stream`). Polling is fast while a page is open (`POLL_ACTIVE`, 0.3 s pause) and slow when none is (`POLL_IDLE`, 30 s). The clock ticks every second; data arrives as fast as the Deco answers (4-5 s per read) and the header shows how old it is. If a device hiccups, the last good data stays up for 45 s with a warning. A device that disappears stays listed for 60 s before it counts as having left. Join/leave events start 75 s after the server starts.

## What it does

- Devices: live table, per-device speed history, rename, block/unblock (Deco), DNS queries and block rate per device (Pi-hole).
- Pi-hole: pause/resume with timer, 24 h chart, top blocked domains, query log, allow/deny a domain.
- Activity: joins and leaves, kept in `data/seen.json` (git-ignored).

## Layout

- `app/` FastAPI backend: `main.py` poller + API, `deco.py`, `pihole.py`, `store.py`.
- `static/` the page: `index.html`, `app.css`, `app.js`, `fonts/` (VT323, IBM Plex Mono and Sans, Source Serif 4: all SIL Open Font License). The earlier light "paper" theme is at `/static/paper.html`.
- Writes need an `X-Homenet: 1` header (blocks cross-site form posts). A rejected password is never retried until you save a new one, so the Deco is not locked out.

## Known gaps

- Block/unblock, rename, Pi-hole pause and allow/deny have not been tested against real hardware.
- Per-device "pause Pi-hole for this device" is not built (needs Pi-hole groups).
- The Deco gives no up/down labels in its web UI, so the speed direction comes from the SDK field names.
- Only the Deco M5 mesh and Pi-hole v6 have been tried.
