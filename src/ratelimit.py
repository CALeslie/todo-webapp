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

Two requests checked at the very same moment can both get through before
either failure is recorded, so a determined guesser may get one or two
extra tries. That's fine for slowing guessing down.
"""

import json
import math
import time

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
            minutes = max(1, math.ceil(wait / 60))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Too many failed attempts. Try again in {minutes} minute{'s' if minutes != 1 else ''}.",
                headers={"Retry-After": str(math.ceil(wait))},
            )

    async def failed(self, db: Database, address: str, username: str) -> None:
        """Remember a failure, and forget the ones that no longer count."""
        now = self._clock()
        await db.batch([
            ("DELETE FROM login_failure WHERE failed_at <= ?", (now - WINDOW_SECONDS,)),
            *(("INSERT INTO login_failure (key, failed_at) VALUES (?, ?)", (key, now))
              for key, _ in self._keys(address, username)),
        ])

    async def succeeded(self, db: Database, address: str, username: str) -> None:
        account_key, _ = self._keys(address, username)[0]
        await db.run("DELETE FROM login_failure WHERE key = ?", account_key)


login_limiter = LoginLimiter()
