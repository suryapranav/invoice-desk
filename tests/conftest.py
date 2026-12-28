import json
import os
from pathlib import Path

import pytest

# Tests wipe their database, so they never use DATABASE_URL from your settings.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres@localhost:5544/desk_test")
os.environ["STAGE_PAUSE"] = "0"
ROOT = Path(__file__).parent.parent
CASES = {c["id"]: c for c in json.loads((ROOT / "eval/expected.json").read_text())}
TRUTH = json.loads((ROOT / "eval/truth.json").read_text())


def pdf(case_id):
    return (ROOT / "samples" / CASES[case_id]["file"]).read_bytes()


@pytest.fixture(scope="session", autouse=True)
def tables():
    from app import db
    db.setup()


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    from app.db import pool
    with pool().connection() as c:
        c.execute("truncate desks, saved_readings, ai_use cascade")
    monkeypatch.delenv("PRACTICE_MODE", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


@pytest.fixture
def practice(monkeypatch):
    monkeypatch.setenv("PRACTICE_MODE", "1")


@pytest.fixture
def desk():
    from app.records import new_desk
    return new_desk()
