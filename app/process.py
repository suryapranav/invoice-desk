"""Runs an invoice through the five stages, pauses for a person, and carries on."""
import os
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from . import reader, records
from .db import pool
from .fields import Reading, parse_date, parse_money, rupees
from .rules import PROBLEMS, evaluate

STAGES = {1: "Read", 2: "Find vendor", 3: "Match PO", 4: "Check", 5: "Decide"}
EDITABLE = ("vendor_name", "vendor_gstin", "invoice_number", "invoice_date", "po_number", "subtotal", "tax", "total",
            "bank_account", "bank_ifsc")
_workers = ThreadPoolExecutor(max_workers=4)


class Stale(Exception):
    """Someone already acted on this invoice."""


class NotAllowed(Exception):
    pass


def plain(x):
    """Make an outcome safe to store as JSON, keeping money exact as text."""
    if isinstance(x, dict):
        return {k: plain(v) for k, v in x.items() if k != "desk"}
    if isinstance(x, (list, tuple)):
        return [plain(v) for v in x]
    if isinstance(x, Decimal):
        return str(x)
    return x.isoformat() if hasattr(x, "isoformat") else x


def today():
    return datetime.now(ZoneInfo("Asia/Kolkata")).date()


def note(run_id, stage, state, says, who=None, c=None):
    sql, args = "insert into events (run_id, stage, state, says, who) values (%s,%s,%s,%s,%s)", (run_id, stage, state, says, who)
    if c:
        c.execute(sql, args)
    else:
        with pool().connection() as own:
            own.execute(sql, args)


def pause():
    """The rules finish in milliseconds. A short gap lets a person follow the stages; set STAGE_PAUSE=0 to remove it."""
    time.sleep(float(os.environ.get("STAGE_PAUSE", "0.45")))


def start_run(desk, filename, pdf, force=False, wait=False) -> str:
    reader.open_pdf(pdf)
    run_id = secrets.token_urlsafe(9)
    with pool().connection() as c:
        c.execute("insert into runs (id, desk, filename, pdf, force_read) values (%s,%s,%s,%s,%s)", (run_id, desk, filename[:120], pdf, force))
    work(run_id) if wait else _workers.submit(work, run_id)
    return run_id


def resume_unfinished():
    """After a restart, pick up runs that were in the middle of something."""
    with pool().connection() as c:
        ids = [r["id"] for r in c.execute("select id from runs where status='running' and created_at > now() - interval '1 day'")]
    for run_id in ids:
        _workers.submit(work, run_id)


def work(run_id):
    try:
        with pool().connection() as c:
            run = c.execute("select * from runs where id=%s", (run_id,)).fetchone()
        if run is None:
            return
        if run["reading"] is None:
            note(run_id, 1, "start", "Turning the page into fields.")
            got = reader.read_invoice(run["pdf"], run["force_read"])
            if got.reading is None:
                with pool().connection() as c:
                    c.execute("update runs set status='waiting', decision='ask', read_by='person', version=version+1 where id=%s", (run_id,))
                    note(run_id, 1, "stop", f"{got.says} Type the details in and the checks will carry on.", c=c)
                return
            with pool().connection() as c:
                c.execute("update runs set reading=%s, read_by=%s where id=%s", (Jsonb(got.reading.model_dump()), got.source, run_id))
                note(run_id, 1, "done", got.says, c=c)
        decide(run_id)
    except Exception as e:
        print(f"[process] run {run_id} failed: {type(e).__name__}: {e}", flush=True)
        try:
            with pool().connection() as c:
                c.execute("update runs set status='failed', version=version+1 where id=%s", (run_id,))
                note(run_id, 5, "stop", "Something went wrong on our side, so nothing was decided. Run the invoice again.", c=c)
        except Exception:
            pass


def _evaluate(c, run, limits):
    vendors, pos, ledger = records.load(c, run["desk"], run["id"])
    return evaluate(Reading(**run["reading"]), vendors, pos, ledger, limits, today(), run["overrides"])


