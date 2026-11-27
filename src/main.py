"""A beginner-friendly to-do API.

Run it with:   fastapi dev src/main.py
Then open:     http://127.0.0.1:8000        (simple page to view and edit your to-dos)
          or:  http://127.0.0.1:8000/docs   (interactive API docs)

To-dos are stored in a SQLite database file (todos.db), so they are kept
when the server restarts. Every to-do belongs to a user, and you only ever
see and change your own (see src/auth.py for how login works).
"""

import math
import sys
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

if __name__ == "main" and "src" not in sys.modules:
    # On a Cloudflare Worker, Wrangler uploads src/'s files as top-level
    # modules, so this file is loaded as `main` and there's no `src` package.
    # Register one that points at this folder, so the imports below work the
    # same as they do locally.
    import types

    _src = types.ModuleType("src")
    _src.__path__ = [str(Path(__file__).parent)]
    sys.modules["src"] = _src

from src.auth import CurrentUser  # noqa: E402  (the block above has to run first)
from src.auth import router as auth_router
from src.database import Database, DbDep
from src.models import PublicPin, Todo, TodoCreate, TodoOrder, TodoPublic, TodoUpdate, User, as_utc
from src.moderation import router as moderation_router


app = FastAPI(
    title="To-do API",
    description="A small CRUD API for learning FastAPI. "
    "Register at /auth/register, then click **Authorize** to log in.",
    version="0.5.0",
)

app.include_router(auth_router)
app.include_router(moderation_router)


# --- Limits -------------------------------------------------------------------
#
# Without these, one account could create tens of thousands of public pins,
# and every user's page would have to download and draw all of them. On
# Cloudflare's free plan a request only gets about 10 ms of CPU time, so a
# list that big would also start to fail.

# Per user. Going over any of these is a 403 with a message saying which.
MAX_TODOS_PER_USER = 100  # all of your to-dos, pinned or not
MAX_PINS_PER_USER = 20  # to-dos with a location, public or private
MAX_PUBLIC_PINS_PER_USER = 10  # pins everyone can see

# GET /pins/public sends at most this many: the newest ones (by id).
MAX_PUBLIC_PINS = 1000

# The web page asks for GET /todos?limit=1000. That's far above
# MAX_TODOS_PER_USER, so it always gets every one of your to-dos.
# Keep MAX_TODOS_PER_USER at or below 1000 so that stays true.


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    """The usual 422 reply, made safe for every input.

    FastAPI's standard 422 echoes the bad input back. If that input is NaN or
    Infinity (which Python's JSON reader accepts), the reply itself can't be
    written as JSON and the server crashes with a 500 instead. Here those
    values are sent back as text ("nan", "inf")."""

    def clean(value):
        if isinstance(value, float) and not math.isfinite(value):
            return str(value)
        if isinstance(value, dict):
            return {key: clean(item) for key, item in value.items()}
        if isinstance(value, list):
            return [clean(item) for item in value]
        return value

    return JSONResponse(status_code=422, content={"detail": clean(jsonable_encoder(exc.errors()))})

class PageStaticFiles(StaticFiles):
    """The built React page, with caching that suits it.

    - index.html and tile-sw.js: "no-cache", meaning "you may keep a copy,
      but ask the server if it's still current before using it", so a new
      build shows up on the next reload.
    - assets/*: Vite puts a hash of each file's contents in its name
      (index-Br1bOXLs.js), so a changed file always gets a new name. The old
      name never changes, so the browser can keep it for a year without asking.
    """

    async def get_response(self, path, scope):
        # _headers holds Cloudflare's caching rules for these files (see
        # frontend/public/_headers). Cloudflare never serves it; nor do we.
        if Path(path).name == "_headers":
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND)
        return await super().get_response(path, scope)

    def file_response(self, full_path, *args, **kwargs):
        response = super().file_response(full_path, *args, **kwargs)
        if Path(full_path).parent.name == "assets":
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response


async def get_todo(db: Database, todo_id: int) -> Todo | None:
    row = await db.first("SELECT * FROM todo WHERE id = ?", todo_id)
    return None if row is None else Todo.model_validate(row)


async def get_todo_or_404(db: Database, todo_id: int, user: User) -> Todo:
    """Fetch one of the user's to-dos. Someone else's to-do gets the same 404
    as a missing one, so users can't even tell which ids exist."""
    todo = await get_todo(db, todo_id)
    if todo is None or todo.user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"To-do {todo_id} not found",
        )
    return todo


def check_location(todo: TodoCreate | Todo, user: User) -> None:
    """A pin needs both a latitude and a longitude, or neither (no pin).
    Only a pinned to-do can be public, and not while its owner is banned
    from public pins."""
    if (todo.latitude is None) != (todo.longitude is None):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Send latitude and longitude together (or both as null to remove the pin)",
        )
    if todo.is_public and todo.latitude is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Only a pinned to-do can be public",
        )
    if todo.is_public and user.is_banned_from_public():
        until = as_utc(user.public_ban_until).strftime("%Y-%m-%d %H:%M UTC")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"You can't make pins public until {until}",
        )


