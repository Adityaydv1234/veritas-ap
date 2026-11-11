"""Veritas AP decision pipeline.

AI extracts. Deterministic, versioned rules decide. Every executed control is recorded as a
`Check`, every failed control becomes an `Outcome` with a rule id, evidence and a next action.
Stages are emitted live through `emit(event)` so the UI can stream them.
"""
import json
import time
from decimal import Decimal as D

from engine import db
from engine.matching import (invoice_tokens, match_line, norm_bank, po_lines, po_ref_variants,
                             resolve_vendor, same_invoice_identity, score_po_candidates)
from engine.models import Check, ExtractedInvoice, Outcome

STAGES = ["intake", "extraction", "document", "vendor", "duplicates", "po_match", "line_match",
          "three_way", "decision"]

SEVERITY_RANK = {"INFO": 0, "REVIEW": 1, "BLOCK": 2}


def mask(acct):
    a = norm_bank(acct)
    return f"****{a[-4:]}" if len(a) > 4 else a


def q2(x):
    return D(x).quantize(D("0.01"))


class Run:
    """Collects checks/outcomes and emits stage events."""

    def __init__(self, emit):
        self.emit_cb = emit or (lambda e: None)
        self.checks, self.outcomes, self.stage_log = [], [], []
        self._t = {}

    def start(self, stage, detail=""):
        self._t[stage] = time.perf_counter()
        self.emit_cb({"stage": stage, "status": "running", "detail": detail})

    def done(self, stage, status="done", detail="", data=None):
        ms = int((time.perf_counter() - self._t.get(stage, time.perf_counter())) * 1000)
        ev = {"stage": stage, "status": status, "detail": detail, "ms": ms, "data": data or {}}
        self.stage_log.append(ev)
        self.emit_cb(ev)

    def check(self, stage, name, passed, detail):
        self.checks.append(Check(stage=stage, name=name, passed=passed, detail=detail))

    def flag(self, rule_id, severity, title, message, action="", **evidence):
        self.outcomes.append(Outcome(rule_id=rule_id, severity=severity, title=title, message=message,
                                     action=action, evidence=evidence))


