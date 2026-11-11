"""Veritas AP API. Run: uvicorn app:app --port 8000"""
from engine.envfile import load_env

load_env()
import asyncio
import hashlib
import json
import os
import queue
import threading
import time
import uuid
from decimal import Decimal as D
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from engine import db
from engine.drafts import draft_for
from engine.models import ExtractedInvoice
from engine.pipeline import evaluate, process, q2
from engine.truth import load_manifest, to_extraction

ROOT = Path(__file__).resolve().parents[1]
UPLOADS = ROOT / "uploads"
UPLOADS.mkdir(exist_ok=True)
def _mock():
    """Offline demo mode: forced by env, or automatic when no API key exists."""
    if os.environ.get("VERITAS_MOCK_EXTRACT") == "1":
        return True
    return not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or os.environ.get("OPENAI_API_KEY") or os.environ.get("ANTHROPIC_API_KEY"))

MAX_BYTES = 10 * 1024 * 1024

app = FastAPI(title="Veritas AP")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
RUNS: dict[str, queue.Queue] = {}


def conn():
    return db.connect()


def startup_seed():
    c = conn()
    db.init_db(c)
    if not c.execute("SELECT 1 FROM vendors LIMIT 1").fetchone():
        reseed(c)
    c.close()


def reseed(c):
    m = load_manifest()
    db.seed(c, prior_hashes={p["id"]: p["sha256"] for p in m["prior"]})


@app.on_event("startup")
def _s():
    startup_seed()


def rowdict(r):
    d = dict(r)
    for k in ("extraction", "result"):
        if d.get(k):
            d[k] = json.loads(d[k])
    return d


def get_extraction(data: bytes, sha: str):
    if _mock():
        m = load_manifest()
        fx = next((f for f in m["fixtures"] if f["sha256"] == sha), None)
        prior = {p["sha256"]: p for p in m["prior"]}
        truth = fx["truth"] if fx and fx["truth"] else (prior[sha]["spec"] if sha in prior else None)
        if not truth:
            raise HTTPException(422, "Mock mode only knows the bundled fixtures; set GEMINI_API_KEY (free), OPENAI_API_KEY or ANTHROPIC_API_KEY for real extraction.")
        ex = to_extraction(truth)
        from engine.extraction import attach_evidence
        attach_evidence(data, ex)
        import fitz
        return ex, {"mode": "mock (ground truth)", "scanned": False, "pages": fitz.open(stream=data, filetype="pdf").page_count}
    from engine.extraction import extract
    return extract(data)


def run_job(run_id, data, filename, source, sender=None):
    q = RUNS[run_id]
    pace = 0.3 if _mock() else 0   # mock runs finish in milliseconds; pace them so stages are visible live

    def emit(e):
        q.put(e)
        if pace and e.get("status") == "running":
            time.sleep(pace)
    c = conn()
    try:
        sha = hashlib.sha256(data).hexdigest()
        (UPLOADS / f"{sha}.pdf").write_bytes(data)
        emit({"stage": "extraction", "status": "running", "detail": "reading document", "data": {"sha": sha}})
        ex, meta = get_extraction(data, sha)
        emit({"stage": "extraction", "status": "done", "detail": f"{meta['mode']}, {len(ex.lines)} line(s)",
              "data": {"meta": meta, "extraction": json.loads(ex.model_dump_json())}})
        res = process(c, ex, sha256=sha, filename=filename, source=source, emit=emit, sender=sender)
        q.put({"stage": "complete", "status": res["status"], "invoice_id": res["invoice_id"]})
    except Exception as e:   # surface failures instead of hanging the stream
        q.put({"stage": "error", "status": "failed", "detail": str(e)})
    finally:
        q.put(None)
        c.close()


def start_job(data: bytes, filename: str, source: str, sender=None):
    run_id = uuid.uuid4().hex[:12]
    RUNS[run_id] = queue.Queue()
    threading.Thread(target=run_job, args=(run_id, data, filename, source, sender), daemon=True).start()
    return run_id


@app.post("/api/invoices")
async def upload(file: UploadFile = File(...), source: str = "upload"):
    data = await file.read()
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "File too large")
    if not data.startswith(b"%PDF"):
        raise HTTPException(415, "Not a PDF")
    return {"run_id": start_job(data, file.filename, source)}


# ---------------- email intake ----------------
from engine import mailbox


def _email_submit(data, filename, sender):
    return start_job(data, filename, f"email", sender)


