"""Roadmap item 47: outbound HTTPS with a client certificate (mutual TLS) and a private CA, against a real server
that requires a client certificate. Everything is generated here; nothing is a real certificate."""
import datetime as dt
import http.server
import json
import ssl
import threading

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app import secret_store, tlsconf
from app.connectors import DeliveryError
from app.connectors.http import send
from app.schemas import Endpoint
from app.transform import live

TOK = {"X-Admin-Token": "admin-secret"}


def _pem(obj) -> str:
    return obj.public_bytes(serialization.Encoding.PEM).decode()


def _key_pem(k, password: bytes | None = None) -> str:
    enc = serialization.BestAvailableEncryption(password) if password else serialization.NoEncryption()
    return k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, enc).decode()


def _cert(subject: str, key, issuer=None, issuer_key=None, ca=False, san=None, days=365):
    now = dt.datetime.now(dt.timezone.utc)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, subject)])
    b = (x509.CertificateBuilder().subject_name(name).issuer_name(issuer.subject if issuer else name)
         .public_key(key.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(now - dt.timedelta(minutes=1)).not_valid_after(now + dt.timedelta(days=days))
         .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
         .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
         .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(
             (issuer_key or key).public_key()), critical=False))
    if ca:
        b = b.add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                          content_commitment=False, key_encipherment=False, data_encipherment=False,
                                          key_agreement=False, encipher_only=False, decipher_only=False), critical=True)
    if san:
        import ipaddress
        b = b.add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(san))]), critical=False)
    return b.sign(issuer_key or key, hashes.SHA256())


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    d = tmp_path_factory.mktemp("pki")
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = _cert("Fictional Hub Test CA", ca_key, ca=True)
    srv_key = ec.generate_private_key(ec.SECP256R1())
    srv = _cert("127.0.0.1", srv_key, ca, ca_key, san="127.0.0.1")
    cli_key = ec.generate_private_key(ec.SECP256R1())
    cli = _cert("parley-test-client", cli_key, ca, ca_key, days=20)
    other_key = ec.generate_private_key(ec.SECP256R1())
    (d / "srv.pem").write_text(_pem(srv))
    (d / "srv.key").write_text(_key_pem(srv_key))
    (d / "ca.pem").write_text(_pem(ca))
    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            seen.append((self.connection.getpeercert()["subject"], body))
            self._reply({"status": "ACCP"})

        def do_GET(self):
            self._reply({"bic": "FICTSGSG"})

        def do_HEAD(self):
            self.send_response(200)
            self.end_headers()

        def _reply(self, obj):
            b = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *a):
            pass

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(d / "srv.pem", d / "srv.key")
    ctx.verify_mode = ssl.CERT_REQUIRED                    # the server insists on a client certificate
    ctx.load_verify_locations(d / "ca.pem")
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    (d / "cli.pem").write_text(_pem(cli))
    yield {"url": f"https://127.0.0.1:{httpd.server_address[1]}", "ca": _pem(ca), "cert": _pem(cli),
           "key": _key_pem(cli_key), "key_enc": _key_pem(cli_key, b"pw-for-tests"),
           "other_key": _key_pem(other_key), "cert_file": str(d / "cli.pem"), "seen": seen}
    httpd.shutdown()


@pytest.fixture
def env(monkeypatch, pki):
    def put(**kv):
        for k, v in kv.items():
            monkeypatch.setenv(k, v)
        secret_store.reset()
    put(HUB_CERT=pki["cert"], HUB_KEY=pki["key"], HUB_CA=pki["ca"])
    yield put
    secret_store.reset()


def ep(pki, **tls):
    return Endpoint(type="http", url=pki["url"] + "/pacs008", tls=tls or None)


def test_delivery_with_a_client_certificate(pki, env):
    r = send(ep(pki, client_cert_env="HUB_CERT", client_key_env="HUB_KEY", ca_env="HUB_CA"),
             '{"x":1}', "application/json", {})
    assert r.status == 200 and json.loads(r.body) == {"status": "ACCP"}
    assert ((("commonName", "parley-test-client"),),) == pki["seen"][-1][0]   # the server saw our certificate


def test_without_the_certificate_the_server_refuses(pki, env):
    with pytest.raises(DeliveryError):
        send(ep(pki, ca_env="HUB_CA"), "{}", "application/json", {})


def test_a_private_ca_is_needed_to_trust_the_partner(pki, env):
    with pytest.raises(DeliveryError, match="(?i)certificate"):
        send(ep(pki, client_cert_env="HUB_CERT", client_key_env="HUB_KEY"), "{}", "application/json", {})


def test_encrypted_key_and_mounted_certificate_file(pki, env):
    env(HUB_CERT=pki["cert_file"], HUB_KEY=pki["key_enc"], HUB_KEY_PW="pw-for-tests")
    r = send(ep(pki, client_cert_env="HUB_CERT", client_key_env="HUB_KEY", key_password_env="HUB_KEY_PW",
                ca_env="HUB_CA"), "{}", "application/json", {})
    assert r.status == 200


@pytest.mark.parametrize("change,msg", [
    ({"HUB_KEY": "other_key"}, "don't load together"),
    ({"HUB_CERT": "not-a-pem-and-not-a-file"}, "neither PEM text nor"),
])
def test_clear_errors_and_no_retry(pki, env, change, msg):
    env(**{k: pki.get(v, v) for k, v in change.items()})
    with pytest.raises(DeliveryError, match=msg) as e:
        send(ep(pki, client_cert_env="HUB_CERT", client_key_env="HUB_KEY", ca_env="HUB_CA"), "{}", "x/y", {})
    assert e.value.retryable is False


def test_missing_secret_and_missing_key(pki, env):
    with pytest.raises(DeliveryError, match="NOPE_CERT"):
        send(ep(pki, client_cert_env="NOPE_CERT", client_key_env="HUB_KEY"), "{}", "x/y", {})
    with pytest.raises(DeliveryError, match="needs tls.client_key_env"):
        send(ep(pki, client_cert_env="HUB_CERT"), "{}", "x/y", {})


def test_unknown_tls_keys_are_refused():
    with pytest.raises(ValueError):
        Endpoint(type="http", url="https://x", tls={"verify": False})          # verification can't be turned off


def test_live_lookup_with_a_client_certificate(pki, env):
    spec = {"url": pki["url"] + "/bic/{value}", "result": "bic", "cache_seconds": 0,
            "tls": {"client_cert_env": "HUB_CERT", "client_key_env": "HUB_KEY", "ca_env": "HUB_CA"}}
    value, _ms, cached = live.call_api(spec, "ACC-1")
    assert value == "FICTSGSG" and not cached


def test_test_connection_shows_the_certificate_and_its_expiry(pki, env):
    from app import conntest
    e = ep(pki, client_cert_env="HUB_CERT", client_key_env="HUB_KEY", ca_env="HUB_CA")
    secrets, conn = conntest.endpoint_checks(e, outbound=True)
    assert secrets["ok"] and "HUB_CERT" in secrets["detail"] and "HUB_CA" in secrets["detail"]
    assert conn["ok"], conn
    assert "CN=parley-test-client" in conn["detail"] and "expires in" in conn["detail"]   # 20 days: warned
