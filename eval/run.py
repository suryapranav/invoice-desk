"""Measures the process against answers written down beforehand.

  python -m eval.run          rules only, using what a careful person would read off each page
  python -m eval.run --ai     the real thing: Gemini reads each page. Stops at the quota and carries on next time.
"""
import json
import os
import sys
import time
from datetime import date
from pathlib import Path

from app import reader
from app.fields import Reading, letters, name_key, parse_date, parse_money
from app.rules import Limits, evaluate
from app.sample_data import LEDGER, POS, VENDORS

HERE = Path(__file__).parent
CASES = json.loads((HERE / "expected.json").read_text())
TRUTH = json.loads((HERE / "truth.json").read_text())
SAME = {"vendor_name": name_key, "vendor_gstin": letters, "invoice_number": letters, "invoice_date": parse_date, "po_number": letters,
        "subtotal": parse_money, "tax": parse_money, "total": parse_money, "bank_account": letters, "bank_ifsc": letters}


def decide(r):
    o = evaluate(r, VENDORS, POS, LEDGER, Limits(), max(date.today(), date(2026, 12, 31)), {})
    return o.decision, [x.rule for x in o.results if x.status == "fail"]


def score(case, r):
    truth = Reading(**TRUTH[case["id"]])
    misread = [f"{f.replace('_', ' ')}: read {getattr(r, f) or 'nothing'}, printed {getattr(truth, f) or 'nothing'}"
               for f, same in SAME.items() if same(getattr(r, f) or None) != same(getattr(truth, f) or None)]
    got, rules = decide(r)
    miss = None if got == case["decision"] else "reading" if decide(truth)[0] == case["decision"] else "rules"
    return dict(id=case["id"], got=got, rules=rules, misread=misread, miss=miss)


def save(name, results, how):
    results = sorted(results, key=lambda x: x["id"])
    (HERE / name).write_text(json.dumps(dict(how=how, date=date.today().isoformat(), results=results), indent=1, ensure_ascii=False))
    bad = {c["id"] for c in CASES if c["decision"] != "approve"}
    done = [x for x in results if x["id"] in bad]
    print(f"{len(results)} of {len(CASES)} run. Right decision: {sum(x['miss'] is None for x in results)}. "
          f"Bad invoices wrongly approved: {sum(x['got'] == 'approve' for x in done)} of {len(done)}.")
    for x in results:
        if x["miss"] or x["misread"]:
            print(" ", x["id"], x["got"], "| miss:", x["miss"], "|", "; ".join(x["misread"]))


def main():
    if "--ai" not in sys.argv:
        return save("results-rules.json", [score(c, Reading(**TRUTH[c["id"]])) for c in CASES], "Fields taken from the answer sheet")
    model, out = os.environ.get("AI_MODEL", "gemini-3.5-flash-lite"), HERE / "results-ai.json"
    old = json.loads(out.read_text()) if out.exists() and "--fresh" not in sys.argv else {"how": f"Read by {model}", "results": []}
    if old["how"] != f"Read by {model}":
        sys.exit(f"results-ai.json is from another model ({old['how']}). Add --fresh to start again.")
    results = old["results"]
    for case in [c for c in CASES if c["id"] not in {x["id"] for x in results}]:
        doc = reader.open_pdf((HERE.parent / "samples" / case["file"]).read_bytes())
        try:
            r = reader.ask_gemini(model, [p.get_pixmap(dpi=150, alpha=False).tobytes("jpeg", jpg_quality=88) for p in doc])
        except Exception as e:
            print(f"Stopped at {case['id']}: {str(e)[:200]}\nRun the same command later to carry on.")
            break
        results.append(score(case, reader.check_against_text(r, doc)))
        save(out.name, results, f"Read by {model}")
        time.sleep(float(os.environ.get("AI_GAP", "6")))


if __name__ == "__main__":
    main()
