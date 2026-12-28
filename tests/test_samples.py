import json
from datetime import date
from pathlib import Path

import pymupdf as fitz
import pytest

from app.fields import Reading
from app.rules import Limits, evaluate
from app.sample_data import LEDGER, POS, VENDORS

ROOT = Path(__file__).parent.parent
CASES = json.loads((ROOT / "eval/expected.json").read_text())
TRUTH = json.loads((ROOT / "eval/truth.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["file"])
def test_expected_decision_when_the_page_is_read_perfectly(case):
    o = evaluate(Reading(**TRUTH[case["id"]]), VENDORS, POS, LEDGER, Limits(), date(2026, 12, 31), {})
    assert o.decision == case["decision"]
    assert [x.rule for x in o.results if x.status == "fail"] == case["rules"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["file"])
def test_pdf_opens_and_scans_have_no_text(case):
    doc = fitz.open(ROOT / "samples" / case["file"])
    assert doc.page_count == 1
    is_scan = case["id"] in ("05", "06", "19")
    text = doc[0].get_text()
    assert (len(text.strip()) == 0) == is_scan
    if not is_scan and TRUTH[case["id"]]["invoice_number"]:
        assert TRUTH[case["id"]]["invoice_number"] in text
