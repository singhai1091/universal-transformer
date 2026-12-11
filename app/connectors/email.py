"""E-mail inbox connector (roadmap item 15): turn attachments from approved senders into messages.

    inbound:
      type: email
      imap_host: imap.example.com
      username_env: ORDERS_MAILBOX_USER       # credentials only via environment variables
      password_env: ORDERS_MAILBOX_PASSWORD
      allowed_senders: [orders@acme.example, "@supplier.example"]   # required
      attachment_pattern: "*.csv"
      processed_mailbox: Processed            # optional: move handled mail here
      every_seconds: 120

Each matching attachment becomes one message (the sender, subject and file name are kept with it).
Mail from anyone not allowed is left unread-marked and ignored, never processed.
"""
from __future__ import annotations

import email
import fnmatch
import imaplib
from email.header import decode_header, make_header
from email.utils import parseaddr
from typing import Any, Callable
from .. import secret_store


class MailError(Exception):
    pass


def _connect(ep) -> Any:          # replaced in tests
    return imaplib.IMAP4_SSL(ep.imap_host, ep.imap_port)


def _decoded(v: str | None) -> str:
    try:
        return str(make_header(decode_header(v or "")))
    except Exception:  # noqa: BLE001
        return v or ""


def allowed(sender: str, rules: list[str]) -> bool:
    s = sender.lower()
    return any((r.lower().startswith("@") and s.endswith(r.lower())) or s == r.lower() for r in rules)


def poll(integ, state, emit: Callable[[bytes, dict], Any]) -> int:
    ep = integ.inbound
    if not ep.imap_host or not ep.allowed_senders:
        raise MailError("email inbound needs imap_host and allowed_senders")
    user, pw = secret_store.get(ep.username_env), secret_store.get(ep.password_env)
    if not user or not pw:
        raise MailError("set the mailbox credentials in the environment variables named by username_env and password_env")
    box = _connect(ep)
    n = 0
    try:
        box.login(user, pw)
        box.select(ep.mailbox)
        typ, data = box.search(None, "UNSEEN")
        for num in (data[0].split() if data and data[0] else []):
            typ, parts = box.fetch(num, "(RFC822)")
            raw = next((p[1] for p in parts if isinstance(p, tuple)), b"")
            msg = email.message_from_bytes(raw)
            sender = parseaddr(msg.get("From", ""))[1]
            if not allowed(sender, ep.allowed_senders):
                box.store(num, "+FLAGS", "\\Seen")
                continue
            subject = _decoded(msg.get("Subject"))
            for part in msg.walk():
                fname = part.get_filename()
                if not fname or part.get_content_maintype() == "multipart":
                    continue
                fname = _decoded(fname)
                if not fnmatch.fnmatch(fname.lower(), ep.attachment_pattern.lower()):
                    continue
                emit(part.get_payload(decode=True) or b"", {"from": sender, "subject": subject[:200], "filename": fname})
                n += 1
            box.store(num, "+FLAGS", "\\Seen")
            if ep.processed_mailbox:
                box.copy(num, ep.processed_mailbox)
                box.store(num, "+FLAGS", "\\Deleted")
        if ep.processed_mailbox:
            box.expunge()
    finally:
        try:
            box.logout()
        except Exception:  # noqa: BLE001
            pass
    return n
