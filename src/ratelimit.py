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

Two requests checked at the very same moment can both get through before
either is recorded, so a determined guesser may get one or two extra
tries. That's fine for slowing things down.

About the table's name: login_failure was made for failed logins, and now
also holds registration attempts (keys starting with "register"). It's
still just "something this address did, and when", so it's reused rather
than renamed: renaming a table on the live D1 database would need a
migration and change nothing about how the app behaves.
"""

import json
import math
import time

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

    async def check(self, db: Database, address: str, username: str) -> None:
        """Reply 429 if this address/username has failed too often lately."""
        now = self._clock()
        wait = 0.0
        for key, limit in self._keys(address, username):
            # The `limit` most recent failures in the window. If there are
            # that many, attempts are allowed again once the oldest expires.
            recent = await db.all(
                "SELECT failed_at FROM login_failure WHERE key = ? AND failed_at > ?"
                " ORDER BY failed_at DESC LIMIT ?",
                key, now - WINDOW_SECONDS, limit,
            )
            if len(recent) >= limit:
                wait = max(wait, WINDOW_SECONDS - (now - recent[-1]["failed_at"]))
        if wait > 0:
            raise too_many("Too many failed attempts.", wait)

    async def failed(self, db: Database, address: str, username: str) -> None:
        """Remember a failure, and forget the ones that no longer count."""
        now = self._clock()
        await db.batch([
            ("DELETE FROM login_failure WHERE failed_at <= ?", (now - KEEP_SECONDS,)),
            *(("INSERT INTO login_failure (key, failed_at) VALUES (?, ?)", (key, now))
              for key, _ in self._keys(address, username)),
        ])

    async def succeeded(self, db: Database, address: str, username: str) -> None:
        account_key, _ = self._keys(address, username)[0]
        await db.run("DELETE FROM login_failure WHERE key = ?", account_key)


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
        recent = await db.all(
            "SELECT failed_at FROM login_failure WHERE key = ? AND failed_at > ?"
            " ORDER BY failed_at DESC LIMIT ?",
            key, now - REGISTER_WINDOW_SECONDS, MAX_REGISTRATIONS,
        )
        if len(recent) >= MAX_REGISTRATIONS:
            # Allowed again once the oldest attempt that counts expires.
            wait = REGISTER_WINDOW_SECONDS - (now - recent[-1]["failed_at"])
            raise too_many("Too many new accounts from your address.", wait)
        await db.batch([
            ("DELETE FROM login_failure WHERE failed_at <= ?", (now - KEEP_SECONDS,)),
            ("INSERT INTO login_failure (key, failed_at) VALUES (?, ?)", (key, now)),
        ])


register_limiter = RegisterLimiter()
