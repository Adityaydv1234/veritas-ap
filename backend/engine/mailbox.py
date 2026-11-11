"""Email intake. Invoices arrive by email, so the mailbox is a first-class input.

`ingest_message` is the single entry point: the IMAP poller and the demo simulator both call it,
so the parsing, de-duplication and PDF handling being demonstrated is the real code path.
Configure a real inbox with IMAP_HOST, IMAP_USER, IMAP_PASSWORD (and optionally IMAP_FOLDER).
"""
import email
import imaplib
import os
from email import policy
from email.message import EmailMessage
from email.utils import parseaddr

from engine import db

MAX_PDF = 10 * 1024 * 1024


def configured():
    return bool(os.environ.get("IMAP_HOST") and os.environ.get("IMAP_USER") and os.environ.get("IMAP_PASSWORD"))


def build_message(sender, subject, filename, pdf_bytes, message_id):
    """Build a realistic RFC822 message (used by the demo simulator and tests)."""
    m = EmailMessage()
    m["From"], m["To"], m["Subject"], m["Message-ID"] = sender, os.environ.get("IMAP_USER", "ap@company.example"), subject, message_id
    m.set_content("Hello,\n\nPlease find our invoice attached.\n\nRegards")
    m.add_attachment(pdf_bytes, maintype="application", subtype="pdf", filename=filename)
    return m.as_bytes()


def ingest_message(conn, raw: bytes, submit):
    """Parse one email. For each new PDF attachment call submit(data, filename, sender) -> run_id.
    Returns a list of {filename, run_id} or [] if the message was already ingested / has no invoice."""
    msg = email.message_from_bytes(raw, policy=policy.default)
    mid = (msg["Message-ID"] or "").strip()
    sender = parseaddr(msg["From"] or "")[1]
    subject = msg["Subject"] or ""
    if not mid:
        mid = "nomid-" + str(hash(raw))
    pdfs = []
    for part in msg.iter_attachments():
        name = part.get_filename() or "invoice.pdf"
        data = part.get_payload(decode=True) or b""
        if (part.get_content_type() == "application/pdf" or name.lower().endswith(".pdf")) and data.startswith(b"%PDF") and len(data) <= MAX_PDF:
            pdfs.append((name, data))
    # claim the message id first: a repeated poll or a re-sent copy must not be processed twice
    cur = conn.execute("INSERT OR IGNORE INTO ingested_messages(message_id,ts,sender,subject,filenames,run_id) VALUES(?,?,?,?,?,?)",
                       (mid, db.now(), sender, subject, ",".join(n for n, _ in pdfs), ""))
    if cur.rowcount == 0 or not pdfs:
        return []
    out = []
    for name, data in pdfs:
        run_id = submit(data, name, sender)
        out.append({"filename": name, "run_id": run_id, "sender": sender})
    conn.execute("UPDATE ingested_messages SET run_id=? WHERE message_id=?", (",".join(o["run_id"] for o in out), mid))
    return out


def poll_imap(conn, submit, limit=20):
    """Fetch UNSEEN messages from the configured inbox."""
    if not configured():
        raise RuntimeError("No inbox configured. Set IMAP_HOST, IMAP_USER and IMAP_PASSWORD.")
    box = imaplib.IMAP4_SSL(os.environ["IMAP_HOST"])
    results = []
    try:
        box.login(os.environ["IMAP_USER"], os.environ["IMAP_PASSWORD"])
        box.select(os.environ.get("IMAP_FOLDER", "INBOX"))
        _, ids = box.search(None, "UNSEEN")
        for num in ids[0].split()[:limit]:
            _, parts = box.fetch(num, "(RFC822)")
            results += ingest_message(conn, parts[0][1], submit)
    finally:
        try:
            box.logout()
        except Exception:
            pass
    return results
