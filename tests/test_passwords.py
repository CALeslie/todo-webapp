"""Tests for password hashing (src/passwords.py)."""

import asyncio

import pytest
from sqlmodel import Session, select

from src import passwords
from src.database import get_session
from src.main import app
from src.models import User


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


def test_old_argon2_account_is_upgraded_on_login(anon):
    """Accounts made before the switch still log in, and get the new hash."""
    pwdlib = pytest.importorskip("pwdlib")
    old_hash = pwdlib.PasswordHash.recommended().hash("password123")
    session = next(app.dependency_overrides[get_session]())
    session.add(User(username="old", hashed_password=old_hash))
    session.commit()

    wrong = anon.post("/auth/token", data={"username": "old", "password": "nope"})
    assert wrong.status_code == 401
    assert session.exec(select(User)).one().hashed_password == old_hash

    response = anon.post("/auth/token", data={"username": "old", "password": "password123"})
    assert response.status_code == 200
    session.expire_all()
    new_hash = session.exec(select(User)).one().hashed_password
    assert new_hash.startswith("pbkdf2-sha256$")
    assert run(passwords.verify_password("password123", new_hash))
    assert anon.post("/auth/token", data={"username": "old", "password": "password123"}).status_code == 200
