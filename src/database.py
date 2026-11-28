"""The database: SQLite on your computer, Cloudflare D1 on a Worker.

Both are SQLite underneath, so the app sends them the same SQL. They differ
in how you reach them, so each has a small class here with the same four
async methods:

    rows = await db.all("SELECT * FROM todo WHERE user_id = ?", user.id)    # every row, as dicts
    row = await db.first("SELECT * FROM todo WHERE id = ?", todo_id)        # one row, or None
    new_id = await db.run("INSERT INTO todo (title) VALUES (?)", "Milk")    # a change; the new row's id
    await db.batch([(sql, params), (sql, params)])                          # several changes, all or nothing

Values always go in through `?` placeholders, never pasted into the SQL, so
text like "'); DROP TABLE todo; --" is stored as plain text.

Endpoints get a database with a `db: DbDep` parameter (see `get_db`).

The tables are defined by the SQL files in migrations/. Locally they're
applied the first time the app opens todos.db; on Cloudflare,
`npx wrangler d1 migrations apply` applies them.
"""

from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Protocol

from fastapi import Depends, Request

from src.models import as_utc

if TYPE_CHECKING:
    import sqlite3

LOCAL_DATABASE = "todos.db"  # created in the folder you start the server from
MIGRATIONS_DIR = Path(__file__).parent.parent / "migrations"

# How dates and times are stored: UTC, as text. It's the format SQLModel
# used, so a todos.db made before the move to D1 reads back the same.
DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S.%f"


def to_db(value: Any) -> Any:
    """Turn a Python value into one SQLite and D1 store as-is: booleans
    become 1/0 and date-times become UTC text."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, datetime):
        return as_utc(value).strftime(DATETIME_FORMAT)
    return value


def from_db_datetime(value: str | datetime | None) -> datetime | None:
    """Turn a stored date-time back into a Python one, in UTC."""
    if value is None or isinstance(value, datetime):
        return as_utc(value)
    return as_utc(datetime.fromisoformat(value))


class Database(Protocol):
    async def all(self, sql: str, *params: Any) -> list[dict]: ...
    async def first(self, sql: str, *params: Any) -> dict | None: ...
    async def run(self, sql: str, *params: Any) -> int | None: ...
    async def batch(self, statements: list[tuple[str, tuple]]) -> None: ...


class SQLiteDatabase:
    """A SQLite file (or ":memory:") through Python's sqlite3 module.

    sqlite3 calls are quick and block for a moment, so they run directly
    rather than in a thread. `with self.connection:` commits at the end of
    the block, or rolls back if something in it fails."""

    def __init__(self, path: str | Path):
        # Imported here, not at the top: a Worker only uses D1, and its Python
        # (Pyodide) doesn't always include sqlite3.
        import sqlite3

        # check_same_thread=False: FastAPI may finish a request on another thread.
        self.connection = sqlite3.connect(path, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row

    def close(self) -> None:
        self.connection.close()

    def _execute(self, sql: str, params: tuple) -> "sqlite3.Cursor":
        return self.connection.execute(sql, tuple(to_db(value) for value in params))

    async def all(self, sql: str, *params: Any) -> list[dict]:
        with self.connection:
            return [dict(row) for row in self._execute(sql, params).fetchall()]

    async def first(self, sql: str, *params: Any) -> dict | None:
        with self.connection:
            row = self._execute(sql, params).fetchone()
        return None if row is None else dict(row)

    async def run(self, sql: str, *params: Any) -> int | None:
        with self.connection:
            return self._execute(sql, params).lastrowid

    async def batch(self, statements: list[tuple[str, tuple]]) -> None:
        with self.connection:  # one transaction for the lot
            for sql, params in statements:
                self._execute(sql, params)


class D1Database:
    """A Cloudflare D1 database, through the Worker's binding (env.DB).

    On a Worker, Cloudflare's Python SDK (the `workers` package) hands the
    app every binding already wrapped. The wrapper turns Python values into
    JavaScript ones on the way in (None becomes null, a list of statements
    becomes an array) and D1's results into Python dicts on the way out, so
    this class works with plain Python values. Every call is awaited."""

    def __init__(self, binding: Any):
        self._binding = binding

    def _statement(self, sql: str, params: tuple) -> Any:
        values = [to_db(value) for value in params]
        statement = self._binding.prepare(sql)
        return statement.bind(*values) if values else statement

    async def all(self, sql: str, *params: Any) -> list[dict]:
        result = await self._statement(sql, params).all()
        return [dict(row) for row in result["results"]]

    async def first(self, sql: str, *params: Any) -> dict | None:
        row = await self._statement(sql, params).first()
        return None if row is None else dict(row)

    async def run(self, sql: str, *params: Any) -> int | None:
        result = await self._statement(sql, params).run()
        return result["meta"]["last_row_id"]

    async def batch(self, statements: list[tuple[str, tuple]]) -> None:
        await self._binding.batch([self._statement(sql, params) for sql, params in statements])


# --- Migrations -------------------------------------------------------------------

# The table Wrangler uses to remember which migration files it has applied.
# Using the same one means a local database and D1 are tracked the same way.
MIGRATIONS_TABLE = """
CREATE TABLE IF NOT EXISTS d1_migrations (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT UNIQUE,
    applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
)
"""


def apply_migrations(db: SQLiteDatabase, folder: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply each migrations/*.sql file this database hasn't had yet, in
    name order. Returns the names of the files applied."""
    conn = db.connection
    conn.execute(MIGRATIONS_TABLE)
    conn.commit()
    done = {row[0] for row in conn.execute("SELECT name FROM d1_migrations")}
    applied = []
    for path in sorted(folder.glob("*.sql")):
        if path.name in done:
            continue
        name = path.name.replace("'", "''")
        # One transaction: the file's changes and the note that it was applied.
        try:
            conn.executescript(
                f"BEGIN;\n{path.read_text(encoding='utf-8')}\n"
                f"INSERT INTO d1_migrations (name) VALUES ('{name}');\nCOMMIT;"
            )
        except Exception:
            conn.rollback()  # a failed file changes nothing
            raise
        applied.append(path.name)
    return applied


# --- The dependency endpoints use ---------------------------------------------------

_local_migrated = False


async def get_db(request: Request) -> AsyncIterator[Database]:
    """Give each request a database: D1 on a Worker (its env has a DB
    binding), otherwise the local todos.db file, closed when the request is
    done. Endpoints ask for one with a `db: DbDep` parameter, and FastAPI
    calls this function for them ("dependency injection")."""
    env = request.scope.get("env")
    if env is not None and getattr(env, "DB", None) is not None:
        yield D1Database(env.DB)
        return

    global _local_migrated
    db = SQLiteDatabase(LOCAL_DATABASE)
    try:
        if not _local_migrated:
            apply_migrations(db)
            _local_migrated = True
        yield db
    finally:
        db.close()


DbDep = Annotated[Database, Depends(get_db)]

