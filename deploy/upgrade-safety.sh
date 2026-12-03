#!/bin/sh
# Pi-only, run from a private staging directory holding app/, static/ and deploy/.
# Never start a second Deco poller. Do not auto-start an older cleartext credential path.
set -eu
base=/opt/homenet/app-root
unit=/etc/systemd/system/homenet.service
python=/opt/homenet/python/bin/python3
export PYTHONPATH=/opt/homenet/packages PYTHONDONTWRITEBYTECODE=1
[ -s /opt/homenet/certs/pihole-ca.crt ] && [ -L "$base/data" ]
[ "$(curl -sS --noproxy '*' --max-time 6 --cacert /opt/homenet/certs/pihole-ca.crt --resolve pi.hole:443:127.0.0.1 -o /dev/null -w '%{http_code}' https://pi.hole/api/auth)" = 401 ]
mkdir -p data
"$python" -B -c 'from app.main import app; from app.store import Store; from app.audit import ActionAudit; assert callable(Store.flush); print("Staged app imports OK; no poller started")'
sudo -n systemd-analyze verify "$PWD/deploy/homenet.service"
backup=$(sudo -n mktemp -d /opt/homenet/rollback-safety.XXXXXXXX)
sudo -n cp -a "$base/app" "$backup/app"; sudo -n install -d -m700 "$backup/static"; sudo -n cp -p "$unit" "$backup/homenet.service"
for f in index.html app.js app-paper.js; do sudo -n cp -p "$base/static/$f" "$backup/static/$f"; done
printf 'Rollback copy: %s\n' "$backup"
sudo -n systemctl stop homenet.service
sudo -n cp -p /var/lib/homenet/seen.json "$backup/seen.json"
sudo -n chmod 600 "$backup/seen.json"
sudo -n install -m644 app/*.py "$base/app/"
sudo -n install -m644 static/index.html static/app.js static/app-paper.js "$base/static/"
sudo -n install -m644 deploy/homenet.service "$unit"
sudo -n systemctl daemon-reload; sudo -n systemctl start homenet.service
for i in $(seq 1 40); do
  if curl -fsS --max-time 4 http://127.0.0.1:8765/api/overview 2>/dev/null | /usr/bin/python3 -c 'import sys,json; s=json.load(sys.stdin)["source"]; print("Deco:",s["deco"],"Pi-hole:",s["pihole"]); sys.exit(s["pihole"] != "live")' 2>/dev/null; then
    systemctl is-active homenet pihole-FTL pi-portal; exit 0
  fi
  sleep 2
done
printf 'Homenet failed live verification; keep troubleshooting. Private history and rollback files were retained at %s. No fallback to plaintext.\n' "$backup" >&2; exit 1
