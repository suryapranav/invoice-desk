"""The seven rules. No AI, no database: the same facts always give the same decision."""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher

from .fields import Reading, letters, name_key, number_key, parse_date, parse_money, rupees

NAMES = {
    1: "Key details are present",
    2: "The sums add up",
    3: "The PO is identified",
    4: "The vendor is approved",
    5: "The PO is not overbilled",
    6: "Bank details match our record",
    7: "It has not been billed before",
}
PROBLEMS = {
    1: "Key details missing",
    2: "Sums don't add up",
    3: "PO not identified",
    4: "Vendor not approved",
    5: "PO overbilled",
    6: "Bank details changed",
    7: "Billed before",
}
STRICTNESS = {"approve": 0, "ask": 1, "hold": 2, "reject": 3}
ONE_RUPEE = Decimal(1)
LABELS = {"vendor_name": "vendor name", "invoice_number": "invoice number", "invoice_date": "invoice date",
          "total": "total", "po_number": "PO number"}


@dataclass(frozen=True)
class Limits:
    pct: Decimal = Decimal(2)
    amount: Decimal = Decimal(5000)


@dataclass
class Result:
    rule: int
    status: str                 # pass, fail, skip, cleared
    says: str                   # one plain sentence with the figures in it
    leads_to: str | None = None  # ask, hold or reject
    fields: list = field(default_factory=list)   # what the clerk can supply
    facts: dict = field(default_factory=dict)

    @property
    def name(self):
        return NAMES[self.rule]


@dataclass
class Outcome:
    decision: str
    results: list
    vendor: dict | None = None
    po: dict | None = None
    candidates: list = field(default_factory=list)
    before_gst: Decimal | None = None
    match_of: dict | None = None      # the earlier invoice this one resembles


def over_limit(po_amount: Decimal, limits: Limits) -> Decimal:
    return min(po_amount * limits.pct / 100, limits.amount)


def find_vendor(r: Reading, vendors):
    """GSTIN first because it is unique. A name alone is accepted only when it matches exactly."""
    gstin = letters(r.vendor_gstin)
    if gstin:
        for v in vendors:
            if letters(v["gstin"]) == gstin:
                return v, "gstin"
    key = name_key(r.vendor_name)
    if not key:
        return None, "none"
    for v in vendors:
        if name_key(v["name"]) == key:
            return v, "conflict" if gstin else "name"
    closest = max(vendors, key=lambda v: SequenceMatcher(None, name_key(v["name"]), key).ratio(), default=None)
    if closest and SequenceMatcher(None, name_key(closest["name"]), key).ratio() >= 0.85:
        return closest, "similar"
    return None, "none"


def find_po(raw, pos):
    key = number_key(raw).replace("P|O|", "PO|")
    if not key:
        return None
    for po in pos:
        if number_key(po["po_number"]) == key:
            return po
    if key.isdigit():
        hits = [po for po in pos if number_key(po["po_number"]).endswith("|" + key)]
        return hits[0] if len(hits) == 1 else None
    return None


def amount_before_gst(r: Reading):
    subtotal, tax, total = parse_money(r.subtotal), parse_money(r.tax), parse_money(r.total)
    if subtotal is not None:
        return subtotal
    if tax is not None and total is not None:
        return total - tax
    return None


def rank_pos(r: Reading, vendor, pos, billed, amount):
    """Likely POs for the clerk to choose from: wording in common first, then closeness of the balance."""
    words = {w for line in r.line_items for w in name_key(line.description).split() if len(w) > 2}
    ranked = []
    for po in pos:
        if po["vendor_code"] != vendor["code"] or po["status"] != "open":
            continue
        left = po["amount"] - billed(po["po_number"])
        if left <= 0:
            continue
        shared = sorted(words & set(name_key(po["description"]).split()))
        gap = abs(left - amount) if amount is not None else Decimal(0)
        ranked.append((-len(shared), gap, po["po_number"], {**po, "left": left, "shared": shared}))
    ranked = [x[3] for x in sorted(ranked, key=lambda x: x[:3])]
    return [po for po in ranked if po["shared"]] or ranked


