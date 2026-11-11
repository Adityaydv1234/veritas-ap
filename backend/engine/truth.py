"""Build ExtractedInvoice objects from the fixture manifest (ground-truth extraction).
Used by tests to verify the rules independently of the language model."""
import json
from decimal import Decimal as D
from pathlib import Path

from engine.models import ExtractedInvoice, ExtractedLine

MANIFEST = Path(__file__).resolve().parents[2] / "datasets" / "manifest.json"


def load_manifest():
    return json.loads(MANIFEST.read_text())


def to_extraction(t):
    from data.seed_data import VENDOR_BY_ID
    v = VENDOR_BY_ID[t["vendor"]]
    return ExtractedInvoice(
        vendor_name=t["name"] or v["name"], invoice_number=t["number"], invoice_date=t["date"],
        po_reference=t["po"], currency=t["currency"], prices_include_tax=t["tax_mode"] == "embedded",
        subtotal=D(t["net"]), tax_amount=D(t["tax_amount"]),
        total=D(t["total"]), bank_account=t["bank"] or v["bank"],
        lines=[ExtractedLine(sku=s, description=d, quantity=D(q), unit_price=D(p)) for s, d, q, p in t["lines"]])
