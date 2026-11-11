"""Deterministic matching utilities. No model calls: every score here is reproducible."""
import json
import re
from decimal import Decimal as D

from rapidfuzz import fuzz

LEGAL_SUFFIX = re.compile(r"\b(pvt|private|ltd|limited|llp|co|company|inc|corp|and)\b\.?", re.I)


def norm_text(s):
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"(\d+)\s*(watts?|w)\b", r"\1w", s)
    s = re.sub(r"(\d+)\s*(millimet\w+|mm)\b", r"\1mm", s)
    s = re.sub(r"(\d+)\s*(inch(es)?|in|\")\b", r"\1in", s)
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def norm_vendor(s):
    return re.sub(r"\s+", " ", LEGAL_SUFFIX.sub(" ", norm_text(s))).strip()


def norm_bank(s):
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


def invoice_tokens(num):
    """'INV-0042', 'INV 0042' and 'inv0042' share one identity: ['INV', '42']."""
    toks = re.findall(r"[A-Za-z]+|\d+", (num or "").upper())
    return [str(int(t)) if t.isdigit() else t for t in toks]


def same_invoice_identity(a, b):
    ta, tb = invoice_tokens(a), invoice_tokens(b)
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    # a bare number ('42') vs a prefixed one ('INV-0042')
    short, long_ = (ta, tb) if len(ta) < len(tb) else (tb, ta)
    return short[0].isdigit() and long_[-len(short):] == short and len(short[0]) >= 3


def resolve_vendor(conn, name, policy):
    """Return (vendor_row | None, method, score). method: exact | alias | learned | fuzzy | none"""
    if not name:
        return None, "none", 0
    target = norm_vendor(name)
    vendors = conn.execute("SELECT * FROM vendors").fetchall()
    for v in vendors:
        if norm_vendor(v["name"]) == target:
            return v, "exact", 100
    learned = conn.execute("SELECT vendor_id FROM alias_map WHERE alias=?", (target,)).fetchone()
    if learned:
        return next(v for v in vendors if v["id"] == learned["vendor_id"]), "learned", 100
    for v in vendors:
        if target in [norm_vendor(a) for a in json.loads(v["aliases"])]:
            return v, "alias", 100
    best, best_score = None, 0
    for v in vendors:
        s = fuzz.token_set_ratio(target, norm_vendor(v["name"]))
        if s > best_score:
            best, best_score = v, s
    if best_score >= policy["fuzzy_alias_threshold"]:
        return best, "fuzzy", best_score
    return None, "none", best_score


def po_lines(conn, po_id):
    return conn.execute("SELECT * FROM po_lines WHERE po_id=? ORDER BY line_no", (po_id,)).fetchall()


def match_line(inv_line, candidates, threshold):
    """Match one invoice line to a PO line. SKU identity first, then description similarity.
    Semantic similarity never overrides an explicit SKU conflict."""
    sku = (inv_line.sku or "").strip().upper()
    if sku:
        for c in candidates:
            if c["sku"].upper() == sku:
                return c, "sku", 100
        # explicit SKU that is not on the PO: do not fall back to fuzzy matching
        return None, "sku_conflict", 0
    desc = norm_text(inv_line.description)
    best, best_score = None, 0
    for c in candidates:
        s = fuzz.token_set_ratio(desc, norm_text(c["description"]))
        if s > best_score:
            best, best_score = c, s
    if best_score >= threshold:
        return best, "description", best_score
    return None, "none", best_score


def po_ref_variants(ref):
    """Common OCR/typing confusions: letter O vs zero, I vs 1."""
    r = re.sub(r"[^A-Z0-9]", "", (ref or "").upper())
    return r.replace("O", "0").replace("I", "1")


def score_po_candidates(conn, vendor_id, inv_lines, policy):
    """Rank a vendor's POs by how well they explain the invoice lines (0-100)."""
    ranked = []
    for po in conn.execute("SELECT * FROM purchase_orders WHERE vendor_id=?", (vendor_id,)).fetchall():
        plines = po_lines(conn, po["id"])
        scores, per_line = [], []
        for il in inv_lines:
            pl, method, s = match_line(il, plines, policy["line_fuzzy_threshold"])
            scores.append(s)
            per_line.append({"invoice_line": il.description, "po_line": pl["sku"] if pl else None,
                             "method": method, "score": s})
        avg = sum(scores) / len(scores) if scores else 0
        ranked.append({"po_id": po["id"], "score": round(avg, 1), "lines": per_line, "date": po["date"]})
    return sorted(ranked, key=lambda r: -r["score"])
