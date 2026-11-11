"""Synthetic procurement environment for Veritas AP.

Everything here is invented. The GRN (goods receipt) table and the vendor bank
master are assumptions we introduce; PS-1 does not supply them.
"""
from decimal import Decimal as D

TAX_RATE = D("0.18")

VENDORS = [
    dict(id="V001", name="Acme Industrial Supplies Pvt Ltd", aliases=["ACME Inds", "Acme Industrial"],
         tax_id="27AABCA1234F1Z5", country="IN", currency="INR", approved=True,
         bank="HDFC0001234 / 50100234567801", contact="accounts@acme-industrial.in"),
    dict(id="V002", name="Bharat Pumps & Valves Ltd", aliases=["Bharat Pumps"],
         tax_id="29AABCB5678G1Z2", country="IN", currency="INR", approved=True,
         bank="ICIC0004567 / 004501234567", contact="billing@bharatpumps.in"),
    dict(id="V003", name="Nexora Office Solutions LLP", aliases=["Nexora Office"],
         tax_id="07AAFFN4321H1Z9", country="IN", currency="INR", approved=True,
         bank="SBIN0001122 / 33445566778", contact="ar@nexora-office.in"),
    dict(id="V004", name="Sunrise Packaging Co", aliases=["Sunrise Pack"],
         tax_id="24AAECS9876K1Z3", country="IN", currency="INR", approved=True,
         bank="UTIB0002233 / 917020045678123", contact="finance@sunrisepack.in"),
    dict(id="V005", name="Kaveri Electricals Pvt Ltd", aliases=["Kaveri Elec"],
         tax_id="33AABCK2468M1Z7", country="IN", currency="INR", approved=True,
         bank="KKBK0003344 / 2211003344556", contact="accounts@kaveri-elec.in"),
    dict(id="V007", name="Himalaya Lab Instruments Pvt Ltd", aliases=["Himalaya Lab"],
         tax_id="05AACCH1357L1Z1", country="IN", currency="INR", approved=True,
         bank="YESB0005566 / 012345600012345", contact="billing@himalayalab.in"),
    dict(id="V008", name="Delta Fasteners & Tools", aliases=["Delta Fasteners"],
         tax_id="06AAGFD8642P1Z6", country="IN", currency="INR", approved=True,
         bank="PUNB0006677 / 1234002100056789", contact="sales@deltafasteners.in"),
    dict(id="V009", name="Zenith Trading Co", aliases=[],
         tax_id="09AAHFZ7531Q1Z8", country="IN", currency="INR", approved=False,
         bank="BARB0007788 / 55600123400987", contact="info@zenithtrading.in"),
]

# lines: (sku, description, qty, unit_price)
POS = [
    dict(id="PO-1001", vendor="V002", date="2026-09-15", currency="INR", lines=[
        ("PMP-100", "Industrial Water Pump", 10, D("8000")),
        ("VLV-200", "Gate Valve 2 inch", 20, D("2500"))]),
    dict(id="PO-1002", vendor="V001", date="2026-09-20", currency="INR", lines=[
        ("BRK-50", "Steel Mounting Bracket", 100, D("1000"))]),
    dict(id="PO-1003", vendor="V003", date="2026-09-25", currency="INR", lines=[
        ("CHR-ERG", "Ergonomic Office Chair", 20, D("6500")),
        ("DSK-ST", "Height Adjustable Standing Desk", 10, D("18000"))]),
    dict(id="PO-1004", vendor="V004", date="2026-10-01", currency="INR", lines=[
        ("BOX-L", "Corrugated Shipping Box Large", 5000, D("12")),
        ("TPE-48", "Packing Tape 48mm", 500, D("45"))]),
    dict(id="PO-1005", vendor="V005", date="2026-10-03", currency="INR", lines=[
        ("LED-40", "LED Panel Light 40W", 200, D("850"))]),
    dict(id="PO-1006", vendor="V005", date="2026-10-05", currency="INR", lines=[
        ("LED-40", "LED Panel 40 Watt", 150, D("850"))]),
    dict(id="PO-1008", vendor="V007", date="2026-09-18", currency="INR", lines=[
        ("CTB-50", "Centrifuge Tube 50ml", 1000, D("35")),
        ("PTT-200", "Pipette Tips 200ul", 2000, D("6"))]),
    dict(id="PO-1009", vendor="V008", date="2026-09-10", currency="INR", lines=[
        ("BLT-M12", "Hex Bolt M12 x 50", 1000, D("18"))]),
    dict(id="PO-1010", vendor="V009", date="2026-10-08", currency="INR", lines=[
        ("CBL-TIE", "Cable Ties 200mm", 1000, D("4"))]),
    dict(id="PO-1011", vendor="V001", date="2026-10-10", currency="INR", lines=[
        ("PLT-10", "Steel Plate 10mm", 40, D("3200"))]),
]

