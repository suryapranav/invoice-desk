"""What an invoice says, and how to compare the way people write things."""
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from pydantic import BaseModel, Field


class Line(BaseModel):
    description: str = ""
    quantity: str | None = None
    unit_price: str | None = None
    amount: str | None = None


class Reading(BaseModel):
    """Values exactly as printed. Numbers stay as text so nothing is rounded on the way in."""
    is_invoice: bool = True
    vendor_name: str | None = None
    vendor_gstin: str | None = None
    invoice_number: str | None = None
    invoice_date: str | None = None
    po_number: str | None = None
    line_items: list[Line] = Field(default_factory=list)
    subtotal: str | None = None
    tax: str | None = None
    total: str | None = None
    bank_account: str | None = None
    bank_ifsc: str | None = None
    unsure: list[str] = Field(default_factory=list)


def parse_money(raw) -> Decimal | None:
    if raw is None:
        return None
    text = re.sub(r"(?i)rs\.?|inr|₹|/-|,|\s", "", str(raw))
    negative = text.startswith("(") and text.endswith(")")
    try:
        value = Decimal(text.strip("()"))
    except InvalidOperation:
        return None
    if not value.is_finite() or abs(value) >= Decimal(10) ** 12:
        return None
    return -value if negative else value


def parse_date(raw) -> date | None:
    text = str(raw or "").strip()
    for form in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%d-%b-%Y"):
        try:
            return datetime.strptime(text, form).date()
        except ValueError:
            pass
    return None


def number_key(raw) -> str:
    """INV-0412, INV0412-R and 'inv 412 (copy)' are the same invoice; 1-12 and 11-2 are not."""
    text = str(raw or "").upper()
    text = re.sub(r"(?<=\d)[\s\-_/.(]*(?:R\d?|REV\d*|COPY|DUP|DUPLICATE|RESENT|RESEND)[\s).]*$", "", text)
    parts = re.findall(r"[A-Z]+|\d+", text)
    return "|".join(p.lstrip("0") or "0" if p.isdigit() else p for p in parts)


def letters(raw) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(raw or "").upper())


def name_key(raw) -> str:
    text = re.sub(r"[^a-z0-9 ]", " ", str(raw or "").lower().replace(".", ""))
    drop = {"pvt", "private", "ltd", "limited", "llp", "the", "co", "company", "and"}
    return " ".join(w for w in text.split() if w not in drop)


def rupees(value) -> str:
    """Indian grouping: 1150000 becomes ₹11,50,000."""
    if value is None:
        return "not known"
    value = Decimal(value).quantize(Decimal("0.01"))
    whole, _, paise = f"{abs(value):f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    text = ",".join(groups + [tail]) + (f".{paise}" if paise != "00" else "")
    return ("-" if value < 0 else "") + "₹" + text
