import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pymupdf
import pytest
from conftest import TRUTH, pdf

from app import reader

SEEN = []
ANSWERS = {}


class FakeGemini(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        model = self.path.split("/models/")[1].split(":")[0]
        SEEN.append((model, body))
        code, text = ANSWERS[model]
        out = {"candidates": [{"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}]} if code == 200 \
            else {"error": {"code": code, "message": "quota", "status": "RESOURCE_EXHAUSTED"}}
        data = json.dumps(out).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(data)))
        self.end_headers(); self.wfile.write(data)

    def log_message(self, *a): pass


@pytest.fixture
def gemini(monkeypatch):
    s = HTTPServer(("127.0.0.1", 0), FakeGemini)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    SEEN.clear(); ANSWERS.clear()
    monkeypatch.setenv("GEMINI_API_KEY", "not-a-real-key"); monkeypatch.setenv("GEMINI_BASE_URL", f"http://127.0.0.1:{s.server_port}")
    monkeypatch.setenv("AI_MODEL", "first"); monkeypatch.setenv("AI_BACKUP_MODEL", "second")
    yield
    s.shutdown()


def good(**kw):
    return 200, json.dumps({**TRUTH["01"], "invoice_date": "2026-12-18", **kw})


def test_one_request_with_the_page_image_and_a_fixed_shape(gemini):
    ANSWERS["first"] = good()
    got = reader.read_invoice(pdf("01"))
    assert got.source == "ai" and got.reading.invoice_number == "INV-0431" and got.reading.unsure == []
    (model, body), = SEEN
    kinds = [next(iter(p)) for p in body["contents"][0]["parts"]]
    assert kinds == ["inlineData", "text"] and body["generationConfig"]["responseMimeType"] == "application/json"


def test_same_file_is_not_sent_twice_unless_asked(gemini):
    ANSWERS["first"] = good()
    reader.read_invoice(pdf("01"))
    assert reader.read_invoice(pdf("01")).source == "saved" and len(SEEN) == 1
    assert reader.read_invoice(pdf("01"), force=True).source == "ai" and len(SEEN) == 2


def test_backup_model_is_used_when_the_first_is_out_of_quota(gemini):
    ANSWERS.update(first=(429, ""), second=good())
    assert reader.read_invoice(pdf("01")).says.startswith("second read")


@pytest.mark.parametrize("bad", [(429, ""), (200, "not json"), (200, "{\"total\": [1]}")])
def test_when_both_fail_a_person_takes_over(gemini, bad):
    ANSWERS.update(first=bad, second=bad)
    got = reader.read_invoice(pdf("01"))
    assert got.reading is None and got.source == "none"


def test_daily_cap_stops_requests(gemini, monkeypatch):
    monkeypatch.setenv("DAILY_AI_LIMIT", "1"); ANSWERS["first"] = good()
    reader.read_invoice(pdf("01"))
    got = reader.read_invoice(pdf("02"))
    assert got.reading is None and "limit" in got.says and len(SEEN) == 1


def test_a_value_ai_made_up_is_flagged(gemini):
    ANSWERS["first"] = good(total="999999", invoice_number="INV-9999")
    assert reader.read_invoice(pdf("01")).reading.unsure == ["invoice_number", "total"]


def test_scans_have_no_text_to_check_against(gemini):
    ANSWERS["first"] = 200, json.dumps(TRUTH["05"])
    assert reader.read_invoice(pdf("05")).reading.unsure == []


def locked():
    d = pymupdf.open(); d.new_page()
    return d.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")


def long():
    d = pymupdf.open()
    for _ in range(6): d.new_page()
    return d.tobytes()


@pytest.mark.parametrize("data,words", [(b"", "not a PDF"), (b"hello", "not a PDF"), (b"%PDF-1.4 rubbish", "damaged|0"),
                                        (locked(), "password"), (long(), "up to 5 pages"), (b"%PDF" + b"0" * (11 * 1024 * 1024), "10 MB")])
def test_bad_files_get_a_useful_message(data, words):
    with pytest.raises(reader.BadFile, match=words):
        reader.read_invoice(data)
