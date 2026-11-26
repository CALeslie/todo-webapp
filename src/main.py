"""A beginner-friendly to-do API.

Run it with:   fastapi dev src/main.py
Then open:     http://127.0.0.1:8000        (simple page to view and edit your to-dos)
          or:  http://127.0.0.1:8000/docs   (interactive API docs)

To-dos are stored in a SQLite database file (todos.db), so they are kept
when the server restarts. Every to-do belongs to a user, and you only ever
see and change your own (see src/auth.py for how login works).
"""

import math
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session, func, select

from src.auth import CurrentUser
from src.auth import router as auth_router
from src.database import SessionDep, create_db_and_tables
from src.models import PublicPin, Todo, TodoCreate, TodoOrder, TodoPublic, TodoUpdate, User, as_utc
from src.moderation import router as moderation_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Code before `yield` runs once when the server starts."""
    create_db_and_tables()
    yield


app = FastAPI(
    title="To-do API",
    description="A small CRUD API for learning FastAPI. "
    "Register at /auth/register, then click **Authorize** to log in.",
    version="0.5.0",
    lifespan=lifespan,
)

app.include_router(auth_router)
app.include_router(moderation_router)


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

    def file_response(self, full_path, *args, **kwargs):
        response = super().file_response(full_path, *args, **kwargs)
        if Path(full_path).parent.name == "assets":
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
        return response


def get_todo_or_404(session: Session, todo_id: int, user: User) -> Todo:
    """Fetch one of the user's to-dos. Someone else's to-do gets the same 404
    as a missing one, so users can't even tell which ids exist."""
    todo = session.get(Todo, todo_id)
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
def list_todos(
    session: SessionDep,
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
    # Roughly: SELECT * FROM todo WHERE user_id = ? [AND done = ?]
    #          ORDER BY done, position, id LIMIT ? OFFSET ?
    # done is stored as 0 or 1, so sorting by it puts open (0) before done (1).
    query = select(Todo).where(Todo.user_id == user.id)
    if done is not None:
        query = query.where(Todo.done == done)
    query = query.order_by(Todo.done, Todo.position, Todo.id).offset(offset).limit(limit)
    return session.exec(query).all()


@app.put("/todos/order", status_code=status.HTTP_204_NO_CONTENT, tags=["todos"])
def reorder_todos(payload: TodoOrder, session: SessionDep, user: CurrentUser):
    """Reorder your to-dos. Send their ids in the order you want them.

    You can send all of your to-dos or just some (say, only the open ones).
    The ones you send swap their places among themselves, and the rest stay
    where they are. Returns 204 No Content on success.
    """
    ids = payload.ids
    if len(set(ids)) != len(ids):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Each id may appear only once")

    todos = session.exec(select(Todo).where(Todo.user_id == user.id, Todo.id.in_(ids))).all()
    if len(todos) != len(ids):  # some ids are missing or belong to someone else
        found = {todo.id for todo in todos}
        missing = [i for i in ids if i not in found]
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=f"To-do {missing[0]} not found")

    # Take the places these to-dos already use, then hand them out again in
    # the new order: the first id gets the smallest place, and so on.
    by_id = {todo.id: todo for todo in todos}
    places = sorted(todo.position for todo in todos)
    if len(set(places)) != len(places):
        # Two share a place (e.g. right after an upgrade): make them distinct
        # by moving this group after everything else in the list.
        top = session.exec(select(func.max(Todo.position)).where(Todo.user_id == user.id)).one()
        places = list(range(top + 1, top + 1 + len(ids)))
    for todo_id, place in zip(ids, places):
        by_id[todo_id].position = place
        session.add(by_id[todo_id])
    session.commit()


@app.get("/pins/public", response_model=list[PublicPin], tags=["map"])
def public_pins(session: SessionDep, user: CurrentUser):
    """Every user's public pins (yours included), with who posted each one."""
    # Roughly: SELECT todo.*, user.username FROM todo JOIN user ON ...
    #          WHERE is_public AND latitude IS NOT NULL
    rows = session.exec(
        select(Todo, User.username)
        .join(User, Todo.user_id == User.id)
        .where(Todo.is_public == True, Todo.latitude.is_not(None))  # noqa: E712
        .order_by(Todo.id)
    ).all()
    return [PublicPin.model_validate({**todo.model_dump(), "username": username}) for todo, username in rows]


@app.get("/todos/{todo_id}", response_model=TodoPublic, tags=["todos"])
def read_todo(todo_id: int, session: SessionDep, user: CurrentUser):
    """Get one of your to-dos by its id."""
    return get_todo_or_404(session, todo_id, user)


@app.post("/todos", response_model=TodoPublic, status_code=status.HTTP_201_CREATED, tags=["todos"])
def create_todo(payload: TodoCreate, session: SessionDep, user: CurrentUser):
    """Create a new to-do owned by you, at the end of your list.
    Returns 201 Created with the new item."""
    last = session.exec(select(func.max(Todo.position)).where(Todo.user_id == user.id)).one()
    position = 0 if last is None else last + 1
    check_location(payload, user)
    todo = Todo.model_validate(payload, update={"user_id": user.id, "position": position})
    session.add(todo)
    session.commit()  # saves to the database, which assigns the id
    session.refresh(todo)  # reloads the row so todo.id is filled in
    return todo


@app.patch("/todos/{todo_id}", response_model=TodoPublic, tags=["todos"])
def update_todo(todo_id: int, payload: TodoUpdate, session: SessionDep, user: CurrentUser):
    """Update some fields of one of your to-dos. Fields you leave out stay the same.

    To pin it on the map, send `latitude` and `longitude`; to remove the pin,
    send both as `null` (that also makes it private again). Send `due_at` as
    `null` to remove the date."""
    todo = get_todo_or_404(session, todo_id, user)
    changes = payload.model_dump(exclude_unset=True)
    if changes.get("is_public", False) is None:
        del changes["is_public"]  # null means "leave it as it is" here
    todo.sqlmodel_update(changes)
    if todo.latitude is None and "is_public" not in changes:
        # Unpinning makes it private, so pinning it again later doesn't
        # suddenly show it to everyone.
        todo.is_public = False
    check_location(todo, user)  # checks the result, so sending just one half fails
    session.add(todo)
    session.commit()
    session.refresh(todo)
    return todo


@app.delete("/todos/{todo_id}", status_code=status.HTTP_204_NO_CONTENT, tags=["todos"])
def delete_todo(todo_id: int, session: SessionDep, user: CurrentUser):
    """Delete one of your to-dos. Returns 204 No Content on success."""
    todo = get_todo_or_404(session, todo_id, user)
    session.delete(todo)
    session.commit()


# --- The web page -------------------------------------------------------------

# Serve the web page at http://127.0.0.1:8000/. It's a React app whose source
# is in frontend/; `npm run build` there writes the finished files here.
# This has to come last: routes are tried in order, and this one answers
# every path, so anything after it (an endpoint, say) would never be reached.
STATIC_DIR = Path(__file__).parent / "static"
app.mount("/", PageStaticFiles(directory=STATIC_DIR, html=True), name="page")
