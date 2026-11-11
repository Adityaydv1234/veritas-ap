import os, sys, tempfile, time, json
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["VERITAS_MOCK_EXTRACT"] = "1"
os.environ["VERITAS_DB"] = tempfile.mktemp(suffix=".db")
from fastapi.testclient import TestClient
import app as A
from engine import mailbox

client = TestClient(A.app)


def wait_invoice(run_id):
    with client.stream("GET", f"/api/runs/{run_id}/events") as s:
        ev = [json.loads(l[6:]) for l in s.iter_lines() if l.startswith("data:")]
    return next(e["invoice_id"] for e in ev if e["stage"] == "complete")


def setup_module(_):
    client.__enter__(); client.post("/api/reset")


def test_email_legit_sender_is_approved_and_deduplicated():
    r = client.post("/api/intake/simulate", json={"fixture_id": "F01", "message_id": "<m1@x>"}).json()
    inv = client.get(f"/api/invoices/{wait_invoice(r['processed'][0]['run_id'])}").json()
    assert inv["status"] == "APPROVED" and inv["source"] == "email"
    again = client.post("/api/intake/simulate", json={"fixture_id": "F01", "message_id": "<m1@x>"}).json()
    assert again["processed"] == []          # same Message-ID is never processed twice


def test_email_from_lookalike_domain_is_held():
    r = client.post("/api/intake/simulate", json={"fixture_id": "F13", "spoof": True}).json()
    inv = client.get(f"/api/invoices/{wait_invoice(r['processed'][0]['run_id'])}").json()
    assert inv["status"] == "REVIEW"
    assert [o["rule_id"] for o in inv["result"]["outcomes"]] == ["SENDER_013"]


def test_cancel_frees_po_quantity_and_return_reduces_receipt():
    pos = {p["id"]: p for p in client.get("/api/pos").json()}
    assert pos["PO-1003"]["lines"][0]["billed"] == 20          # F01 consumed it
    iid = next(i["id"] for i in client.get("/api/invoices").json() if i["number"] == "INV-NX-7781")
    assert client.post(f"/api/invoices/{iid}/cancel", json={"reason": "short"}).status_code == 422
    assert client.post(f"/api/invoices/{iid}/cancel", json={"reason": "Vendor issued credit note CN-77"}).json()["status"] == "CANCELLED"
    assert {p["id"]: p for p in client.get("/api/pos").json()}["PO-1003"]["lines"][0]["billed"] == 0
    r = client.post("/api/grn/return", json={"po_id": "PO-1002", "sku": "BRK-50", "qty": 30, "reason": "damaged on arrival"}).json()
    assert r["received_now"] == 40 and r["billed_exceeds_received"] is True    # 50 already billed vs 40 held


def test_password_protection():
    os.environ["VERITAS_PASSWORD"] = "s3cret"
    try:
        assert client.get("/api/status").status_code == 401
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/status", auth=("u", "s3cret")).status_code == 200
    finally:
        del os.environ["VERITAS_PASSWORD"]
