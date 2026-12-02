"""Clears the join/leave history in data/seen.json (keeps first-seen times). Stop the server first."""
import json
from pathlib import Path

p = Path(__file__).parent / "data" / "seen.json"
d = json.loads(p.read_text())
n = len(d.get("events", []))
d["events"] = []
p.write_text(json.dumps(d))
print(f"cleared {n} events; kept {len(d.get('seen', {}))} devices")