@app.get("/api/intake")
def intake_log():
    c = conn()
    return {"configured": mailbox.configured(),
            "mode": "IMAP inbox" if mailbox.configured() else "demo inbox (simulated vendor emails)",
            "messages": [dict(r) for r in c.execute("SELECT * FROM ingested_messages ORDER BY ts DESC LIMIT 15")]}


@app.post("/api/intake/poll")
def intake_poll():
    try:
        got = mailbox.poll_imap(conn(), _email_submit)
    except Exception as e:
        raise HTTPException(400, str(e))
    return {"processed": got}


class SimEmail(BaseModel):
    fixture_id: str
    spoof: bool = False
    message_id: str | None = None


@app.post("/api/intake/simulate")
def intake_simulate(body: SimEmail):
    """Feed a realistic RFC822 email through the real ingestion code (no mail server needed)."""
    m = load_manifest()
    fx = next((f for f in m["fixtures"] if f["id"] == body.fixture_id), None)
    if not fx:
        raise HTTPException(404, "Unknown fixture")
    from data.seed_data import VENDOR_BY_ID
    truth = fx["truth"] or next(p["spec"] for p in m["prior"] if p["id"] == "INV-0042")
    contact = VENDOR_BY_ID[truth["vendor"]]["contact"]
    user, dom = contact.split("@")
    sender = f"{user}@{dom.replace('.in', '-payments.com')}" if body.spoof else contact
    data = (ROOT / "datasets" / fx["file"]).read_bytes()
    raw = mailbox.build_message(sender, f"Invoice {truth['number'] or ''}".strip(), f"{fx['id']}.pdf", data,
                                body.message_id or f"<{uuid.uuid4().hex}@mail.demo>")
    got = mailbox.ingest_message(conn(), raw, _email_submit)
    if not got:
        return {"processed": [], "note": "Message already ingested (duplicate Message-ID) or had no PDF."}
    return {"processed": got, "sender": sender}


@app.get("/api/runs/{run_id}/events")
async def events(run_id: str):
    q = RUNS.get(run_id)
    if q is None:
        raise HTTPException(404)

    async def gen():
        loop = asyncio.get_event_loop()
        while True:
            ev = await loop.run_in_executor(None, q.get)
            if ev is None:
                break
            yield f"data: {json.dumps(ev, default=str)}\n\n"
        RUNS.pop(run_id, None)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@app.get("/api/invoices")
def list_invoices(status: str | None = None):
    c = conn()
    sql = "SELECT id,vendor_id,number,date,po_id,currency,total,status,filename,source,policy_version,created_at,duration_ms FROM invoices"
    rows = c.execute(sql + (" WHERE status=?" if status else "") + " ORDER BY id DESC", (status,) if status else ()).fetchall()
    return [dict(r) for r in rows]


@app.get("/api/invoices/{iid}")
def get_invoice(iid: int):
    c = conn()
    r = c.execute("SELECT * FROM invoices WHERE id=?", (iid,)).fetchone()
    if not r:
        raise HTTPException(404)
    d = rowdict(r)
    v = c.execute("SELECT name, contact FROM vendors WHERE id=?", (d["vendor_id"],)).fetchone()
    d["vendor"] = dict(v) if v else None
    try:
        import fitz
        d["pages"] = fitz.open(pdf_path(iid)).page_count
    except Exception:
        d["pages"] = 1
    d["audit"] = [dict(a) for a in c.execute("SELECT ts,actor,event,payload,hash FROM audit_log WHERE invoice_id=? ORDER BY id", (iid,))]
    if d.get("result") and d["status"] != "APPROVED":
        d["draft"] = draft_for(d["result"], v["name"] if v else None, v["contact"] if v else None, d["number"])
    return d


def pdf_path(iid: int):
    r = conn().execute("SELECT sha256 FROM invoices WHERE id=?", (iid,)).fetchone()
    if not r or not r["sha256"]:
        raise HTTPException(404)
    p = UPLOADS / f"{r['sha256']}.pdf"
    if p.exists():
        return p
    for prior in load_manifest()["prior"]:
        if prior["sha256"] == r["sha256"]:
            return ROOT / "datasets" / prior["file"]
    raise HTTPException(404)


@app.get("/api/preview/{sha}.png")
def preview(sha: str, dpi: int = 110, page: int = 1):
    import fitz
    from fastapi.responses import Response
    if not sha.isalnum():
        raise HTTPException(400)
    p = UPLOADS / f"{sha}.pdf"
    if not p.exists():
        raise HTTPException(404)
    doc = fitz.open(p)
    if not 1 <= page <= len(doc):
        raise HTTPException(404)
    return Response(doc[page - 1].get_pixmap(dpi=min(max(dpi, 60), 200)).tobytes("png"), media_type="image/png")


