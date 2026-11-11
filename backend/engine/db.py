"""SQLite persistence for Veritas AP.

SQLite is used for a zero-config demo. `BEGIN IMMEDIATE` takes the write lock before
any allocation is read, so two invoices processed at once cannot both consume the same
remaining PO balance (the same guarantee `SELECT ... FOR UPDATE` gives on Postgres).
"""
import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path

from data.seed_data import GRNS, POS, PRIOR_INVOICES, VENDORS

DB_PATH = Path(os.environ.get("VERITAS_DB", Path(__file__).resolve().parents[2] / "veritas.db"))

DEFAULT_POLICY = {
    "price_tolerance_pct": "2.0",      # allowed unit-price variance vs PO
    "flag_underpricing": True,         # price below contract also needs a human look
    "qty_tolerance_pct": "0",          # allowed over-billing vs ordered / received
    "tax_rate": "0.18",
    "arithmetic_tolerance": "1.00",    # rounding slack on totals (currency units)
    "approval_limit": "500000",        # gross value above which a human must approve
    "fuzzy_alias_threshold": 92,       # vendor-name similarity to auto-resolve an alias
    "line_fuzzy_threshold": 80,        # description similarity to match a line without SKU
    "ambiguity_threshold": 75,         # 2nd-best PO score at/above this makes the match ambiguous
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS vendors(id TEXT PRIMARY KEY, name TEXT, aliases TEXT, tax_id TEXT, country TEXT,
  currency TEXT, approved INTEGER, bank TEXT, contact TEXT);
CREATE TABLE IF NOT EXISTS alias_map(alias TEXT PRIMARY KEY, vendor_id TEXT, learned_by TEXT, learned_at TEXT);
CREATE TABLE IF NOT EXISTS purchase_orders(id TEXT PRIMARY KEY, vendor_id TEXT, date TEXT, currency TEXT);
CREATE TABLE IF NOT EXISTS po_lines(po_id TEXT, line_no INTEGER, sku TEXT, description TEXT, qty INTEGER,
  unit_price TEXT, PRIMARY KEY(po_id, line_no));
CREATE TABLE IF NOT EXISTS grns(id INTEGER PRIMARY KEY AUTOINCREMENT, po_id TEXT, sku TEXT, qty_received INTEGER, date TEXT);
CREATE TABLE IF NOT EXISTS invoices(id INTEGER PRIMARY KEY AUTOINCREMENT, vendor_id TEXT, number TEXT, date TEXT,
  po_id TEXT, currency TEXT, total TEXT, status TEXT, sha256 TEXT, filename TEXT, source TEXT, policy_version INTEGER,
  extraction TEXT, result TEXT, created_at TEXT, duration_ms INTEGER, sender TEXT);
CREATE TABLE IF NOT EXISTS allocations(id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_id INTEGER, po_id TEXT, sku TEXT,
  qty INTEGER, unit_price TEXT, state TEXT);
CREATE TABLE IF NOT EXISTS policies(version INTEGER PRIMARY KEY AUTOINCREMENT, body TEXT, created_at TEXT, created_by TEXT);
CREATE TABLE IF NOT EXISTS audit_log(id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_id INTEGER, ts TEXT, actor TEXT,
  event TEXT, payload TEXT, prev_hash TEXT, hash TEXT);
CREATE TABLE IF NOT EXISTS ingested_messages(message_id TEXT PRIMARY KEY, ts TEXT, sender TEXT, subject TEXT, filenames TEXT, run_id TEXT);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path=None):
    conn = sqlite3.connect(str(path or DB_PATH), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


@contextmanager
def write_tx(conn):
    """Exclusive write transaction: the concurrency guard for PO allocations."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def init_db(conn):
    conn.executescript(SCHEMA)


def seed(conn, reset=True, prior_hashes=None):
    """(Re)load vendors, POs, GRNs, prior approved invoices and the default policy."""
    init_db(conn)
    if reset:
        for t in ("vendors", "alias_map", "purchase_orders", "po_lines", "grns", "invoices",
                  "allocations", "policies", "audit_log", "ingested_messages"):
            conn.execute(f"DELETE FROM {t}")
        conn.execute("DELETE FROM sqlite_sequence")
    for v in VENDORS:
        conn.execute("INSERT INTO vendors VALUES(?,?,?,?,?,?,?,?,?)",
                     (v["id"], v["name"], json.dumps(v["aliases"]), v["tax_id"], v["country"], v["currency"],
                      int(v["approved"]), v["bank"], v["contact"]))
    for p in POS:
        conn.execute("INSERT INTO purchase_orders VALUES(?,?,?,?)", (p["id"], p["vendor"], p["date"], p["currency"]))
        for i, (sku, desc, qty, price) in enumerate(p["lines"], 1):
            conn.execute("INSERT INTO po_lines VALUES(?,?,?,?,?,?)", (p["id"], i, sku, desc, qty, str(price)))
    for po, sku, qty, date in GRNS:
        conn.execute("INSERT INTO grns(po_id,sku,qty_received,date) VALUES(?,?,?,?)", (po, sku, qty, date))
    set_policy(conn, DEFAULT_POLICY, "system")
    prior_hashes = prior_hashes or {}
    for p in PRIOR_INVOICES:
        total = sum((D(q) * pr for _, _, q, pr in p["lines"]), D("0")) * (1 + D("0.18"))
        cur = conn.execute(
            "INSERT INTO invoices(vendor_id,number,date,po_id,currency,total,status,sha256,filename,source,policy_version,"
            "extraction,result,created_at,duration_ms) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (p["vendor"], p["id"], p["date"], p["po"], "INR", str(total.quantize(D("0.01"))), "APPROVED",
             prior_hashes.get(p["id"]), f"{p['id']}.pdf", "seed", 1, None, None, now(), 0))
        for sku, _, qty, price in p["lines"]:
            conn.execute("INSERT INTO allocations(invoice_id,po_id,sku,qty,unit_price,state) VALUES(?,?,?,?,?,?)",
                         (cur.lastrowid, p["po"], sku, qty, str(price), "COMMITTED"))
        audit(conn, cur.lastrowid, "system", "SEEDED_PRIOR_INVOICE", {"number": p["id"]})


# ---- policy (versioned) -------------------------------------------------------------
def get_policy(conn):
    row = conn.execute("SELECT version, body FROM policies ORDER BY version DESC LIMIT 1").fetchone()
    return row["version"], json.loads(row["body"])


def set_policy(conn, body, actor):
    """Policies are immutable once written; a change creates a new version."""
    merged = {**DEFAULT_POLICY, **body}
    cur = conn.execute("INSERT INTO policies(body,created_at,created_by) VALUES(?,?,?)",
                       (json.dumps(merged), now(), actor))
    return cur.lastrowid


# ---- audit log (hash chained) ------------------------------------------------------
def audit(conn, invoice_id, actor, event, payload):
    prev = conn.execute("SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
    prev_hash = prev["hash"] if prev else "GENESIS"
    ts = now()
    body = json.dumps(payload, sort_keys=True, default=str)
    h = hashlib.sha256(f"{prev_hash}|{invoice_id}|{ts}|{actor}|{event}|{body}".encode()).hexdigest()
    conn.execute("INSERT INTO audit_log(invoice_id,ts,actor,event,payload,prev_hash,hash) VALUES(?,?,?,?,?,?,?)",
                 (invoice_id, ts, actor, event, body, prev_hash, h))


def verify_audit_chain(conn):
    prev_hash = "GENESIS"
    for r in conn.execute("SELECT * FROM audit_log ORDER BY id"):
        expect = hashlib.sha256(
            f"{prev_hash}|{r['invoice_id']}|{r['ts']}|{r['actor']}|{r['event']}|{r['payload']}".encode()).hexdigest()
        if r["prev_hash"] != prev_hash or r["hash"] != expect:
            return False, r["id"]
        prev_hash = r["hash"]
    return True, None