async def count_todos(db: Database, user: User, condition: str = "", skip_id: int | None = None) -> int:
    """How many to-dos the user has, optionally only those matching
    `condition` (a fixed piece of SQL, never from a request). `skip_id`
    leaves one to-do out of the count: the one being changed."""
    sql, params = "SELECT count(*) AS n FROM todo WHERE user_id = ?", [user.id]
    if condition:
        sql += f" AND {condition}"
    if skip_id is not None:
        sql += " AND id != ?"
        params.append(skip_id)
    return (await db.first(sql, *params))["n"]


async def check_pin_limits(db: Database, todo: TodoCreate | Todo, user: User, before: Todo | None = None) -> None:
    """Stop the user going over MAX_PINS_PER_USER or MAX_PUBLIC_PINS_PER_USER.

    `todo` is the to-do as it will be saved; `before` is how it was, for an
    edit (None for a new to-do). Only a to-do that is *becoming* a pin (or
    public) is counted, so moving or renaming one you already have always
    works, even right at the limit."""
    skip_id = None if before is None else before.id
    becomes_pin = todo.latitude is not None and (before is None or before.latitude is None)
    if becomes_pin and await count_todos(db, user, "latitude IS NOT NULL", skip_id) >= MAX_PINS_PER_USER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"You can have at most {MAX_PINS_PER_USER} pins at a time. "
            "Remove a location from one to add another.",
        )
    becomes_public = todo.is_public and (before is None or not before.is_public)
    if becomes_public and await count_todos(db, user, "is_public = 1", skip_id) >= MAX_PUBLIC_PINS_PER_USER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"You can have at most {MAX_PUBLIC_PINS_PER_USER} public pins at a time. "
            "Make one private to make another public.",
        )


# The todo table's columns, apart from id, which the database assigns.
# They're pasted into SQL, so they're fixed here and never come from a request.
EDITABLE_COLUMNS = ["title", "description", "done", "latitude", "longitude", "due_at", "is_public"]
TODO_COLUMNS = EDITABLE_COLUMNS + ["user_id", "position"]


# --- Endpoints --------------------------------------------------------------


@app.get("/health")
def health():
    """A simple health check."""
    return {"status": "ok", "docs": "/docs", "ui": "/"}


@app.get("/ui", include_in_schema=False)
@app.get("/ui/", include_in_schema=False)
def old_ui_address():
    """The page used to live at /ui. Send old links and bookmarks to /.
    307 is a temporary redirect, so browsers don't remember it for good."""
    return RedirectResponse("/", status_code=status.HTTP_307_TEMPORARY_REDIRECT)


@app.get("/todos", response_model=list[TodoPublic], tags=["todos"])
async def list_todos(
    db: DbDep,
    user: CurrentUser,
    done: bool | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    """List your to-dos: open ones first, then done ones, each in your chosen
    order (see `PUT /todos/order`). Optional query parameters:

    - `done=true` / `done=false` to filter by status
    - `limit` and `offset` for pagination
    """
    # done is stored as 0 or 1, so sorting by it puts open (0) before done (1).
    sql, params = "SELECT * FROM todo WHERE user_id = ?", [user.id]
    if done is not None:
        sql += " AND done = ?"
        params.append(done)
    sql += " ORDER BY done, position, id LIMIT ? OFFSET ?"
    rows = await db.all(sql, *params, limit, offset)
    return [Todo.model_validate(row) for row in rows]


@app.put("/todos/order", status_code=status.HTTP_204_NO_CONTENT, tags=["todos"])
async def reorder_todos(payload: TodoOrder, db: DbDep, user: CurrentUser):
    """Reorder your to-dos. Send their ids in the order you want them.

    You can send all of your to-dos or just some (say, only the open ones).
    The ones you send swap their places among themselves, and the rest stay
    where they are. Returns 204 No Content on success.
    """
    ids = payload.ids
    if len(set(ids)) != len(ids):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Each id may appear only once")

    # Load the place of every one of this user's to-dos, then pick out the
    # ones we were sent here in Python. Why not `AND id IN (?, ?, ...)` with
    # one ? per id? Cloudflare D1 refuses any query with more than 100 ?
    # values, so that would break for anyone reordering 100+ to-dos. This
    # query always has exactly one ?, however long the list is.
    rows = await db.all("SELECT id, position FROM todo WHERE user_id = ?", user.id)
    position_of = {row["id"]: row["position"] for row in rows}  # id -> place
    missing = [i for i in ids if i not in position_of]  # not there, or someone else's
    if missing:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"To-do {missing[0]} not found")

    # Take the places these to-dos already use, then hand them out again in
    # the new order: the first id gets the smallest place, and so on.
    places = sorted(position_of[i] for i in ids)
    if len(set(places)) != len(places):
        # Two share a place (e.g. right after an upgrade): make them distinct
        # by moving this group after everything else in the list.
        top = (await db.first("SELECT max(position) AS top FROM todo WHERE user_id = ?", user.id))["top"]
        places = list(range(top + 1, top + 1 + len(ids)))
    # All or nothing, so a failure can't leave the list half reordered.
    # Each UPDATE binds just 2 values, and D1 counts the whole batch as one
    # query, so this stays within D1's limits for any list size.
    await db.batch([
        ("UPDATE todo SET position = ? WHERE id = ?", (place, todo_id)) for todo_id, place in zip(ids, places)
    ])


