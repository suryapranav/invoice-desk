"""Fictional records for Tamarind Lane Retail. Every visitor starts with a private copy."""
from datetime import date
from decimal import Decimal as D

BUYER = {"name": "Tamarind Lane Retail Pvt Ltd", "address": "14 Lantern Street, Bengaluru 560000", "gstin": ""}
_C = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"


def gstin(state, pan):
    """A well-formed GSTIN with a correct check digit. The PANs start ZZZ, so they belong to nobody."""
    body, total = f"{state}{pan}1Z", 0
    for i, ch in enumerate(body):
        n = _C.index(ch) * (1 + i % 2)
        total += n // 36 + n % 36
    return body + _C[(36 - total % 36) % 36]


BUYER["gstin"] = gstin("29", "ZZZCT0000A")


def _v(code, name, state, letter, approved, n, city):
    return dict(code=code, name=name, gstin=gstin(state, f"ZZZC{letter}000{n}A"), approved=approved,
                bank_account=f"50100{n}4471{n}26" if approved else "", bank_ifsc=f"TEST000010{n}" if approved else "",
                phone=f"080-5550-010{n}", email=f"accounts@{name.split()[0].lower()}.example", city=city)


VENDORS = [
    _v("V001", "Neelkurinji Packaging Pvt Ltd", "29", "N", True, 1, "Bengaluru"),
    _v("V002", "Saffron Loom Textiles", "33", "S", True, 2, "Coimbatore"),
    _v("V003", "Copperleaf Logistics", "29", "C", True, 3, "Hubballi"),
    _v("V004", "Banyan Byte IT Services", "27", "B", True, 4, "Pune"),
    _v("V005", "Monsoon Facility Care", "29", "M", True, 5, "Bengaluru"),
    _v("V006", "Quiet Harbour Furniture", "32", "Q", False, 6, "Kochi"),
]


def _po(number, vendor, description, amount, status="open"):
    return dict(po_number=number, vendor_code=vendor, description=description, amount=D(amount), status=status)


POS = [
    _po("PO-2601", "V001", "Corrugated boxes, festive order", 120000),
    _po("PO-2602", "V002", "Store fit-out textiles, three deliveries", 1000000),
    _po("PO-2603", "V003", "Festive freight, metro lanes", 85000),
    _po("PO-2604", "V003", "Regional freight, October to December", 90000),
    _po("PO-2605", "V004", "Laptop maintenance, yearly", 240000),
    _po("PO-2606", "V001", "Printed tape rolls, two orders", 150000),
    _po("PO-2607", "V005", "Store cleaning, twelve months", 360000),
    _po("PO-2608", "V004", "Billing software licences", 500000),
    _po("PO-2609", "V004", "Network upgrade, two stores", 500000),
    _po("PO-2610", "V006", "Display shelves", 180000),
    _po("PO-2611", "V003", "Return shipments", 200000),
    _po("PO-2612", "V001", "Tissue paper and stickers", 48000),
    _po("PO-2613", "V004", "Website support, December", 75000),
    _po("PO-2614", "V001", "Gift bags, summer order", 50000, "closed"),
]


def _old(vendor, po, number, day, subtotal):
    s = D(subtotal)
    return dict(vendor_code=vendor, po_number=po, invoice_number=number, invoice_date=day, subtotal=s,
                total=s * D("1.18"), status="approved")


LEDGER = [
    _old("V002", "PO-2602", "SL/118", date(2026, 10, 5), 400000),
    _old("V002", "PO-2602", "SL/131", date(2026, 11, 9), 400000),
    _old("V001", "PO-2606", "INV-0412", date(2026, 12, 2), 60000),
    _old("V003", "PO-2611", "CL-7719", date(2026, 12, 5), 25000),
    _old("V005", "PO-2607", "MFC-1009", date(2026, 9, 30), 30000),
    _old("V005", "PO-2607", "MFC-1010", date(2026, 10, 31), 30000),
    _old("V005", "PO-2607", "MFC-1011", date(2026, 11, 30), 30000),
]
FEATURED = ["01", "02", "03", "04", "05"]
