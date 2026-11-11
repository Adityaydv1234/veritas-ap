"""Measured evaluation of Veritas AP against the 20 labelled fixture invoices.

  python evaluate.py --mode rules        offline: ground-truth extraction -> rules (tests the decision logic)
  python evaluate.py --mode extraction   live: real PDF -> model extraction -> rules (needs an API key)
Writes reports/evaluation.json and reports/evaluation.md
"""
import argparse
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from decimal import Decimal as D
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine.envfile import load_env

load_env()
from engine import db
from engine.matching import norm_bank, norm_text, norm_vendor
from engine.pipeline import process
from engine.truth import load_manifest, to_extraction

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"


def fresh_conn(prior_hashes):
    f = tempfile.NamedTemporaryFile(suffix=".db", delete=False); f.close()
    c = db.connect(f.name); db.seed(c, prior_hashes=prior_hashes)
    return c, f.name


def field_scores(ex, truth):
    """Compare an extraction with the ground truth, field by field. Returns {field: bool}."""
    from data.seed_data import VENDOR_BY_ID
    v = VENDOR_BY_ID[truth["vendor"]]
    exp_bank = truth["bank"] or v["bank"]
    s = {
        "vendor_name": norm_vendor(ex.vendor_name) == norm_vendor(truth["name"] or v["name"]),
        "invoice_number": (norm_text(ex.invoice_number) == norm_text(truth["number"])) if truth["number"] else not ex.invoice_number,
        "invoice_date": ex.invoice_date == truth["date"],
        "po_reference": (norm_text(ex.po_reference) == norm_text(truth["po"])) if truth["po"] else not ex.po_reference,
        "currency": (ex.currency or "").upper() == truth["currency"],
        "total": ex.total is not None and abs(D(ex.total) - D(truth["total"])) <= D("0.01"),
        "bank_account": norm_bank(ex.bank_account) == norm_bank(exp_bank),
    }
    want = [(norm_text(d), D(str(q)), D(str(p))) for _, d, q, p in truth["lines"]]
    got = [(norm_text(l.description), D(l.quantity), D(l.unit_price)) for l in ex.lines]
    s["line_items"] = sorted(want) == sorted(got)
    s["tax_mode"] = ex.prices_include_tax == (truth["tax_mode"] == "embedded")
    return s


