#!/bin/zsh
# This control panel trusts the local host. Use the owner-gated Tailscale portal or SSH.
if [[ ${HOMENET_HOST:-127.0.0.1} != 127.0.0.1 ]]; then
  print -u2 'Homenet refuses a non-loopback bind. Use the Tailscale portal or an SSH tunnel.'
  exit 64
fi
cd "$(dirname "$0")" || exit 1
exec .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port "${PORT:-8765}" --no-proxy-headers
