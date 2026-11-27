"""Slow down password guessing, and mass account creation.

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

Registrations are limited too (see RegisterLimiter below): each new account
costs a slow password hash and a database write, and without a limit a
script could make thousands of accounts, or a user banned from public pins
could just make a new one.

About the table's name: login_failure was made for failed logins, and now
also holds registration attempts (keys starting with "register"). It's
still just "something this address did, and when", so it's reused rather
than renamed: renaming a table on the live D1 database would need a
migration and change nothing about how the app behaves.

Requests sent at the same moment
--------------------------------
Checking a password is slow on purpose (see passwords.py). If we looked at
the count, then checked the password, and only then wrote the failure down,
a guesser could send 60 guesses at once: all 60 would look at the count
before any of them had written anything, and all 60 would get a real check.

So each login attempt is written down *first*, as if it had failed, before
the password is checked (see `LoginLimiter.attempt`). Then it counts the
rows written before its own, including those of attempts still running.
Only the first 5 (or 30) get through. The rest take their rows back out and
get 429, so the limit holds however many requests arrive together. If the
password turns out to be right, `succeeded` removes the rows again.
Registrations work the same way (see `RegisterLimiter.attempt`).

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

REGISTER_WINDOW_SECONDS = 60 * 60  # registration attempts count for an hour
MAX_REGISTRATIONS = 5              # registration attempts per address

# How long rows are kept before being deleted. Both limiters share one table
# and either may do the cleaning, so it has to be the LONGER window: deleting
# after 15 minutes would forget registrations that should still count for an
# hour. (Failed logins just stay a little longer than needed, which is
# harmless: the checks only look at rows inside their own window.)
KEEP_SECONDS = max(WINDOW_SECONDS, REGISTER_WINDOW_SECONDS)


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


def too_many(message: str, wait: float) -> HTTPException:
    """A 429 reply saying how long to wait, in words and in the Retry-After
    header (seconds), which programs can read."""
    minutes = max(1, math.ceil(wait / 60))
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=f"{message} Try again in {minutes} minute{'s' if minutes != 1 else ''}.",
        headers={"Retry-After": str(math.ceil(wait))},
    )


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

    async def check(self, db: Database, address: str, username: str) -> None:
        """Reply 429 if this address/username has failed too often lately."""
        wait = await self._wait(db, self._clock(), address, username)
        if wait > 0:
            raise too_many("Too many failed attempts.", wait)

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
        # Forget the rows that no longer count (KEEP_SECONDS, not
        # WINDOW_SECONDS: registrations in the same table count for an hour),
        # then write this attempt.
        await db.run("DELETE FROM login_failure WHERE failed_at <= ?", now - KEEP_SECONDS)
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
                raise too_many("Too many failed attempts.", wait or WINDOW_SECONDS)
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


class RegisterLimiter:
    """At most MAX_REGISTRATIONS registration attempts per address per hour.

    Every attempt that gets past the limit counts, whether it then makes an
    account or not (a taken username still costs a database lookup, and
    counting only successes would let a script probe usernames for free).
    Attempts refused with 429 aren't counted, so retrying while blocked
    doesn't make the wait longer.

    5 an hour is plenty for a family sharing one home address, but a script
    can only make 120 accounts a day from one address instead of thousands."""

    def __init__(self, clock=time.time):
        self._clock = clock

    @staticmethod
    def _key(address: str) -> str:
        return json.dumps(["register", address])

    async def attempt(self, db: Database, address: str) -> None:
        """Reply 429 if this address has registered too often lately;
        otherwise count this attempt. Call it BEFORE hashing the password,
        so a blocked attempt costs almost nothing."""
        now = self._clock()
        key = self._key(address)

        # Already blocked: refuse without writing anything, so the block
        # isn't made any longer.
        wait = await self._wait(db, now, key)
        if wait > 0:
            raise too_many("Too many new accounts from your address.", wait)

        # Write this attempt down first, then count it together with every
        # attempt written before it, the same way LoginLimiter.attempt does
        # (see "Requests sent at the same moment" at the top of this file).
        await db.run("DELETE FROM login_failure WHERE failed_at <= ?", now - KEEP_SECONDS)
        row_id = await db.run("INSERT INTO login_failure (key, failed_at) VALUES (?, ?)", key, now)
        row = await db.first(
            "SELECT COUNT(*) AS n FROM login_failure WHERE key = ? AND failed_at > ? AND rowid <= ?",
            key, now - REGISTER_WINDOW_SECONDS, row_id,
        )
        if row["n"] > MAX_REGISTRATIONS:
            # One too many: take this attempt back out (refused attempts
            # aren't kept) and say when the attempts ahead of it expire.
            await db.run("DELETE FROM login_failure WHERE rowid = ?", row_id)
            wait = await self._wait(db, now, key, before_row=row_id)
            raise too_many("Too many new accounts from your address.", wait or REGISTER_WINDOW_SECONDS)

    @staticmethod
    async def _wait(db: Database, now: float, key: str, before_row: int | None = None) -> float:
        """Seconds until this address may register again (0 if it may now).
        With `before_row`, only attempts written before that row count."""
        sql = "SELECT failed_at FROM login_failure WHERE key = ? AND failed_at > ?"
        params = [key, now - REGISTER_WINDOW_SECONDS]
        if before_row is not None:
            sql += " AND rowid < ?"
            params.append(before_row)
        recent = await db.all(sql + " ORDER BY failed_at DESC LIMIT ?", *params, MAX_REGISTRATIONS)
        if len(recent) < MAX_REGISTRATIONS:
            return 0.0
        # Allowed again once the oldest attempt that counts expires.
        return REGISTER_WINDOW_SECONDS - (now - recent[-1]["failed_at"])


register_limiter = RegisterLimiter()
