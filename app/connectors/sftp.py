"""SFTP connector (roadmap item 15): pick up files from a partner's or ERP's SFTP server, and upload files to one.

    inbound:
      type: sftp
      sftp_host: sftp.partner.example.com
      host_key: "SHA256:nThbg6kXUpJWGl7E1IGOCspRomTxdCARLviKw6E5SY8"   # or the server's public key line
      username_env: PARTNER_SFTP_USER
      private_key_env: PARTNER_SFTP_KEY        # or password_env
      path: /outbound
      pattern: "ORDERS_*.xml"
      every_seconds: 60
    outbound:
      type: sftp
      ... same connection settings ...
      path: /inbound
      filename: "{timestamp}-{correlation_id}.{ext}"
      checksum_file: true                      # also write <name>.sha256

The server's identity must be pinned with host_key (from your partner, or `ssh-keygen -lf` on a key you trust):
a server whose key doesn't match is refused, there is no "trust on first use". Credentials come from the secret
store (password_env, or private_key_env with optional private_key_passphrase_env: an OpenSSH or PEM key).
Files read are moved to <path>/processed (or <path>/failed when Parley could not store the message); uploads are
written under a hidden temporary name and renamed when complete, so the partner never picks up half a file.
"""
from __future__ import annotations

import base64
import fnmatch
import hashlib
import io
import posixpath
import stat
import time
from typing import Any, Callable

from .. import secret_store, settings
from ..schemas import Endpoint
from . import DeliveryError, DeliveryResult, body_bytes
from .folder import _name

TIMEOUT = 20


class SftpError(Exception):
    pass


def _secret(name: str | None, what: str) -> str:
    v = secret_store.get(name) if name else None
    if not v:
        raise SftpError(f"secret {name or '(not named)'} ({what}) is not set")
    return v


def fingerprint(key) -> str:
    """OpenSSH-style SHA256 fingerprint of a paramiko key: SHA256:<base64 without padding>."""
    return "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


def _host_key_matches(expected: str, key) -> bool:
    expected = expected.strip()
    if expected.startswith("SHA256:"):
        return expected.rstrip("=") == fingerprint(key)
    parts = expected.split()            # "ssh-ed25519 AAAA... [comment]" or "host ssh-ed25519 AAAA..."
    blobs = [p for p in parts if p.startswith("AAAA")]
    return bool(blobs) and base64.b64decode(blobs[0]) == key.asbytes()


def _private_key(text: str, passphrase: str | None):
    import paramiko
    errors = []
    for cls in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
        try:
            return cls.from_private_key(io.StringIO(text), password=passphrase)
        except paramiko.PasswordRequiredException:
            raise SftpError("the private key is encrypted: set private_key_passphrase_env") from None
        except (paramiko.SSHException, ValueError) as e:
            errors.append(str(e))
    raise SftpError("private_key_env doesn't hold a usable OpenSSH or PEM private key (Ed25519, ECDSA or RSA)")


class _Session:
    def __init__(self, ep: Endpoint):
        import paramiko
        if not ep.sftp_host:
            raise SftpError("sftp needs sftp_host")
        if not ep.host_key:
            raise SftpError("sftp needs host_key: the server's public key or SHA256 fingerprint, to be sure it is "
                            "the right server (ask the partner, or run ssh-keygen -lf on a key you trust)")
        user = _secret(ep.username_env, "user name")
        self.t = paramiko.Transport((ep.sftp_host, ep.sftp_port))
        self.t.banner_timeout = self.t.auth_timeout = TIMEOUT
        try:
            self.t.start_client(timeout=TIMEOUT)
            key = self.t.get_remote_server_key()
            if not _host_key_matches(ep.host_key, key):
                raise SftpError(f"the server's key ({key.get_name()} {fingerprint(key)}) is not the one in "
                                "host_key: refusing to connect (if the partner changed it, confirm with them first)")
            if ep.private_key_env:
                pk = _private_key(_secret(ep.private_key_env, "private key"),
                                  secret_store.get(ep.private_key_passphrase_env) if ep.private_key_passphrase_env
                                  else None)
                self.t.auth_publickey(user, pk)
            else:
                self.t.auth_password(user, _secret(ep.password_env, "password"))
            self.sftp = paramiko.SFTPClient.from_transport(self.t)
            self.sftp.get_channel().settimeout(TIMEOUT)
        except paramiko.AuthenticationException:
            self.close()
            raise SftpError("the server refused the user name and credentials") from None
        except SftpError:
            self.close()
            raise
        except (paramiko.SSHException, OSError) as e:
            self.close()
            raise SftpError(f"cannot reach {ep.sftp_host}:{ep.sftp_port}: {e}") from None
        self.host_key = f"{key.get_name()} {fingerprint(key)}"

    def close(self) -> None:
        try:
            self.t.close()
        except Exception:  # noqa: BLE001
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _ensure_dir(sftp, path: str) -> None:
    try:
        sftp.stat(path)
    except FileNotFoundError:
        sftp.mkdir(path)