@app.get("/api/invoices/{iid}/pdf")
def invoice_pdf(iid: int):
    return FileResponse(pdf_path(iid), media_type="application/pdf")


@app.get("/api/invoices/{iid}/page.png")
def invoice_page(iid: int, page: int = 1, dpi: int = 110):
    import fitz
    from fastapi.responses import Response
    doc = fitz.open(pdf_path(iid))
    if not 1 <= page <= len(doc):
        raise HTTPException(404)
    pix = doc[page - 1].get_pixmap(dpi=min(max(dpi, 60), 200))
    return Response(pix.tobytes("png"), media_type="image/png",
                    headers={"X-Scale": str(round(pix.width / doc[page - 1].rect.width, 4))})


class Resolve(BaseModel):
    action: str                       # select_po | correct | approve_override
    reviewer: str = "reviewer"
    reason: str = ""
    po_id: str | None = None
    fields: dict | None = None
    channel: str | None = None        # verify_bank: how the change was verified


@app.post("/api/invoices/{iid}/resolve")
def resolve(iid: int, body: Resolve):
    c = conn()
    with db.write_tx(c):
        r = c.execute("SELECT * FROM invoices WHERE id=?", (iid,)).fetchone()
        if not r:
            raise HTTPException(404)
        if r["status"] == "APPROVED":
            raise HTTPException(409, "Already approved")
        before = json.loads(r["result"])
        ex = ExtractedInvoice.model_validate_json(r["extraction"])
        forced = None
        if body.action == "select_po":
            forced = body.po_id
        elif body.action == "correct":
            for k, v in (body.fields or {}).items():
                if k not in ExtractedInvoice.model_fields or k in ("lines", "evidence"):
                    raise HTTPException(422, f"Cannot correct field '{k}'")
                setattr(ex, k, v)
            ex = ExtractedInvoice.model_validate(ex.model_dump())
        elif body.action == "rerun":
            pass   # re-evaluate unchanged data under the current policy
        elif body.action == "verify_bank":
            if not any(o["rule_id"] == "BANK_001" for o in before["outcomes"]):
                raise HTTPException(409, "This invoice has no bank-detail change to verify.")
            if body.channel not in ("phone_on_file", "in_person", "vendor_portal"):
                raise HTTPException(422, "Verification must use a trusted channel: phone number on file, in person, or vendor portal. Email or the invoice itself is not accepted.")
            if len(body.reason.strip()) < 10:
                raise HTTPException(422, "Record who you spoke to and what was confirmed (min 10 characters).")
            if not ex.bank_account:
                raise HTTPException(422, "No bank details on the invoice.")
            old = c.execute("SELECT bank FROM vendors WHERE id=?", (r["vendor_id"],)).fetchone()["bank"]
            c.execute("UPDATE vendors SET bank=? WHERE id=?", (ex.bank_account, r["vendor_id"]))
            db.audit(c, iid, body.reviewer, "BANK_MASTER_UPDATED", {
                "vendor_id": r["vendor_id"], "old_account_masked": "****" + old[-4:], "new_account_masked": "****" + ex.bank_account[-4:],
                "verified_via": body.channel, "note": body.reason})
        elif body.action == "approve_override":
            if any(o["severity"] == "BLOCK" for o in before["outcomes"]):
                raise HTTPException(403, "Hard controls (duplicate, bank, vendor) cannot be overridden here.")
            if len(body.reason.strip()) < 10:
                raise HTTPException(422, "An override requires a written reason.")
        else:
            raise HTTPException(422, "Unknown action")
        if body.action != "approve_override":
            version, policy = db.get_policy(c)
            after = evaluate(c, ex, sha256=r["sha256"], filename=r["filename"], exclude_invoice_id=iid, sender=r["sender"],
                             policy=policy, forced_po=forced or r["po_id"] if body.action == "select_po" else None)
            after["policy_version"] = version
        else:
            after = dict(before); after["status"] = "APPROVED"
            after["summary"] = f"Approved by {body.reviewer} with documented override."
        c.execute("UPDATE invoices SET status=?, result=?, extraction=?, po_id=?, number=?, date=?, total=? WHERE id=?",
                  (after["status"], json.dumps(after, default=str), ex.model_dump_json(), after["po_id"], ex.invoice_number,
                   ex.invoice_date, str(q2(ex.total)) if ex.total is not None else None, iid))
        c.execute("DELETE FROM allocations WHERE invoice_id=?", (iid,))
        if after["status"] == "APPROVED":
            for row in after["three_way"]:
                c.execute("INSERT INTO allocations(invoice_id,po_id,sku,qty,unit_price,state) VALUES(?,?,?,?,?,?)",
                          (iid, after["po_id"], row["sku"], row["this_invoice"], "0", "COMMITTED"))
        db.audit(c, iid, body.reviewer, "REVIEWER_ACTION", {
            "action": body.action, "reason": body.reason, "po_id": body.po_id, "fields": body.fields,
            "status_before": r["status"], "status_after": after["status"],
            "rules_before": [o["rule_id"] for o in before["outcomes"]],
            "rules_after": [o["rule_id"] for o in after["outcomes"]]})
    return get_invoice(iid)


