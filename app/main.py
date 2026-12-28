"""Web pages."""
import json
import re
import secrets
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote, unquote

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import db, process, reader, records
from .fields import parse_date, parse_money, rupees
from .rules import NAMES, PROBLEMS
from .sample_data import BUYER, FEATURED

ROOT = Path(__file__).parent
CASES = json.loads((ROOT.parent / "eval/expected.json").read_text())
BY_ID = {c["id"]: c for c in CASES}
WORDS = {"approve": "Approved", "ask": "Asking", "hold": "On hold", "reject": "Rejected"}
MAX_RUNS = 200


@asynccontextmanager
async def life(app):
    db.setup()
    process.resume_unfinished()
    yield


app = FastAPI(lifespan=life, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
pages = Jinja2Templates(directory=ROOT / "templates")
pages.env.filters["rupees"] = lambda x: rupees(parse_money(x) if isinstance(x, str) else x)
pages.env.filters["day"] = lambda x: (parse_date(x) if isinstance(x, str) else x).strftime("%d %b %Y") if x and (not isinstance(x, str) or parse_date(x)) else (x or "not known")
pages.env.globals.update(WORDS=WORDS, STAGES=process.STAGES, RULES=NAMES, PROBLEMS=PROBLEMS, BUYER=BUYER)


@app.middleware("http")
async def headers(request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    return response


def desk_of(request):
    desk = request.cookies.get("desk")
    return (desk, False) if records.desk_exists(desk) else (records.new_desk(), True)


def who(request):
    return unquote(request.cookies.get("name", "")) or "AP clerk"


def keep(request, response, desk, new=False, name=None):
    secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    if new:
        response.set_cookie("desk", desk, max_age=45 * 86400, httponly=True, samesite="lax", secure=secure)
    if name:
        response.set_cookie("name", quote(name), max_age=45 * 86400, samesite="lax", secure=secure)
    return response


def show(request, template, desk, new=False, status=200, **data):
    with db.pool().connection() as c:
        waiting = c.execute("select count(*) n from runs where desk=%s and status='waiting'", (desk,)).fetchone()["n"]
    data |= dict(waiting=waiting, practice=reader.practice_mode(), name=who(request))
    return keep(request, pages.TemplateResponse(request, template, data, status_code=status), desk, new)


def go(url):
    return RedirectResponse(url, 303)


@app.get("/healthz")
def health():
    return {"ok": True}


@app.get("/", response_class=HTMLResponse)
def home(request: Request, problem: str = ""):
    desk, new = desk_of(request)
    return show(request, "new.html", desk, new, tab="new", problem=problem[:200], featured=[BY_ID[i] for i in FEATURED],
                more=[c for c in CASES if c["id"] not in FEATURED])


def room(desk):
    with db.pool().connection() as c:
        return c.execute("select count(*) n from runs where desk=%s", (desk,)).fetchone()["n"] < MAX_RUNS


@app.post("/runs")
def upload(request: Request, file: UploadFile = File(None), sample: list[str] = Form([]), fresh: str = Form("")):
    desk, new = desk_of(request)
    if not room(desk):
        response = go("/?problem=" + quote("This desk is full. Reset it under Records and rules, then run the invoice."))
    elif sample:
        ids = [process.start_run(desk, BY_ID[s]["file"], (ROOT.parent / "samples" / BY_ID[s]["file"]).read_bytes(), bool(fresh))
               for s in sample if s in BY_ID]
        response = go(f"/runs/{ids[0]}" if len(ids) == 1 else "/dashboard")
    else:
        data = file.file.read(reader.MAX_BYTES + 1) if file and file.filename else b""
        try:
            if not data:
                raise reader.BadFile("Choose a PDF first.")
            response = go(f"/runs/{process.start_run(desk, file.filename, data, bool(fresh))}")
        except reader.BadFile as e:
            response = go("/?problem=" + quote(str(e)))
    return keep(request, response, desk, new)


def run_data(desk, run_id):
    with db.pool().connection() as c:
        run = c.execute("select id, desk, filename, status, decision, reading, read_by, outcome, overrides, limit_pct, limit_amount, "
                        "touched, version, created_at, finished_at from runs where id=%s and desk=%s", (run_id, desk)).fetchone()
        if run is None:
            return None
        events = c.execute("select *, to_char(at at time zone 'Asia/Kolkata', 'HH24:MI:SS') t from events where run_id=%s order by id", (run_id,)).fetchall()
    stages = {n: {"state": "todo", "says": ""} for n in process.STAGES}
    for e in events:
        if e["stage"] == 0:        # a person acted, so everything after reading is worked out again
            stages.update({n: {"state": "todo", "says": ""} for n in (2, 3, 4, 5)})
            if stages[1]["state"] == "stop":
                stages[1] = {"state": "done", "says": f"{e['who']} typed the details in."}
        elif e["state"] != "person":
            stages[e["stage"]] = {"state": e["state"], "says": e["says"]}
    o = run["outcome"] if run["status"] in ("waiting", "done") else None
    failed = [x for x in o["results"] if x["status"] == "fail"] if o else []
    strict = [x for x in failed if x["leads_to"] in ("hold", "reject")]
    fields = list(dict.fromkeys(f for x in failed if x["leads_to"] == "ask" for f in x["fields"])) if o else list(process.EDITABLE)
    return dict(run=run, events=[e for e in events if e["state"] != "start"], stages=stages, o=o, failed=failed, strict=strict, ask_fields=fields,
                closed=run["status"] == "done", person_rejected=any(e["state"] == "person" and e["stage"] == 5 for e in events))


@app.get("/runs/{run_id}", response_class=HTMLResponse)
def run_page(request: Request, run_id: str, stale: int = 0, problem: str = ""):
    desk, new = desk_of(request)
    data = run_data(desk, run_id)
    if data is None:
        return show(request, "missing.html", desk, new, 404, tab="")
    return show(request, "run.html", desk, new, tab="", stale=stale, problem=problem[:200], **data)


@app.get("/runs/{run_id}/panel", response_class=HTMLResponse)
def run_panel(request: Request, run_id: str):
    data = run_data(request.cookies.get("desk"), run_id)
    if data is None:
        return Response(status_code=404)
    return pages.TemplateResponse(request, "_panel.html", {**data, "name": who(request)}, headers={"X-Run-Status": data["run"]["status"]})


@app.get("/runs/{run_id}/page.jpg")
def run_image(request: Request, run_id: str):
    with db.pool().connection() as c:
        run = c.execute("select pdf from runs where id=%s and desk=%s", (run_id, request.cookies.get("desk"))).fetchone()
    if run is None:
        return Response(status_code=404)
    return Response(reader.page_image(run["pdf"], dpi=130), media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.post("/runs/{run_id}/act")
async def act(request: Request, run_id: str):
    form = {k: v for k, v in (await request.form()).items() if isinstance(v, str)}
    from fastapi.concurrency import run_in_threadpool
    return await run_in_threadpool(_act, request, run_id, form)


def _act(request, run_id, form):
    desk = request.cookies.get("desk")
    by = re.sub(r"\s+", " ", form.get("by", "")).strip()[:60] or "AP clerk"
    why = form.get("why", "").strip()[:300]
    back = f"/runs/{run_id}"
    try:
        version = int(form.get("version", "0"))
        what = form.get("do")
        if what == "answer":
            given = {k[2:]: v[:200] for k, v in form.items() if k.startswith("f_")}
            if form.get("f_po_number") == "other":
                given["po_number"] = form.get("other_po", "")[:60]
            process.answer(desk, run_id, version, by, given)
        elif what == "recheck":
            process.recheck(desk, run_id, version, by)
        elif not why:
            raise process.NotAllowed("Add a short note first, so the next person knows why.")
        elif what == "clear":
            process.clear_rule(desk, run_id, version, by, int(form.get("rule", "0")), why)
        elif what == "reject":
            process.close_run(desk, run_id, version, by, why)
        response = go(back)
    except process.Stale:
        response = go(back + "?stale=1")
    except (process.NotAllowed, ValueError) as e:
        text = str(e) if isinstance(e, process.NotAllowed) else "That form was incomplete. Try again."
        response = go(back + "?problem=" + quote(text))
    return keep(request, response, desk, name=by)


LIST = "select id, filename, status, decision, outcome, reading, touched, created_at, read_by from runs where desk=%s "


@app.get("/review", response_class=HTMLResponse)
def review(request: Request):
    desk, new = desk_of(request)
    with db.pool().connection() as c:
        runs = c.execute(LIST + "and status='waiting' order by created_at", (desk,)).fetchall()
    return show(request, "review.html", desk, new, tab="review", runs=runs)


@app.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, only: str = ""):
    desk, new = desk_of(request)
    with db.pool().connection() as c:
        runs = c.execute(LIST + "order by created_at desc", (desk,)).fetchall()
    value = lambda r: parse_money((r["reading"] or {}).get("total")) or Decimal(0)
    finished = [r for r in runs if r["status"] in ("waiting", "done")]
    alone = [r for r in finished if r["status"] == "done" and not r["touched"]]
    held = [r for r in finished if r["status"] == "waiting" and r["decision"] == "hold"]
    reasons = {}
    for r in finished:
        for x in (r["outcome"] or {}).get("results", []):
            if x["status"] in ("fail", "cleared"):
                reasons[x["rule"]] = reasons.get(x["rule"], 0) + 1
    stats = dict(total=len(finished), alone=len(alone), share=round(100 * len(alone) / len(finished)) if finished else 0, held=sum(map(value, held), Decimal(0)),
                 held_n=len(held), approved=sum((value(r) for r in finished if r["decision"] == "approve"), Decimal(0)),
                 approved_n=sum(r["decision"] == "approve" for r in finished),
                 reasons=sorted(reasons.items(), key=lambda x: (-x[1], x[0])), running=any(r["status"] == "running" for r in runs))
    return show(request, "dashboard.html", desk, new, tab="dashboard", runs=[r for r in runs if not only or r["decision"] == only],
                stats=stats, only=only if only in WORDS else "", any=bool(runs))


@app.get("/records", response_class=HTMLResponse)
def record_page(request: Request, saved: int = 0, problem: str = ""):
    desk, new = desk_of(request)
    with db.pool().connection() as c:
        vendors, pos, ledger = records.load(c, desk)
        limits = records.limits(c, desk)
        over = c.execute(LIST + "and status='waiting' and outcome->'results'->4->>'status'='fail' order by created_at", (desk,)).fetchall()
    names = {v["code"]: v["name"] for v in vendors}
    for p in pos:
        p["billed"] = sum((e["subtotal"] or 0 for e in ledger if e["po_number"] == p["po_number"] and e["status"] == "approved"), Decimal(0))
        p["share"] = min(100, int(100 * p["billed"] / p["amount"]))
    return show(request, "records.html", desk, new, tab="records", vendors=vendors, pos=pos, names=names, limits=limits, over=over, saved=saved, problem=problem[:200],
                ledger=[e for e in ledger if e["run_id"] is None])


@app.post("/records/limits")
def save_limits(request: Request, pct: str = Form(""), amount: str = Form("")):
    desk, new = desk_of(request)
    p, a = parse_money(pct), parse_money(amount)
    if p is None or a is None or not 0 <= p <= 100 or not 0 <= a <= 10_000_000:
        response = go("/records?problem=" + quote("Use a percentage from 0 to 100 and an amount from 0 to 1,00,00,000."))
    else:
        records.set_limits(desk, p, a)
        response = go("/records?saved=1")
    return keep(request, response, desk, new)


@app.post("/records/reset")
def reset(request: Request):
    desk, new = desk_of(request)
    records.reset_desk(desk)
    return keep(request, go("/"), desk, new)


@app.get("/report", response_class=HTMLResponse)
def report(request: Request):
    desk, new = desk_of(request)
    found = {}
    for key in ("ai", "rules"):
        path = ROOT.parent / f"eval/results-{key}.json"
        if path.exists():
            data = json.loads(path.read_text())
            rows = [{**BY_ID[x["id"]], **x, "flagged": x["rules"]} for x in data["results"]]
            bad = [x for x in rows if x["decision"] != "approve"]
            found[key] = dict(how=data["how"], date=data["date"], rows=rows, n=len(rows), right=sum(x["miss"] is None for x in rows), bad=len(bad),
                              leaked=sum(x["got"] == "approve" for x in bad), by_reading=sum(x["miss"] == "reading" for x in rows),
                              by_rules=sum(x["miss"] == "rules" for x in rows), misread=sum(bool(x["misread"]) for x in rows))
    return show(request, "report.html", desk, new, tab="report", ai=found.get("ai"), rules=found.get("rules"), size=len(CASES))