# (po, sku, qty_received, date)
GRNS = [
    ("PO-1001", "PMP-100", 6, "2026-10-20"), ("PO-1001", "VLV-200", 20, "2026-10-20"),
    ("PO-1002", "BRK-50", 70, "2026-10-18"),
    ("PO-1003", "CHR-ERG", 20, "2026-10-22"), ("PO-1003", "DSK-ST", 10, "2026-10-22"),
    ("PO-1004", "BOX-L", 5000, "2026-10-25"), ("PO-1004", "TPE-48", 500, "2026-10-25"),
    ("PO-1005", "LED-40", 200, "2026-10-28"), ("PO-1006", "LED-40", 150, "2026-10-28"),
    ("PO-1008", "CTB-50", 1000, "2026-10-15"), ("PO-1008", "PTT-200", 2000, "2026-10-15"),
    ("PO-1009", "BLT-M12", 600, "2026-10-10"),
    ("PO-1010", "CBL-TIE", 1000, "2026-10-20"),
    ("PO-1011", "PLT-10", 40, "2026-10-25"),
]

# Invoices already processed and approved (they consume PO quantity)
PRIOR_INVOICES = [
    dict(id="INV-BR-221", vendor="V001", po="PO-1002", date="2026-10-15", layout="A",
         lines=[("BRK-50", "Steel Mounting Bracket", 50, D("1000"))]),
    dict(id="INV-DF-0310", vendor="V008", po="PO-1009", date="2026-10-12", layout="A",
         lines=[("BLT-M12", "Hex Bolt M12 x 50", 200, D("18"))]),
    dict(id="INV-0042", vendor="V007", po="PO-1008", date="2026-10-20", layout="A",
         lines=[("CTB-50", "Centrifuge Tube 50ml", 400, D("35")),
                ("PTT-200", "Pipette Tips 200ul", 800, D("6"))]),
]

VENDOR_BY_ID = {v["id"]: v for v in VENDORS}
PO_BY_ID = {p["id"]: p for p in POS}


def inv(vendor, number, date, po, lines, *, layout="A", tax="separate", name=None,
        bank=None, currency="INR", declared_total=None, scan=False):
    """Build a fixture spec. lines: (sku|None, desc, qty, unit_price)."""
    return dict(vendor=vendor, number=number, date=date, po=po, lines=lines, layout=layout,
                tax=tax, name=name, bank=bank, currency=currency,
                declared_total=declared_total, scan=scan)


