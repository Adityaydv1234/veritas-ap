"""Render fixture invoices to PDF (3 text layouts + a scanned image-only variant).

Run:  python -m data.generate_invoices
Writes datasets/invoices/*.pdf, datasets/prior/*.pdf and datasets/manifest.json
"""
import hashlib
import json
import random
import shutil
import subprocess
import tempfile
from decimal import Decimal as D
from pathlib import Path

from PIL import Image, ImageFilter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from data.seed_data import FIXTURES, PRIOR_INVOICES, TAX_RATE, VENDOR_BY_ID

ROOT = Path(__file__).resolve().parents[2] / "datasets"
W, H = A4


def money(x, cur="INR"):
    return f"{cur} {x:,.2f}"


def totals(spec):
    gross_lines = [D(q) * p for (_, _, q, p) in spec["lines"]]
    s = sum(gross_lines, D("0"))
    if spec["tax"] == "embedded":
        total = s
        net = (s / (1 + TAX_RATE)).quantize(D("0.01"))
        tax = total - net
    else:
        net = s
        tax = (s * TAX_RATE).quantize(D("0.01"))
        total = net + tax
    if spec.get("declared_total") is not None:
        total = spec["declared_total"]
    return net, tax, total, gross_lines


def prior_spec(p):
    return dict(vendor=p["vendor"], number=p["id"], date=p["date"], po=p["po"], lines=p["lines"],
                layout=p["layout"], tax="separate", name=None, bank=None, currency="INR",
                declared_total=None, scan=False)


def draw_invoice(path, spec):
    v = VENDOR_BY_ID[spec["vendor"]]
    name = spec["name"] or v["name"]
    bank = spec["bank"] or v["bank"]
    cur = spec["currency"]
    net, tax, total, gross_lines = totals(spec)
    c = canvas.Canvas(str(path), pagesize=A4)
    layout = spec["layout"]
    inc = spec["tax"] == "embedded"

    if layout == "A":
        c.setFont("Helvetica-Bold", 20); c.drawString(40, H - 60, name.upper())
        c.setFont("Helvetica", 9)
        c.drawString(40, H - 76, f"GSTIN: {v['tax_id']}   |   {v['contact']}")
        c.setFont("Helvetica-Bold", 16); c.drawRightString(W - 40, H - 60, "TAX INVOICE")
        c.setFont("Helvetica", 10)
        y = H - 110
        if spec["number"]:
            c.drawString(40, y, f"Invoice No: {spec['number']}"); y -= 15
        c.drawString(40, y, f"Invoice Date: {spec['date']}"); y -= 15
        if spec["po"]:
            c.drawString(40, y, f"PO Reference: {spec['po']}"); y -= 15
        c.drawString(40, y, f"Currency: {cur}"); y -= 30
        c.setFont("Helvetica-Bold", 9)
        cols = [40, 110, 330, 380, 450]
        for x, t in zip(cols, ["Item Code", "Description", "Qty", "Unit Price", "Amount"]):
            c.drawString(x, y, t)
        c.line(40, y - 4, W - 40, y - 4); y -= 20
        c.setFont("Helvetica", 9)
        for (sku, desc, q, p), g in zip(spec["lines"], gross_lines):
            c.drawString(cols[0], y, sku or "-"); c.drawString(cols[1], y, desc)
            c.drawString(cols[2], y, str(q)); c.drawString(cols[3], y, f"{p:,.2f}")
            c.drawString(cols[4], y, f"{g:,.2f}"); y -= 16
        y -= 10; c.line(330, y + 8, W - 40, y + 8)
        if inc:
            c.drawString(330, y, f"Taxable value: {net:,.2f}"); y -= 14
            c.drawString(330, y, f"GST 18% (included): {tax:,.2f}"); y -= 14
        else:
            c.drawString(330, y, f"Subtotal: {net:,.2f}"); y -= 14
            c.drawString(330, y, f"GST @ 18%: {tax:,.2f}"); y -= 14
        c.setFont("Helvetica-Bold", 11)
        c.drawString(330, y, f"Grand Total: {money(total, cur)}"); y -= 40
        c.setFont("Helvetica", 9)
        c.drawString(40, y, f"Bank: {bank}"); y -= 13
        c.drawString(40, y, "Payment terms: Net 30 days")

    elif layout == "B":
        c.setFillColor(colors.HexColor("#1F3A5F")); c.rect(0, H - 90, W, 90, fill=1, stroke=0)
        c.setFillColor(colors.white); c.setFont("Helvetica-Bold", 18); c.drawString(40, H - 50, name)
        c.setFont("Helvetica", 9); c.drawString(40, H - 68, f"GST {v['tax_id']}  -  {v['contact']}")
        c.setFont("Helvetica-Bold", 22); c.drawRightString(W - 40, H - 55, "INVOICE")
        c.setFillColor(colors.black); c.setFont("Helvetica", 10)
        y = H - 125
        if spec["number"]:
            c.drawString(40, y, f"Invoice #: {spec['number']}")
        c.drawString(300, y, f"Date: {spec['date']}"); y -= 16
        if spec["po"]:
            c.drawString(40, y, f"Purchase Order: {spec['po']}")
        c.drawString(300, y, f"Currency: {cur}"); y -= 34
        c.setFillColor(colors.HexColor("#E8EEF5")); c.rect(40, y - 4, W - 80, 18, fill=1, stroke=0)
        c.setFillColor(colors.black); c.setFont("Helvetica-Bold", 9)
        for x, t in zip([46, 120, 340, 395, 470], ["SKU", "Item", "Qty", "Rate", "Line Total"]):
            c.drawString(x, y, t)
        y -= 22; c.setFont("Helvetica", 9)
        for (sku, desc, q, p), g in zip(spec["lines"], gross_lines):
            c.drawString(46, y, sku or ""); c.drawString(120, y, desc); c.drawString(340, y, str(q))
            c.drawString(395, y, f"{p:,.2f}"); c.drawString(470, y, f"{g:,.2f}"); y -= 18
        y -= 12
        c.rect(330, y - 56, W - 370, 70, fill=0, stroke=1)
        c.drawString(340, y, "Taxable amount" if not inc else "Taxable (derived)"); c.drawRightString(W - 50, y, f"{net:,.2f}")
        c.drawString(340, y - 16, "IGST 18%"); c.drawRightString(W - 50, y - 16, f"{tax:,.2f}")
        c.setFont("Helvetica-Bold", 10)
        c.drawString(340, y - 36, "TOTAL DUE"); c.drawRightString(W - 50, y - 36, money(total, cur))
        c.setFont("Helvetica", 9)
        c.drawString(40, y - 90, f"Remit to: {bank}")

    else:  # layout C: loose text lines, no table
        c.setFont("Courier-Bold", 13); c.drawString(40, H - 60, name)
        c.setFont("Courier", 9); c.drawString(40, H - 74, f"GSTIN {v['tax_id']}")
        y = H - 110
        if spec["number"]:
            c.drawString(40, y, f"Bill no. {spec['number']}   dated {spec['date']}"); y -= 14
        else:
            c.drawString(40, y, f"dated {spec['date']}"); y -= 14
        if spec["po"]:
            c.drawString(40, y, f"Against your order {spec['po']}"); y -= 14
        c.drawString(40, y, f"All amounts in {cur}" + ("; rates include GST 18%" if inc else "")); y -= 28
        for (sku, desc, q, p), g in zip(spec["lines"], gross_lines):
            c.drawString(40, y, f"{desc}{' ['+sku+']' if sku else ''}"); y -= 12
            c.drawString(60, y, f"{q} nos x {p:,.2f} = {g:,.2f}"); y -= 18
        y -= 6
        if not inc:
            c.drawString(40, y, f"Total before tax {net:,.2f}"); y -= 12
            c.drawString(40, y, f"GST 18% {tax:,.2f}"); y -= 12
        c.setFont("Courier-Bold", 10); c.drawString(40, y, f"NET PAYABLE {money(total, cur)}"); y -= 30
        c.setFont("Courier", 9); c.drawString(40, y, f"Our bank details {bank}")
    c.save()