def poll(integ, state, emit: Callable[[bytes, dict], Any]) -> int:
    ep = integ.inbound
    path = ep.path or "."
    with _Session(ep) as s:
        try:
            entries = s.sftp.listdir_attr(path)
        except FileNotFoundError:
            raise SftpError(f"folder {path} does not exist on {ep.sftp_host}") from None
        if integ.large_file.enabled:      # very large files: fetched and processed chunk by chunk (item 20)
            from .. import large_files
            names = {a.filename for a in entries}
            listing = [(posixpath.join(path, a.filename), a.st_size or 0, a.st_mtime or 0) for a in entries
                       if stat.S_ISREG(a.st_mode or 0) and not a.filename.startswith(".")
                       and fnmatch.fnmatch(a.filename, ep.pattern)]
            return large_files.discover(integ, state, listing,
                                        lambda p: posixpath.basename(p) in names, "sftp")
        now = time.time()
        files = sorted((a for a in entries if stat.S_ISREG(a.st_mode or 0) and not a.filename.startswith(".")
                        and fnmatch.fnmatch(a.filename, ep.pattern) and now - (a.st_mtime or 0) >= ep.min_age_seconds
                        and not a.filename.endswith(".sha256")), key=lambda a: a.st_mtime or 0)
        n = 0
        for a in files:
            src = posixpath.join(path, a.filename)
            if a.st_size is not None and a.st_size > settings.MAX_SFTP_FILE:
                raise SftpError(f"{src} is {a.st_size} bytes, more than UT_SFTP_MAX_BYTES")
            with s.sftp.open(src, "rb") as f:
                data = f.read()
            try:
                emit(data, {"filename": a.filename, "sftp_host": ep.sftp_host})
                folder = posixpath.join(path, ep.archive)
            except Exception:  # noqa: BLE001  (could not even be stored: keep the file aside)
                folder = posixpath.join(path, "failed")
            _ensure_dir(s.sftp, folder)
            dest = posixpath.join(folder, a.filename)
            try:
                s.sftp.stat(dest)
                stem, dot, ext = a.filename.rpartition(".")
                dest = posixpath.join(folder, f"{stem or ext}-{int(now * 1000)}{dot + ext if stem else ''}")
            except FileNotFoundError:
                pass
            s.sftp.rename(src, dest)
            n += 1
        return n


def _exists(sftp, path: str) -> bool:
    try:
        sftp.stat(path)
        return True
    except FileNotFoundError:
        return False


def send(ep: Endpoint, payload: str, content_type: str, headers: dict) -> DeliveryResult:
    try:
        name = _name(ep.filename, content_type, headers)
        data = body_bytes(payload, content_type)
        folder = ep.path or "."
        with _Session(ep) as s:
            final = posixpath.join(folder, name)
            if _exists(s.sftp, final):
                raise DeliveryError(f"file {name} already exists on {ep.sftp_host}", retryable=False)
            tmp = posixpath.join(folder, f".{name}.part")
            with s.sftp.open(tmp, "wb") as f:
                f.set_pipelined(True)
                f.write(data)
            if s.sftp.stat(tmp).st_size != len(data):
                s.sftp.remove(tmp)
                raise DeliveryError(f"upload of {name} was incomplete")
            s.sftp.rename(tmp, final)              # appears complete, never half-written
            sha = hashlib.sha256(data).hexdigest()
            if ep.checksum_file:
                with s.sftp.open(final + ".sha256", "w") as f:
                    f.write(f"{sha}  {name}\n")
    except SftpError as e:
        raise DeliveryError(str(e), retryable="cannot reach" in str(e)) from e
    except OSError as e:
        raise DeliveryError(f"SFTP upload to {ep.sftp_host} failed: {e}") from e
    return DeliveryResult(status=None, body=f'{{"file": "{name}", "sha256": "{sha}", "bytes": {len(data)}}}',
                          content_type="application/json")


def check(ep: Endpoint, outbound: bool) -> str:
    """For Test connection: the server is the pinned one, the sign-in works, the folder exists."""
    folder = ep.path or "."
    with _Session(ep) as s:
        try:
            a = s.sftp.stat(folder)
        except FileNotFoundError:
            raise SftpError(f"signed in, but folder {folder} does not exist") from None
        if not stat.S_ISDIR(a.st_mode or 0):
            raise SftpError(f"signed in, but {folder} is not a folder")
        detail = f"server key {s.host_key} matches host_key; signed in; folder {folder} exists"
        if not outbound:
            n = sum(1 for x in s.sftp.listdir_attr(folder) if stat.S_ISREG(x.st_mode or 0)
                    and fnmatch.fnmatch(x.filename, ep.pattern) and not x.filename.startswith("."))
            detail += f"; {n} file(s) waiting"
        return detail