def run(mode):
    m = load_manifest()
    prior_hashes = {p["id"]: p["sha256"] for p in m["prior"]}
    prior_truth = {p["id"]: p["spec"] for p in m["prior"]}
    rows, ext_fields = [], {}
    for fx in m["fixtures"]:
        truth = fx["truth"] or prior_truth["INV-0042"]
        conn, path = fresh_conn(prior_hashes)
        t0 = time.perf_counter()
        meta, fs = {}, None
        if mode == "extraction":
            from engine.extraction import extract
            data = (ROOT / "datasets" / fx["file"]).read_bytes()
            try:
                ex, meta = extract(data)
                fs = field_scores(ex, truth)
            except Exception as e:                      # a failed extraction is a failed case, not a crash
                rows.append(dict(id=fx["id"], scenario=fx["scenario"], expected=fx["expected_status"],
                                 expected_rules=fx["expected_rules"], got=f"ERROR: {e}", got_rules=[], ok=False,
                                 rules_ok=False, ms=0, extraction=None)); conn.close(); os.unlink(path); continue
        else:
            ex = to_extraction(truth)
        res = process(conn, ex, sha256=fx["sha256"], filename=fx["file"])
        ms = int((time.perf_counter() - t0) * 1000)
        got_rules = sorted(o["rule_id"] for o in res["outcomes"])
        rows.append(dict(id=fx["id"], scenario=fx["scenario"], expected=fx["expected_status"],
                         expected_rules=sorted(fx["expected_rules"]), got=res["status"], got_rules=got_rules,
                         ok=res["status"] == fx["expected_status"], rules_ok=got_rules == sorted(fx["expected_rules"]),
                         ms=ms, extraction=fs, scanned=meta.get("scanned")))
        if fs:
            for k, v in fs.items():
                ext_fields.setdefault(k, []).append(v)
        conn.close(); os.unlink(path)

    n = len(rows)
    tp = sum(len(set(r["expected_rules"]) & set(r["got_rules"])) for r in rows)
    fp = sum(len(set(r["got_rules"]) - set(r["expected_rules"])) for r in rows)
    fn = sum(len(set(r["expected_rules"]) - set(r["got_rules"])) for r in rows)
    prec = tp / (tp + fp) if tp + fp else 1.0
    rec = tp / (tp + fn) if tp + fn else 1.0
    dup_exp = [r for r in rows if any(x.startswith("DUP") for x in r["expected_rules"])]
    dup_hit = [r for r in dup_exp if r["got"] == "BLOCKED"]
    dup_fp = [r for r in rows if not any(x.startswith("DUP") for x in r["expected_rules"]) and any(x.startswith("DUP") for x in r["got_rules"])]
    report = {
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "mode": mode, "n": n,
        "provider": meta.get("provider") if mode == "extraction" else None,
        "model": meta.get("model") if mode == "extraction" else None,
        "decision_accuracy": round(sum(r["ok"] for r in rows) / n * 100, 1),
        "rule_exact_match": round(sum(r["rules_ok"] for r in rows) / n * 100, 1),
        "rule_precision": round(prec * 100, 1), "rule_recall": round(rec * 100, 1),
        "false_approvals": [r["id"] for r in rows if r["expected"] != "APPROVED" and r["got"] == "APPROVED"],
        "false_holds": [r["id"] for r in rows if r["expected"] == "APPROVED" and r["got"] != "APPROVED"],
        "duplicate_recall": f"{len(dup_hit)}/{len(dup_exp)}", "duplicate_false_positives": [r["id"] for r in dup_fp],
        "avg_ms": int(sum(r["ms"] for r in rows) / n), "max_ms": max(r["ms"] for r in rows),
        "field_accuracy": {k: round(sum(v) / len(v) * 100, 1) for k, v in ext_fields.items()} if ext_fields else None,
        "rows": rows,
    }
    return report


def to_markdown(r):
    L = [f"# Veritas AP evaluation ({r['mode']} mode)", "", f"Generated {r['generated']}. {r['n']} labelled invoices.", ""]
    if r["model"]:
        L.append(f"Extraction: {r['provider']} / {r['model']}\n")
    L += ["| Metric | Result |", "|---|---|",
          f"| Decision accuracy | {r['decision_accuracy']}% |", f"| Exact rule-set match | {r['rule_exact_match']}% |",
          f"| Rule precision / recall | {r['rule_precision']}% / {r['rule_recall']}% |",
          f"| False approvals (the costly error) | {len(r['false_approvals'])} {r['false_approvals']} |",
          f"| False holds (extra human work) | {len(r['false_holds'])} {r['false_holds']} |",
          f"| Duplicate recall | {r['duplicate_recall']}; false positives {r['duplicate_false_positives']} |",
          f"| Time per invoice | avg {r['avg_ms']} ms, max {r['max_ms']} ms |"]
    if r["field_accuracy"]:
        L += ["", "## Extraction field accuracy", "", "| Field | Accuracy |", "|---|---|"] + [f"| {k} | {v}% |" for k, v in r["field_accuracy"].items()]
    L += ["", "## Per invoice", "", "| ID | Scenario | Expected | Got | Rules | OK |", "|---|---|---|---|---|---|"]
    for x in r["rows"]:
        L.append(f"| {x['id']} | {x['scenario']} | {x['expected']} | {x['got']} | {', '.join(x['got_rules']) or '-'} | {'yes' if x['ok'] and x['rules_ok'] else 'NO'} |")
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--mode", choices=["rules", "extraction"], default="rules")
    a = ap.parse_args()
    rep = run(a.mode)
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / f"evaluation_{a.mode}.json").write_text(json.dumps(rep, indent=2))
    (REPORTS / f"evaluation_{a.mode}.md").write_text(to_markdown(rep))
    print(to_markdown(rep))
