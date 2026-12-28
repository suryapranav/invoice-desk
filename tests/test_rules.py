from datetime import date
from decimal import Decimal as D

import pytest

from app.fields import Reading, number_key, parse_money, parse_date
from app.rules import Limits, evaluate, find_vendor, over_limit

TODAY = date(2026, 12, 28)
VENDORS = [
    dict(code="V1", name="Neelkurinji Packaging Pvt Ltd", gstin="29ZZZCN0001A1Z5", approved=True,
         bank_account="001122334455", bank_ifsc="TEST0000101", phone="080-5550-0101"),
    dict(code="V2", name="Copperleaf Logistics", gstin="29ZZZCC0003A1Z9", approved=True,
         bank_account="009988776655", bank_ifsc="TEST0000103", phone="080-5550-0103"),
    dict(code="V3", name="Quiet Harbour Furniture", gstin="29ZZZCQ0006A1Z1", approved=False,
         bank_account="", bank_ifsc="", phone="080-5550-0106"),
]
POS = [
    dict(po_number="PO-2601", vendor_code="V1", description="Corrugated boxes", amount=D(120000), status="open"),
    dict(po_number="PO-2603", vendor_code="V2", description="Festive freight", amount=D(85000), status="open"),
    dict(po_number="PO-2604", vendor_code="V2", description="Regional freight Q4", amount=D(90000), status="open"),
    dict(po_number="PO-2610", vendor_code="V1", description="Old order", amount=D(50000), status="closed"),
]


def reading(**kw):
    base = dict(vendor_name="Neelkurinji Packaging Pvt. Ltd.", vendor_gstin="29ZZZCN0001A1Z5",
                invoice_number="NP/501", invoice_date="2026-12-20", po_number="PO-2601",
                line_items=[dict(description="Boxes", amount="1,20,000.00")],
                subtotal="1,20,000.00", tax="21,600.00", total="1,41,600.00",
                bank_account="0011 2233 4455", bank_ifsc="TEST0000101")
    return Reading(**{**base, **kw})


def run(r, ledger=(), overrides=None, limits=Limits()):
    return evaluate(r, VENDORS, POS, list(ledger), limits, TODAY, overrides or {})


def failed(o):
    return [x.rule for x in o.results if x.status == "fail"]


def earlier(**kw):
    return {**dict(vendor_code="V1", po_number="PO-2601", invoice_number="NP/400", invoice_date=date(2026, 11, 1),
                   subtotal=D(1000), total=D(1180), status="approved", run_id=None), **kw}


# --- reading values as people write them
@pytest.mark.parametrize("raw,want", [("1,20,000.00", D("120000.00")), ("₹ 1,41,600/-", D(141600)),
                                      ("Rs. 5000", D(5000)), ("INR 12.50", D("12.50")), (1200.5, D("1200.5")),
                                      ("", None), (None, None), ("twelve", None), ("(500.00)", D("-500.00"))])
def test_money(raw, want):
    assert parse_money(raw) == want


@pytest.mark.parametrize("raw,want", [("2026-12-20", date(2026, 12, 20)), ("20/12/2026", date(2026, 12, 20)),
                                      ("20 Dec 2026", date(2026, 12, 20)), ("31/02/2026", None), ("", None)])
def test_date(raw, want):
    assert parse_date(raw) == want


def test_invoice_numbers_compare_the_way_a_clerk_would():
    assert number_key("INV-0412") == number_key("INV0412-R") == number_key("inv 412") == number_key("INV-0412 (COPY)")
    assert number_key("1-12") != number_key("11-2")
    assert number_key("INV-0412") != number_key("INV-0413")


# --- the seven rules
def test_clean_match_is_approved_with_all_seven_passing():
    o = run(reading())
    assert o.decision == "approve"
    assert [x.status for x in o.results] == ["pass"] * 7


@pytest.mark.parametrize("field", ["invoice_number", "invoice_date", "total"])
def test_missing_key_field_asks(field):
    o = run(reading(**{field: None}))
    assert o.decision == "ask" and 1 in failed(o)


def test_future_date_asks():
    assert run(reading(invoice_date="2027-06-01")).decision == "ask"


def test_field_that_was_not_found_in_the_pdf_text_asks():
    o = run(reading(unsure=["total"]))
    assert o.decision == "ask" and failed(o) == [1]


def test_not_an_invoice_asks():
    assert run(reading(is_invoice=False)).decision == "ask"


def test_totals_within_a_rupee_pass_and_beyond_ask():
    assert run(reading(total="1,41,601.00")).decision == "approve"
    o = run(reading(total="1,41,602.00"))
    assert o.decision == "ask" and failed(o) == [2]


def test_lines_must_agree_with_subtotal():
    assert 2 in failed(run(reading(line_items=[dict(description="Boxes", amount="1,00,000")])))


def test_bundled_invoice_without_lines_is_fine():
    assert run(reading(line_items=[])).decision == "approve"


