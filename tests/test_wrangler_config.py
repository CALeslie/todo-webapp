"""Checks on the Cloudflare settings (wrangler.jsonc and
wrangler.preview-migrations.jsonc), above all that previews can never touch
the production database."""

import json
import re
from pathlib import Path

ROOT = Path(__file__).parent.parent


def read_jsonc(name: str) -> dict:
    """Read a .jsonc file: JSON plus // comments and trailing commas."""
    text = (ROOT / name).read_text(encoding="utf-8")
    # Drop // comments, but leave anything inside "strings" alone.
    text = re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*', lambda m: m.group(1) or "", text)
    text = re.sub(r",(\s*[}\]])", r"\1", text)  # trailing commas
    return json.loads(text)


def production_db() -> dict:
    (db,) = [d for d in read_jsonc("wrangler.jsonc")["d1_databases"] if d["binding"] == "DB"]
    return db


def preview_db() -> dict:
    (db,) = [d for d in read_jsonc("wrangler.jsonc")["previews"]["d1_databases"] if d["binding"] == "DB"]
    return db


def test_previews_have_their_own_database():
    """Without a DB binding under "previews" the app has no database there;
    with the production one, previews would change real users' data."""
    assert preview_db()["database_id"] != production_db()["database_id"]
    assert preview_db()["database_name"] != production_db()["database_name"]


def test_preview_migrations_go_to_the_preview_database():
    """The migrations-only config must point at the same database the
    previews use, and never at production."""
    (migrations_db,) = read_jsonc("wrangler.preview-migrations.jsonc")["d1_databases"]
    assert migrations_db["database_id"] == preview_db()["database_id"]
    assert migrations_db["database_name"] == preview_db()["database_name"]
    assert migrations_db["database_id"] != production_db()["database_id"]
    assert migrations_db["migrations_dir"] == production_db()["migrations_dir"]
