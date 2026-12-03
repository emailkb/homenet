"""Offline: real TLS over AF_UNIX socketpairs, fake Pi-hole credentials, no device or poller."""
import json
import os
import socket
import ssl
import tempfile
import threading
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from httpcore._backends.sync import SyncBackend, SyncStream
from pydantic import ValidationError

import setup_credentials
from app.pihole import PiholeSource, pihole_client

TARGET = "192.0.2.10"  # documentation-only; not contacted, even on loopback
SESSION = {"session": {"valid": True, "sid": "fixture-sid"}}
BAD_PAUSES = [None, 0, -1, 14_401, 10**30, False, True, "300", 1.0, 1.5, [], {}]


def make_tls_fixture(directory):
    """Ephemeral CA and a server certificate whose only SAN is pi.hole (not TARGET)."""
    now = datetime.now(timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "Homenet test CA")])

    def certificate(name, key, ca):
        builder = (x509.CertificateBuilder().subject_name(name).issuer_name(ca_name)
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=1))
                   .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
                   .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), False)
                   .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False)
                   .add_extension(x509.KeyUsage(True, False, False, False, False, ca, ca, False, False), True))
        if not ca:
            builder = builder.add_extension(x509.SubjectAlternativeName([x509.DNSName("pi.hole")]), False)
        return builder.sign(ca_key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)

    ca_file, leaf_file, key_file = (directory / name for name in ("ca.pem", "server.pem", "server.key"))
    ca_file.write_bytes(certificate(ca_name, ca_key, True))
    leaf_file.write_bytes(certificate(x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "fixture")]), leaf_key, False))
    key_file.write_bytes(leaf_key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                               serialization.NoEncryption()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(leaf_file, key_file)
    return ca_file, context


@contextmanager
def tls_peer(context, redirect=False):
    """Replace only TCP dialing; exercise actual httpx, httpcore, and TLS verification."""
    dials, sni, requests, threads, errors = [], [], [], [], []
    context.set_servername_callback(lambda _, name, ctx: sni.append(name))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def handle_api(self):
            data = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            requests.append((self.command, self.path, self.headers["Host"], self.headers["X-FTL-SID"],
                             json.loads(data) if data else None))
            body = json.dumps(SESSION if self.command == "POST" and self.path == "/api/auth" else {}).encode()
            self.send_response(307 if redirect else 200)
            if redirect:
                self.send_header("Location", "http://redirect.invalid/")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_POST = do_DELETE = do_GET = handle_api

    def serve(sock):
        with sock:
            try:
                with context.wrap_socket(sock, server_side=True) as stream:
                    Handler(stream, ("fixture", 0), Mock())
            except ssl.SSLError:
                pass  # expected when the client rejects the certificate
            except Exception as exc:
                errors.append(exc)

    def dial(*, host, port, **kwargs):
        dials.append((host, port))
        client, server = socket.socketpair()
        server.settimeout(4)
        thread = threading.Thread(target=serve, args=(server,), daemon=True)
        threads.append(thread)
        thread.start()
        return SyncStream(client)

    with patch.object(SyncBackend, "connect_tcp", side_effect=dial), \
            patch("socket.create_connection", side_effect=AssertionError("unexpected network access")):
        try:
            yield dials, sni, requests
        finally:
            for thread in threads:
                thread.join(5)
                if thread.is_alive():
                    raise AssertionError("test TLS server did not stop")
            if errors:
                raise errors[0]


class TLSTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.ca, cls.server = make_tls_fixture(Path(temp.name))

    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"PIHOLE_CA_FILE": str(self.ca), "NO_PROXY": "",
                                                  "HTTPS_PROXY": "http://proxy.invalid:8080"}))
        os.environ.pop("PIHOLE_TLS_NAME", None)  # exercise the documented default

    def test_adapter_dials_ip_and_uses_tls_name_for_sni_verification_and_host(self):
        with tls_peer(self.server) as (dials, names, requests):
            source = PiholeSource(TARGET + ":8443", "fixture-password")
            self.addCleanup(source._http.close)
            source.set_blocking(False, 14_400)
            source.set_blocking(True)
        self.assertEqual(dials, [(TARGET, 8443)] * 3)
        self.assertEqual(names, ["pi.hole"] * 3)
        self.assertEqual(requests, [
            ("POST", "/api/auth", "pi.hole:8443", None, {"password": "fixture-password"}),
            ("POST", "/api/dns/blocking", "pi.hole:8443", "fixture-sid", {"blocking": False, "timer": 14_400}),
            ("POST", "/api/dns/blocking", "pi.hole:8443", "fixture-sid", {"blocking": True}),
        ])

    def test_setup_authenticates_and_logs_out_over_the_same_verified_transport(self):
        with patch.object(setup_credentials.config, "PIHOLE_HOST", TARGET), tls_peer(self.server) as (dials, names, reqs):
            self.assertIsNone(setup_credentials.test_pihole("fixture-password"))
        self.assertEqual(dials, [(TARGET, 443)] * 2)
        self.assertEqual(names, ["pi.hole"] * 2)
        self.assertEqual(reqs, [("POST", "/api/auth", "pi.hole", None, {"password": "fixture-password"}),
                                ("DELETE", "/api/auth", "pi.hole", "fixture-sid", None)])

    def test_wrong_name_or_untrusted_ca_never_sends_http_or_retries(self):
        for wrong_name in [True, False]:
            with self.subTest(wrong_name=wrong_name), patch.dict(os.environ), tls_peer(self.server) as (dials, names, reqs):
                if wrong_name:
                    os.environ["PIHOLE_TLS_NAME"] = "wrong.example"
                else:
                    del os.environ["PIHOLE_CA_FILE"]  # default roots cannot trust the ephemeral private CA
                source = PiholeSource(TARGET, "fixture-password")
                self.addCleanup(source._http.close)
                with self.assertRaisesRegex(httpx.ConnectError, "CERTIFICATE_VERIFY_FAILED"):
                    source.queries()
                with patch.object(setup_credentials.config, "PIHOLE_HOST", TARGET):
                    self.assertIn("CERTIFICATE_VERIFY_FAILED", setup_credentials.test_pihole("fixture-password") or "")
                self.assertEqual(dials, [(TARGET, 443)] * 2)
                self.assertEqual(names, ["wrong.example" if wrong_name else "pi.hole"] * 2)
                self.assertEqual(reqs, [])

    def test_redirect_does_not_forward_credentials(self):
        with tls_peer(self.server, redirect=True) as (dials, names, reqs):
            with patch.object(setup_credentials.config, "PIHOLE_HOST", TARGET):
                self.assertIn("307", setup_credentials.test_pihole("fixture") or "")
            self.assertEqual(dials, [(TARGET, 443)])
            self.assertEqual(names, ["pi.hole"])
            self.assertEqual(len(reqs), 1)

    def test_bad_configuration_does_not_dial(self):
        with patch.object(SyncBackend, "connect_tcp", side_effect=AssertionError) as dial:
            for host in ["http://example.test", "bad@host", "host/path", "host?port=80"]:
                with self.subTest(host=host), self.assertRaises(ValueError):
                    pihole_client(host)
            with patch.dict(os.environ, {"PIHOLE_TLS_NAME": ""}), self.assertRaises(ValueError):
                PiholeSource(TARGET, "fixture").queries()
            with patch.dict(os.environ, {"PIHOLE_CA_FILE": ""}), self.assertRaises(ValueError):
                PiholeSource(TARGET, "fixture").queries()
            with patch.dict(os.environ, {"PIHOLE_CA_FILE": str(self.ca) + ".missing"}), self.assertRaises(FileNotFoundError):
                PiholeSource(TARGET, "fixture").queries()
            dial.assert_not_called()

    def test_failed_setup_cannot_save_pihole_credentials(self):
        with patch.object(setup_credentials, "keyring") as ring, patch("getpass.getpass", return_value="fixture"), \
                patch("builtins.print"):
            for err in ["No route to host", "[Errno 65]", "CERTIFICATE_VERIFY_FAILED"]:
                setup_credentials.ask("test", "pihole", Mock(return_value=err))
            ring.set_password.assert_not_called()


