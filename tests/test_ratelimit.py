"""Tests for the rate limiters (src/ratelimit.py) on their own, against both
databases: failed logins and registrations. The tests in test_todos.py
check them through the API."""

import asyncio
import json

import pytest

from src.ratelimit import (
    KEEP_SECONDS,
    MAX_PER_ACCOUNT,
    MAX_PER_ADDRESS,
    MAX_REGISTRATIONS,
    REGISTER_WINDOW_SECONDS,
    WINDOW_SECONDS,
    LoginLimiter,
    RegisterLimiter,
)
from tests.test_database import make_d1, make_sqlite, run


@pytest.fixture(params=["sqlite", "d1"])
def db(request):
    return make_sqlite() if request.param == "sqlite" else make_d1()


class Clock:
    """A clock the test moves by hand."""

    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def is_blocked(limiter, db, address, username):
    try:
        run(limiter.check(db, address, username))
    except Exception as error:
        assert error.status_code == 429
        return True
    return False


def fail(limiter, db, address, username, times=1):
    """Make failed attempts. An attempt counts as a failure unless
    succeeded() is called for it, as when the password was wrong."""
    for _ in range(times):
        run(limiter.attempt(db, address, username))


def test_blocks_after_too_many_failures(db):
    limiter = LoginLimiter(clock=Clock())
    fail(limiter, db, "1.2.3.4", "alice", MAX_PER_ACCOUNT - 1)
    assert not is_blocked(limiter, db, "1.2.3.4", "alice")
    fail(limiter, db, "1.2.3.4", "alice")
    assert is_blocked(limiter, db, "1.2.3.4", "alice")
    assert is_blocked(limiter, db, "1.2.3.4", "ALICE")  # usernames match whatever the case
    assert not is_blocked(limiter, db, "5.6.7.8", "alice")  # a different address isn't blocked


def test_failures_are_shared_by_every_copy_of_the_worker(db):
    """Each copy of a Worker has its own memory. The count has to live in
    the database, so failures made through one copy block the others."""
    clock = Clock()
    first, second = LoginLimiter(clock=clock), LoginLimiter(clock=clock)
    fail(first, db, "1.2.3.4", "alice", MAX_PER_ACCOUNT)
    assert is_blocked(second, db, "1.2.3.4", "alice")


def test_blocks_expire(db):
    clock = Clock()
    limiter = LoginLimiter(clock=clock)
    fail(limiter, db, "1.2.3.4", "alice", MAX_PER_ACCOUNT)
    clock.now += WINDOW_SECONDS - 1
    assert is_blocked(limiter, db, "1.2.3.4", "alice")
    clock.now += 1
    assert not is_blocked(limiter, db, "1.2.3.4", "alice")


def test_the_window_slides(db):
    """Blocked until the oldest failure that counts expires, not all of them."""
    clock = Clock()
    limiter = LoginLimiter(clock=clock)
    fail(limiter, db, "1.2.3.4", "alice")           # at 0 minutes
    clock.now += 600
    fail(limiter, db, "1.2.3.4", "alice", MAX_PER_ACCOUNT - 1)  # at 10 minutes
    clock.now += 300                                 # 15 minutes: the first one expires
    assert not is_blocked(limiter, db, "1.2.3.4", "alice")
    fail(limiter, db, "1.2.3.4", "alice")
    assert is_blocked(limiter, db, "1.2.3.4", "alice")


def test_retry_after_says_when_the_block_ends(db):
    clock = Clock()
    limiter = LoginLimiter(clock=clock)
    fail(limiter, db, "1.2.3.4", "alice", MAX_PER_ACCOUNT)
    clock.now += 60
    with pytest.raises(Exception) as blocked:
        run(limiter.check(db, "1.2.3.4", "alice"))
    assert blocked.value.headers["Retry-After"] == str(WINDOW_SECONDS - 60)
    assert "Try again in 14 minutes" in blocked.value.detail


def test_one_address_cant_try_many_accounts(db):
    limiter = LoginLimiter(clock=Clock())
    for i in range(MAX_PER_ADDRESS):
        fail(limiter, db, "1.2.3.4", f"user{i}")
    assert is_blocked(limiter, db, "1.2.3.4", "someone-new")
    assert not is_blocked(limiter, db, "5.6.7.8", "someone-new")