def make_scan(src_pdf, dst_pdf):
    """Rasterise, add skew/noise/blur, and save as an image-only PDF (no text layer)."""
    random.seed(7)
    with tempfile.TemporaryDirectory() as td:
        subprocess.run(["pdftoppm", "-r", "110", "-png", "-singlefile", str(src_pdf), f"{td}/p"], check=True)
        img = Image.open(f"{td}/p.png").convert("L")
        img = img.rotate(1.4, expand=True, fillcolor=255).filter(ImageFilter.GaussianBlur(0.7))
        px = img.load()
        for _ in range(int(img.width * img.height * 0.012)):
            x, y = random.randrange(img.width), random.randrange(img.height)
            px[x, y] = max(0, px[x, y] - random.randrange(60, 160))
        img.convert("RGB").save(dst_pdf, "PDF", resolution=110)


def serial(spec):
    out = dict(spec)
    out["lines"] = [[s, d, q, str(p)] for (s, d, q, p) in spec["lines"]]
    if spec.get("declared_total") is not None:
        out["declared_total"] = str(spec["declared_total"])
    net, tax, total, _ = totals(spec)
    out.update(tax_mode=spec["tax"], net=str(net), tax_amount=str(tax), total=str(total))
    return out


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    inv_dir, prior_dir = ROOT / "invoices", ROOT / "prior"
    for d in (inv_dir, prior_dir):
        shutil.rmtree(d, ignore_errors=True); d.mkdir(parents=True)
    manifest = {"prior": [], "fixtures": []}
    for p in PRIOR_INVOICES:
        spec = prior_spec(p)
        f = prior_dir / f"{p['id']}.pdf"
        draw_invoice(f, spec)
        manifest["prior"].append(dict(id=p["id"], file=f"prior/{f.name}", sha256=sha(f), spec=serial(spec)))
    prior_042 = prior_dir / "INV-0042.pdf"
    for fx in FIXTURES:
        f = inv_dir / f"{fx['id']}.pdf"
        if fx["spec"] is None:
            shutil.copy(prior_042, f)
            spec_out = None
        else:
            spec = fx["spec"]
            if spec["scan"]:
                tmp = inv_dir / f"_{fx['id']}.pdf"
                draw_invoice(tmp, spec); make_scan(tmp, f); tmp.unlink()
            else:
                draw_invoice(f, spec)
            spec_out = serial(spec)
        manifest["fixtures"].append(dict(id=fx["id"], file=f"invoices/{f.name}", scenario=fx["scenario"],
                                         expected_status=fx["expected"][0], expected_rules=fx["expected"][1],
                                         sha256=sha(f), truth=spec_out))
    (ROOT / "manifest.json").write_text(json.dumps(manifest, indent=2))
    print(f"wrote {len(manifest['fixtures'])} fixtures, {len(manifest['prior'])} prior invoices")


if __name__ == "__main__":
    main()
