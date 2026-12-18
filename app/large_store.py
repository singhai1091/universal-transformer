"""Where very large files and their chunk outputs are kept (roadmap item 20).

UT_LARGE_FILE_STORE
    file:///var/lib/parley/large     a folder on a disk (default: <data>/large); shared by instances if it is
                                     a shared volume, otherwise each file is processed where it is stored
    s3://bucket/prefix               an S3-compatible object store (AWS S3, MinIO, Ceph, ...); needs boto3.
                                     UT_LARGE_FILE_S3_ENDPOINT for MinIO and other non-AWS endpoints; credentials
                                     from the usual AWS settings
Everything Parley writes here (uploaded and fetched source files, chunk outputs, error reports, combined
outputs) is encrypted with the data key (UT_DATA_KEY) in frames of 1 MiB: AES-256-GCM per frame, the frame
number and a last-frame flag bound in, so frames can't be reordered, swapped or cut off unnoticed, and a reader
can jump to any position without decrypting what comes before (resume from the last good chunk).
UT_LARGE_FILE_MIN_FREE_MB (default 1024): a disk store with less free space pauses processing.
"""
from __future__ import annotations

import io
import os
import secrets
import shutil
import struct
from pathlib import Path
from typing import BinaryIO, Iterator

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"PLYLF1\n"
FRAME = 1 << 20                     # plaintext bytes per frame
TAG = 16


class StoreError(Exception):
    pass


def _key(kid: str | None = None) -> tuple[str, bytes]:
    from . import protect
    current, keys, _ = protect._keys()
    kid = kid or current
    if kid not in keys:
        raise StoreError(f"data key {kid} is not configured (UT_DATA_KEYS_OLD), so this stored file can't be read")
    return kid, keys[kid]


# ------------------------------------------------------------------ encrypted frames
class EncryptedWriter(io.RawIOBase):
    """Write plaintext; frames of FRAME bytes are encrypted to the underlying stream."""

    def __init__(self, raw: BinaryIO):
        self.raw = raw
        self.kid, key = _key()
        self.aes = AESGCM(key)
        self.prefix = secrets.token_bytes(8)
        kidb = self.kid.encode()
        self.header = MAGIC + bytes([len(kidb)]) + kidb + self.prefix
        raw.write(self.header)
        self.buf = bytearray()
        self.n = 0
        self.size = 0

    def writable(self) -> bool:
        return True

    def _emit(self, chunk: bytes, last: bool) -> None:
        nonce = self.prefix + struct.pack(">I", self.n)
        ct = self.aes.encrypt(nonce, chunk, self.header + struct.pack(">I?", self.n, last))
        self.raw.write(struct.pack(">I", len(ct)) + ct)
        self.n += 1

    def write(self, b) -> int:
        self.buf += b
        self.size += len(b)
        while len(self.buf) > FRAME:            # keep at least one byte back: the last frame is flagged
            self._emit(bytes(self.buf[:FRAME]), False)
            del self.buf[:FRAME]
        return len(b)

    def close(self) -> None:
        if not self.closed and hasattr(self, "buf"):     # not if setting up failed (no header was written)
            self._emit(bytes(self.buf), True)
            self.buf = bytearray()
            self.raw.close()
        super().close()


