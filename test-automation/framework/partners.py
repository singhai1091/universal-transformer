"""Fictional partner systems for the api suite, started on this machine for the run: an HTTPS server that requires
a client certificate (mutual TLS, from a private CA made here) and an SFTP server with its own host key.
Nothing here is a real certificate, key or password."""
from __future__ import annotations

import asyncio
import datetime as dt
import http.server
import ipaddress
import json
import secrets
import ssl
import tempfile
import threading
from pathlib import Path


# ------------------------------------------------------------------ certificates
def _pki() -> dict:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    def cert(subject, key, issuer=None, issuer_key=None, ca=False, ip=None, days=365):
        now = dt.datetime.now(dt.timezone.utc)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)])
        b = (x509.CertificateBuilder().subject_name(name).issuer_name(issuer.subject if issuer else name)
             .public_key(key.public_key()).serial_number(x509.random_serial_number())
             .not_valid_before(now - dt.timedelta(minutes=1)).not_valid_after(now + dt.timedelta(days=days))
             .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
             .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
             .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key((issuer_key or key).public_key()),
                            critical=False))
        if ca:
            b = b.add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                              content_commitment=False, key_encipherment=False,
                                              data_encipherment=False, key_agreement=False, encipher_only=False,
                                              decipher_only=False), critical=True)
        if ip:
            b = b.add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(ip))]),
                                critical=False)
        return b.sign(issuer_key or key, hashes.SHA256())

    pem = lambda c: c.public_bytes(serialization.Encoding.PEM).decode()            # noqa: E731
    kpem = lambda k: k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,  # noqa: E731
                                     serialization.NoEncryption()).decode()
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = cert("Fictional Partner Test CA", ca_key, ca=True)
    srv_key = ec.generate_private_key(ec.SECP256R1())
    srv = cert("127.0.0.1", srv_key, ca, ca_key, ip="127.0.0.1")
    cli_key = ec.generate_private_key(ec.SECP256R1())
    cli = cert("parley-test-client", cli_key, ca, ca_key, days=20)
    return {"ca": pem(ca), "server_cert": pem(srv), "server_key": kpem(srv_key),
            "client_cert": pem(cli), "client_key": kpem(cli_key)}