class CancelIn(BaseModel):
    reviewer: str = "reviewer"
    reason: str


@app.post("/api/invoices/{iid}/cancel")
def cancel_invoice(iid: int, body: CancelIn):
    """Cancel an invoice (vendor credit note, error, or duplicate payment avoided). Frees its PO quantity."""
    if len(body.reason.strip()) < 10:
        raise HTTPException(422, "A cancellation needs a written reason.")
    c = conn()
    with db.write_tx(c):
        r = c.execute("SELECT status FROM invoices WHERE id=?", (iid,)).fetchone()
        if not r:
            raise HTTPException(404)
        if r["status"] not in ("APPROVED", "REVIEW"):
            raise HTTPException(409, f"A {r['status'].lower()} invoice cannot be cancelled.")
        c.execute("UPDATE invoices SET status='CANCELLED' WHERE id=?", (iid,))
        freed = c.execute("SELECT COALESCE(SUM(qty),0) q FROM allocations WHERE invoice_id=? AND state='COMMITTED'", (iid,)).fetchone()["q"]
        c.execute("UPDATE allocations SET state='RELEASED' WHERE invoice_id=?", (iid,))
        db.audit(c, iid, body.reviewer, "INVOICE_CANCELLED", {"reason": body.reason, "status_before": r["status"], "quantity_released": freed})
    return get_invoice(iid)


class ReturnIn(BaseModel):
    po_id: str
    sku: str
    qty: int
    reason: str
    actor: str = "receiving"


@app.post("/api/grn/return")
def goods_return(body: ReturnIn):
    """Record goods returned to the vendor. Reduces accepted receipts, so later invoices for those
    units are no longer covered. Also reports approved invoices that now exceed what is held."""
    c = conn()
    if body.qty <= 0 or len(body.reason.strip()) < 5:
        raise HTTPException(422, "Quantity must be positive and a reason is required.")
    with db.write_tx(c):
        rec = c.execute("SELECT COALESCE(SUM(qty_received),0) q FROM grns WHERE po_id=? AND sku=?", (body.po_id, body.sku)).fetchone()["q"]
        if rec == 0:
            raise HTTPException(404, "No receipts for that PO line.")
        if body.qty > rec:
            raise HTTPException(422, f"Cannot return {body.qty}; only {rec} are held as received.")
        c.execute("INSERT INTO grns(po_id,sku,qty_received,date) VALUES(?,?,?,?)", (body.po_id, body.sku, -body.qty, db.now()[:10]))
        billed = c.execute("SELECT COALESCE(SUM(qty),0) q FROM allocations WHERE po_id=? AND sku=? AND state='COMMITTED'", (body.po_id, body.sku)).fetchone()["q"]
        db.audit(c, None, body.actor, "GOODS_RETURNED", {"po_id": body.po_id, "sku": body.sku, "qty": body.qty, "reason": body.reason})
    new_rec = rec - body.qty
    return {"received_now": new_rec, "billed": billed, "billed_exceeds_received": billed > new_rec,
            "note": f"{billed - new_rec} unit(s) are billed but no longer held. Request a credit note." if billed > new_rec else "Receipts still cover all billed units."}


@app.get("/api/health")
def health():
    return {"ok": True}


@app.middleware("http")
async def basic_auth(request, call_next):
    """Optional shared-password protection for the whole app. Set VERITAS_PASSWORD to enable."""
    pw = os.environ.get("VERITAS_PASSWORD")
    if pw and request.url.path != "/api/health":
        import base64, hmac
        from fastapi.responses import Response
        h = request.headers.get("authorization", "")
        ok = False
        if h.startswith("Basic "):
            try:
                ok = hmac.compare_digest(base64.b64decode(h[6:]).decode().split(":", 1)[1], pw)
            except Exception:
                ok = False
        if not ok:
            return Response("Authentication required", status_code=401, headers={"WWW-Authenticate": 'Basic realm="Veritas AP"'})
    return await call_next(request)