@app.get("/pins/public", response_model=list[PublicPin], tags=["map"])
async def public_pins(db: DbDep, user: CurrentUser):
    """Every user's public pins (yours included), with who posted each one.

    At most the newest 1000 (by id), oldest first, so the reply stays small
    however many pins there are."""
    # The inner query picks the newest MAX_PUBLIC_PINS (highest ids first);
    # the outer one puts them back in oldest-first order for the page.
    rows = await db.all(
        "SELECT * FROM ("
        " SELECT todo.*, user.username FROM todo JOIN user ON todo.user_id = user.id"
        " WHERE todo.is_public = 1 AND todo.latitude IS NOT NULL ORDER BY todo.id DESC LIMIT ?"
        ") ORDER BY id",
        MAX_PUBLIC_PINS,
    )
    return [PublicPin.model_validate(row) for row in rows]


@app.get("/todos/{todo_id}", response_model=TodoPublic, tags=["todos"])
async def read_todo(todo_id: int, db: DbDep, user: CurrentUser):
    """Get one of your to-dos by its id."""
    return await get_todo_or_404(db, todo_id, user)


@app.post("/todos", response_model=TodoPublic, status_code=status.HTTP_201_CREATED, tags=["todos"])
async def create_todo(payload: TodoCreate, db: DbDep, user: CurrentUser):
    """Create a new to-do owned by you, at the end of your list.
    Returns 201 Created with the new item, or 403 if you're at one of the
    limits (see MAX_TODOS_PER_USER and the others near the top)."""
    if await count_todos(db, user) >= MAX_TODOS_PER_USER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"You can have at most {MAX_TODOS_PER_USER} to-dos. Delete one to add another.",
        )
    check_location(payload, user)
    await check_pin_limits(db, payload, user)
    last = (await db.first("SELECT max(position) AS last FROM todo WHERE user_id = ?", user.id))["last"]
    position = 0 if last is None else last + 1
    todo = Todo.model_validate(payload, update={"user_id": user.id, "position": position})
    columns = ", ".join(TODO_COLUMNS)
    marks = ", ".join("?" for _ in TODO_COLUMNS)
    # The database assigns the id.
    todo.id = await db.run(
        f"INSERT INTO todo ({columns}) VALUES ({marks})", *(getattr(todo, column) for column in TODO_COLUMNS)
    )
    return todo


@app.patch("/todos/{todo_id}", response_model=TodoPublic, tags=["todos"])
async def update_todo(todo_id: int, payload: TodoUpdate, db: DbDep, user: CurrentUser):
    """Update some fields of one of your to-dos. Fields you leave out stay the same.

    To pin it on the map, send `latitude` and `longitude`; to remove the pin,
    send both as `null` (that also makes it private again). Send `due_at` as
    `null` to remove the date."""
    todo = await get_todo_or_404(db, todo_id, user)
    before = todo.model_copy()  # how it was, for check_pin_limits
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("is_public", False) is None:
        del changes["is_public"]  # null means "leave it as it is" here
    todo.sqlmodel_update(changes)
    if todo.latitude is None and "is_public" not in changes:
        # Unpinning makes it private, so pinning it again later doesn't
        # suddenly show it to everyone.
        todo.is_public = False
    check_location(todo, user)  # checks the result, so sending just one half fails
    await check_pin_limits(db, todo, user, before)
    settings = ", ".join(f"{column} = ?" for column in EDITABLE_COLUMNS)
    await db.run(
        f"UPDATE todo SET {settings} WHERE id = ?", *(getattr(todo, column) for column in EDITABLE_COLUMNS), todo.id
    )
    return await get_todo(db, todo.id)


@app.delete("/todos/{todo_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["todos"])
async def delete_todo(todo_id: int, db: DbDep, user: CurrentUser):
    """Delete one of your to-dos. Returns 204 No Content on success."""
    todo = await get_todo_or_404(db, todo_id, user)
    await db.run("DELETE FROM todo WHERE id = ?", todo.id)


# --- The web page -------------------------------------------------------------

# Serve the web page at http://127.0.0.1:8000/. It's a React app whose source
# is in frontend/; `npm run build` there writes the finished files here.
# This has to come last: routes are tried in order, and this one answers
# every path, so anything after it (an endpoint, say) would never be reached.
#
# check_dir=False: if the folder isn't there (a Cloudflare Worker doesn't get
# it yet), the app still starts and the page just answers 404.
STATIC_DIR = Path(__file__).parent / "static"
app.mount("/", PageStaticFiles(directory=STATIC_DIR, html=True, check_dir=False), name="page")


# --- Running on Cloudflare Workers ----------------------------------------------

# On a Worker (Python there runs in Pyodide), Cloudflare calls `Default` for
# every request. Locally nothing here runs, so the `workers` package isn't needed.
if sys.platform == "emscripten":
    from workers import asgi

    Default = asgi.entrypoint(app)
