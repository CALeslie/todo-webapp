"""Slow down password guessing.

Every failed login (or failed account deletion) is remembered for a while.
Too many failures and further attempts get **429 Too Many Requests** until
the oldest failures expire, even if the password is right. Two limits:

- per username + address: stops someone hammering one account,
- per address: stops one machine trying many accounts.

A successful login clears that username + address count, so a person who
mistypes a few times and then gets it right starts fresh.

The failures are kept in the database (the login_failure table, see
migrations/0002_login_failures.sql), not in memory. A Cloudflare Worker
runs as many separate copies that share no memory and can be stopped at
any moment, so counts kept in memory would be split between copies and
forgotten early. Every copy sees the same table.

Requests sent at the same moment
--------------------------------
Checking a password is slow on purpose (see passwords.py). If we looked at
the count, then checked the password, and only then wrote the failure down,
a guesser could send 60 guesses at once: all 60 would look at the count
before any of them had written anything, and all 60 would get a real check.

So each attempt is written down *first*, as if it had failed, before the
password is checked (see `attempt`). Then it counts the rows written before
its own, including those of attempts still running. Only the first 5 (or
30) get through. The rest take their rows back out and get 429, so the
limit holds however many requests arrive together. If the password turns
out to be right, `succeeded` removes the rows again.

Attempts refused with 429 are not remembered, so retrying while blocked
doesn't push the end of the block further away.
"""

import json
import math
import time
from dataclasses import dataclass

from fastapi import HTTPException, Request, status

from src.database import Database

WINDOW_SECONDS = 15 * 60          # failures count for 15 minutes
MAX_PER_ACCOUNT = 5               # failures per username + address
MAX_PER_ADDRESS = 30              # failures per address, across all usernames


def client_address(request: Request) -> str:
    """The address of the person making the request.

    On a Cloudflare Worker, the app isn't told who connected; Cloudflare puts
    the visitor's address in the CF-Connecting-IP header instead (and
    replaces any copy the visitor sent, so it can't be faked). Anywhere else
    that header could be made up by anyone, so it's ignored."""
    if request.scope.get("env") is not None:
        if address := request.headers.get("cf-connecting-ip"):
            return address
    return request.client.host if request.client else "unknown"


@dataclass
class Attempt:
    """One login attempt that `LoginLimiter.attempt` let through: which
    account it was for, and the ids of the rows it wrote."""
    account_key: str
    row_ids: list[int]


class LoginLimiter:
    def __init__(self, clock=time.time):
        # Real time (seconds since 1970), not time.monotonic(): the times are
        # stored, and compared by other copies of the Worker.
        self._clock = clock

    @staticmethod
    def _keys(address: str, username: str) -> list[tuple[str, int]]:
        # JSON, so no address or username can be mistaken for another one
        # (with plain spaces, "1.2.3.4 a" + "b" would match "1.2.3.4" + "a b").
        return [(json.dumps(["account", address, username.lower()]), MAX_PER_ACCOUNT),
                (json.dumps(["address", address]), MAX_PER_ADDRESS)]

    async def _wait(self, db: Database, now: float, address: str, username: str,
                    before_row: list[int] | None = None) -> float:
        """How many seconds until another attempt is allowed (0 if it is now).

        With `before_row` (one row id per key), only rows written before
        those count: the attempts that got in ahead of this one."""
        wait = 0.0
        for i, (key, limit) in enumerate(self._keys(address, username)):
            # The `limit` most recent failures in the window. If there are
            # that many, attempts are allowed again once the oldest expires.
            sql = "SELECT failed_at FROM login_failure WHERE key = ? AND failed_at > ?"
            params = [key, now - WINDOW_SECONDS]
            if before_row is not None:
                # rowid is the number SQLite gives every row. Each new row
                # gets a bigger one than any row already there, so it tells
                # us which attempt was written first.
                sql += " AND rowid < ?"
                params.append(before_row[i])
            recent = await db.all(sql + " ORDER BY failed_at DESC LIMIT ?", *params, limit)
            if len(recent) >= limit:
                wait = max(wait, WINDOW_SECONDS - (now - recent[-1]["failed_at"]))
        return wait

    @staticmethod
    def _too_many(wait: float) -> HTTPException:
        minutes = max(1, math.ceil(wait / 60))
        return HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many failed attempts. Try again in {minutes} minute{'s' if minutes != 1 else ''}.",
            headers={"Retry-After": str(math.ceil(wait))},
        )

    async def check(self, db: Database, address: str, username: str) -> None:
        """Reply 429 if this address/username has failed too often lately."""
        wait = await self._wait(db, self._clock(), address, username)
        if wait > 0:
            raise self._too_many(wait)

    async def attempt(self, db: Database, address: str, username: str) -> Attempt:
        """Call this before checking a password. Replies 429 if there have
        been too many failures lately. Otherwise writes this attempt down as
        a failure, and returns it: pass it to `succeeded` if the password was
        right. If the password was wrong, there's nothing more to do.

        See "Requests sent at the same moment" at the top of this file."""
        # Already blocked: refuse without writing anything, so the block
        # isn't made any longer.
        await self.check(db, address, username)

        now = self._clock()
        keys = self._keys(address, username)
        # Forget the failures that no longer count, then write this attempt.
        await db.run("DELETE FROM login_failure WHERE failed_at <= ?", now - WINDOW_SECONDS)
        row_ids = [await db.run("INSERT INTO login_failure (key, failed_at) VALUES (?, ?)", key, now)
                   for key, _ in keys]
        attempt = Attempt(account_key=keys[0][0], row_ids=row_ids)

        # Other attempts may have been written between our check and our
        # insert. Count our row and every row written before it: if that's
        # more than the limit, we're one too many. Later rows don't count
        # against us, so exactly `limit` attempts get through.
        for (key, limit), row_id in zip(keys, row_ids):
            row = await db.first(
                "SELECT COUNT(*) AS n FROM login_failure WHERE key = ? AND failed_at > ? AND rowid <= ?",
                key, now - WINDOW_SECONDS, row_id,
            )
            if row["n"] > limit:
                await self._forget(db, attempt)  # refused attempts aren't kept
                wait = await self._wait(db, now, address, username, before_row=row_ids)
                raise self._too_many(wait or WINDOW_SECONDS)
        return attempt

    @staticmethod
    async def _forget(db: Database, attempt: Attempt) -> None:
        await db.batch([("DELETE FROM login_failure WHERE rowid = ?", (row_id,))
                        for row_id in attempt.row_ids])

    async def succeeded(self, db: Database, attempt: Attempt) -> None:
        """The password was right: clear the username + address count, and
        take back this attempt's per-address row too (it wasn't a failure).
        Earlier failures from this address, for any username, still count."""
        await db.batch([
            ("DELETE FROM login_failure WHERE key = ?", (attempt.account_key,)),
            *(("DELETE FROM login_failure WHERE rowid = ?", (row_id,)) for row_id in attempt.row_ids),
        ])


login_limiter = LoginLimiter()
