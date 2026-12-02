#!/bin/zsh
# Serves on this Mac only. Set HOMENET_HOST=0.0.0.0 to open it to the LAN (there is no login on the page).
# Not named HOST on purpose: zsh sets $HOST to the machine's hostname, which would silently expose the server.
cd "$(dirname "$0")"
exec .venv/bin/uvicorn app.main:app --host "${HOMENET_HOST:-127.0.0.1}" --port "${PORT:-8765}"
