"""Vendor communication drafts. Drafts only: nothing is ever sent automatically."""

BODY = {
    "DOC_006": "Your invoice {num} is missing: {detail}. Please send a corrected invoice so we can process payment.",
    "TAX_004": "The total on invoice {num} does not equal the line items plus tax ({detail}). Please confirm the correct amount or reissue the invoice.",
    "ITEM_005": "Invoice {num} bills unit prices that differ from purchase order {po}: {detail}. Please issue a credit note or corrected invoice at the contracted prices.",
    "ITEM_006": "Invoice {num} includes items that are not on purchase order {po}: {detail}. Please confirm the authorisation for these items.",
    "GRN_001": "We are reviewing invoice {num} against purchase order {po}. Our receiving records do not yet cover the full quantity billed ({detail}). Could you confirm the delivery details or share delivery documentation?",
    "PO_002": "Invoice {num} would take cumulative billing above the quantity ordered on {po} ({detail}). Please confirm, or we will need a PO amendment before paying the excess.",
    "CURR_009": "Invoice {num} is in a different currency from purchase order {po}. Please confirm the currency and agreed exchange rate.",
    "DATE_008": "Invoice {num} is dated before purchase order {po} was issued. Please confirm the order date and delivery timeline.",
    "DUP_004": "Invoice {num} resembles an invoice we have already processed. Please confirm this is a separate transaction.",
}
BANK = ("We received invoice {num} showing payment details that differ from our records. We will not act on bank "
        "details received by invoice or email. Please contact us via your established account contact so we can "
        "verify the change.")


def draft_for(result, vendor_name, vendor_contact, invoice_number):
    outs = sorted(result["outcomes"], key=lambda o: {"BLOCK": 0, "REVIEW": 1, "INFO": 2}[o["severity"]])
    outs = [o for o in outs if o["severity"] != "INFO"]
    if not outs:
        return None
    num = invoice_number or "(no number)"
    po = result.get("po_id") or "the referenced PO"
    paras = []
    for o in outs:
        if o["rule_id"] == "BANK_001":
            paras.append(BANK.format(num=num))
        elif o["rule_id"] in BODY:
            paras.append(BODY[o["rule_id"]].format(num=num, po=po, detail=o["message"]))
    if not paras:
        return None
    to = vendor_contact or ""
    if any(o["rule_id"] == "BANK_001" for o in outs):
        to = f"{vendor_contact} (contact already on file; do not reply to the invoice address)"
    body = "Hello,\n\n" + "\n\n".join(paras) + "\n\nThank you,\nAccounts Payable Team"
    return {"to": to, "subject": f"Clarification required: Invoice {num}", "body": body,
            "status": "DRAFT - requires approval before sending", "rules": [o["rule_id"] for o in outs]}
