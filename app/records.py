"""Each visitor's private copy of vendors, POs and earlier invoices."""
import secrets
from decimal import Decimal

from . import sample_data as sample
from .db import pool
from .rules import Limits


def _fill(c, desk):
    with c.cursor() as cur:
        cur.executemany("insert into vendors values (%(desk)s,%(code)s,%(name)s,%(gstin)s,%(approved)s,%(bank_account)s,"
                        "%(bank_ifsc)s,%(phone)s,%(email)s,%(city)s)", [{**v, "desk": desk} for v in sample.VENDORS])
        cur.executemany("insert into pos values (%(desk)s,%(po_number)s,%(vendor_code)s,%(description)s,%(amount)s,%(status)s)",
                        [{**p, "desk": desk} for p in sample.POS])
        cur.executemany("insert into ledger (desk,vendor_code,po_number,invoice_number,invoice_date,subtotal,total,status) values "
                        "(%(desk)s,%(vendor_code)s,%(po_number)s,%(invoice_number)s,%(invoice_date)s,%(subtotal)s,%(total)s,%(status)s)",
                        [{**e, "desk": desk} for e in sample.LEDGER])


def new_desk() -> str:
    desk = secrets.token_urlsafe(16)
    with pool().connection() as c:
        c.execute("insert into desks (id) values (%s)", (desk,))
        _fill(c, desk)
    return desk


def desk_exists(desk) -> bool:
    if not desk:
        return False
    with pool().connection() as c:
        return c.execute("select 1 from desks where id=%s", (desk,)).fetchone() is not None


def reset_desk(desk):
    with pool().connection() as c:
        for table in ("runs", "ledger", "pos", "vendors"):
            c.execute(f"delete from {table} where desk=%s", (desk,))
        c.execute("update desks set limit_pct=2, limit_amount=5000 where id=%s", (desk,))
        _fill(c, desk)


def limits(c, desk) -> Limits:
    row = c.execute("select limit_pct, limit_amount from desks where id=%s", (desk,)).fetchone()
    return Limits(row["limit_pct"], row["limit_amount"])


def set_limits(desk, pct: Decimal, amount: Decimal):
    with pool().connection() as c:
        c.execute("update desks set limit_pct=%s, limit_amount=%s where id=%s", (pct, amount, desk))


def load(c, desk, except_run=None):
    vendors = c.execute("select * from vendors where desk=%s order by code", (desk,)).fetchall()
    pos = c.execute("select * from pos where desk=%s order by po_number", (desk,)).fetchall()
    ledger = c.execute("select * from ledger where desk=%s and coalesce(run_id, '') <> %s order by id", (desk, except_run or "none")).fetchall()
    return vendors, pos, ledger
