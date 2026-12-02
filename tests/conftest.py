"""Shared test setup.

Database tests need a local PostgreSQL. Point TEST_DATABASE_ADMIN_URL at a
server where you may create databases, e.g.
  export TEST_DATABASE_ADMIN_URL="postgresql://postgres@localhost:5432/postgres"
If it is not set, database tests are skipped (the rest still run).
"""
import os
import sys
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))

from databaiz.web import FixtureWeb  # noqa: E402

FX = ROOT / "tests" / "fixtures"


def fx(name: str) -> bytes:
    return (FX / name).read_bytes()


KL = "https://new.kenyalaw.org"
PARL = "https://www.parliament.go.ke"
HANSARD_12 = PARL + "/sites/default/files/2026-11/Hansard%20Report%20-%20Thursday%2C%2012th%20November%202026%20%28P%29.pdf"
HANSARD_11 = PARL + "/sites/default/files/2026-11/Hansard%20Report%20-%20Wednesday%2C%2011th%20November%202026%20%28A%29.pdf"


@pytest.fixture
def web():
    html, pdf, js, txt = "text/html", "application/pdf", "application/json", "text/plain"
    return FixtureWeb({
        KL + "/robots.txt": (fx("kenyalaw_robots.txt"), txt),
        KL + "/judgments/all/": (fx("kenyalaw_judgments_listing.html"), html),
        KL + "/akn/ke/judgment/kehc/2026/9001/eng@2026-11-18": (fx("kenyalaw_judgment_9001.html"), html),
        KL + "/gazettes/2026": (fx("kenyalaw_gazette_listing_2026.html"), html),
        KL + "/akn/ke/officialGazette/2026-11-13/221/eng@2026-11-13": (fx("kenyalaw_gazette_221.html"), html),
        KL + "/akn/ke/officialGazette/2026-11-13/221/eng@2026-11-13/source.pdf": (fx("gazette_221.pdf"), pdf),
        "https://odpp.go.ke/robots.txt": (fx("odpp_robots.txt"), txt),
        "https://odpp.go.ke/wp-json/wp/v2/posts?per_page=15&_fields=date,link,title,content": (fx("odpp_posts.json"), js),
        PARL + "/robots.txt": (fx("parliament_robots.txt"), txt),
        PARL + "/the-national-assembly/house-business/hansard": (fx("parliament_hansard_na.html"), html),
        HANSARD_12: (fx("hansard_12nov.pdf"), pdf),
        HANSARD_11: (fx("hansard_11nov.pdf"), pdf),
        "https://example.org/scanned.pdf": (fx("scanned.pdf"), pdf),
    })


@pytest.fixture
def db():
    """A brand-new database with the Supabase stand-in and our schema."""
    admin = os.getenv("TEST_DATABASE_ADMIN_URL")
    if not admin:
        pytest.skip("TEST_DATABASE_ADMIN_URL not set")
    import psycopg
    name = "dbz_" + uuid.uuid4().hex[:10]
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f'create database "{name}"')
    url = admin.rsplit("/", 1)[0] + "/" + name
    with psycopg.connect(url, autocommit=True) as c:
        c.execute((ROOT / "tests" / "supabase_stub.sql").read_text())
        c.execute((ROOT / "supabase" / "schema.sql").read_text())
    yield url
    with psycopg.connect(admin, autocommit=True) as c:
        c.execute(f'drop database "{name}" with (force)')