class EncryptedReader(io.RawIOBase):
    """Read plaintext from an encrypted stream; seek(pos) jumps to the right frame."""

    def __init__(self, raw: BinaryIO):
        self.raw = raw
        head = raw.read(len(MAGIC) + 1)
        if head[:len(MAGIC)] != MAGIC:
            raise StoreError("not a Parley large-file store object")
        kid = raw.read(head[-1]).decode()
        self.prefix = raw.read(8)
        self.header = head + kid.encode() + self.prefix
        self.aes = AESGCM(_key(kid)[1])
        self.base = len(self.header)
        self.frame_bytes = 4 + FRAME + TAG
        self.n = 0
        self.buf = b""
        self.pos = 0
        self.eof = False

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def _frame(self) -> bool:
        if self.eof:
            return False
        hdr = self.raw.read(4)
        if len(hdr) < 4:
            raise StoreError("stored file is cut short (no last frame): it was not written completely")
        (ln,) = struct.unpack(">I", hdr)
        ct = self.raw.read(ln)
        nonce = self.prefix + struct.pack(">I", self.n)
        for last in (False, True):
            try:
                pt = self.aes.decrypt(nonce, ct, self.header + struct.pack(">I?", self.n, last))
                break
            except Exception:  # noqa: BLE001
                pt = None
        if pt is None:
            raise StoreError(f"stored file frame {self.n} failed its integrity check (changed or damaged)")
        self.n += 1
        self.eof = last
        self.buf += pt
        return True

    def read(self, size: int = -1) -> bytes:
        while (size < 0 or len(self.buf) < size) and self._frame():
            pass
        if size < 0:
            out, self.buf = self.buf, b""
        else:
            out, self.buf = self.buf[:size], self.buf[size:]
        self.pos += len(out)
        return out

    def readinto(self, b) -> int:
        data = self.read(len(b))
        b[:len(data)] = data
        return len(data)

    def seek(self, pos: int, whence: int = 0) -> int:
        if whence != 0:
            raise io.UnsupportedOperation("absolute seeks only")
        frame, inner = divmod(pos, FRAME)
        self.raw.seek(self.base + frame * self.frame_bytes)
        self.n, self.buf, self.eof = frame, b"", False
        self.read(inner)
        self.pos = pos
        return pos

    def tell(self) -> int:
        return self.pos

    def close(self) -> None:
        self.raw.close()
        super().close()


# ------------------------------------------------------------------ backends
class DiskStore:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def _p(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root.resolve() not in p.parents:
            raise StoreError(f"bad store key {key}")
        return p

    def open_write(self, key: str) -> "_Committing":
        p = self._p(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".part")
        return _Committing(EncryptedWriter(open(tmp, "wb")), lambda: os.replace(tmp, p))

    def open_read(self, key: str) -> EncryptedReader:
        try:
            return EncryptedReader(open(self._p(key), "rb"))
        except FileNotFoundError:
            raise StoreError(f"stored object {key} is missing") from None

    def exists(self, key: str) -> bool:
        return self._p(key).exists()

    def delete_prefix(self, prefix: str) -> None:
        p = self._p(prefix)
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        elif p.exists():
            p.unlink()

    def free_bytes(self) -> int | None:
        return shutil.disk_usage(self.root).free

    def describe(self) -> str:
        return f"disk {self.root}"


class S3Store:
    def __init__(self, bucket: str, prefix: str):
        try:
            import boto3
        except ImportError:
            raise StoreError("UT_LARGE_FILE_STORE is s3://... but boto3 is not installed (pip install boto3)") from None
        kw = {"endpoint_url": os.getenv("UT_LARGE_FILE_S3_ENDPOINT")} if os.getenv("UT_LARGE_FILE_S3_ENDPOINT") else {}
        self.s3 = boto3.client("s3", **kw)
        self.bucket, self.prefix = bucket, prefix.strip("/")

    def _k(self, key: str) -> str:
        return f"{self.prefix}/{key}" if self.prefix else key

    def open_write(self, key: str) -> "_Committing":
        up = _S3Upload(self.s3, self.bucket, self._k(key))
        return _Committing(EncryptedWriter(up), lambda: None)

    def open_read(self, key: str) -> EncryptedReader:
        try:
            self.s3.head_object(Bucket=self.bucket, Key=self._k(key))
        except Exception:  # noqa: BLE001
            raise StoreError(f"stored object {key} is missing") from None
        return EncryptedReader(_S3Range(self.s3, self.bucket, self._k(key)))

    def exists(self, key: str) -> bool:
        try:
            self.s3.head_object(Bucket=self.bucket, Key=self._k(key))
            return True
        except Exception:  # noqa: BLE001
            return False

    def delete_prefix(self, prefix: str) -> None:
        pages = self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=self._k(prefix))
        for page in pages:
            for o in page.get("Contents") or []:
                self.s3.delete_object(Bucket=self.bucket, Key=o["Key"])

    def free_bytes(self) -> int | None:
        return None                           # object stores don't run out in the same way

    def describe(self) -> str:
        return f"s3://{self.bucket}/{self.prefix}"