def test_gst_included_without_breakdown_asks():
    o = run(reading(line_items=[], subtotal=None, tax=None))
    assert o.decision == "ask" and 2 in failed(o)


def test_missing_po_asks_and_ranks_candidates_even_when_only_one_fits():
    o = run(reading(vendor_name="Copperleaf Logistics", vendor_gstin="29ZZZCC0003A1Z9", po_number=None,
                    line_items=[dict(description="Regional freight December", amount="84000")],
                    subtotal="84000", tax="15120", total="99120", bank_account=None, bank_ifsc=None))
    assert o.decision == "ask" and failed(o) == [3]
    assert [c["po_number"] for c in o.candidates] == ["PO-2604", "PO-2603"]
    one = run(reading(po_number=None))
    assert one.decision == "ask" and [c["po_number"] for c in one.candidates] == ["PO-2601"]


@pytest.mark.parametrize("po", ["PO-2603", "PO-9999", "PO-2610"])
def test_po_of_another_vendor_unknown_or_closed_asks(po):
    o = run(reading(po_number=po))
    assert o.decision == "ask" and 3 in failed(o)


@pytest.mark.parametrize("po", ["P.O. 2601", "po2601", "2601"])
def test_po_written_loosely_still_matches(po):
    assert run(reading(po_number=po)).decision == "approve"


def test_unapproved_unknown_or_impersonated_vendor_is_held():
    assert run(reading(vendor_name="Quiet Harbour Furniture", vendor_gstin="29ZZZCQ0006A1Z1")).decision == "hold"
    assert run(reading(vendor_name="Nobody Known", vendor_gstin=None)).decision == "hold"
    o = run(reading(vendor_gstin="07ZZZCX9999A1Z2"))
    assert o.decision == "hold" and 4 in failed(o)


def test_vendor_found_by_gstin_when_the_name_is_misspelt():
    v, how = find_vendor(reading(vendor_name="Neelkurnji Packing"), VENDORS)
    assert v["code"] == "V1" and how == "gstin"


def test_limit_is_the_lower_of_the_two():
    assert over_limit(D(120000), Limits()) == D(2400)
    assert over_limit(D(1000000), Limits()) == D(5000)


def test_running_total_counts_only_approved_invoices():
    small = dict(line_items=[], subtotal="22,400", tax="0", total="22,400")
    past = [earlier(subtotal=D(100000), total=D(118000))]
    assert run(reading(**small), past).decision == "approve"           # exactly 2,400 over
    small["subtotal"] = small["total"] = "22,401"
    o = run(reading(**small), past)
    assert o.decision == "hold" and failed(o) == [5]
    assert run(reading(), [earlier(status="hold", subtotal=D(100000), total=D(118000))]).decision == "approve"


def test_changing_the_limit_changes_the_decision():
    big = dict(line_items=[], subtotal="1,30,000", tax="0", total="1,30,000")
    assert run(reading(**big)).decision == "hold"
    assert run(reading(**big), limits=Limits(pct=D(10), amount=D(20000))).decision == "approve"


def test_bank_change_is_held_and_missing_bank_details_are_fine():
    assert run(reading(bank_account="998877665544")).decision == "hold"
    assert run(reading(bank_ifsc="TEST0000999")).decision == "hold"
    assert run(reading(bank_account=None, bank_ifsc=None)).decision == "approve"


def test_duplicates():
    same = dict(invoice_date=date(2026, 12, 20), subtotal=D(1000), total=D(141600))
    assert run(reading(), [earlier(invoice_number="NP-501 R", **same)]).decision == "reject"
    assert run(reading(), [earlier(invoice_number="NP/501")]).decision == "hold"            # amount differs
    assert run(reading(), [earlier(invoice_number="NP/777", **same)]).decision == "hold"    # number differs
    assert run(reading(), [earlier(invoice_number="NP/501", vendor_code="V2", **same)]).decision == "approve"
    assert run(reading(), [earlier(invoice_number="NP/501", status="hold", **same)]).decision == "reject"
    assert run(reading(), [earlier(invoice_number="NP/501", status="reject", **same)]).decision == "approve"


def test_strictest_result_wins_and_every_problem_is_listed():
    o = run(reading(po_number=None, bank_account="998877665544"))
    assert o.decision == "hold" and failed(o) == [3, 6]


def test_a_rule_that_could_not_run_never_counts_as_passed():
    o = run(reading(vendor_name="Nobody Known", vendor_gstin=None), overrides={"4": {"by": "Asha", "note": "ok"}})
    assert "skip" in [x.status for x in o.results]
    assert o.decision != "approve"


def test_a_person_can_clear_a_rule_but_only_that_rule():
    o = run(reading(po_number=None, bank_account="998877665544"), overrides={"6": {"by": "Asha", "note": "called"}})
    assert o.decision == "ask" and failed(o) == [3]
    assert next(x for x in o.results if x.rule == 6).status == "cleared"


def test_negative_total_asks():
    assert run(reading(line_items=[], subtotal="-100", tax="0", total="-100")).decision == "ask"