class CommandTests(unittest.TestCase):
    def test_direct_adapter_rejects_unbounded_or_coerced_input_before_network(self):
        source = PiholeSource(TARGET, "fixture")
        with patch.object(source, "_req") as send:
            for value in BAD_PAUSES:
                with self.subTest(timer=value), self.assertRaises(ValidationError):
                    source.set_blocking(False, value)
            for args in [(False,), (True, 300), (0, 300), ("false", 300)]:
                with self.subTest(args=args), self.assertRaises(ValidationError):
                    source.set_blocking(*args)
            send.assert_not_called()

    def test_writes_are_not_replayed(self):
        for operation in [lambda s: s.set_blocking(False, 300), lambda s: s.add_domain("example.test", "deny")]:
            for result in [401, 403, 503, 307, "timeout"]:
                with self.subTest(operation=operation, result=result):
                    sent = []

                    def reply(request):
                        sent.append(request.method)
                        if result == "timeout":
                            raise httpx.ReadTimeout("fixture", request=request)
                        return httpx.Response(result, headers={"Location": "http://other.invalid/"})

                    source = PiholeSource(TARGET, "fixture")
                    source._sid = "expired"
                    with httpx.Client(base_url="https://fixture.invalid/api/", transport=httpx.MockTransport(reply)) as source._http:
                        with self.assertRaises(httpx.HTTPError):
                            operation(source)
                    self.assertEqual(sent, ["POST"])
                    if result == 401:
                        self.assertIsNone(source._sid)

    def test_read_reauthenticates_only_once(self):
        for last_status in (200, 401):
            with self.subTest(last_status=last_status):
                replies = iter([(401, {}), (200, SESSION), (last_status, {"queries": []})])
                calls = []

                def reply(request):
                    calls.append((request.method, request.url.path, request.headers.get("X-FTL-SID")))
                    status, data = next(replies)
                    return httpx.Response(status, json=data)

                source = PiholeSource(TARGET, "fixture")
                source._sid = "expired"
                with httpx.Client(base_url="https://fixture.invalid/api/", transport=httpx.MockTransport(reply)) as source._http:
                    if last_status == 200:
                        self.assertEqual(source.queries(), [])
                    else:
                        with self.assertRaises(httpx.HTTPStatusError):
                            source.queries()
                        self.assertIsNone(source._sid)
                self.assertEqual(calls, [("GET", "/api/queries", "expired"), ("POST", "/api/auth", None),
                                         ("GET", "/api/queries", "fixture-sid")])


class RouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_pause_validation_and_resume_at_the_actual_ingress(self):
        from app import main
        source = Mock()
        # ASGITransport does not run lifespan. Stub the post-action refresh and audit so history,
        # real credentials, and devices are never touched.
        with patch.dict(main.S, {"pihole": source}), patch.object(main, "refresh_now", new_callable=AsyncMock), \
                patch.object(main.audit, "call", side_effect=lambda action, target, fn, *args: fn(*args)) as audit:
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test",
                                         headers={"X-Homenet": "1"}) as api:
                url = "/api/pihole/blocking"
                invalid = [{"enabled": False}, {"enabled": "false", "timer": 300}, {"enabled": True, "timer": 1},
                           *({"enabled": False, "timer": t} for t in BAD_PAUSES)]
                for payload in invalid:
                    with self.subTest(payload=payload):
                        self.assertEqual((await api.post(url, json=payload)).status_code, 422)
                source.set_blocking.assert_not_called()
                audit.assert_not_called()
                for payload in [{"enabled": False, "timer": 1}, {"enabled": False, "timer": 14_400}, {"enabled": True}]:
                    self.assertEqual((await api.post(url, json=payload)).status_code, 200)
                    source.set_blocking.assert_called_with(payload["enabled"], payload.get("timer"))