@app.get("/api/dashboard")
def dashboard():
    c = conn()
    rows = [dict(r) for r in c.execute("SELECT * FROM invoices WHERE source!='seed' AND status!='CANCELLED'")]
    n = len(rows)
    by = {s: sum(1 for r in rows if r["status"] == s) for s in ("APPROVED", "REVIEW", "BLOCKED")}
    held = sum(D(r["total"] or "0") for r in rows if r["status"] in ("REVIEW", "BLOCKED"))
    reasons = {}
    for r in rows:
        if r["result"]:
            for o in json.loads(r["result"])["outcomes"]:
                if o["severity"] != "INFO":
                    reasons[o["rule_id"]] = reasons.get(o["rule_id"], 0) + 1
    avg = int(sum(r["duration_ms"] or 0 for r in rows) / n) if n else 0
    return {"total": n, "by_status": by, "stp_rate": round(by["APPROVED"] / n * 100, 1) if n else 0,
            "value_on_hold": str(held), "top_reasons": sorted(reasons.items(), key=lambda x: -x[1]),
            "avg_ms": avg, "est_minutes_saved": by["APPROVED"] * 8,
            "est_note": "Assumption: 8 minutes of manual handling per auto-validated invoice."}


@app.get("/api/pos")
def pos():
    c = conn()
    out = []
    for p in c.execute("SELECT * FROM purchase_orders"):
        lines = []
        for l in c.execute("SELECT * FROM po_lines WHERE po_id=? ORDER BY line_no", (p["id"],)):
            rec = c.execute("SELECT COALESCE(SUM(qty_received),0) q FROM grns WHERE po_id=? AND sku=?", (p["id"], l["sku"])).fetchone()["q"]
            bil = c.execute("SELECT COALESCE(SUM(qty),0) q FROM allocations WHERE po_id=? AND sku=? AND state='COMMITTED'", (p["id"], l["sku"])).fetchone()["q"]
            lines.append({**dict(l), "received": rec, "billed": bil})
        out.append({**dict(p), "lines": lines})
    return out


@app.get("/api/policy")
def get_policy():
    v, body = db.get_policy(conn())
    return {"version": v, "policy": body}


class PolicyIn(BaseModel):
    policy: dict
    actor: str = "admin"


@app.put("/api/policy")
def put_policy(body: PolicyIn):
    c = conn()
    allowed = set(db.DEFAULT_POLICY)
    bad = set(body.policy) - allowed
    if bad:
        raise HTTPException(422, f"Unknown policy keys: {sorted(bad)}")
    for k in ("price_tolerance_pct", "qty_tolerance_pct", "approval_limit"):
        if k in body.policy and D(str(body.policy[k])) < 0:
            raise HTTPException(422, f"{k} must be >= 0")
    v = db.set_policy(c, body.policy, body.actor)
    db.audit(c, None, body.actor, "POLICY_CHANGED", {"version": v, "changes": body.policy})
    return get_policy()


@app.get("/api/fixtures")
def fixtures():
    return [{"id": f["id"], "scenario": f["scenario"], "expected": f["expected_status"], "file": f["file"]}
            for f in load_manifest()["fixtures"]]


@app.get("/api/fixtures/{fid}/pdf")
def fixture_pdf(fid: str):
    f = next((f for f in load_manifest()["fixtures"] if f["id"] == fid), None)
    if not f:
        raise HTTPException(404)
    return FileResponse(ROOT / "datasets" / f["file"], media_type="application/pdf")


@app.post("/api/reset")
def reset():
    c = conn()
    reseed(c)
    for p in UPLOADS.glob("*.pdf"):
        p.unlink()
    return {"ok": True}


@app.get("/api/audit/verify")
def audit_verify():
    ok, bad = db.verify_audit_chain(conn())
    return {"intact": ok, "first_bad_entry": bad}


@app.get("/api/status")
def status():
    from engine.extraction import provider, model_name
    return {"extraction": "mock (bundled fixtures only)" if _mock() else f"{provider()} / {model_name()}"}


@app.get("/api/evaluation")
def evaluation():
    d = ROOT / "reports"
    out = {}
    for mode in ("extraction", "rules"):
        f = d / f"evaluation_{mode}.json"
        if f.exists():
            rep = json.loads(f.read_text())
            rep.pop("rows", None)
            out[mode] = rep
    return out


from fastapi.staticfiles import StaticFiles
app.mount("/", StaticFiles(directory=str(ROOT / "frontend"), html=True), name="ui")
