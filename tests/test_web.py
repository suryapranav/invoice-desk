import re

import pytest
from conftest import pdf
from fastapi.testclient import TestClient

from app import process
from app.main import app

pytestmark = pytest.mark.usefixtures("practice")


@pytest.fixture
def web(monkeypatch):
    monkeypatch.setattr(process._workers, "submit", lambda f, *a: f(*a))
    with TestClient(app) as c:
        c.get("/")
        yield c


def version(page):
    return re.search(r'name="version" value="(\d+)"', page.text).group(1)


@pytest.mark.parametrize("path", ["/", "/review", "/dashboard", "/records", "/report", "/healthz"])
def test_pages_open_on_an_empty_desk(web, path):
    assert web.get(path).status_code == 200


def test_every_sample_page_renders(web):
    from app.main import CASES
    for c in CASES:
        web.post("/records/reset")
        assert web.post("/runs", data={"sample": c["id"]}).status_code == 200


def test_ask_answer_approve(web):
    page = web.post("/runs", data={"sample": "02"})
    assert "PO-2604" in page.text and "One question" in page.text
    page = web.post(str(page.url) + "/act", data={"version": version(page), "do": "answer", "f_po_number": "PO-2604", "by": "Asha"})
    assert "ready for the payment run" in page.text


def test_double_click_says_so(web):
    page = web.post("/runs", data={"sample": "04"}); v = version(page); url = str(page.url) + "/act"
    form = {"version": v, "do": "clear", "rule": "6", "why": "Called", "by": "Asha"}
    assert "ready for the payment run" in web.post(url, data=form).text
    assert "already moved on" in web.post(url, data=form).text


def test_clearing_needs_a_note(web):
    page = web.post("/runs", data={"sample": "04"})
    assert "Add a short note" in web.post(str(page.url) + "/act", data={"version": version(page), "do": "clear", "rule": "6", "why": " "}).text


@pytest.mark.parametrize("name,data,words", [("a.txt", b"hello", "not a PDF"), ("", b"", "Choose a PDF")])
def test_bad_upload(web, name, data, words):
    assert words in web.post("/runs", files={"file": (name or "x.pdf", data)}).text


def test_upload_and_names_are_shown_as_text_not_code(web):
    page = web.post("/runs", files={"file": ("<script>alert(1)</script>.pdf", pdf("01"))})
    assert "Approved" in page.text and "<script>alert(1)" not in page.text


def test_other_visitors_see_nothing(web):
    url = str(web.post("/runs", data={"sample": "01"}).url)
    with TestClient(app) as other:
        assert other.get(url).status_code == 404 and other.get(url + "/page.jpg").status_code == 404


@pytest.mark.parametrize("pct,amount", [("-1", "5"), ("abc", "5"), ("101", "5"), ("NaN", "5")])
def test_bad_limits_are_refused(web, pct, amount):
    assert "Use a percentage" in web.post("/records/limits", data={"pct": pct, "amount": amount}).text


def test_run_all_five_then_dashboard_and_review(web):
    page = web.post("/runs", data={"sample": ["01", "02", "03", "04", "05"]})
    assert "2 of 5 invoices needed no one" in page.text
    assert "3 invoices waiting" in web.get("/review").text


def test_typing_when_ai_is_down(web, monkeypatch):
    monkeypatch.delenv("PRACTICE_MODE")
    page = web.post("/runs", data={"sample": "01"})
    assert "Type in what the invoice says" in page.text
    assert web.get("/dashboard").status_code == web.get("/review").status_code == 200


def test_live_rule_change_from_the_screens(web):
    page = web.post("/runs", data={"sample": "03"}); v = version(page); url = str(page.url)
    saved = web.post("/records/limits", data={"pct": "15", "amount": "1,50,000"})
    assert "Open SL/146" in saved.text and "8,00,000" in saved.text
    assert "ready for the payment run" in web.post(url + "/act", data={"version": v, "do": "recheck", "by": "Asha"}).text