class HttpsPartner:
    """Accepts POSTs only from a client certificate signed by the test CA; remembers who sent what."""

    def __init__(self):
        self.pki = _pki()
        d = Path(tempfile.mkdtemp(prefix="parley-pki-"))
        (d / "srv.pem").write_text(self.pki["server_cert"])
        (d / "srv.key").write_text(self.pki["server_key"])
        (d / "ca.pem").write_text(self.pki["ca"])
        self.seen: list[dict] = []
        seen = self.seen

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                subject = dict(x[0] for x in self.connection.getpeercert()["subject"])
                seen.append({"client": subject.get("commonName"), "body": body.decode(errors="replace"),
                             "correlation_id": self.headers.get("X-Correlation-Id")})
                out = json.dumps({"status": "ACCP"}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

            def do_HEAD(self):
                self.send_response(200)
                self.end_headers()

            def log_message(self, *a):
                pass

        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(d / "srv.pem", d / "srv.key")
        ctx.load_verify_locations(d / "ca.pem")
        ctx.verify_mode = ssl.CERT_REQUIRED
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.httpd.socket = ctx.wrap_socket(self.httpd.socket, server_side=True)
        self.url = f"https://127.0.0.1:{self.httpd.server_address[1]}/payments"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def env(self) -> dict:
        """The secrets Parley needs, under the names the test integration uses."""
        return {"TA_PARTNER_CERT": self.pki["client_cert"], "TA_PARTNER_KEY": self.pki["client_key"],
                "TA_PARTNER_CA": self.pki["ca"]}

    def stop(self) -> None:
        self.httpd.shutdown()


class SftpPartner:
    """An SFTP server (asyncssh) with inbound/ and outbound/ folders and a password for user 'partner'."""

    def __init__(self):
        import asyncssh
        self.root = Path(tempfile.mkdtemp(prefix="parley-sftp-"))
        (self.root / "inbound").mkdir()
        (self.root / "outbound").mkdir()
        self.password = "ta-" + secrets.token_urlsafe(12)
        host_key = asyncssh.generate_private_key("ssh-ed25519")
        self.fingerprint = host_key.get_fingerprint("sha256")
        password = self.password
        root = str(self.root)

        class Srv(asyncssh.SSHServer):
            def begin_auth(self, username):
                return True

            def password_auth_supported(self):
                return True

            def validate_password(self, username, pw):
                return username == "partner" and pw == password

        self.loop = asyncio.new_event_loop()
        ready = threading.Event()
        box: dict = {}

        async def start():
            box["srv"] = await asyncssh.listen("127.0.0.1", 0, server_host_keys=[host_key], server_factory=Srv,
                                               sftp_factory=lambda chan: asyncssh.SFTPServer(chan, chroot=root))
            ready.set()

        def run():
            asyncio.set_event_loop(self.loop)
            self.loop.run_until_complete(start())
            self.loop.run_forever()

        threading.Thread(target=run, daemon=True).start()
        if not ready.wait(15):
            raise RuntimeError("SFTP test server did not start")
        self.srv = box["srv"]
        self.port = self.srv.sockets[0].getsockname()[1]

    def env(self) -> dict:
        return {"TA_SFTP_USER": "partner", "TA_SFTP_PASSWORD": self.password}

    def stop(self) -> None:
        self.loop.call_soon_threadsafe(self.srv.close)
        self.loop.call_soon_threadsafe(self.loop.stop)


# ------------------------------------------------------------------ a Git host (roadmap item 26)
class GitPartner:
    """A fictional GitHub-style Git host on this machine (plain HTTP on 127.0.0.1): one repository with pull
    requests, reviews, comments and status checks, kept in memory (tests/gitfake.py)."""

    TOKEN, HOOK = "tok", "ta-webhook-secret"

    def __init__(self):
        import httpx
        from tests.gitfake import Repo
        self.repo = Repo()
        repo = self.repo

        class H(http.server.BaseHTTPRequestHandler):
            def _any(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0) or 0))
                req = httpx.Request(self.command, f"http://git.local{self.path}", headers=dict(self.headers), content=body)
                try:
                    r = repo._github(req)
                except KeyError as e:
                    r = httpx.Response(404, json={"message": f"not found {e}"})
                data = r.content
                self.send_response(r.status_code)
                self.send_header("Content-Type", r.headers.get("content-type", "application/json"))
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_POST = do_PATCH = do_PUT = do_DELETE = _any

            def log_message(self, *a):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def env(self) -> dict:
        return {"TA_GIT_TOKEN": self.TOKEN, "TA_GIT_WEBHOOK": self.HOOK}

    def settings(self, enabled: bool = True) -> dict:
        return {"enabled": enabled, "provider": "github", "api_url": self.url, "repo": "acme/parley-config",
                "branch": "main", "path": "parley", "token_secret": "TA_GIT_TOKEN", "webhook_secret": "TA_GIT_WEBHOOK"}

    def webhook(self, kind: str, n: int) -> tuple[bytes, dict]:
        """The body and headers GitHub sends for a pull-request event, signed with the shared secret."""
        import hashlib
        import hmac
        action = {"opened": "opened", "updated": "synchronize", "merged": "closed", "closed": "closed"}[kind]
        body = json.dumps({"action": action, "pull_request": {"number": n, "merged": kind == "merged",
                                                              "base": {"ref": "main"}}}).encode()
        sig = "sha256=" + hmac.new(self.HOOK.encode(), body, hashlib.sha256).hexdigest()
        return body, {"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": sig, "Content-Type": "application/json"}

    def stop(self) -> None:
        self.httpd.shutdown()


class TeamsPartner:
    """Stands in for a Microsoft Teams channel's Workflows webhook: records every card posted to it. Its address is
    given to the Parley under test as the secret TA_TEAMS_WEBHOOK, as a bank keeps the real address."""

    def __init__(self):
        self.seen: list[dict] = []
        seen = self.seen

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                seen.append({"path": self.path, "body": json.loads(body or b"{}")})
                self.send_response(202)
                self.end_headers()

            def log_message(self, *a):
                pass

        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}/workflows/payments-ops"

    def env(self) -> dict:
        return {"TA_TEAMS_WEBHOOK": self.url}

    def cards(self) -> list[dict]:
        return [s["body"]["attachments"][0]["content"] for s in self.seen if s["body"].get("attachments")]

    def stop(self) -> None:
        self.srv.shutdown()