def evaluate(r: Reading, vendors, pos, ledger, limits: Limits, today: date, overrides: dict) -> Outcome:
    results = []
    out = Outcome("approve", results)

    def add(rule, ok, says, leads_to=None, fields=(), **facts):
        if ok:
            results.append(Result(rule, "pass", says, facts=facts))
        elif str(rule) in overrides:
            who = overrides[str(rule)]
            results.append(Result(rule, "cleared", f"{says} Cleared by {who['by']}: {who['note']}", facts=facts))
        else:
            results.append(Result(rule, "fail", says, leads_to, list(fields), facts))

    def skip(rule, says):
        results.append(Result(rule, "skip", says))

    def billed(po_number):
        return sum((e["subtotal"] or Decimal(0) for e in ledger
                    if e["po_number"] == po_number and e["status"] == "approved"), Decimal(0))

    when, total = parse_date(r.invoice_date), parse_money(r.total)
    amount = out.before_gst = amount_before_gst(r)

    # 1. Key details
    missing = [f for f in ("vendor_name", "invoice_number", "invoice_date", "total") if not getattr(r, f)]
    unreadable = [f for f, bad in (("invoice_date", r.invoice_date and not when),
                                   ("total", r.total and (total is None or total <= 0))) if bad]
    unsure = [f for f in r.unsure if f in LABELS and f not in missing + unreadable and getattr(r, f)]
    if not r.is_invoice:
        add(1, False, "This does not look like an invoice.", "ask", ["vendor_name", "invoice_number", "invoice_date", "total"])
    elif missing:
        add(1, False, f"The {' and '.join(LABELS[f] for f in missing)} could not be found.", "ask", missing + unreadable)
    elif unreadable:
        add(1, False, f"The {' and '.join(LABELS[f] for f in unreadable)} cannot be used as printed.", "ask", unreadable)
    elif when > today:
        add(1, False, f"The invoice is dated {when:%d %b %Y}, which is in the future.", "ask", ["invoice_date"])
    elif unsure:
        add(1, False, f"The {' and '.join(LABELS[f] for f in unsure)} that AI read is not in the PDF's own text.", "ask", unsure)
    else:
        add(1, True, "Vendor, invoice number, date and total were all found.")

    # 2. Sums
    lines = [parse_money(x.amount) for x in r.line_items]
    subtotal, tax = parse_money(r.subtotal), parse_money(r.tax)
    if total is None:
        skip(2, "Needs the total first.")
    elif amount is None:
        add(2, False, "GST is not shown separately, so the amount before GST is unknown.", "ask", ["subtotal", "tax", "total"])
    elif lines and None not in lines and abs(sum(lines) - amount) > ONE_RUPEE:
        add(2, False, f"The lines come to {rupees(sum(lines))} but the amount before GST is {rupees(amount)}.", "ask",
            ["subtotal", "tax", "total"])
    elif subtotal is not None and abs(subtotal + (tax or 0) - total) > ONE_RUPEE:
        add(2, False, f"{rupees(subtotal)} plus {rupees(tax or 0)} GST is {rupees(subtotal + (tax or 0))}, "
                      f"but the printed total is {rupees(total)}.", "ask", ["subtotal", "tax", "total"])
    else:
        add(2, True, f"{rupees(amount)} plus {rupees(total - amount)} GST is {rupees(total)}.")

    # 4 is worked out before 3 because a PO is matched within one vendor. Shown in rule order.
    vendor, how = find_vendor(r, vendors)
    out.vendor = vendor if how in ("gstin", "name", "conflict", "similar") else None
    if vendor is None:
        vendor_rule = (False, f"There is no record of {r.vendor_name or 'this vendor'}.")
    elif how == "conflict":
        vendor_rule = (False, f"The name matches {vendor['name']}, but the GSTIN {r.vendor_gstin} is not theirs.")
    elif how == "similar":
        vendor_rule = (False, f"The closest record is {vendor['name']}, but the name is not the same and there is no GSTIN match.")
    elif not vendor["approved"]:
        vendor_rule = (False, f"{vendor['name']} is on record but not approved yet.")
    else:
        vendor_rule = (True, f"{vendor['name']} is approved, matched by {'GSTIN' if how == 'gstin' else 'name'}.")

    # 3. PO
    if vendor is None:
        skip(3, "Needs a known vendor first.")
    else:
        po = find_po(r.po_number, pos)
        if po and po["vendor_code"] == vendor["code"] and po["status"] == "open":
            out.po = po
            add(3, True, f"{po['po_number']} is open for {vendor['name']}: {po['description']}.")
        else:
            out.candidates = rank_pos(r, vendor, pos, billed, amount)
            n = len(out.candidates)
            fits = "no open PO could fit" if n == 0 else f"{n} open PO{'s' if n > 1 else ''} could fit"
            if not r.po_number:
                why = f"No PO number is printed; {fits}."
            elif not po:
                why = f"{r.po_number} is not in our records; {fits}."
            elif po["vendor_code"] != vendor["code"]:
                why = f"{po['po_number']} was issued to a different vendor; {fits}."
            else:
                why = f"{po['po_number']} is closed; {fits}."
            add(3, False, why, "ask", ["po_number"])
    add(4, vendor_rule[0], vendor_rule[1], "hold")

    # 5. Running total
    if out.po is None or amount is None:
        skip(5, "Needs the PO and the amount before GST first.")
    else:
        po, already = out.po, billed(out.po["po_number"])
        after = already + amount
        over, allowed = after - po["amount"], over_limit(po["amount"], limits)
        facts = dict(po_amount=po["amount"], already=already, this=amount, after=after, over=max(over, Decimal(0)), allowed=allowed)
        if over > allowed:
            add(5, False, f"This takes {po['po_number']} to {rupees(after)} against {rupees(po['amount'])}. That is "
                          f"{rupees(over)} over ({over / po['amount'] * 100:.1f}%), and the limit is {rupees(allowed)}.", "hold", **facts)
        elif over > 0:
            add(5, True, f"{rupees(over)} over {po['po_number']}, inside the {rupees(allowed)} limit.", **facts)
        else:
            add(5, True, f"{rupees(after)} billed against {rupees(po['amount'])}; {rupees(-over)} left.", **facts)

    # 6. Bank details
    if vendor is None:
        skip(6, "Needs a known vendor first.")
    elif not letters(r.bank_account) and not letters(r.bank_ifsc):
        add(6, True, "No bank details are printed, so the account on file stands.")
    else:
        wrong = [label for label, ours, theirs in (("account number", vendor["bank_account"], r.bank_account),
                                                   ("IFSC", vendor["bank_ifsc"], r.bank_ifsc))
                 if letters(theirs) and letters(theirs) != letters(ours)]
        if wrong:
            add(6, False, f"The {' and '.join(wrong)} on the invoice differ{'s' if len(wrong) == 1 else ''} from our record. "
                          f"Call {vendor['phone']}, the number on file.", "hold",
                printed=r.bank_account, on_file=vendor["bank_account"], phone=vendor["phone"])
        else:
            add(6, True, "The bank details match our record.")

    # 7. Repeats
    if vendor is None:
        skip(7, "Needs a known vendor first.")
    elif not (r.invoice_number and when and total is not None):
        skip(7, "Needs the invoice number, date and total first.")
    else:
        exact = partial = None
        for e in ledger:
            if e["vendor_code"] != vendor["code"] or e["status"] == "reject":
                continue
            number = number_key(e["invoice_number"]) == number_key(r.invoice_number)
            rest = e["invoice_date"] == when and e["total"] is not None and abs(e["total"] - total) <= ONE_RUPEE
            if number and rest:
                exact = exact or e
            elif number or rest:
                partial = partial or e
        out.match_of = exact or partial
        if exact:
            add(7, False, f"This is {exact['invoice_number']} again: same vendor, date and total, already on record.", "reject")
        elif partial and number_key(partial["invoice_number"]) == number_key(r.invoice_number):
            add(7, False, f"{partial['invoice_number']} is already on record, with a different date or total "
                          f"({rupees(partial['total'])}).", "hold")
        elif partial:
            add(7, False, f"{partial['invoice_number']} has the same vendor, date and total, under a different number.", "hold")
        else:
            add(7, True, "No earlier invoice from this vendor looks like it.")

    for x in results:
        if x.status == "fail" and STRICTNESS[x.leads_to] > STRICTNESS[out.decision]:
            out.decision = x.leads_to
    if out.decision == "approve" and any(x.status == "skip" for x in results):
        out.decision = "hold"       # a check that never ran is not a pass
    return out
