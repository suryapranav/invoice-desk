# Invoice Desk

Drop in an invoice PDF and get a decision you can check: **approve, ask, hold or reject**.
AI reads the page, seven written rules decide, and a person handles the exceptions.

Built for a fictional company, Tamarind Lane Retail. Every vendor, account and invoice is made up.

## How it works

1. **Read.** Gemini copies the printed fields off the page. This is the only use of AI. For PDFs with their own
   text, the invoice number, PO number and total must also appear in that text, or a person is asked.
2. **Find vendor.** By GSTIN, then by exact name.
3. **Match PO.** If the number is missing or wrong, the clerk is shown likely POs. It is never guessed.
4. **Check.** Seven rules in `app/rules.py`. All of them run every time.
5. **Decide.** The strictest result wins: reject, hold, ask, approve. Approved means ready to pay; nothing is paid.

A paused invoice is saved in Postgres, so it can wait for a person and carry on after a restart.

## Put it online

You need free accounts on GitHub, Neon, Google AI Studio and Render.

1. **Neon:** create a project and copy its connection string.
2. **Google AI Studio:** create an API key.
3. **GitHub:** push this folder to a repository.
4. **Render:** choose New, then Blueprint, and pick the repository. Paste the two values when asked:
   `DATABASE_URL` and `GEMINI_API_KEY`. Never put either of them in a file here.
5. Open the site and run the first test invoice with "Read again with AI" ticked.

Render's free sites sleep after 15 quiet minutes and take about a minute to wake.

## Run it on your computer

    pip install -r requirements-dev.txt
    export DATABASE_URL="your Neon connection string"
    export GEMINI_API_KEY="your key"
    uvicorn app.main:app --reload

Set `PRACTICE_MODE=1` to rehearse without AI. It uses the known answers for the test invoices and says so on every page.

## Test report

The 25 right answers in `eval/expected.json` were committed before any decision code.

    python -m eval.run          # rules only
    python -m eval.run --ai     # Gemini reads every page; stops at the quota and carries on next time

Commit `eval/results-ai.json` and the Test report page shows it, misses included.

To run the tests, set `TEST_DATABASE_URL` to a spare, empty Postgres database, then `python -m pytest`. They clear that
database and ignore `DATABASE_URL`, so your live site is safe.

## Settings

| Name | Default | Meaning |
|---|---|---|
| `AI_MODEL`, `AI_BACKUP_MODEL` | `gemini-3.5-flash-lite`, `gemini-3.8-flash` | The backup is used if the first fails |
| `DAILY_AI_LIMIT` | 100 | Set it below the daily limit AI Studio shows you |
| `STAGE_PAUSE` | 0.45 | Seconds between stages, so people can follow. The rules themselves take milliseconds |

## Assumptions

- The PO is compared with the amount before GST. Only approved invoices count towards it.
- The overbilling limit (2% or Rs 5,000, whichever is lower) is invented and can be changed on the site.
- An invoice without bank details is fine, because payment goes to the account on file.

## Known limits

- It doesn't check that goods arrived, that the invoice is addressed to the right company, or credit notes.
- Scans have no text to cross-check, so a misread figure is only caught if the sums stop adding up.
- There are no logins. A name typed on an action is taken on trust.
