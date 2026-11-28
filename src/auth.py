"""User accounts and login.

How it works:
1. A user registers with a username and password. We store a *hash* of the
   password (PBKDF2, see passwords.py), never the password itself.
2. To log in, the client sends the username and password to /auth/token and
   gets back an "access token": a JWT, which is a signed string saying
   "this is user 7, valid until <time>".
3. The client sends that token on every request in a header:
       Authorization: Bearer <token>
   The `CurrentUser` dependency checks the signature and loads the user.
   Endpoints that take a `user: CurrentUser` parameter require a login.

Nobody can forge a token without the secret key, so keep it secret.
"""

import functools
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm

from src import passwords
from src.database import Database, DbDep
from src.models import AccountDeletion, Me, Token, User, UserCreate, UserPublic
from src.ratelimit import client_address, login_limiter, register_limiter

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE = timedelta(days=1)


@functools.cache
def load_local_secret_key() -> str:
    """The key on your computer: the SECRET_KEY environment variable if it's
    set, otherwise a random key made once and kept in a .secret_key file
    (ignored by git), so logins survive server restarts. Made on the first
    request, not when the app loads."""
    if key := os.environ.get("SECRET_KEY"):
        return key
    key_file = Path(".secret_key")
    if key_file.exists():
        return key_file.read_text().strip()
    key = secrets.token_hex(32)
    key_file.write_text(key)
    return key


def get_secret_key(request: Request) -> str:
    """The key that signs login tokens, looked up for each request.

    On a Cloudflare Worker it's the SECRET_KEY secret, which arrives with each
    request in the Worker's env (set it with `npx wrangler secret put
    SECRET_KEY`). The Worker never makes one up: every copy of the Worker has
    to use the same key, or a token from one copy would fail on another. And
    Workers don't allow randomness while the app loads, which is why nothing
    here runs until a request comes in."""
    env = request.scope.get("env")
    if env is None:
        return load_local_secret_key()
    key = getattr(env, "SECRET_KEY", None)
    if not key:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="SECRET_KEY isn't set for this Worker. Set it with: npx wrangler secret put SECRET_KEY",
        )
    return str(key)


SecretKey = Annotated[str, Depends(get_secret_key)]

# Tells FastAPI (and the /docs "Authorize" button) where to log in.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/token")


def create_access_token(user: User, secret_key: str) -> str:
    expires = datetime.now(timezone.utc) + ACCESS_TOKEN_EXPIRE
    # "sub" (subject) is the standard JWT field for who the token is about.
    # "salt" ties the token to this exact account (see User.token_salt).
    claims = {"sub": str(user.id), "salt": user.token_salt, "exp": expires}
    return jwt.encode(claims, secret_key, algorithm=ALGORITHM)


async def get_user_by(db: Database, column: str, value) -> User | None:
    """Load one user by "id" or "username", or None if there's no such user.
    Usernames match whatever their capitalization."""
    assert column in ("id", "username")  # never paste anything else into SQL
    collate = " COLLATE NOCASE" if column == "username" else ""
    row = await db.first(f"SELECT * FROM user WHERE {column} = ?{collate}", value)
    return None if row is None else User.model_validate(row)


async def get_current_user(token: Annotated[str, Depends(oauth2_scheme)], db: DbDep, secret_key: SecretKey) -> User:
    """Turn the token from the Authorization header into a User, or reply 401."""
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not logged in, or your login has expired",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, secret_key, algorithms=[ALGORITHM])
        user_id = int(payload["sub"])
    except (jwt.InvalidTokenError, KeyError, ValueError):
        raise unauthorized
    user = await get_user_by(db, "id", user_id)
    # No such user, or a different account now has that id (the old one was
    # deleted): either way, this token doesn't belong to anyone any more.
    if user is None or payload.get("salt") != user.token_salt:
        raise unauthorized
    return user