# Each fixture: scenario, spec (also ground-truth extraction), expected outcome.
FIXTURES = [
    dict(id="F01", scenario="Happy path: full clean invoice", expected=("APPROVED", []),
         spec=inv("V003", "INV-NX-7781", "2026-10-28", "PO-1003",
                  [("CHR-ERG", "Ergonomic Office Chair", 20, D("6500")),
                   ("DSK-ST", "Height Adjustable Standing Desk", 10, D("18000"))])),
    dict(id="F02", scenario="Legitimate partial billing against a shared PO", expected=("APPROVED", []),
         spec=inv("V008", "INV-DF-0344", "2026-11-02", "PO-1009",
                  [("BLT-M12", "Hex Bolt M12 x 50", 300, D("18"))], layout="B")),
    dict(id="F03", scenario="Tax-inclusive prices + vendor alias on invoice", expected=("APPROVED", ["VENDOR_002"]),
         spec=inv("V001", "AC/26/1187", "2026-11-03", "PO-1011",
                  [(None, "Steel Plate 10mm", 40, D("3776"))], layout="C", tax="embedded", name="ACME Inds")),
    dict(id="F04", scenario="CASE D: unit prices swapped, invoice total unchanged", expected=("REVIEW", ["ITEM_005"]),
         spec=inv("V002", "INV-BP-5521", "2026-11-01", "PO-1001",
                  [("PMP-100", "Industrial Water Pump", 4, D("8500")),
                   ("VLV-200", "Gate Valve 2 inch", 10, D("2300"))], layout="B")),
    dict(id="F05", scenario="CASE B: bank account differs from vendor master", expected=("BLOCKED", ["BANK_001"]),
         spec=inv("V004", "INV-SP-3309", "2026-11-04", "PO-1004",
                  [("BOX-L", "Corrugated Shipping Box Large", 2000, D("12")),
                   ("TPE-48", "Packing Tape 48mm", 100, D("45"))],
                  bank="UTIB0002233 / 917099988877665")),
    dict(id="F06", scenario="CASE C: cumulative billing exceeds goods received (three-way)", expected=("REVIEW", ["GRN_001"]),
         spec=inv("V001", "INV-AC-9020", "2026-11-05", "PO-1002",
                  [("BRK-50", "Steel Mounting Bracket", 30, D("1000"))], layout="B")),
    dict(id="F07", scenario="CASE A: scanned invoice, no PO number, two plausible POs", expected=("REVIEW", ["MATCH_007"]),
         spec=inv("V005", "KE-2026-0455", "2026-11-06", None,
                  [(None, "LED Panel Light 40W", 120, D("850"))], layout="A", scan=True)),
    dict(id="F08", scenario="Reformatted duplicate (INV 0042, new layout, new PDF)", expected=("BLOCKED", ["DUP_003"]),
         spec=inv("V007", "INV 0042", "2026-10-20", "PO-1008",
                  [("CTB-50", "Centrifuge Tube 50ml", 400, D("35")),
                   ("PTT-200", "Pipette Tips 200ul", 800, D("6"))], layout="C")),
    dict(id="F09", scenario="Exact PDF re-upload of an already processed invoice", expected=("BLOCKED", ["DUP_001"]),
         spec=None),  # file copied from the prior INV-0042 PDF
    dict(id="F10", scenario="Vendor not approved", expected=("BLOCKED", ["VENDOR_001"]),
         spec=inv("V009", "INV-ZT-101", "2026-11-02", "PO-1010",
                  [("CBL-TIE", "Cable Ties 200mm", 1000, D("4"))])),
    dict(id="F11", scenario="Invoice number missing", expected=("REVIEW", ["DOC_006"]),
         spec=inv("V003", None, "2026-10-29", "PO-1003",
                  [("CHR-ERG", "Ergonomic Office Chair", 10, D("6500"))], layout="C")),
    dict(id="F12", scenario="Printed total does not equal lines plus tax", expected=("REVIEW", ["TAX_004"]),
         spec=inv("V003", "INV-NX-7790", "2026-10-30", "PO-1003",
                  [("CHR-ERG", "Ergonomic Office Chair", 10, D("6500"))], layout="B",
                  declared_total=D("78000"))),
    dict(id="F13", scenario="Price variance inside tolerance (1.5%)", expected=("APPROVED", []),
         spec=inv("V002", "INV-BP-5530", "2026-11-02", "PO-1001",
                  [("PMP-100", "Industrial Water Pump", 4, D("8120")),
                   ("VLV-200", "Gate Valve 2 inch", 10, D("2500"))])),
    dict(id="F14", scenario="Price variance outside tolerance (6%)", expected=("REVIEW", ["ITEM_005"]),
         spec=inv("V002", "INV-BP-5531", "2026-11-02", "PO-1001",
                  [("PMP-100", "Industrial Water Pump", 4, D("8480")),
                   ("VLV-200", "Gate Valve 2 inch", 10, D("2500"))], layout="C")),
    dict(id="F15", scenario="Invoice dated before the PO", expected=("REVIEW", ["DATE_008"]),
         spec=inv("V003", "INV-NX-7795", "2026-09-20", "PO-1003",
                  [("CHR-ERG", "Ergonomic Office Chair", 10, D("6500"))])),
    dict(id="F16", scenario="Billed quantity exceeds ordered quantity", expected=("REVIEW", ["PO_002", "GRN_001"]),
         spec=inv("V001", "AC/26/1190", "2026-11-04", "PO-1011",
                  [("PLT-10", "Steel Plate 10mm", 45, D("3200"))], layout="B")),
    dict(id="F17", scenario="Invoice currency differs from PO", expected=("REVIEW", ["CURR_009"]),
         spec=inv("V002", "INV-BP-5540", "2026-11-02", "PO-1001",
                  [("VLV-200", "Gate Valve 2 inch", 10, D("30"))], currency="USD")),
    dict(id="F18", scenario="Invoice bills an item that is not on the PO", expected=("REVIEW", ["ITEM_006"]),
         spec=inv("V004", "INV-SP-3320", "2026-11-04", "PO-1004",
                  [("BOX-L", "Corrugated Shipping Box Large", 1000, D("12")),
                   (None, "Pallet Wrap Stretch Film", 40, D("350"))], layout="C")),
    dict(id="F19", scenario="PO reference mistyped; inferred from line items", expected=("REVIEW", ["MATCH_008"]),
         spec=inv("V003", "INV-NX-7801", "2026-10-31", "PO-1O03",
                  [("DSK-ST", "Height Adjustable Standing Desk", 5, D("18000"))], layout="B")),
    dict(id="F20", scenario="Final invoice that legitimately completes a PO", expected=("APPROVED", []),
         spec=inv("V007", "INV-HL-0107", "2026-11-05", "PO-1008",
                  [("CTB-50", "Centrifuge Tube 50ml", 600, D("35")),
                   ("PTT-200", "Pipette Tips 200ul", 1200, D("6"))], layout="B")),
]
