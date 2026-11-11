import sys, tempfile, os
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
from engine import db
from engine.pipeline import process
from engine.truth import load_manifest, to_extraction

M = load_manifest()
PRIOR_HASHES = {p["id"]: p["sha256"] for p in M["prior"]}
PRIOR_TRUTH = {p["id"]: p["spec"] for p in M["prior"]}


@pytest.fixture()
def conn():
    f = tempfile.NamedTemporaryFile(suffix=".db", delete=False); f.close()
    c = db.connect(f.name); db.seed(c, prior_hashes=PRIOR_HASHES)
    yield c
    c.close(); os.unlink(f.name)


@pytest.mark.parametrize("fx", M["fixtures"], ids=[f["id"] for f in M["fixtures"]])
def test_fixture(conn, fx):
    truth = fx["truth"] or PRIOR_TRUTH["INV-0042"]
    r = process(conn, to_extraction(truth), sha256=fx["sha256"], filename=fx["file"])
    got = sorted(o["rule_id"] for o in r["outcomes"])
    assert r["status"] == fx["expected_status"], (r["summary"], got)
    assert got == sorted(fx["expected_rules"]), (fx["id"], got)


def test_audit_chain_intact(conn):
    fx = M["fixtures"][0]
    process(conn, to_extraction(fx["truth"]), sha256=fx["sha256"], filename="x")
    ok, bad = db.verify_audit_chain(conn)
    assert ok, bad


def test_sequential_overbilling_is_blocked_by_state(conn):
    """Two invoices that each fit the remaining receipt on their own, but not together."""
    a = to_extraction(M["fixtures"][5]["truth"])          # F06 needs 30, only 20 remain covered
    a.lines[0].quantity = 15; a.total = None
    a.total = 15 * 1000 * __import__("decimal").Decimal("1.18")
    r1 = process(conn, a, sha256="a1", filename="a")
    assert r1["status"] == "APPROVED"
    b = a.model_copy(deep=True); b.invoice_number = "INV-AC-9021"; b.lines[0].quantity = 15
    r2 = process(conn, b, sha256="a2", filename="b")
    assert r2["status"] == "REVIEW" and "GRN_001" in [o["rule_id"] for o in r2["outcomes"]]


def test_bank_change_needs_trusted_channel_then_clears(conn):
    from fastapi import HTTPException
    fx = M["fixtures"][4]   # F05 bank change
    r = process(conn, to_extraction(fx["truth"]), sha256=fx["sha256"], filename="f05")
    assert r["status"] == "BLOCKED"
    # simulate the verified action: master updated, then re-evaluated
    from engine.pipeline import evaluate
    conn.execute("UPDATE vendors SET bank=? WHERE id='V004'", (fx["truth"]["bank"],))
    again = evaluate(conn, to_extraction(fx["truth"]), exclude_invoice_id=r["invoice_id"])
    assert again["status"] == "APPROVED"


def test_scanned_disagreement_on_bank_is_review_not_block(conn, monkeypatch):
    """Two reads of a scan disagree on the bank account: a reading problem (REVIEW), not a changed-account block."""
    from engine import extraction as X
    good = M["fixtures"][6]["truth"]    # F07 scan
    from data.seed_data import VENDOR_BY_ID
    reads = []
    base = {"vendor_name": VENDOR_BY_ID["V005"]["name"], "invoice_number": "KE-2026-0455", "invoice_date": "2026-11-06",
            "po_reference": None, "currency": "INR", "prices_include_tax": False, "total": 120360,
            "lines": [{"sku": None, "description": "LED Panel Light 40W", "quantity": 120, "unit_price": 850}]}
    def fake(text, images):
        reads.append(1)
        return {**base, "bank_account": "KKBK0003344 / 2211003344556" if len(reads) == 1 else "KKBK0003344 / 2211003344588"}
    monkeypatch.setattr(X, "call_model", fake)
    monkeypatch.setattr(X, "provider", lambda: "stub")
    ex, meta = X.extract(open(str(Path(__file__).resolve().parents[2] / "datasets" / "invoices" / "F07.pdf"), "rb").read())
    assert meta["scanned"] and "bank_account" in ex.uncertain_fields
    r = process(conn, ex, sha256="scan1", filename="F07")
    ids = [o["rule_id"] for o in r["outcomes"]]
    assert "BANK_002" in ids and "BANK_001" not in ids and r["status"] == "REVIEW"
