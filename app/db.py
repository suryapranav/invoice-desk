"""Postgres connection and tables."""
import os

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

SCHEMA = """
create table if not exists desks (
  id text primary key, limit_pct numeric not null default 2, limit_amount numeric not null default 5000,
  created_at timestamptz not null default now());
create table if not exists vendors (
  desk text references desks on delete cascade, code text, name text, gstin text, approved boolean,
  bank_account text, bank_ifsc text, phone text, email text, city text, primary key (desk, code));
create table if not exists pos (
  desk text references desks on delete cascade, po_number text, vendor_code text, description text,
  amount numeric(14,2), status text, primary key (desk, po_number));
create table if not exists runs (
  id text primary key, desk text references desks on delete cascade, filename text, pdf bytea,
  status text not null default 'running', decision text, reading jsonb, read_by text, outcome jsonb,
  overrides jsonb not null default '{}', limit_pct numeric, limit_amount numeric,
  force_read boolean not null default false, touched boolean not null default false,
  version int not null default 1, created_at timestamptz not null default now(), finished_at timestamptz);
create index if not exists runs_desk on runs (desk, created_at desc);
create table if not exists ledger (
  id bigserial primary key, desk text references desks on delete cascade, run_id text unique references runs on delete cascade,
  vendor_code text, po_number text, invoice_number text, invoice_date date, subtotal numeric(14,2), total numeric(14,2), status text);
create index if not exists ledger_desk on ledger (desk);
create table if not exists events (
  id bigserial primary key, run_id text references runs on delete cascade, stage int, state text, says text,
  who text, at timestamptz not null default now());
create index if not exists events_run on events (run_id, id);
create table if not exists saved_readings (
  sha text primary key, model text, reading jsonb, at timestamptz not null default now());
create table if not exists ai_use (day date primary key, requests int not null default 0);
"""

_pool = None


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        url = os.environ.get("DATABASE_URL")
        if not url:
            raise RuntimeError("Set DATABASE_URL to your Postgres address. See README.md.")
        # check= quietly replaces connections that Neon closed while the database slept
        import atexit
        _pool = ConnectionPool(url, min_size=0, max_size=8, max_idle=120, open=True, timeout=20, check=ConnectionPool.check_connection,
                               kwargs={"row_factory": dict_row, "prepare_threshold": None})
        atexit.register(_pool.close)
    return _pool


def setup():
    with pool().connection() as c:
        c.execute("select pg_advisory_xact_lock(4120)")
        c.execute(SCHEMA)
        c.execute("delete from desks where created_at < now() - interval '45 days'")