async def authenticate(db: Database, request: Request, username: str, password: str) -> User:
    """Check a username and password. Returns the user, or replies 401.
    Replies 429 instead after too many recent failures (see src/ratelimit.py).
    A user whose hash uses an older scheme gets a new one (see passwords.py)."""
    address = client_address(request)
    # Written down as a failure *before* the slow password check, so that
    # many requests sent at once can't all slip past the limit.
    attempt = await login_limiter.attempt(db, address, username)
    user = await get_user_by(db, "username", username)
    hashed = user.hashed_password if user else passwords.DUMMY_HASH
    if not await passwords.verify_password(password, hashed) or user is None:
        # Nothing to record: the attempt is already counted as a failure.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Wrong username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    await login_limiter.succeeded(db, attempt)
    if passwords.needs_rehash(user.hashed_password):
        user.hashed_password = await passwords.hash_password(password)
        await db.run("UPDATE user SET hashed_password = ? WHERE id = ?", user.hashed_password, user.id)
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def get_admin_user(user: CurrentUser) -> User:
    """Like CurrentUser, but replies 403 Forbidden unless the user is an admin."""
    if not user.is_admin:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only admins can do that")
    return user


AdminUser = Annotated[User, Depends(get_admin_user)]


# --- Endpoints --------------------------------------------------------------

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserPublic, status_code=status.HTTP_201_CREATED)
async def register(payload: UserCreate, db: DbDep, request: Request):
    """Create an account. Returns 409 Conflict if the username is taken, and
    429 after too many attempts from one address (see src/ratelimit.py)."""
    # First, before any slow work: hashing the password below is the most
    # expensive thing this app does, so a blocked attempt mustn't get there.
    await register_limiter.attempt(db, client_address(request))
    if await get_user_by(db, "username", payload.username) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="That username is taken")

    is_first_user = await db.first("SELECT id FROM user LIMIT 1") is None
    user = User(username=payload.username, hashed_password=await passwords.hash_password(payload.password))
    # The check above can miss a registration of the same name that arrived
    # at the same moment. So the insert checks again, in the same statement,
    # and inserts nothing (RETURNING gives back no row) if the name is taken.
    # Any other problem still raises an error.
    inserted = await db.first(
        "INSERT INTO user (username, hashed_password, is_admin, public_ban_until, token_salt)"
        " SELECT ?, ?, ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM user WHERE username = ? COLLATE NOCASE)"
        " RETURNING id",
        user.username, user.hashed_password, user.is_admin, user.public_ban_until, user.token_salt,
        user.username,
    )
    if inserted is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="That username is taken")
    user.id = inserted["id"]

    # To-dos made before accounts existed have no owner. Give them to the
    # first person who registers, so they aren't lost. (A separate step,
    # because it needs the new user's id.)
    if is_first_user:
        await db.run("UPDATE todo SET user_id = ? WHERE user_id IS NULL", user.id)
    return user


@router.post("/token", response_model=Token)
async def login(
    form: Annotated[OAuth2PasswordRequestForm, Depends()], db: DbDep, request: Request, secret_key: SecretKey
):
    """Log in with a username and password (sent as form fields, which is
    what the OAuth2 standard and the /docs Authorize button use)."""
    user = await authenticate(db, request, form.username, form.password)
    return Token(access_token=create_access_token(user, secret_key))


@router.post("/delete-account", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(payload: AccountDeletion, db: DbDep, request: Request):
    """Permanently delete an account and everything it owns: all its to-dos
    (and so all its pins, public ones included) and its notices. Needs the
    account's username and password. Can't be undone."""
    user = await authenticate(db, request, payload.username, payload.password)
    await db.batch([  # all or nothing
        ("DELETE FROM todo WHERE user_id = ?", (user.id,)),
        ("DELETE FROM notice WHERE user_id = ?", (user.id,)),
        ("DELETE FROM user WHERE id = ?", (user.id,)),
    ])


@router.get("/me", response_model=Me)
def read_me(user: CurrentUser):
    """Who am I logged in as, am I an admin, and am I banned from public pins?"""
    return user