def test_success_clears_only_that_account(db):
    limiter = LoginLimiter(clock=Clock())
    fail(limiter, db, "1.2.3.4", "alice", MAX_PER_ACCOUNT - 1)
    fail(limiter, db, "1.2.3.4", "bob", MAX_PER_ACCOUNT)
    attempt = run(limiter.attempt(db, "1.2.3.4", "alice"))  # the right password, this time
    run(limiter.succeeded(db, attempt))
    assert not is_blocked(limiter, db, "1.2.3.4", "alice")
    assert is_blocked(limiter, db, "1.2.3.4", "bob")


def test_usernames_cant_be_mixed_up_with_addresses(db):
    """The stored keys can't collide, whatever characters a name contains."""
    limiter = LoginLimiter(clock=Clock())
    fail(limiter, db, "1.2.3.4", "a b", MAX_PER_ACCOUNT)
    assert not is_blocked(limiter, db, "1.2.3.4 a", "b")


class Interleaved:
    """Wraps a database so that every call lets other tasks run first, the
    way every D1 call on a Worker waits for an answer. Without this the
    test databases answer at once, and tasks never get the chance to overlap."""

    def __init__(self, db):
        self._db = db

    def __getattr__(self, name):
        method = getattr(self._db, name)

        async def call(*args):
            await asyncio.sleep(0)  # let the other attempts go first
            return await method(*args)

        return call


def attempt_all_at_once(limiter, db, address, username, times):
    """Start `times` attempts together. Returns how many were let through."""

    async def one():
        try:
            await limiter.attempt(db, address, username)
        except Exception as error:
            assert error.status_code == 429
            return False
        return True

    async def all_of_them():
        return await asyncio.gather(*(one() for _ in range(times)))

    return run(all_of_them()).count(True)


def account_rows(db, address, username):
    key = json.dumps(["account", address, username])
    return len(run(db.all("SELECT * FROM login_failure WHERE key = ?", key)))


def test_attempts_at_the_same_moment_cant_get_round_the_limit(db):
    limiter = LoginLimiter(clock=Clock())
    let_through = attempt_all_at_once(limiter, Interleaved(db), "1.2.3.4", "alice", 20)
    assert let_through == MAX_PER_ACCOUNT
    # The refused attempts aren't kept, so they don't make the block longer.
    assert account_rows(db, "1.2.3.4", "alice") == MAX_PER_ACCOUNT


def test_the_address_limit_holds_too_at_the_same_moment(db):
    limiter = LoginLimiter(clock=Clock())

    async def many_usernames():
        async def one(i):
            try:
                await limiter.attempt(Interleaved(db), "1.2.3.4", f"user{i}")
            except Exception:
                return False
            return True
        return await asyncio.gather(*(one(i) for i in range(MAX_PER_ADDRESS + 20)))

    assert run(many_usernames()).count(True) == MAX_PER_ADDRESS


def test_blocked_attempts_are_not_recorded(db):
    """Retrying while blocked doesn't push the end of the block back."""
    clock = Clock()
    limiter = LoginLimiter(clock=clock)
    fail(limiter, db, "1.2.3.4", "alice", MAX_PER_ACCOUNT)
    clock.now += 60
    with pytest.raises(Exception) as blocked:
        run(limiter.attempt(db, "1.2.3.4", "alice"))
    assert blocked.value.status_code == 429
    assert blocked.value.headers["Retry-After"] == str(WINDOW_SECONDS - 60)
    assert account_rows(db, "1.2.3.4", "alice") == MAX_PER_ACCOUNT


def test_a_successful_attempt_leaves_no_rows(db):
    """An attempt is written down before the password is checked. If the
    password was right, both of its rows go again, so a success doesn't
    count towards the per-address limit."""
    limiter = LoginLimiter(clock=Clock())
    fail(limiter, db, "1.2.3.4", "alice", 2)
    fail(limiter, db, "1.2.3.4", "bob")
    attempt = run(limiter.attempt(db, "1.2.3.4", "alice"))
    run(limiter.succeeded(db, attempt))
    keys = [row["key"] for row in run(db.all("SELECT key FROM login_failure"))]
    assert sorted(keys) == sorted([json.dumps(["account", "1.2.3.4", "bob"])]
                                  + [json.dumps(["address", "1.2.3.4"])] * 3)