def evaluate(conn, ex: ExtractedInvoice, *, sha256=None, filename="", exclude_invoice_id=None,
             emit=None, policy=None, forced_po=None, sender=None):
    """Run every control against an extraction. Pure with respect to the database (reads only).

    forced_po: a PO chosen by a human reviewer; skips PO inference but still runs every other control.
    """
    run = Run(emit)
    if policy is None:
        _, policy = db.get_policy(conn)
    tol_price = D(str(policy["price_tolerance_pct"]))
    tol_qty = D(str(policy["qty_tolerance_pct"]))
    rate = D(str(policy["tax_rate"]))
    excl = exclude_invoice_id or -1
    halted = None          # reason downstream reconciliation was skipped
    po = None
    vendor = None
    line_matches, three_way, po_candidates = [], [], []

    run.stage_log.append({"stage": "intake", "status": "done", "ms": 0, "detail": f"{filename or 'invoice'} received",
                          "data": {"sha256": sha256}})
    run.emit_cb({"stage": "intake", "status": "done", "detail": f"{filename or 'invoice'} received", "ms": 0})

    # ---- extraction summary -------------------------------------------------------------
    run.stage_log.append({"stage": "extraction", "status": "done", "ms": 0,
                          "detail": f"{len(ex.lines)} line(s), total {ex.total}",
                          "data": {"uncertain_fields": ex.uncertain_fields}})   # emitted by the caller
    other_uncertain = [f for f in ex.uncertain_fields if f != "bank_account"]
    if other_uncertain:
        run.flag("EXT_012", "REVIEW", "Extraction uncertain",
                 f"The extractor could not verify: {', '.join(other_uncertain)}.",
                 "Confirm these fields against the source document.", fields=other_uncertain)

    # ---- document completeness and arithmetic -------------------------------------------
    run.start("document")
    missing = [f for f, v in (("invoice number", ex.invoice_number), ("invoice date", ex.invoice_date),
                              ("total amount", ex.total), ("vendor name", ex.vendor_name),
                              ("line items", ex.lines or None)) if not v]
    run.check("document", "Required fields present", not missing,
              "all present" if not missing else f"missing: {', '.join(missing)}")
    if missing:
        run.flag("DOC_006", "REVIEW", "Required information missing",
                 f"The invoice is missing: {', '.join(missing)}.",
                 "Request a corrected invoice from the vendor.", missing=missing)
    if ex.lines and ex.total is not None:
        lines_sum = sum((l.quantity * l.unit_price for l in ex.lines), D("0"))
        expected = lines_sum if ex.prices_include_tax else lines_sum * (1 + rate)
        diff = abs(D(ex.total) - expected)
        ok = diff <= D(str(policy["arithmetic_tolerance"]))
        run.check("document", "Lines + tax equal printed total", ok,
                  f"expected {q2(expected)}, printed {q2(ex.total)}")
        if not ok:
            run.flag("TAX_004", "REVIEW", "Invoice arithmetic inconsistent",
                     f"Line items {'(tax inclusive)' if ex.prices_include_tax else f'plus {rate:.0%} tax'} "
                     f"come to {q2(expected)} but the invoice states {q2(ex.total)}.",
                     "Ask the vendor to confirm the correct amount.",
                     expected=str(q2(expected)), printed=str(q2(ex.total)), difference=str(q2(diff)))
    run.done("document", detail="completeness + arithmetic checked")

    # ---- vendor + bank ------------------------------------------------------------------
    run.start("vendor")
    vendor, method, score = resolve_vendor(conn, ex.vendor_name, policy)
    if vendor is None:
        run.check("vendor", "Vendor in master", False, f"'{ex.vendor_name}' not found (best similarity {score})")
        run.flag("VENDOR_001", "BLOCK", "Vendor not in master",
                 f"'{ex.vendor_name}' does not match any vendor in the master.",
                 "Route to vendor onboarding before any payment.", vendor_name=ex.vendor_name)
        halted = "vendor unresolved"
    else:
        run.check("vendor", "Vendor in master", True, f"{vendor['name']} ({method} match)")
        if method in ("alias", "learned", "fuzzy"):
            run.flag("VENDOR_002", "INFO", "Vendor name resolved via alias",
                     f"'{ex.vendor_name}' was resolved to {vendor['name']} ({method}).",
                     "", method=method, similarity=score)
        if not vendor["approved"]:
            run.check("vendor", "Vendor approved", False, f"{vendor['name']} is not an approved vendor")
            run.flag("VENDOR_001", "BLOCK", "Vendor not approved",
                     f"{vendor['name']} is not on the approved vendor list.",
                     "Do not pay. Route to procurement for vendor approval.", vendor_id=vendor["id"])
            halted = "vendor not approved"
        else:
            run.check("vendor", "Vendor approved", True, "approved")
        if sender and "@" in sender:
            dom = sender.rsplit("@", 1)[1].lower().strip(">")
            vdom = vendor["contact"].rsplit("@", 1)[1].lower()
            ok_dom = dom == vdom or dom.endswith("." + vdom)
            run.check("vendor", "Email sender matches vendor domain", ok_dom, f"sent from {dom}, vendor contact domain {vdom}")
            if not ok_dom:
                run.flag("SENDER_013", "REVIEW", "Sent from an unrecognised address",
                         f"The invoice arrived from {sender}, but {vendor['name']} normally writes from @{vdom}. "
                         "Look-alike domains are a common invoice-fraud signal.",
                         f"Confirm the invoice is genuine with the contact already on file ({vendor['contact']}).",
                         sender=sender, expected_domain=vdom)
        if "bank_account" in ex.uncertain_fields:
            run.check("vendor", "Bank details match vendor master", False, "bank details could not be read reliably")
            run.flag("BANK_002", "REVIEW", "Bank details could not be read reliably",
                     "Two independent reads of this document disagree on the payment account, so it was not compared "
                     "with the vendor master. This is a reading problem, not evidence of a changed account.",
                     "Check the account on the original document and correct it in the workbench; checks will re-run.",
                     verify_via=vendor["contact"])
        elif ex.bank_account:
            same = norm_bank(ex.bank_account) == norm_bank(vendor["bank"])
            run.check("vendor", "Bank details match vendor master", same,
                      "match" if same else f"invoice {mask(ex.bank_account)} vs master {mask(vendor['bank'])}")
            if not same:
                run.flag("BANK_001", "BLOCK", "Payment details differ from vendor master",
                         f"The invoice shows account {mask(ex.bank_account)} but the verified master has "
                         f"{mask(vendor['bank'])}. A different account is not proof of fraud, but it must be "
                         "verified before any payment.",
                         f"Verify by calling the contact already on file ({vendor['contact']}). "
                         "Neither this invoice nor an email reply can authorise a bank change.",
                         invoice_account=mask(ex.bank_account), master_account=mask(vendor["bank"]),
                         verify_via=vendor["contact"])
        else:
            run.check("vendor", "Bank details match vendor master", True, "no bank details on invoice")
    run.done("vendor", status="done" if not halted else "blocked",
             detail=(vendor["name"] if vendor else "unresolved"))

    # ---- duplicates ---------------------------------------------------------------------
    run.start("duplicates")
    dup = None
    if sha256:
        row = conn.execute("SELECT * FROM invoices WHERE sha256=? AND id!=? AND status IN "
                           "('APPROVED','REVIEW','PAID') LIMIT 1", (sha256, excl)).fetchone()
        if row:
            dup = ("DUP_001", f"Identical file already processed as invoice #{row['id']} ({row['number']}).", row)
    if not dup and vendor and ex.invoice_number:
        for row in conn.execute("SELECT * FROM invoices WHERE vendor_id=? AND id!=? AND status IN "
                                "('APPROVED','REVIEW','PAID')", (vendor["id"], excl)):
            if row["number"] == ex.invoice_number:
                dup = ("DUP_002", f"Vendor + invoice number already exist (#{row['id']}).", row)
                break
            if same_invoice_identity(row["number"], ex.invoice_number):
                dup = ("DUP_003", f"'{ex.invoice_number}' is the same invoice identity as '{row['number']}' "
                       f"(#{row['id']}), reformatted. Different PDF, same transaction.", row)
                break
    if dup:
        rule, msg, row = dup
        run.check("duplicates", "No duplicate invoice", False, msg)
        run.flag(rule, "BLOCK", "Duplicate invoice", msg,
                 "Do not pay again. Link to the original and notify the vendor if needed.",
                 original_invoice_id=row["id"], original_number=row["number"],
                 signals=[s for s in ("file hash" if rule == "DUP_001" else None,
                                      "invoice number identity", "same vendor",
                                      "same PO" if row["po_id"] == ex.po_reference else None) if s])
        halted = halted or "duplicate"
    elif vendor and ex.total is not None:
        near = conn.execute("SELECT * FROM invoices WHERE vendor_id=? AND id!=? AND date=? AND total=? AND status IN "
                            "('APPROVED','REVIEW','PAID')", (vendor["id"], excl, ex.invoice_date,
                                                             str(q2(ex.total)))).fetchone()
        run.check("duplicates", "No duplicate invoice", near is None,
                  "no match on file hash, number identity or amount+date" if not near
                  else f"same vendor, date and amount as #{near['id']}")
        if near:
            run.flag("DUP_004", "REVIEW", "Possible duplicate",
                     f"Same vendor, date and amount as invoice #{near['id']} ({near['number']}) but a different number.",
                     "Confirm this is a separate transaction.", original_invoice_id=near["id"])
    else:
        run.check("duplicates", "No duplicate invoice", True, "no match")
    run.done("duplicates", status="blocked" if dup else "done",
             detail=dup[1] if dup else "no duplicate signals")

    # ---- PO match -----------------------------------------------------------------------
    run.start("po_match")
    if halted:
        run.done("po_match", status="skipped", detail=f"skipped: {halted}")
    else:
        if forced_po:
            po = conn.execute("SELECT * FROM purchase_orders WHERE id=?", (forced_po,)).fetchone()
            run.check("po_match", "PO selected", True, f"{forced_po} chosen by reviewer")
        elif ex.po_reference:
            ref = ex.po_reference.strip().upper()
            po = conn.execute("SELECT * FROM purchase_orders WHERE UPPER(id)=?", (ref,)).fetchone()
            if po:
                run.check("po_match", "PO reference found", True, f"{po['id']} (explicit)")
            else:
                run.check("po_match", "PO reference found", False, f"'{ex.po_reference}' is not a known PO")
                variant = next((p for p in conn.execute("SELECT * FROM purchase_orders WHERE vendor_id=?",
                                                        (vendor["id"],)) if po_ref_variants(p["id"]) ==
                                po_ref_variants(ref)), None)
                po_candidates = score_po_candidates(conn, vendor["id"], ex.lines, policy)
                top = po_candidates[0] if po_candidates else None
                if variant and top and top["po_id"] == variant["id"] and top["score"] >= policy["line_fuzzy_threshold"]:
                    po = variant
                    run.flag("MATCH_008", "REVIEW", "PO inferred, confirmation needed",
                             f"Reference '{ex.po_reference}' is not a known PO. It resembles {po['id']} and the line "
                             f"items match {po['id']} (score {top['score']}).",
                             f"Confirm {po['id']} is the intended PO.", candidates=po_candidates[:3])
        if po is None:
            if not po_candidates:
                po_candidates = score_po_candidates(conn, vendor["id"], ex.lines, policy)
            plausible = [c for c in po_candidates if c["score"] >= policy["line_fuzzy_threshold"]]
            if not plausible:
                run.check("po_match", "PO identified", False, "no PO explains the invoice lines")
                run.flag("PO_001", "REVIEW", "No matching purchase order",
                         "No purchase order for this vendor explains the invoice line items.",
                         "Find the PO or confirm this is an unauthorised purchase.", candidates=po_candidates[:3])
                halted = "no PO"
            elif len(plausible) > 1 and plausible[1]["score"] >= policy["ambiguity_threshold"] and \
                    plausible[0]["score"] - plausible[1]["score"] < 15:
                run.check("po_match", "PO identified", False,
                          f"{len(plausible)} plausible POs: " + ", ".join(c["po_id"] for c in plausible))
                run.flag("MATCH_007", "REVIEW", "Multiple plausible purchase orders",
                         f"The invoice has no usable PO reference and its lines fit {len(plausible)} POs equally well "
                         f"({', '.join(c['po_id'] for c in plausible)}). The system will not guess.",
                         "Select the correct PO; checks will re-run automatically.", candidates=plausible)
                halted = "ambiguous PO"
            else:
                po = conn.execute("SELECT * FROM purchase_orders WHERE id=?", (plausible[0]["po_id"],)).fetchone()
                run.check("po_match", "PO identified", True, f"{po['id']} inferred from line items")
                run.flag("MATCH_008", "REVIEW", "PO inferred, confirmation needed",
                         f"No PO reference on the invoice; {po['id']} is the only PO that fits the lines.",
                         f"Confirm {po['id']} is the intended PO.", candidates=plausible[:3])
        if po is not None and vendor and po["vendor_id"] != vendor["id"]:
            run.check("po_match", "PO belongs to vendor", False, f"{po['id']} belongs to {po['vendor_id']}")
            run.flag("PO_004", "REVIEW", "PO belongs to a different vendor",
                     f"{po['id']} was issued to a different vendor than {vendor['name']}.",
                     "Verify the PO reference and vendor identity.", po_vendor=po["vendor_id"])
        elif po is not None:
            run.check("po_match", "PO belongs to vendor", True, "yes")
        run.done("po_match", status="done" if po else "needs_review",
                 detail=po["id"] if po else (halted or "unresolved"),
                 data={"candidates": po_candidates[:4]})

    # ---- line match, price, three-way --------------------------------------------------
    run.start("line_match")
    if po is None:
        run.done("line_match", status="skipped", detail="no PO selected")
        run.start("three_way")
        run.done("three_way", status="skipped", detail="no PO selected")
    else:
        plines = po_lines(conn, po["id"])
        cur_mismatch = bool(ex.currency) and ex.currency.upper() != (po["currency"] or "").upper()
        run.check("line_match", "Currency matches PO", not cur_mismatch,
                  f"invoice {ex.currency} vs PO {po['currency']}")
        if cur_mismatch:
            run.flag("CURR_009", "REVIEW", "Currency differs from PO",
                     f"Invoice is in {ex.currency} but {po['id']} is in {po['currency']}; prices cannot be compared.",
                     "Confirm currency and agreed exchange rate.", invoice=ex.currency, po=po["currency"])
        if ex.invoice_date and ex.invoice_date < po["date"]:
            run.check("line_match", "Invoice dated on/after PO", False, f"{ex.invoice_date} < {po['date']}")
            run.flag("DATE_008", "REVIEW", "Invoice predates the PO",
                     f"Invoice dated {ex.invoice_date} but {po['id']} was raised on {po['date']}.",
                     "Confirm the work was authorised before it was performed.",
                     invoice_date=ex.invoice_date, po_date=po["date"])
        elif ex.invoice_date:
            run.check("line_match", "Invoice dated on/after PO", True, f"{ex.invoice_date} >= {po['date']}")

        price_issues, unmatched, qty_by_sku = [], [], {}
        po_priced_total = D("0")
        net_total = D("0")
        for il in ex.lines:
            pl, method, sc = match_line(il, plines, policy["line_fuzzy_threshold"])
            if pl is None:
                unmatched.append({"description": il.description, "sku": il.sku, "reason": method})
                line_matches.append({"description": il.description, "po_sku": None, "method": method,
                                     "score": sc, "status": "not_on_po"})
                run.check("line_match", f"Line '{il.description}' on PO", False,
                          "explicit SKU not on PO" if method == "sku_conflict" else "no similar PO line")
                continue
            po_price = D(pl["unit_price"])
            inv_net = (il.unit_price / (1 + rate)) if ex.prices_include_tax else il.unit_price
            var = ((inv_net - po_price) / po_price * 100) if po_price else D("0")
            po_priced_total += po_price * il.quantity
            net_total += inv_net * il.quantity
            qty_by_sku[pl["sku"]] = qty_by_sku.get(pl["sku"], 0) + il.quantity
            breach = abs(var) > tol_price and (var > 0 or policy["flag_underpricing"]) and not cur_mismatch
            line_matches.append({"description": il.description, "po_sku": pl["sku"], "method": method,
                                 "score": sc, "po_price": str(po_price), "invoice_price": str(q2(inv_net)),
                                 "variance_pct": str(var.quantize(D("0.01"))), "status": "price_variance" if breach else "ok"})
            if breach:
                price_issues.append({"sku": pl["sku"], "po_price": str(po_price), "invoice_price": str(q2(inv_net)),
                                     "variance_pct": str(var.quantize(D("0.01"))), "qty": str(il.quantity)})
            run.check("line_match", f"Price: {pl['sku']}", not breach,
                      f"PO {po_price} vs invoice {q2(inv_net)} ({var:+.2f}%, tolerance {tol_price}%)")
        if unmatched:
            run.flag("ITEM_006", "REVIEW", "Item not on the purchase order",
                     f"{len(unmatched)} invoice line(s) do not correspond to any line on {po['id']}: "
                     + "; ".join(u["description"] for u in unmatched) + ".",
                     "Ask the vendor to explain, or raise a PO amendment.", lines=unmatched)
        if price_issues:
            total_matches = po_priced_total and abs(net_total - po_priced_total) / po_priced_total < D("0.005")
            note = (" The invoice total equals the PO-priced total, so a total-only check would have passed this invoice."
                    if total_matches else "")
            run.flag("ITEM_005", "REVIEW", "Unit price differs from contract",
                     "; ".join(f"{p['sku']}: PO {p['po_price']} vs invoice {p['invoice_price']} ({p['variance_pct']}%)"
                               for p in price_issues) + f". Tolerance is {tol_price}%." + note,
                     "Request a credit note or corrected invoice; do not pay the variance.",
                     lines=price_issues, total_matches_po=bool(total_matches))
        run.done("line_match", status="done", detail=f"{len(ex.lines) - len(unmatched)}/{len(ex.lines)} lines matched",
                 data={"lines": line_matches})

        # three-way: PO ordered vs goods received vs cumulative billed
        run.start("three_way")
        over_order, over_receipt = [], []
        for pl in plines:
            this_qty = qty_by_sku.get(pl["sku"], 0)
            if this_qty == 0:
                continue
            received = conn.execute("SELECT COALESCE(SUM(qty_received),0) q FROM grns WHERE po_id=? AND sku=?",
                                    (po["id"], pl["sku"])).fetchone()["q"]
            billed = conn.execute("SELECT COALESCE(SUM(qty),0) q FROM allocations WHERE po_id=? AND sku=? AND "
                                  "state='COMMITTED' AND invoice_id!=?", (po["id"], pl["sku"], excl)).fetchone()["q"]
            cumulative = billed + this_qty
            covered = max(0, min(this_qty, received - billed))
            row = {"sku": pl["sku"], "description": pl["description"], "ordered": pl["qty"], "received": received,
                   "previously_billed": billed, "this_invoice": int(this_qty), "cumulative": int(cumulative),
                   "covered_by_receipt": int(covered), "unsupported": int(this_qty - covered),
                   "remaining_to_bill_after": int(pl["qty"] - cumulative)}
            three_way.append(row)
            if D(cumulative) > D(pl["qty"]) * (1 + tol_qty / 100):
                over_order.append(row)
            if D(cumulative) > D(received) * (1 + tol_qty / 100):
                over_receipt.append(row)
            run.check("three_way", f"{pl['sku']}: billed within ordered", row not in over_order,
                      f"{cumulative} billed vs {pl['qty']} ordered")
            run.check("three_way", f"{pl['sku']}: billed within received", row not in over_receipt,
                      f"{cumulative} billed vs {received} received")
        if over_order:
            run.flag("PO_002", "REVIEW", "Cumulative billing exceeds the PO",
                     "; ".join(f"{r['sku']}: {r['cumulative']} billed in total vs {r['ordered']} ordered" for r in over_order) + ".",
                     "Hold the excess; request a PO amendment or corrected invoice.", lines=over_order)
        if over_receipt:
            run.flag("GRN_001", "REVIEW", "Billed quantity not supported by goods receipt",
                     "; ".join(f"{r['sku']}: {r['unsupported']} unit(s) billed beyond what was received "
                               f"({r['cumulative']} billed vs {r['received']} received)" for r in over_receipt) + ".",
                     "Hold until receiving confirms delivery, or ask the vendor for delivery proof.", lines=over_receipt)
        run.done("three_way", detail=f"{len(three_way)} PO line(s) reconciled", data={"rows": three_way})

    # ---- approval limit -----------------------------------------------------------------
    if ex.total is not None and D(ex.total) > D(str(policy["approval_limit"])) and not halted:
        run.flag("APPR_011", "REVIEW", "Above auto-approval limit",
                 f"Invoice total {q2(ex.total)} exceeds the auto-approval limit of {policy['approval_limit']}.",
                 "Route to an authorised approver.", limit=policy["approval_limit"])

    # ---- decision -----------------------------------------------------------------------
    run.start("decision")
    worst = max((SEVERITY_RANK[o.severity] for o in run.outcomes), default=0)
    status = {0: "APPROVED", 1: "REVIEW", 2: "BLOCKED"}[worst]
    actions = []
    for o in sorted(run.outcomes, key=lambda o: -SEVERITY_RANK[o.severity]):
        if o.action and o.action not in actions:
            actions.append(o.action)
    summary = {"APPROVED": "All controls passed. Invoice validated for payment.",
               "REVIEW": "Held for review: " + "; ".join(o.title for o in run.outcomes if o.severity == "REVIEW"),
               "BLOCKED": "Blocked: " + "; ".join(o.title for o in run.outcomes if o.severity == "BLOCK")}[status]
    result = {"status": status, "summary": summary, "po_id": po["id"] if po else None,
              "vendor_id": vendor["id"] if vendor else None,
              "vendor_match": None if not vendor else {"name": vendor["name"], "contact": vendor["contact"]},
              "outcomes": [o.model_dump() for o in run.outcomes], "checks": [c.model_dump() for c in run.checks],
              "required_actions": actions, "line_matches": line_matches, "three_way": three_way,
              "po_candidates": po_candidates[:4], "stages": run.stage_log}
    run.done("decision", status=status.lower(), detail=summary, data={"status": status})
    result["stages"] = run.stage_log
    return result


