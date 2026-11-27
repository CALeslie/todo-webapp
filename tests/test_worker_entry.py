"""The app has to start the way a Cloudflare Worker loads it.

Wrangler uploads the files in src/ as top-level modules (main.py, auth.py,
...), with no `src` package around them. So on a Worker, main.py is
imported as `main`, and its `from src.auth import ...` lines must still work.
"""

import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).parent.parent / "src"


def test_main_imports_as_a_top_level_module(tmp_path):
    # Run from an empty folder with only src/ on the path: there is no `src`
    # package to find, just like on a Worker.
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "import main; print(type(main.app).__name__, main.app.title)"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code, str(SRC)], cwd=tmp_path, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "FastAPI To-do API"


def test_app_starts_without_sqlite3(tmp_path):
    """Pyodide ships sqlite3 as an optional extra. A Worker only uses D1, so
    the app must start even where sqlite3 can't be imported."""
    code = (
        "import sys; sys.modules['sqlite3'] = None; sys.path.insert(0, sys.argv[1]); "
        "import main; print('started')"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code, str(SRC)], cwd=tmp_path, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "started"


def test_worker_caches_hashed_assets_for_good():
    """On Cloudflare, the page's files are served straight from src/static
    (wrangler.jsonc "assets"), not by FastAPI, so their caching comes from
    the _headers file. Vite copies it there from frontend/public/."""
    rules = (SRC / "static" / "_headers").read_text(encoding="utf-8").splitlines()
    assets = rules.index("/assets/*")
    assert rules[assets + 1].strip() == "Cache-Control: public, max-age=31536000, immutable"


def test_app_starts_without_randomness(tmp_path):
    """Workers forbid randomness while the code loads (it would be frozen
    into the start-up snapshot and shared by every copy of the Worker).
    Load the app with randomness switched off, with no SECRET_KEY and no
    .secret_key file, as on a Worker.

    The libraries are loaded first: locally, fastapi[standard] brings an
    optional telemetry module (not on the Worker) that uses randomness."""
    code = (
        "import os, random, fastapi, fastapi.security, fastapi.staticfiles, jwt, sqlmodel\n"
        "def no_randomness(n): raise OSError('Randomness is not allowed while a Worker is starting')\n"
        "os.urandom = random._urandom = no_randomness\n"
        "os.environ.pop('SECRET_KEY', None)\n"
        "import sys; sys.path.insert(0, sys.argv[1])\n"
        "import main; print('started')\n"
    )
    result = subprocess.run(
        [sys.executable, "-I", "-c", code, str(SRC)], cwd=tmp_path, capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "started"
    assert not (tmp_path / ".secret_key").exists()
