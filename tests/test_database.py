"""Tests for the database layer (src/database.py): both backends, value
conversion, and migrations."""

import asyncio
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from src.database import MIGRATIONS_DIR, D1Database, SQLiteDatabase, apply_migrations, from_db_datetime, to_db
from tests.fake_d1 import FakeD1Binding


def run(coroutine):
    return asyncio.run(coroutine)


def make_sqlite():
    db = SQLiteDatabase(":memory:")
    apply_migrations(db)
    return db


def make_d1():
    # The stand-in shares one in-memory database with an SQLiteDatabase that
    # has the migrations applied.
    local = make_sqlite()
    return D1Database(FakeD1Binding(local.connection))


@pytest.fixture(params=["sqlite", "d1"])
def db(request):
    return make_sqlite() if request.param == "sqlite" else make_d1()


def table_names(conn):
    return {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


# --- Migrations -----------------------------------------------------------------


ALL_MIGRATIONS = ["0001_initial.sql", "0002_login_failures.sql", "0003_username_nocase.sql"]


def test_migrations_create_tables_once():
    db = SQLiteDatabase(":memory:")
    assert apply_migrations(db) == ALL_MIGRATIONS
    assert apply_migrations(db) == []
    assert {"user", "todo", "notice", "login_failure", "d1_migrations"} <= table_names(db.connection)


# How SQLModel made todos.db: the first tables, then columns added later.
OLD_SQLMODEL_SCHEMA = """
CREATE TABLE user (
	id INTEGER NOT NULL,
	username VARCHAR(50) NOT NULL,
	hashed_password VARCHAR NOT NULL, is_admin BOOLEAN NOT NULL DEFAULT 0, public_ban_until DATETIME,
	token_salt VARCHAR NOT NULL DEFAULT '',
	PRIMARY KEY (id)
);
CREATE UNIQUE INDEX ix_user_username ON user (username);
CREATE TABLE todo (
	title VARCHAR(200) NOT NULL,
	description VARCHAR,
	done BOOLEAN NOT NULL,
	id INTEGER NOT NULL, user_id INTEGER REFERENCES user (id), position INTEGER NOT NULL DEFAULT 0,
	latitude FLOAT, longitude FLOAT, due_at DATETIME, is_public BOOLEAN NOT NULL DEFAULT 0,
	PRIMARY KEY (id)
);
CREATE INDEX ix_todo_user_id ON todo (user_id);
"""


def test_existing_sqlmodel_database_opens_intact(tmp_path):
    path = tmp_path / "todos.db"
    with sqlite3.connect(path) as conn:
        conn.executescript(OLD_SQLMODEL_SCHEMA)
        conn.execute("INSERT INTO user (id, username, hashed_password, token_salt) VALUES (1, 'ada', 'h', 'abc')")
        conn.execute(
            "INSERT INTO todo (id, title, done, user_id, position, latitude, longitude, due_at, is_public)"
            " VALUES (7, 'Old one', 0, 1, 3, 51.5, -0.1, '2026-12-01 19:00:00.000000', 1)"
        )
    conn.close()

    db = SQLiteDatabase(path)
    assert apply_migrations(db) == ALL_MIGRATIONS
    row = run(db.first("SELECT * FROM todo"))
    assert row == {
        "title": "Old one", "description": None, "done": 0, "id": 7, "user_id": 1, "position": 3,
        "latitude": 51.5, "longitude": -0.1, "due_at": "2026-12-01 19:00:00.000000", "is_public": 1,
    }
    assert from_db_datetime(row["due_at"]) == datetime(2026, 12, 1, 19, tzinfo=timezone.utc)
    assert run(db.first("SELECT username FROM user")) == {"username": "ada"}
    db.close()


def test_usernames_are_unique_ignoring_case():
    db = make_sqlite()
    run(db.run("INSERT INTO user (username, hashed_password, token_salt) VALUES ('Ada', 'h', 's')"))
    with pytest.raises(sqlite3.IntegrityError):
        run(db.run("INSERT INTO user (username, hashed_password, token_salt) VALUES ('ada', 'h', 's')"))
    db.close()


def test_case_clash_stops_the_nocase_migration_and_changes_nothing(tmp_path):
    # A database from before 0003, holding two names that differ only in case.
    for name in ALL_MIGRATIONS[:2]:
        shutil.copy(MIGRATIONS_DIR / name, tmp_path / name)
    db = SQLiteDatabase(":memory:")
    apply_migrations(db, tmp_path)
    run(db.run("INSERT INTO user (username, hashed_password, token_salt) VALUES ('Alice', 'h', 's'), ('alice', 'h', 's')"))

    with pytest.raises(sqlite3.IntegrityError):
        apply_migrations(db)

    assert not db.connection.in_transaction
    indexes = {row["name"] for row in run(db.all("SELECT name FROM sqlite_master WHERE type = 'index'"))}
    assert "ix_user_username" in indexes and "ix_user_username_nocase" not in indexes
    assert [row["name"] for row in run(db.all("SELECT name FROM d1_migrations"))] == ALL_MIGRATIONS[:2]

    # Once one is renamed, the migration goes through.
    run(db.run("UPDATE user SET username = 'alice2' WHERE username = 'alice'"))
    assert apply_migrations(db) == ["0003_username_nocase.sql"]
    db.close()


# --- Values ---------------------------------------------------------------------


def test_to_db_converts_values():
    assert to_db(True) == 1 and to_db(False) == 0
    assert to_db(datetime(2026, 12, 1, 10, 30, tzinfo=timezone(timedelta(hours=1)))) == "2026-12-01 09:30:00.000000"
    assert to_db(datetime(2026, 12, 1, 9, 30)) == "2026-12-01 09:30:00.000000"  # no zone: already UTC
    assert to_db("x") == "x" and to_db(7) == 7 and to_db(1.5) == 1.5
    assert to_db(None) is None


def test_from_db_datetime():
    assert from_db_datetime(None) is None
    assert from_db_datetime("2026-12-01 09:30:00.000000") == datetime(2026, 12, 1, 9, 30, tzinfo=timezone.utc)


# --- Both backends --------------------------------------------------------------


def test_all_first_run(db):
    insert = "INSERT INTO user (username, hashed_password, token_salt) VALUES (?, ?, ?)"
    assert run(db.run(insert, "ada", "h", "s1")) == 1
    assert run(db.run(insert, "bob", "h", "s2")) == 2
    rows = run(db.all("SELECT id, username, is_admin FROM user ORDER BY id"))
    assert rows == [{"id": 1, "username": "ada", "is_admin": 0}, {"id": 2, "username": "bob", "is_admin": 0}]
    assert run(db.first("SELECT * FROM user WHERE username = ?", "nobody")) is None
    assert run(db.first("SELECT username FROM user WHERE id = ?", 2)) == {"username": "bob"}


def test_run_converts_parameters(db):
    due = datetime(2026, 12, 1, 10, 30, tzinfo=timezone(timedelta(hours=1)))
    run(db.run("INSERT INTO todo (title, done, due_at) VALUES (?, ?, ?)", "x", True, due))
    assert run(db.first("SELECT done, due_at FROM todo")) == {"done": 1, "due_at": "2026-12-01 09:30:00.000000"}


def test_batch_is_all_or_nothing(db):
    insert = "INSERT INTO user (username, hashed_password, token_salt) VALUES (?, ?, ?)"
    with pytest.raises(Exception):
        run(db.batch([(insert, ("ada", "h", "s1")), (insert, ("ada", "h", "s2"))]))  # same username twice
    assert run(db.all("SELECT * FROM user")) == []


def test_batch_runs_every_statement(db):
    insert = "INSERT INTO user (username, hashed_password, token_salt) VALUES (?, ?, ?)"
    run(db.batch([(insert, ("ada", "h", "s1")), (insert, ("bob", "h", "s2")), ("DELETE FROM user WHERE username = ?", ("ada",))]))
    assert run(db.all("SELECT username FROM user")) == [{"username": "bob"}]


def test_d1_refuses_more_than_100_bound_values():
    """Like real D1: one query may bind at most 100 values."""
    db = make_d1()

    def marks(n):  # "?, ?, ..." with n question marks
        return ", ".join("?" for _ in range(n))

    assert run(db.all(f"SELECT 1 WHERE -1 IN ({marks(100)})", *range(100))) == []  # 100 is fine
    with pytest.raises(sqlite3.OperationalError, match="too many SQL variables"):
        run(db.all(f"SELECT 1 WHERE -1 IN ({marks(101)})", *range(101)))


def test_d1_sends_none_as_null():
    db = make_d1()
    run(db.run("INSERT INTO todo (title, done, due_at) VALUES (?, ?, ?)", "x", False, None))
    assert run(db.first("SELECT due_at FROM todo")) == {"due_at": None}
    run(db.batch([("UPDATE todo SET description = ?", (None,))]))
    assert run(db.first("SELECT description FROM todo")) == {"description": None}
