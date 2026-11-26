"""Slow down password guessing.

Every failed login (or failed account deletion) is remembered for a while.
Too many failures and further attempts get **429 Too Many Requests** until
the oldest failures expire, even if the password is right. Two limits:

- per username + address: stops someone hammering one account,
- per address: stops one machine trying many accounts.

A successful login clears that username + address count, so a person who
mistypes a few times and then gets it right starts fresh.

This is kept in memory, so it resets when the server restarts and only
works for a single server process. A bigger deployment would keep these
counts somewhere shared, such as Redis.
"""

import math
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, status

WINDOW_SECONDS = 15 * 60          # failures count for 15 minutes
MAX_PER_ACCOUNT = 5               # failures per username + address
MAX_PER_ADDRESS = 30              # failures per address, across all usernames


class LoginLimiter:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._failures: dict[tuple, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()  # FastAPI may handle requests on several threads

    def _keys(self, address: str, username: str) -> list[tuple[tuple, int]]:
        return [(("account", address, username.lower()), MAX_PER_ACCOUNT),
                (("address", address), MAX_PER_ADDRESS)]

    def _prune(self, key: tuple, now: float) -> deque[float]:
        times = self._failures[key]
        while times and now - times[0] >= WINDOW_SECONDS:
            times.popleft()
        if not times:
            del self._failures[key]  # don't keep empty entries forever
            return deque()
        return times

    def check(self, address: str, username: str) -> None:
        """Reply 429 if this address/username has failed too often lately."""
        now = self._clock()
        with self._lock:
            wait = 0.0
            for key, limit in self._keys(address, username):
                times = self._prune(key, now)
                if len(times) >= limit:
                    # Allowed again once the oldest failure that counts expires.
                    wait = max(wait, WINDOW_SECONDS - (now - times[-limit]))
        if wait > 0:
            minutes = max(1, math.ceil(wait / 60))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Too many failed attempts. Try again in {minutes} minute{'s' if minutes != 1 else ''}.",
                headers={"Retry-After": str(math.ceil(wait))},
            )

    def failed(self, address: str, username: str) -> None:
        now = self._clock()
        with self._lock:
            for key, _ in self._keys(address, username):
                self._failures[key].append(now)

    def succeeded(self, address: str, username: str) -> None:
        with self._lock:
            self._failures.pop(("account", address, username.lower()), None)

    def reset(self) -> None:
        """Forget everything (used by the tests)."""
        with self._lock:
            self._failures.clear()


login_limiter = LoginLimiter()
