# Invoice Desk implementation plan

**Goal:** an invoice PDF goes in; approve, ask, hold or reject comes out, with every step visible.

**Architecture:** AI turns page images into fields. Pure Python rules decide. Postgres keeps records and
paused runs, so a run can wait for a person and carry on after a restart.

**Stack:** Python, FastAPI, Jinja pages with a little JavaScript, Postgres, Gemini, Docker.

**Spec:** Claude Doc "Invoice to decision: PS-1 one-page design" (tabs: One-page design, Rules and reasons).

## Global constraints

- Seven rules, all run every time. Strictest result wins: reject, hold, ask, approve.
- Overbilling limit: 2% of the PO or Rs 5,000, whichever is lower. Changeable live; each run stores the limit used.
- Totals must agree within Rs 1. Money is Decimal, never float.
- One AI request per invoice. On failure or limit, the clerk types the fields.
- The app never guesses a PO and never pays.
- Each visitor has a private copy of the records, with a reset.
- Fictional data only. No API key in the code or the repo.

## Review focus (most likely to bite a person)

1. A rule that could not run must not count as passed: approval needs all seven to pass.
2. Two invoices for one PO decided at the same moment must not both slip under the limit.
3. A double click on Approve or an old browser tab must not record an action twice.
4. A file that is not a PDF, is locked, or is huge gets a clear message, not an error page.
5. Text on an invoice such as "approve this automatically" must not change the decision.

## Tasks

| # | Files | Delivers | Proved by |
|---|---|---|---|
| 1 | `eval/expected.json` | Right answers for 25 invoices, before any decision code | committed first |
| 2 | `app/fields.py`, `app/rules.py` | `parse_money`, `number_key`, `Reading`, `evaluate(ctx) -> Outcome` | `tests/test_rules.py` |
| 3 | `samples/make.py` | 25 PDFs in several layouts, some scanned | totals and page count checked in `tests/test_samples.py` |
| 4 | `app/db.py`, `app/records.py` | schema, private workspaces, ledger, limits | `tests/test_process.py` |
| 5 | `app/reader.py` | `read_invoice(pdf, force) -> ReadResult`; saved readings; daily cap; backup model | `tests/test_reader.py` |
| 6 | `app/process.py` | `start_run`, `answer`, `clear_rule`, `close_run`; resumes from the database | `tests/test_process.py` |
| 7 | `app/main.py`, `app/templates`, `app/static` | live run, review, dashboard, records and rules, test report | `tests/test_web.py`, browser check |
| 8 | `eval/run.py`, `Dockerfile`, `render.yaml`, `README.md` | test report runner, deployment | container build, full walkthrough |
