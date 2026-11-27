"""A stand-in for a Cloudflare D1 binding (`env.DB`), backed by sqlite3.

On a Worker, the app doesn't see D1's raw JavaScript object. Cloudflare's
Python SDK (the `workers` package) wraps every binding in `env`, and the
wrapper converts in both directions:

- Python values going in become JavaScript ones: None becomes null, and a
  Python list of statements becomes a JavaScript array.
- Results coming back become Python dicts and lists, with null as None.

So this stand-in takes and returns plain Python values, the way the wrapped
binding does:

    binding.prepare(sql).bind(*params)    -> a statement
    await statement.all()                 -> {"results": [row, ...], "success": True, "meta": {...}}
    await statement.first()               -> a row dict, or None
    await statement.run()                 -> {"success": True, "meta": {"last_row_id": ..., "changes": ...}}
    await binding.batch([statement, ...]) -> a list of run() results; all or nothing

It checks the Python side of src/database.py's D1Database. It can't check
the real runtime; running the Worker (`uv run pywrangler dev`) does that.
"""

import sqlite3

# Real D1 refuses any single query that binds more than 100 values (the ?
# marks), even though local SQLite allows thousands. The stand-in enforces
# the same limit, so a query that would fail on Cloudflare fails here too.
# See https://developers.cloudflare.com/d1/platform/limits/
MAX_BOUND_PARAMETERS = 100


class _Statement:
    def __init__(self, conn: sqlite3.Connection, sql: str, params: tuple = ()):
        self._conn, self.sql, self.params = conn, sql, params

    def bind(self, *params):
        return _Statement(self._conn, self.sql, params)

    def _execute(self):
        if len(self.params) > MAX_BOUND_PARAMETERS:
            # Roughly the error D1 itself gives for this.
            raise sqlite3.OperationalError(f"D1_ERROR: too many SQL variables ({len(self.params)} bound)")
        return self._conn.execute(self.sql, self.params)

    @staticmethod
    def _run_result(cursor):
        return {"success": True, "meta": {"last_row_id": cursor.lastrowid, "changes": cursor.rowcount}}

    async def all(self):
        with self._conn:
            cursor = self._execute()
            rows = [dict(row) for row in cursor.fetchall()]
        return {"results": rows, "success": True, "meta": {"changes": cursor.rowcount}}

    async def first(self):
        with self._conn:
            row = self._execute().fetchone()
        return None if row is None else dict(row)

    async def run(self):
        with self._conn:
            return self._run_result(self._execute())


class FakeD1Binding:
    def __init__(self, conn: sqlite3.Connection):
        conn.row_factory = sqlite3.Row
        self._conn = conn

    def prepare(self, sql: str) -> _Statement:
        return _Statement(self._conn, sql)

    async def batch(self, statements: list):
        if not isinstance(statements, list) or not all(isinstance(s, _Statement) for s in statements):
            raise TypeError("batch() takes a Python list of prepared statements")
        results = []
        with self._conn:  # one transaction: commits at the end, rolls back on an error
            for statement in statements:
                results.append(statement._run_result(statement._execute()))
        return results