class _S3Upload(io.RawIOBase):
    """Multipart upload in 16 MiB parts; becomes visible only when complete."""
    PART = 16 << 20

    def __init__(self, s3, bucket: str, key: str):
        self.s3, self.bucket, self.key = s3, bucket, key
        self.mp = s3.create_multipart_upload(Bucket=bucket, Key=key)["UploadId"]
        self.parts, self.buf = [], bytearray()

    def writable(self) -> bool:
        return True

    def _send(self) -> None:
        n = len(self.parts) + 1
        r = self.s3.upload_part(Bucket=self.bucket, Key=self.key, UploadId=self.mp, PartNumber=n,
                                Body=bytes(self.buf))
        self.parts.append({"ETag": r["ETag"], "PartNumber": n})
        self.buf = bytearray()

    def write(self, b) -> int:
        self.buf += b
        if len(self.buf) >= self.PART:
            self._send()
        return len(b)

    def close(self) -> None:
        if not self.closed:
            if self.buf or not self.parts:
                self._send()
            self.s3.complete_multipart_upload(Bucket=self.bucket, Key=self.key, UploadId=self.mp,
                                              MultipartUpload={"Parts": self.parts})
        super().close()


class _S3Range(io.RawIOBase):
    """Reads an S3 object with ranged GETs, so seek() is cheap."""

    def __init__(self, s3, bucket: str, key: str):
        self.s3, self.bucket, self.key, self.pos, self.body = s3, bucket, key, 0, None

    def readable(self) -> bool:
        return True

    def seek(self, pos: int, whence: int = 0) -> int:
        self.pos, self.body = pos, None
        return pos

    def read(self, n: int = -1) -> bytes:
        if self.body is None:
            self.body = self.s3.get_object(Bucket=self.bucket, Key=self.key, Range=f"bytes={self.pos}-")["Body"]
        data = self.body.read(n if n >= 0 else None)
        self.pos += len(data)
        return data


class _Committing:
    """A writer that only makes the object visible after close(); abort() leaves nothing behind."""

    def __init__(self, w: EncryptedWriter, commit):
        self.w, self.commit = w, commit

    def write(self, b) -> int:
        return self.w.write(b)

    @property
    def size(self) -> int:
        return self.w.size

    def close(self) -> None:
        self.w.close()
        self.commit()

    def __enter__(self):
        return self

    def __exit__(self, et, ev, tb):
        if et is None:
            self.close()
        return False


_store = None


def store():
    global _store
    if _store is None:
        url = os.getenv("UT_LARGE_FILE_STORE", "")
        if url.startswith("s3://"):
            bucket, _, prefix = url[5:].partition("/")
            _store = S3Store(bucket, prefix)
        else:
            from . import settings
            root = Path(url[7:]) if url.startswith("file://") else (settings.BASE_DIR / "data" / "large")
            _store = DiskStore(root)
    return _store


def reset() -> None:
    global _store
    _store = None


def min_free_bytes() -> int:
    try:
        return int(os.getenv("UT_LARGE_FILE_MIN_FREE_MB", "1024")) * 1024 * 1024
    except ValueError:
        return 1024 * 1024 * 1024


def iter_read(r, size: int = 1 << 20) -> Iterator[bytes]:
    while True:
        b = r.read(size)
        if not b:
            return
        yield b
