import sqlite3
from contextlib import closing
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from app.audit import ActionAudit
from app.quality import parse_ping, dns

class AuditTests(unittest.TestCase):
    def test_intent_committed_before_device_call(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'log.db'
            def receipt():
                with closing(sqlite3.connect(p)) as db: return db.execute('SELECT action,target,outcome FROM actions').fetchone()
            def observe(): self.assertEqual(receipt(), ('pause','300s','pending')); return 7
            self.assertEqual(ActionAudit(p).call('pause','300s',observe),7)
            self.assertEqual(receipt(),('pause','300s','acknowledged'))
    def test_timeout_not_replayed_or_described_as_definite_failure(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'log'; command=Mock(side_effect=TimeoutError())
            with self.assertRaises(TimeoutError): ActionAudit(p).call('block','device',command)
            command.assert_called_once()
            with closing(sqlite3.connect(p)) as db: self.assertEqual(db.execute('select outcome from actions').fetchone()[0],'not-confirmed')
    def test_no_command_without_durable_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            command=Mock()
            with self.assertRaises(sqlite3.Error): ActionAudit(Path(d)/'missing'/'db').call('resume','',command)
            command.assert_not_called()

class QualityTests(unittest.TestCase):
    def test_probe_result_or_unknown(self):
        self.assertEqual(parse_ping('3 packets transmitted, 3 received, 0% packet loss\nrtt min/avg/max/mdev = 2.2/3.3/4.4/0.9 ms'),{'latency_ms':3.3,'jitter_ms':0.9,'loss_pct':0})
        self.assertEqual(parse_ping('100% packet loss'),{'latency_ms':None,'jitter_ms':None,'loss_pct':100})
        self.assertIsNone(parse_ping('permission denied')['loss_pct'])
    def test_dns_requires_answer_not_only_elapsed_time(self):
        for out, expected in [('status: NOERROR, ANSWER: 1\n;; Query time: 0 msec',True),('status: SERVFAIL, ANSWER: 0\n;; Query time: 10 msec',False),('',False)]:
            with patch('app.quality.command',return_value=out): self.assertEqual(dns()['answered'],expected)
