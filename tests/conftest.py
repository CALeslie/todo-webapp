"""Fixtures shared by every test file. pytest finds this file by its name."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from src import database
from src.database import SQLiteDatabase, apply_migrations, get_db
from src.main import app
from src.ratelimit import login_limiter


@pytest.fixture(autouse=True)
def never_touch_todos_db(monkeypatch, tmp_path):
    """A safety net: if anything opens the local database file during a
    test, it's a throwaway file, never your real todos.db."""
    monkeypatch.setattr(database, "LOCAL_DATABASE", str(tmp_path / "stray.db"))


@pytest.fixture
def db():
    """A brand-new, empty database that lives only in memory, with the
    tables from migrations/. Tests that look inside the database use it
    directly, through the same methods the app uses (see run_db)."""
    database = SQLiteDatabase(":memory:")
    apply_migrations(database)
    yield database
    database.close()


def run_db(coroutine):
    """Run one database call from a (non-async) test: run_db(db.first(...))."""
    return asyncio.run(coroutine)


@pytest.fixture
def anon(db):
    """A client that is not logged in, using the test's own empty database."""

    async def get_test_db():
        yield db

    # Swap the real database dependency for the test one.
    app.dependency_overrides[get_db] = get_test_db
    login_limiter.reset()  # each test starts with no failed logins remembered
    yield TestClient(app)
    app.dependency_overrides.clear()
    login_limiter.reset()
