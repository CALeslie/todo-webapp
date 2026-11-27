"""Models describe the shape of the data.

SQLModel classes are Pydantic models: they check requests and shape
responses. User, Todo and Notice are what a row of each table holds; the
tables themselves are defined in migrations/, and src/database.py runs the
queries. A row from the database becomes a model with Model.model_validate(row).
"""

import math
import secrets
from datetime import datetime, timezone

from pydantic import field_validator, model_validator
from sqlmodel import Field, SQLModel


def as_utc(value: datetime | None) -> datetime | None:
    """Store and send every date-time in UTC.

    A time with a zone (like "2026-12-01T09:00:00+01:00") is converted to UTC.
    A time without one is taken to be UTC already. SQLite forgets the zone
    when it saves a time, so times read back from the database get it again
    here, and the API always sends them with a "Z" (= UTC) on the end.
    """
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def finite(value: float | None) -> float | None:
    """Reject NaN and infinity. JSON from Python clients can contain them,
    and they slip past the range checks (NaN isn't < or > anything)."""
    if value is not None and not math.isfinite(value):
        raise ValueError("must be a real number")
    return value


DESCRIPTION_MAX = 2000


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# --- Users --------------------------------------------------------------------


class User(SQLModel):
    """A row of the user table. We never store the password itself, only a hash of it.

    is_admin: admins can delete anyone's public pins. Make someone an admin
    with `python -m src.make_admin <username>`.
    public_ban_until: if this is in the future, the user can't make pins
    public until then (an admin can set it when deleting one of their pins).
    """

    id: int | None = None  # None until the database assigns one
    username: str = Field(max_length=50)
    hashed_password: str
    is_admin: bool = False
    public_ban_until: datetime | None = None
    # A random value built into this user's login tokens. Tokens only work
    # while it matches, so a deleted account's old tokens can never log in as
    # a new account that happens to get the same id.
    token_salt: str = Field(default_factory=lambda: secrets.token_hex(8))

    def is_banned_from_public(self) -> bool:
        return self.public_ban_until is not None and as_utc(self.public_ban_until) > utc_now()


class UserCreate(SQLModel):
    """What a client sends to register."""

    username: str = Field(
        min_length=3, max_length=50,
        # Only these ASCII characters, so a name can't pass for another one
        # using lookalike letters or invisible characters. It goes in
        # schema_extra because SQLModel's own `regex=` is silently ignored.
        schema_extra={"pattern": r"^[A-Za-z0-9_.-]+$", "examples": ["alice"]},
    )
    password: str = Field(min_length=8, max_length=128, schema_extra={"examples": ["correct horse"]})


class UserPublic(SQLModel):
    """What the API sends back about a user. No password hash here!"""

    id: int
    username: str


class AccountDeletion(SQLModel):
    """What a client sends to delete an account: the username and password,
    so nobody can delete an account they can't log in to."""

    username: str
    password: str


class Me(SQLModel):
    """What /auth/me sends back: who you are and what you're allowed to do."""

    id: int
    username: str
    is_admin: bool
    public_ban_until: datetime | None  # null, or when your ban on public pins ends

    _ban_utc = field_validator("public_ban_until")(as_utc)


class Token(SQLModel):
    """The response from a successful login."""

    access_token: str
    token_type: str = "bearer"


# --- To-dos -------------------------------------------------------------------


class TodoBase(SQLModel):
    """Fields shared by every to-do model."""

    title: str = Field(min_length=1, max_length=200, schema_extra={"examples": ["Buy groceries"]})
    description: str | None = Field(
        default=None, max_length=DESCRIPTION_MAX, schema_extra={"examples": ["Milk, eggs, bread"]},
    )
    done: bool = False
    # An optional pin on the map. Set both or neither.
    latitude: float | None = Field(default=None, ge=-90, le=90, schema_extra={"examples": [51.5072]})
    longitude: float | None = Field(default=None, ge=-180, le=180, schema_extra={"examples": [-0.1276]})
    # Optional date and time the to-do is due.
    due_at: datetime | None = Field(default=None, schema_extra={"examples": ["2026-12-01T09:30:00Z"]})
    # Public pins show up on everyone's map, with the owner's username.
    # Only a pinned to-do can be public.
    is_public: bool = False

    _due_at_utc = field_validator("due_at")(as_utc)
    _finite_location = field_validator("latitude", "longitude")(finite)


class Todo(TodoBase):
    """A row of the todo table. The id is None until the database assigns one.

    user_id links each to-do to the user who owns it (a "foreign key").
    position is where it sits in its owner's list: smaller numbers come first.
    """

    id: int | None = None
    user_id: int | None = None
    position: int = 0


class TodoCreate(TodoBase):
    """What a client sends to create a to-do. The owner comes from the login
    token, not from the request body, so nobody can create to-dos for others."""


class TodoPublic(TodoBase):
    """What the API sends back. Here the id is always set."""

    id: int


class TodoOrder(SQLModel):
    """What a client sends to reorder to-dos: ids in the order they want."""

    # At most 1000, the most GET /todos returns at once, so a client can't
    # send a huge list that makes the server do lots of work for nothing.
    ids: list[int] = Field(min_length=1, max_length=1000, schema_extra={"examples": [[3, 1, 2]]})


class TodoUpdate(SQLModel):
    """What a client sends to change a to-do. Every field is optional,
    so the client only sends the fields it wants to change."""

    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX)
    done: bool | None = None
    # Send both to move the pin, or both as null to remove it.
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    due_at: datetime | None = None  # null removes the date
    is_public: bool | None = None

    _due_at_utc = field_validator("due_at")(as_utc)
    _finite_location = field_validator("latitude", "longitude")(finite)

    @model_validator(mode="after")
    def no_null_for_required_fields(self):
        """Every to-do must have a title and a done/open state, so these can
        be left out of an update but not set to null."""
        for name in ("title", "done"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} can't be null (leave it out to keep it as it is)")
        return self


class PublicPin(SQLModel):
    """A public pin as everyone sees it: the to-do plus who posted it."""

    id: int
    title: str
    description: str | None
    done: bool
    due_at: datetime | None
    latitude: float
    longitude: float
    username: str

    _due_at_utc = field_validator("due_at")(as_utc)


# --- Moderation -----------------------------------------------------------------


class PinRemoval(SQLModel):
    """What an admin sends when deleting someone's public pin."""

    reason: str = Field(min_length=1, max_length=500, schema_extra={"examples": ["Shares a private address"]})
    # Optional: stop the owner making pins public for this many days.
    ban_days: int | None = Field(default=None, ge=1, le=3650, schema_extra={"examples": [7]})


class Notice(SQLModel):
    """A row of the notice table: a message for a user, shown as a popup the next time they open the site.
    Made when an admin deletes one of their public pins."""

    id: int | None = None
    user_id: int                   # who it's for
    pin_title: str                 # the deleted to-do's title, so they know which one
    reason: str
    ban_until: datetime | None = None
    created_at: datetime = Field(default_factory=utc_now)
    seen: bool = False             # set once they've dismissed the popup


class NoticePublic(SQLModel):
    """A notice as the API sends it."""

    id: int
    pin_title: str
    reason: str
    ban_until: datetime | None
    created_at: datetime

    _times_utc = field_validator("ban_until", "created_at")(as_utc)
