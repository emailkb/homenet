"""Unprivileged Pi timer: fixed-target ICMP and actual Pi-hole DNS queries, no router credentials."""
import concurrent.futures
import datetime as dt
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path


def command(*argv):
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=7, env=dict(os.environ, LC_ALL='C'))
        return r.stdout
    except (OSError, subprocess.TimeoutExpired):
        return ''


def parse_ping(output):
    loss = re.search(r'(\d+(?:\.\d+)?)% packet loss', output)
    rtt = re.search(r'=\s*[\d.]+/([\d.]+)/[\d.]+/([\d.]+) ms', output)
    return {'loss_pct': float(loss[1]) if loss else None, 'latency_ms': float(rtt[1]) if rtt else None,
            'jitter_ms': float(rtt[2]) if rtt else None}


def probe(host):
    return parse_ping(command('ping', '-n', '-c', '3', '-w', '5', host))


def dns():
    out = command('dig', '+time=2', '+tries=1', '@127.0.0.1', 'example.org', 'A')
    ms = re.search(r'Query time: (\d+) msec', out)
    status = re.search(r'status: (\w+)', out)
    return {'rcode': status[1] if status else None, 'latency_ms': int(ms[1]) if ms else None,
            'answered': bool(status and status[1]=='NOERROR' and re.search(r'ANSWER: [1-9]\d*', out))}


def sample():
    route = re.search(r'^default via ([\d.]+)', command('ip','-4','route','show','default'), re.M)
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        gateway = pool.submit(probe,route[1]) if route else None
        external = pool.submit(probe,'1.1.1.1'); resolver = pool.submit(dns)
        return {'measured_at':dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
                'gateway': gateway.result() if gateway else parse_ping(''), 'external':external.result(), 'dns':resolver.result()}


def main():
    path = Path(os.environ['STATE_DIRECTORY'])/'quality.json'
    reading = sample(); fd, name = tempfile.mkstemp(dir=path.parent, prefix='.quality-')
    try:
        with os.fdopen(fd,'w') as f: json.dump(reading,f)
        os.replace(name,path)
    finally:
        Path(name).unlink(missing_ok=True)
    print('DNS answer=' + str(reading['dns']['answered']) + ', external ICMP loss=' + str(reading['external']['loss_pct']))

if __name__=='__main__': main()