def decide(run_id):
    with pool().connection() as c:
        run = c.execute("select * from runs where id=%s", (run_id,)).fetchone()
        first = _evaluate(c, run, records.limits(c, run["desk"]))
    by = {x.rule: x for x in first.results}
    for stage, rule in ((2, 4), (3, 3)):
        note(run_id, stage, "start", ""); pause()
        note(run_id, stage, "done" if by[rule].status in ("pass", "cleared") else "stop", by[rule].says)
    note(run_id, 4, "start", ""); pause()
    # The decision itself: one at a time per desk, so two invoices cannot both use the last of a PO.
    with pool().connection() as c:
        c.execute("select pg_advisory_xact_lock(hashtext(%s))", (run["desk"],))
        limits = records.limits(c, run["desk"])
        run = c.execute("select * from runs where id=%s for update", (run_id,)).fetchone()
        o = _evaluate(c, run, limits)
        r = Reading(**run["reading"])
        passed = sum(x.status in ("pass", "cleared") for x in o.results)
        stopped = [PROBLEMS[x.rule] for x in o.results if x.status == "fail"]
        note(run_id, 4, "done" if passed == 7 else "stop",
             f"{passed} of 7 rules passed." + (f" {'; '.join(stopped)}." if stopped else ""), c=c)
        done = o.decision in ("approve", "reject")
        c.execute("update runs set status=%s, decision=%s, outcome=%s, limit_pct=%s, limit_amount=%s, version=version+1, "
                  "finished_at=case when %s then now() end where id=%s",
                  ("done" if done else "waiting", o.decision, Jsonb(plain(asdict(o))), limits.pct, limits.amount, done, run_id))
        c.execute("insert into ledger (desk,run_id,vendor_code,po_number,invoice_number,invoice_date,subtotal,total,status) "
                  "values (%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict (run_id) do update set vendor_code=excluded.vendor_code, "
                  "po_number=excluded.po_number, invoice_number=excluded.invoice_number, invoice_date=excluded.invoice_date, "
                  "subtotal=excluded.subtotal, total=excluded.total, status=excluded.status",
                  (run["desk"], run_id, o.vendor and o.vendor["code"], o.po and o.po["po_number"], r.invoice_number,
                   parse_date(r.invoice_date), o.before_gst, parse_money(r.total), "approved" if o.decision == "approve" else o.decision))
        note(run_id, 5, "done" if done else "stop", {"approve": "Approved. Ready for the payment run.",
             "ask": "Paused. One answer is needed to carry on.", "hold": "Held until a person has checked it.",
             "reject": "Rejected as a repeat."}[o.decision], c=c)


def _take(c, desk, run_id, version, states=("waiting",)):
    """Lock the run and make sure the person was looking at its latest state."""
    run = c.execute("select * from runs where id=%s and desk=%s for update", (run_id, desk)).fetchone()
    if run is None:
        raise NotAllowed("This invoice is not on your desk.")
    if run["version"] != version or run["status"] not in states:
        raise Stale
    return run


def _again(c, run_id, **sets):
    cols = "".join(f", {k}=%s" for k in sets)
    c.execute(f"update runs set status='running', touched=true, version=version+1{cols} where id=%s", (*sets.values(), run_id))


def _go(run_id, wait):
    work(run_id) if wait else _workers.submit(work, run_id)


def answer(desk, run_id, version, by, fields: dict, wait=False):
    fields = {k: (v or "").strip() or None for k, v in fields.items() if k in EDITABLE}
    with pool().connection() as c:
        run = _take(c, desk, run_id, version)
        old = run["reading"] or Reading(unsure=[]).model_dump()
        changed = [f"{k.replace('_', ' ')}: {old.get(k) or 'blank'} changed to {v or 'blank'}" for k, v in fields.items() if (old.get(k) or None) != v]
        confirmed = [k.replace("_", " ") for k in fields if k in (old.get("unsure") or []) and (old.get(k) or None) == fields[k]]
        new = {**old, **fields, "is_invoice": True, "unsure": [f for f in old.get("unsure") or [] if f not in fields]}
        # Printed lines no longer describe the invoice once a person corrects the sums
        if any(k in fields and old.get(k) != fields[k] for k in ("subtotal", "tax", "total")):
            new["line_items"] = []
        _again(c, run_id, reading=Jsonb(new), read_by=run["read_by"] or "person")
        said = "; ".join(changed + [f"{k} confirmed" for k in confirmed]) or "Confirmed the details as they are."
        note(run_id, 0, "person", said[0].upper() + said[1:], by, c)
    _go(run_id, wait)


def clear_rule(desk, run_id, version, by, rule: int, why, wait=False):
    with pool().connection() as c:
        run = _take(c, desk, run_id, version, ("waiting", "done"))
        o = run["outcome"] or {}
        hit = next((x for x in o.get("results", []) if x["rule"] == rule and x["status"] == "fail"), None)
        if hit is None or hit["leads_to"] not in ("hold", "reject") or (run["status"] == "done" and run["decision"] != "reject"):
            raise NotAllowed("That check does not need clearing.")
        if o.get("vendor") is None:
            raise NotAllowed("Add this vendor to the records before the invoice can move.")
        note(run_id, 0, "person", f"Cleared rule {rule}: {why}", by, c)
        _again(c, run_id, overrides=Jsonb({**run["overrides"], str(rule): {"by": by, "note": why}}))
    _go(run_id, wait)


def recheck(desk, run_id, version, by, wait=False):
    """Apply today's records and limit to an invoice that is still waiting."""
    with pool().connection() as c:
        run = _take(c, desk, run_id, version)
        if run["reading"] is None:
            raise NotAllowed("Type the details in first.")
        now = records.limits(c, desk)
        note(run_id, 0, "person", f"Asked for a fresh check. The overbilling limit is now {now.pct.normalize():f}% or {rupees(now.amount)}.", by, c)
        _again(c, run_id)
    _go(run_id, wait)


def close_run(desk, run_id, version, by, why):
    with pool().connection() as c:
        _take(c, desk, run_id, version)
        c.execute("update runs set status='done', decision='reject', touched=true, version=version+1, finished_at=now() where id=%s", (run_id,))
        c.execute("update ledger set status='reject' where run_id=%s", (run_id,))
        note(run_id, 5, "person", f"Rejected: {why}", by, c)
