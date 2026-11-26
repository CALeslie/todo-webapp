"""Password hashing with PBKDF2-SHA256 through the WebCrypto API.

We never store a password, only a hash made from it and a random salt. The
hash is made with PBKDF2: it runs SHA-256 over and over (ITERATIONS times),
so each guess costs an attacker real time.

On Cloudflare Workers, Python runs inside the JavaScript runtime (Pyodide),
and the hashing is done by the runtime's WebCrypto API, `crypto.subtle`.
Anywhere else (your computer, the tests) Python's own hashlib does the same
calculation. Both give exactly the same bytes for the same inputs, so a hash
made in one place can be checked in the other.

A stored hash looks like this, with the salt and hash in base64:
    pbkdf2-sha256$100000$<salt>$<hash>

Accounts made before this module existed have argon2 hashes ("$argon2...").
Those can still log in where the pwdlib package is installed, and auth.py
then replaces the hash with a PBKDF2 one (see `needs_rehash`).
"""

import asyncio
import base64
import hashlib
import hmac
import secrets
import sys

SCHEME = "pbkdf2-sha256"
# Cloudflare's WebCrypto refuses PBKDF2 with more than 100,000 iterations,
# so this is as high as it can go there.
ITERATIONS = 100_000
SALT_BYTES = 16
HASH_BYTES = 32

# True inside Pyodide, which is how Cloudflare Workers run Python.
ON_WORKERS = sys.platform == "emscripten"


def b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def b64decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


async def derive(password: bytes, salt: bytes, iterations: int) -> bytes:
    """Run PBKDF2-SHA256 and return HASH_BYTES bytes."""
    if ON_WORKERS:
        return await _derive_webcrypto(password, salt, iterations)
    # hashlib blocks while it works, so run it in a thread to keep the
    # server answering other requests in the meantime.
    return await asyncio.to_thread(hashlib.pbkdf2_hmac, "sha256", password, salt, iterations, HASH_BYTES)


async def _derive_webcrypto(password: bytes, salt: bytes, iterations: int) -> bytes:
    # These modules only exist inside Pyodide.
    from js import Object, crypto
    from pyodide.ffi import to_js

    key = await crypto.subtle.importKey("raw", to_js(password), "PBKDF2", False, to_js(["deriveBits"]))
    params = to_js(
        {"name": "PBKDF2", "hash": "SHA-256", "salt": to_js(salt), "iterations": iterations},
        dict_converter=Object.fromEntries,
    )
    bits = await crypto.subtle.deriveBits(params, key, HASH_BYTES * 8)
    return bits.to_bytes()


async def hash_password(password: str) -> str:
    salt = secrets.token_bytes(SALT_BYTES)
    digest = await derive(password.encode(), salt, ITERATIONS)
    return f"{SCHEME}${ITERATIONS}${b64encode(salt)}${b64encode(digest)}"


async def verify_password(password: str, stored: str) -> bool:
    """Does `password` match the stored hash? A malformed hash never matches."""
    if stored.startswith("$argon2"):
        return _verify_argon2(password, stored)
    try:
        scheme, iterations, salt, expected = stored.split("$")
        if scheme != SCHEME:
            return False
        iterations, salt, expected = int(iterations), b64decode(salt), b64decode(expected)
    except ValueError:  # wrong number of parts, not a number, or bad base64
        return False
    digest = await derive(password.encode(), salt, iterations)
    # compare_digest takes the same time wherever the bytes differ, so the
    # response time doesn't hint at how close a guess was.
    return hmac.compare_digest(digest, expected)


def needs_rehash(stored: str) -> bool:
    """True if the hash should be replaced (old scheme or iteration count)
    the next time the user logs in with the right password."""
    return not stored.startswith(f"{SCHEME}${ITERATIONS}$")


def _verify_argon2(password: str, stored: str) -> bool:
    try:
        from pwdlib import PasswordHash
    except ImportError:  # not installed (on Workers, for one)
        return False
    return PasswordHash.recommended().verify(password, stored)


# Checked when the username doesn't exist, so that takes as long as a real
# check and response times don't reveal which usernames are taken.
DUMMY_HASH = f"{SCHEME}${ITERATIONS}${b64encode(b'dummy-salt-0000!')}${b64encode(bytes(HASH_BYTES))}"
