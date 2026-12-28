from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D

import pytest
from conftest import CASES, pdf

from app import process, records
from app.db import pool

pytestmark = pytest.mark.usefixtures("practice")


def get(run_id):
    with pool().connection() as c:
        return c.execute("select * from runs where id=%s", (run_id,)).fetchone()


def go(desk, case_id):
    return get(process.start_run(desk, CASES[case_id]["file"], pdf(case_id), wait=True))


@pytest.mark.parametrize("case_id", list(CASES))
def test_every_invoice_reaches_its_expected_decision(desk, case_id):
    assert go(desk, case_id)["decision"] == CASES[case_id]["decision"]


def test_missing_po_pauses_then_carries_on_from_the_answer(desk):
    r = go(desk, "02")
    assert (r["status"], [c["po_number"] for c in r["outcome"]["candidates"]]) == ("waiting", ["PO-2604", "PO-2603"])
    process.answer(desk, r["id"], r["version"], "Asha", {"po_number": "PO-2604"}, wait=True)
    r = get(r["id"])
    assert (r["status"], r["decision"], r["touched"]) == ("done", "approve", True)


def test_same_invoice_twice_is_rejected_but_another_desk_is_unaffected(desk):
    assert go(desk, "01")["decision"] == "approve"
    assert go(desk, "01")["decision"] == "reject"
    assert go(records.new_desk(), "01")["decision"] == "approve"


def test_hold_is_cleared_by_name_and_then_approved(desk):
    r = go(desk, "04")
    process.clear_rule(desk, r["id"], r["version"], "Asha", 6, "Called 080-5550-0104, confirmed", wait=True)
    assert get(r["id"])["decision"] == "approve"


def test_clearing_one_problem_leaves_the_other(desk):
    r = go(desk, "25")
    process.clear_rule(desk, r["id"], r["version"], "Asha", 6, "Called", wait=True)
    assert get(r["id"])["decision"] == "ask"


def test_second_click_is_refused_and_recorded_once(desk):
    r = go(desk, "04")
    process.clear_rule(desk, r["id"], r["version"], "Asha", 6, "Called", wait=True)
    with pytest.raises(process.Stale):
        process.clear_rule(desk, r["id"], r["version"], "Asha", 6, "Called", wait=True)
    with pool().connection() as c:
        assert c.execute("select count(*) n from events where run_id=%s and who='Asha'", (r["id"],)).fetchone()["n"] == 1


def test_other_desks_cannot_touch_a_run(desk):
    r = go(desk, "04")
    with pytest.raises(process.NotAllowed):
        process.close_run(records.new_desk(), r["id"], r["version"], "X", "no")


def test_unknown_vendor_cannot_be_waved_through(desk):
    r = go(desk, "12")
    with pytest.raises(process.NotAllowed):
        process.clear_rule(desk, r["id"], r["version"], "Asha", 4, "fine", wait=True)


def test_two_invoices_at_once_cannot_both_use_the_last_of_a_po(desk):
    """PO-2607 with only one month left; two different monthly invoices arrive together."""
    for _ in range(4):
        d = records.new_desk()
        with pool().connection() as c:
            c.execute("update pos set amount=120000 where desk=%s and po_number='PO-2607'", (d,))
        with ThreadPoolExecutor(2) as t:
            ids = list(t.map(lambda k: process.start_run(d, CASES[k]["file"], pdf(k), wait=True), ("06", "18")))
        assert sorted(get(i)["decision"] for i in ids) == ["approve", "hold"]


def test_changing_the_limit_changes_the_next_run_and_old_runs_keep_theirs(desk):
    old = go(desk, "08")
    process.close_run(desk, old["id"], old["version"], "Asha", "trying again")
    records.set_limits(desk, D(5), D(20000))
    new = go(desk, "08")
    assert (old["decision"], old["limit_amount"], new["decision"], new["limit_amount"]) == ("hold", 5000, "approve", 20000)


def test_run_interrupted_by_a_restart_is_finished(desk, monkeypatch):
    monkeypatch.setattr(process._workers, "submit", lambda *a: None)
    run_id = process.start_run(desk, "x.pdf", pdf("01"))
    monkeypatch.setattr(process._workers, "submit", lambda f, *a: f(*a))
    process.resume_unfinished()
    assert get(run_id)["decision"] == "approve"


def test_when_ai_is_unavailable_a_person_types_and_the_rules_carry_on(desk, monkeypatch):
    monkeypatch.delenv("PRACTICE_MODE")
    r = go(desk, "01")
    assert (r["status"], r["reading"]) == ("waiting", None)
    process.answer(desk, r["id"], r["version"], "Asha", dict(vendor_name="Neelkurinji Packaging Pvt Ltd", invoice_number="INV-0431",
                   invoice_date="2026-12-18", po_number="PO-2601", subtotal="1,20,000", tax="21,600", total="1,41,600"), wait=True)
    assert get(r["id"])["decision"] == "approve"


def test_reset_clears_runs_and_restores_records(desk):
    go(desk, "01"); records.set_limits(desk, D(9), D(9)); records.reset_desk(desk)
    assert go(desk, "01")["decision"] == "approve"


def test_raising_the_limit_and_checking_again_approves_the_split_po(desk):
    r = go(desk, "03")
    records.set_limits(desk, D(15), D(150000))
    process.recheck(desk, r["id"], r["version"], "Asha", wait=True)
    r = get(r["id"])
    assert (r["decision"], r["limit_amount"]) == ("approve", 150000)


def test_records_page_counts_earlier_invoices(desk):
    with pool().connection() as c:
        assert len(records.load(c, desk)[2]) == 7