def test_expired_failures_are_deleted(db):
    """The table doesn't grow forever: old failures go when new ones arrive."""
    clock = Clock()
    limiter = LoginLimiter(clock=clock)
    fail(limiter, db, "1.2.3.4", "alice", 3)
    clock.now += KEEP_SECONDS  # the longest window of the two limiters, see KEEP_SECONDS
    fail(limiter, db, "5.6.7.8", "bob")
    rows = run(db.all("SELECT * FROM login_failure"))
    assert len(rows) == 2  # bob's account and address rows only


# --- Registrations ----------------------------------------------------------------


def register_blocked(limiter, db, address):
    """Try to register once. True if the attempt was refused with 429."""
    try:
        run(limiter.attempt(db, address))
    except Exception as error:
        assert error.status_code == 429
        return True
    return False


def test_registrations_are_limited_per_address(db):
    limiter = RegisterLimiter(clock=Clock())
    for _ in range(MAX_REGISTRATIONS):
        assert not register_blocked(limiter, db, "1.2.3.4")
    assert register_blocked(limiter, db, "1.2.3.4")
    assert not register_blocked(limiter, db, "5.6.7.8")  # a different address isn't blocked


def test_registration_block_expires(db):
    clock = Clock()
    limiter = RegisterLimiter(clock=clock)
    for _ in range(MAX_REGISTRATIONS):
        run(limiter.attempt(db, "1.2.3.4"))
    clock.now += REGISTER_WINDOW_SECONDS - 1
    assert register_blocked(limiter, db, "1.2.3.4")
    clock.now += 1
    assert not register_blocked(limiter, db, "1.2.3.4")


def test_registration_retry_after_says_when_the_block_ends(db):
    clock = Clock()
    limiter = RegisterLimiter(clock=clock)
    for _ in range(MAX_REGISTRATIONS):
        run(limiter.attempt(db, "1.2.3.4"))
    clock.now += 60
    with pytest.raises(Exception) as blocked:
        run(limiter.attempt(db, "1.2.3.4"))
    assert blocked.value.headers["Retry-After"] == str(REGISTER_WINDOW_SECONDS - 60)
    assert "Too many new accounts" in blocked.value.detail
    assert "Try again in 59 minutes" in blocked.value.detail


def test_refused_registrations_dont_extend_the_block(db):
    """Only attempts that got through are counted, so retrying while blocked
    doesn't push the end of the block further away."""
    clock = Clock()
    limiter = RegisterLimiter(clock=clock)
    for _ in range(MAX_REGISTRATIONS):
        run(limiter.attempt(db, "1.2.3.4"))
    clock.now += 600
    for _ in range(10):
        assert register_blocked(limiter, db, "1.2.3.4")
    clock.now += REGISTER_WINDOW_SECONDS - 600
    assert not register_blocked(limiter, db, "1.2.3.4")


def test_login_cleanup_keeps_recent_registrations(db):
    """Both limiters share one table. A failed login deletes old rows, but
    must not delete registrations that still count (their window is longer)."""
    clock = Clock()
    logins, registrations = LoginLimiter(clock=clock), RegisterLimiter(clock=clock)
    for _ in range(MAX_REGISTRATIONS):
        run(registrations.attempt(db, "1.2.3.4"))
    clock.now += WINDOW_SECONDS + 60   # past the login window, inside the register one
    fail(logins, db, "5.6.7.8", "bob")
    assert register_blocked(registrations, db, "1.2.3.4")


def test_old_registrations_are_deleted(db):
    clock = Clock()
    limiter = RegisterLimiter(clock=clock)
    run(limiter.attempt(db, "1.2.3.4"))
    clock.now += KEEP_SECONDS
    run(limiter.attempt(db, "5.6.7.8"))
    rows = run(db.all("SELECT * FROM login_failure"))
    assert len(rows) == 1  # only the new one


def register_rows(db, address):
    key = json.dumps(["register", address])
    return len(run(db.all("SELECT * FROM login_failure WHERE key = ?", key)))


def test_registrations_at_the_same_moment_cant_get_round_the_limit(db):
    """A script sending many registrations at once still gets only 5 through,
    and the refused ones aren't kept (so they don't make the block longer)."""
    limiter = RegisterLimiter(clock=Clock())

    async def all_at_once():
        async def one():
            try:
                await limiter.attempt(Interleaved(db), "1.2.3.4")
            except Exception as error:
                assert error.status_code == 429
                return False
            return True
        return await asyncio.gather(*(one() for _ in range(20)))

    assert run(all_at_once()).count(True) == MAX_REGISTRATIONS
    assert register_rows(db, "1.2.3.4") == MAX_REGISTRATIONS