def process(conn, ex: ExtractedInvoice, *, sha256=None, filename="", source="upload", actor="system", emit=None, sender=None):
    """Evaluate and persist atomically. The write lock is taken first so concurrent invoices
    cannot both claim the same remaining PO quantity."""
    t0 = time.perf_counter()
    with db.write_tx(conn):
        version, policy = db.get_policy(conn)
        result = evaluate(conn, ex, sha256=sha256, filename=filename, emit=emit, policy=policy, sender=sender)
        result["policy_version"] = version
        ms = int((time.perf_counter() - t0) * 1000)
        cur = conn.execute(
            "INSERT INTO invoices(vendor_id,number,date,po_id,currency,total,status,sha256,filename,source,"
            "policy_version,extraction,result,created_at,duration_ms,sender) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (result["vendor_id"], ex.invoice_number, ex.invoice_date, result["po_id"], ex.currency,
             str(q2(ex.total)) if ex.total is not None else None, result["status"], sha256, filename, source,
             version, ex.model_dump_json(), json.dumps(result, default=str), db.now(), ms, sender))
        inv_id = cur.lastrowid
        if result["status"] == "APPROVED":
            for row in result["three_way"]:
                conn.execute("INSERT INTO allocations(invoice_id,po_id,sku,qty,unit_price,state) VALUES(?,?,?,?,?,?)",
                             (inv_id, result["po_id"], row["sku"], row["this_invoice"], "0", "COMMITTED"))
        db.audit(conn, inv_id, actor, "INVOICE_RECEIVED", {"filename": filename, "source": source, "sender": sender, "sha256": sha256})
        db.audit(conn, inv_id, "system", "DECISION", {
            "status": result["status"], "rules": [o["rule_id"] for o in result["outcomes"]],
            "policy_version": version})
    result["invoice_id"] = inv_id
    result["duration_ms"] = ms
    return result
