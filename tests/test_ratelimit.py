"""Tests for the login rate limiter (src/ratelimit.py) on its own, against
both databases. The tests in test_todos.py check it through the API."""

import pytest

from src.ratelimit import MAX_PER_ACCOUNT, MAX_PER_ADDRESS, WINDOW_SECONDS, LoginLimiter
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
    for _ in range(times):
        run(limiter.failed(db, address, username))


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
    fail(limiter, db, "1.2.3.4", "alice", MAX_PER_ACCOUNT)
    fail(limiter, db, "1.2.3.4", "bob", MAX_PER_ACCOUNT)
    run(limiter.succeeded(db, "1.2.3.4", "alice"))
    assert not is_blocked(limiter, db, "1.2.3.4", "alice")
    assert is_blocked(limiter, db, "1.2.3.4", "bob")


def test_usernames_cant_be_mixed_up_with_addresses(db):
    """The stored keys can't collide, whatever characters a name contains."""
    limiter = LoginLimiter(clock=Clock())
    fail(limiter, db, "1.2.3.4", "a b", MAX_PER_ACCOUNT)
    assert not is_blocked(limiter, db, "1.2.3.4 a", "b")


def test_expired_failures_are_deleted(db):
    """The table doesn't grow forever: old failures go when new ones arrive."""
    clock = Clock()
    limiter = LoginLimiter(clock=clock)
    fail(limiter, db, "1.2.3.4", "alice", 3)
    clock.now += WINDOW_SECONDS
    fail(limiter, db, "5.6.7.8", "bob")
    rows = run(db.all("SELECT * FROM login_failure"))
    assert len(rows) == 2  # bob's account and address rows only
