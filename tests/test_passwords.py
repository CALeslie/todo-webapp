"""Tests for password hashing (src/passwords.py)."""

import asyncio

import pytest

from src import passwords
from tests.conftest import run_db


def run(coroutine):
    return asyncio.run(coroutine)


def test_hash_and_verify():
    stored = run(passwords.hash_password("password123"))
    assert stored.startswith(f"pbkdf2-sha256${passwords.ITERATIONS}$")
    assert "password123" not in stored
    assert run(passwords.verify_password("password123", stored))
    assert not run(passwords.verify_password("password124", stored))


def test_same_password_gets_a_different_salt():
    first = run(passwords.hash_password("password123"))
    second = run(passwords.hash_password("password123"))
    assert first != second
    assert run(passwords.verify_password("password123", second))


def test_matches_webcrypto():
    """The same inputs give the same result as WebCrypto's PBKDF2 (this value
    came from crypto.subtle.deriveBits in Node), so hashes made locally and
    on Cloudflare can be checked by either."""
    derived = run(passwords.derive(b"correct horse", b"0123456789abcdef", 100_000))
    assert passwords.b64encode(derived) == "WYEVV1ul0qBt7iGnOFpq5RmH0aOFvmOKTlUAgn9mWYM"


@pytest.mark.parametrize("stored", ["", "nonsense", "pbkdf2-sha256$abc$x$y", "pbkdf2-sha256$100000$!!$!!"])
def test_malformed_hash_never_matches(stored):
    assert not run(passwords.verify_password("password123", stored))


def test_needs_rehash():
    assert not passwords.needs_rehash(run(passwords.hash_password("password123")))
    assert passwords.needs_rehash("pbkdf2-sha256$1000$c2FsdA$aGFzaA")
    assert passwords.needs_rehash("$argon2id$v=19$m=65536,t=3,p=4$abc$def")


def stored_hash(db):
    return run_db(db.first("SELECT hashed_password FROM user"))["hashed_password"]


def test_old_argon2_account_is_upgraded_on_login(anon, db):
    """Accounts made before the switch still log in, and get the new hash."""
    pwdlib = pytest.importorskip("pwdlib")
    old_hash = pwdlib.PasswordHash.recommended().hash("password123")
    run_db(db.run("INSERT INTO user (username, hashed_password, token_salt) VALUES ('old', ?, 'salt')", old_hash))

    wrong = anon.post("/auth/token", data={"username": "old", "password": "nope"})
    assert wrong.status_code == 401
    assert stored_hash(db) == old_hash

    response = anon.post("/auth/token", data={"username": "old", "password": "password123"})
    assert response.status_code == 200
    new_hash = stored_hash(db)
    assert new_hash.startswith("pbkdf2-sha256$")
    assert run(passwords.verify_password("password123", new_hash))
    assert anon.post("/auth/token", data={"username": "old", "password": "password123"}).status_code == 200
